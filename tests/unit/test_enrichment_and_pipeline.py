import json
import re
from datetime import timedelta

import httpx
import pytest

from builders import BODY
from conftest import NOW, issue_node, issue_page, repo_json
from scout.config import Config, RepositorySettings
from scout.enrichment import is_claim, parse_issue, parse_repository
from scout.pipeline import run_ranking
from scout.storage import Store

pytestmark = pytest.mark.anyio

USER = {"login": "ann", "__typename": "User"}
BOT = {"login": "bot", "__typename": "Bot"}


def pull(author=USER, association="CONTRIBUTOR", merged="2026-12-20T00:00:00Z"):
    return {
        "createdAt": "2026-12-19T00:00:00Z",
        "mergedAt": merged,
        "authorAssociation": association,
        "author": author,
    }


def repo_node(*pulls):
    return {
        "diskUsage": 1024**2,
        "contributingGuidelines": None,
        "latestRelease": None,
        "pullRequests": {"nodes": list(pulls)},
    }


def comment(body, author=USER, association="NONE"):
    return {
        "createdAt": "2026-12-20T00:00:00Z",
        "authorAssociation": association,
        "author": author,
        "body": body,
    }


def facts_node(*comments, events=()):
    return {
        "state": "OPEN",
        "updatedAt": "2026-12-20T00:00:00Z",
        "assignees": {"totalCount": 0},
        "reactions": {"totalCount": 0},
        "comments": {"totalCount": len(comments), "nodes": list(comments)},
        "timelineItems": {"nodes": list(events)},
    }


@pytest.mark.parametrize(
    "text",
    [
        "I'd like to work on this",
        "I\u2019m working on this now",
        "Can I take this?",
        "please assign this to me",
        "/assign",
        "I'll submit a PR tomorrow",
    ],
)
def test_claims(text):
    assert is_claim(text)


@pytest.mark.parametrize(
    "text",
    ["This is not working on Linux", "> I'd like to work on this\nAny news?", "Who can fix it?"],
)
def test_not_claims(text):
    assert not is_claim(text)


def test_repository_facts_exclude_bots_and_separate_the_team():
    team = pull({"login": "bob", "__typename": "User"}, "MEMBER")
    facts = parse_repository("a/b", repo_node(pull(), pull(), team, pull(BOT), pull(None)), NOW)
    assert facts.merged_sample == 4
    assert (facts.distinct_authors, facts.outside_authors) == (2, 1)
    assert facts.outside_median_merge_hours == 24
    assert facts.size_gb == 1
    assert parse_repository("a/b", repo_node(), NOW).last_merged_at is None


def test_issue_facts_separate_closing_and_mentioning_pull_requests():
    def event(number, state, closes):
        source = {"__typename": "PullRequest", "number": number, "state": state}
        return {"willCloseTarget": closes, "source": source}

    node = facts_node(
        comment("I will fix this", author=BOT),
        comment("Thanks", association="MEMBER"),
        events=[
            event(1, "OPEN", True),
            event(2, "OPEN", False),
            event(3, "CLOSED", True),
            {"willCloseTarget": False, "source": {"__typename": "Issue"}},
        ],
    )
    facts = parse_issue("a/b#9", node, NOW)
    assert (facts.open_closing_prs, facts.open_mentioning_prs) == ((1,), (2,))
    assert facts.maintainer_commented
    assert facts.last_claim_at is None  # the only claim came from a bot


class Killed(Exception):
    """Stands in for the process dying: nothing in the pipeline handles it."""


class FakeGitHub:
    """Two repositories with two issues each. Counts each kind of request."""

    def __init__(self):
        self.calls = {"search": 0, "repository": 0, "issues": 0}
        self.crash_on_issues_of = None

    def __call__(self, request):
        if request.method == "GET":
            return httpx.Response(200, json=repo_json(request.url.path.removeprefix("/repos/")))
        body = json.loads(request.content)
        query, variables = body["query"], body["variables"]
        if "IssueSearch" in query:
            self.calls["search"] += 1
            nodes = [issue_node(n, title="Race condition in lock", body=BODY) for n in (1, 2)]
            return httpx.Response(200, json=issue_page(nodes))
        if "RepositoryFacts" in query:
            self.calls["repository"] += 1
            data = {"rateLimit": {"cost": 1}, "repository": repo_node(pull())}
            return httpx.Response(200, json={"data": data})
        self.calls["issues"] += 1
        if variables["owner"] == self.crash_on_issues_of:
            raise Killed
        numbers = re.findall(r"i(\d+): issue", query)
        # Issue 2 was transferred away, so GitHub returns null for it plus an error.
        found = {f"i{n}": facts_node() if n == "1" else None for n in numbers}
        return httpx.Response(
            200,
            json={
                "data": {"rateLimit": {"cost": 1}, "repository": found},
                "errors": [{"type": "NOT_FOUND", "message": "gone"}],
            },
        )


CONFIG = Config(repositories=RepositorySettings(watchlist=("a/one", "b/two")))


async def test_ranking_run_keeps_partial_batches_and_caches(make_client, metrics):
    github = FakeGitHub()
    client = make_client(github)
    with Store(":memory:") as store:
        ranked, failures = await run_ranking(client, store, CONFIG, metrics, NOW)
        assert failures == []
        assert len(ranked) == 4
        enriched = {a.key for a in ranked if a.candidate.issue_facts}
        assert enriched == {"a/one#1", "b/two#1"}
        assert store.run_statuses() == ["finished"]

        await run_ranking(client, store, CONFIG, metrics, NOW + timedelta(hours=1))
        assert github.calls["repository"] == 2  # served from the cache
        await run_ranking(client, store, CONFIG, metrics, NOW + timedelta(hours=25))
        assert github.calls["repository"] == 4  # the cache expired


async def test_interrupted_run_keeps_finished_work(make_client, metrics, tmp_path):
    github = FakeGitHub()
    github.crash_on_issues_of = "b"
    path = tmp_path / "scout.db"
    with Store(path) as store, pytest.raises(Killed):
        await run_ranking(make_client(github), store, CONFIG, metrics, NOW)

    github.crash_on_issues_of = None
    with Store(path) as store:
        ranked, _ = await run_ranking(make_client(github), store, CONFIG, metrics, NOW)
        assert store.run_statuses() == ["interrupted", "finished"]
    assert len(ranked) == 4
    assert github.calls["repository"] == 2  # not fetched again after the crash
