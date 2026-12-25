import json
import re
from datetime import timedelta

import httpx
import pytest

from builders import BODY, repository_facts
from conftest import NOW, issue_node, issue_page, repo_json
from scout.claims import is_claim, is_confirmation, is_doubt, is_hold, opened_prs
from scout.config import Config, EnrichmentSettings, RepositorySettings
from scout.enrichment import parse_issue, parse_repository
from scout.pipeline import run_ranking
from scout.storage import Store

pytestmark = pytest.mark.anyio

USER = {"login": "ann", "__typename": "User"}
IN_REPO = {"repository": {"nameWithOwner": "a/b"}}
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
        source = {"__typename": "PullRequest", "number": number, "state": state, **IN_REPO}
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


def test_repository_rules_on_ai_are_collected():
    node = repo_node() | {"agents": {"text": "We do not accept LLM-generated contributions."}}
    facts = parse_repository("acme/db", node, NOW)
    assert facts.ai_policy == "banned"
    assert parse_repository("acme/db", repo_node(), NOW).ai_policy == "not_found"


async def test_beginner_issues_are_looked_up_before_higher_scores(make_client, metrics):
    looked_up = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=repo_json("a/one"))
        query = json.loads(request.content)["query"]
        if "IssueSearch" in query:
            strong = issue_node(1, title="API error", body=BODY)
            labels = {"nodes": [{"name": "Good-First-Issue"}]}
            weak = issue_node(2, title="Tidy up", body="Rename things. " * 10, labels=labels)
            return httpx.Response(200, json=issue_page([strong, weak]))
        if "RepositoryFacts" in query:
            return httpx.Response(200, json={"data": {"repository": repo_node(pull())}})
        looked_up.extend(re.findall(r"i(\d+): issue", query))
        return httpx.Response(200, json={"data": {"repository": {"i2": facts_node()}}})

    config = Config(
        repositories=RepositorySettings(watchlist=("a/one",)),
        enrichment=EnrichmentSettings(max_issues=1),
    )
    with Store(":memory:") as store:
        await run_ranking(make_client(handler), store, config, metrics, NOW)
    assert looked_up == ["2"]


async def test_facts_saved_before_ai_rules_existed_are_fetched_again(make_client, metrics):
    github = FakeGitHub()
    with Store(":memory:") as store:
        store.save_repository_facts(repository_facts("a/one", ai_policy=None))
        store.save_repository_facts(repository_facts("b/two", ai_policy="allowed"))
        await run_ranking(make_client(github), store, CONFIG, metrics, NOW)
    assert github.calls["repository"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "Hello, would love to take this on!",
        "Hi, I'm picking this up and will open a draft PR in the next few days.",
        "I can take this up if maintainers agree.",
        "I am interested to work on this",
        "Opened #77163 as a Draft follow-up.",
        "@ann I opened #77620, which fixes the HTTP 500",
        "Thanks for picking this up!",
        "I'm looking into this.",
        "I'd like to extract the task error helpers. Is this scope available and useful?",
        "Our team would like to contribute to this issue",
        "Can I get assigned to this issue",
        "With your patch, all four retried once.",
    ],
)
def test_real_claim_wording_is_caught(text):
    assert is_claim(text)


@pytest.mark.parametrize(
    "text",
    [
        "I'm not working on it myself.",
        "I have not opened a PR because the fix depends on the design.",
        "Nobody is working on a fix as far as I know.",
        "I won't open a PR for this one.",
        "If you are interested in working on this, read the guide first.",
        "I'd like to ask which fix you prefer.",
        "I can reproduce this on main.",
    ],
)
def test_other_wording_is_not_a_claim(text):
    assert not is_claim(text)


def test_holds_are_recognized():
    assert is_hold("The upstream issue is still on hold so you can't pick this up")
    assert is_hold("I'd like this once it's ready for contributions")
    assert is_hold("so the Core team will take it.")
    assert not is_hold("Threads hold on to the lock")


def test_pull_request_announced_in_a_comment_counts_as_competing():
    assert opened_prs("I've opened #12 with a fix, see #99\nRelated: #13") == {12, 99}
    source = {"__typename": "PullRequest", "number": 12, "state": "OPEN", **IN_REPO}
    event = {"willCloseTarget": False, "source": source}
    node = facts_node(comment("I've opened #12 with a fix"), events=[event])
    assert parse_issue("a/b#9", node, NOW).open_closing_prs == (12,)

    elsewhere = event | {"source": source | {"repository": {"nameWithOwner": "fork/b"}}}
    facts = parse_issue("a/b#9", facts_node(events=[elsewhere]), NOW)
    assert facts.open_closing_prs == facts.open_mentioning_prs == ()


@pytest.mark.parametrize(
    "text",
    [
        "I tried this against current main and could not reproduce it.",
        "I tried this today on main against real Bedrock and I could not get the hang.",
        "Looks already fixed on `develop`.",
        "Fixed on main in 40ea83a120. Could you retest?",
        "I haven't found evidence that this occurs in production.",
        "IMO it's working as intended.",
        "The fix for this is in Ray 2.60.0 and later",
        "The check is already in place. So can this issue be closed?",
        "I agree that this issue can now be closed as a duplicate of #65694.",
        "Ray 2.61.0 includes the Python 3.14 async-actor fix from #64772",
    ],
)
def test_doubts_are_recognized(text):
    assert is_doubt(text)


@pytest.mark.parametrize(
    "text",
    [
        "I've been able to reproduce the error and am looking into a fix.",
        "The case you did not reproduce is the one we hit.",
        "This should be fixed in the next release.",
        "It is not fixed on master.",
    ],
)
def test_other_wording_is_not_doubt(text):
    assert not is_doubt(text)


def test_comments_that_confirm_a_problem():
    assert is_confirmation("I've been able to reproduce the error")
    assert is_confirmation("tools/call still fails for me")
    assert not is_confirmation("I was not able to reproduce it")
    assert not is_confirmation("I could not reproduce it")
