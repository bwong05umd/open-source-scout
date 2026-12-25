import json

import httpx
import pytest

from conftest import NOW, issue_node, issue_page, repo_json
from scout.config import Config, IssueSettings, RepositorySettings
from scout.discovery.issues import build_search, discover_issues
from scout.discovery.repositories import build_queries, discover_repositories, select
from scout.models import DiscoverySource, Issue, Repository
from scout.pipeline import run_discovery

pytestmark = pytest.mark.anyio


def repo(name, source=DiscoverySource.ESTABLISHED, **overrides):
    return Repository.from_rest(repo_json(name, **overrides), source)


def variables(request):
    return json.loads(request.content)["variables"]


def test_queries_cover_established_and_emerging():
    settings = RepositorySettings(topics=("database",), min_stars=1000, emerging_min_stars=200)
    (established, _), (emerging, _) = build_queries(settings, NOW)
    assert "stars:>=1000" in established
    assert "pushed:>=2026-11-24" in established
    assert "stars:>=200 created:>=2025-12-24" in emerging


def test_select_takes_turns_dedupes_and_caps():
    searches = [[repo("a/1"), repo("a/2")], [repo("b/1")], [repo("A/1"), repo("c/2")]]
    chosen = select([repo("w/1")], searches, RepositorySettings(max_repositories=4))
    assert [r.name for r in chosen] == ["w/1", "a/1", "b/1", "a/2"]


def test_select_drops_archived_and_excluded():
    settings = RepositorySettings(exclude=("X/Y",))
    chosen = select([repo("a/old", archived=True)], [[repo("x/y"), repo("a/new")]], settings)
    assert [r.name for r in chosen] == ["a/new"]


async def test_repository_failures_are_isolated(make_client, metrics):
    def handler(request):
        if request.url.path == "/repos/gone/gone":
            return httpx.Response(404, json={"message": "Not Found"})
        if request.url.path == "/repos/a/watched":
            return httpx.Response(200, json=repo_json("a/watched"))
        return httpx.Response(200, json={"items": [{"broken": True}, repo_json("a/found")]})

    settings = RepositorySettings(watchlist=("gone/gone", "a/watched"), topics=("database",))
    found, failures = await discover_repositories(make_client(handler), settings, metrics, NOW)
    assert [r.name for r in found] == ["a/watched", "a/found"]
    assert [f.target for f in failures] == ["gone/gone"]
    assert metrics.malformed_records == 2  # one per search


def test_issue_search_string():
    settings = IssueSettings(exclude_labels=("good first issue",))
    search = build_search("a/b", settings, NOW, NOW)
    assert "repo:a/b is:issue is:open no:assignee" in search
    assert '-linked:pr -label:"good first issue"' in search
    unfiltered = IssueSettings(exclude_linked_prs=False)
    assert "linked" not in build_search("a/b", unfiltered, NOW, NOW)


async def test_issues_paginate_dedupe_and_stop_at_cap(make_client, metrics):
    def handler(request):
        if variables(request)["after"] is None:
            return httpx.Response(200, json=issue_page([issue_node(1), issue_node(2)], cursor="c"))
        page = issue_page([issue_node(2), issue_node(3)], cursor="d")
        return httpx.Response(200, json=page)

    settings = IssueSettings(max_per_repository=3)
    issues = await discover_issues(make_client(handler), "a/b", settings, metrics, NOW)
    assert [i.number for i in issues] == [1, 2, 3]
    assert metrics.api_requests == 2


async def test_large_result_sets_are_split_by_date_newest_first(make_client, metrics):
    searches = []

    def handler(request):
        searches.append(variables(request)["search"])
        if len(searches) == 1:
            return httpx.Response(200, json=issue_page([issue_node(9)], count=1500))
        return httpx.Response(200, json=issue_page([issue_node(len(searches))]))

    settings = IssueSettings(max_per_repository=5000, updated_within_days=10)
    issues = await discover_issues(make_client(handler), "a/b", settings, metrics, NOW)
    assert "2026-12-19T00:00:00Z..2026-12-24T00:00:00Z" in searches[1]
    assert "2026-12-14T00:00:00Z..2026-12-19T00:00:00Z" in searches[2]
    assert [i.number for i in issues] == [2, 3]


async def test_malformed_issue_is_skipped_and_counted(make_client, metrics):
    page = issue_page([{}, issue_node(1)])
    client = make_client(lambda _: httpx.Response(200, json=page))
    issues = await discover_issues(client, "a/b", IssueSettings(), metrics, NOW)
    assert [i.number for i in issues] == [1]
    assert metrics.malformed_records == 1


def test_missing_metadata_stays_unknown():
    sparse = repo("a/b", license=None, language=None, description=None, pushed_at=None)
    assert (sparse.license, sparse.language, sparse.pushed_at) == (None, None, None)
    deleted_author = Issue.from_graphql(issue_node(1, author=None), "a/b")
    assert deleted_author.author is None
    assert not deleted_author.author_is_bot


async def test_one_failing_repository_does_not_stop_the_run(make_client, metrics):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=repo_json(request.url.path.removeprefix("/repos/")))
        if "repo:a/bad" in variables(request)["search"]:
            return httpx.Response(200, json={"errors": [{"message": "boom"}]})
        return httpx.Response(200, json=issue_page([issue_node(1)]))

    config = Config(repositories=RepositorySettings(watchlist=("a/bad", "a/good")))
    result = await run_discovery(make_client(handler), config, metrics, NOW)
    assert [i.key for i in result.issues] == ["a/good#1"]
    assert [(f.stage, f.target) for f in result.failures] == [("issue_discovery", "a/bad")]
    assert result.metrics["issues_discovered"] == 1


def test_beginner_projects_get_reserved_places_and_no_more():
    settings = RepositorySettings(
        beginner_languages=("python",), beginner_repositories=1, max_repositories=3
    )
    query, source = build_queries(settings, NOW)[-1]
    assert "good-first-issues:>=5 language:python" in query
    easy = [repo("easy/1", source), repo("easy/2", source)]
    chosen = select([repo("w/1")], [[repo("t/1"), repo("t/2")], easy], settings)
    assert [r.name for r in chosen] == ["w/1", "easy/1", "t/1"]


async def test_beginner_issues_survive_the_cap(make_client, metrics):
    def handler(request):
        search = json.loads(request.content)["variables"]["search"]
        number = 1 if 'label:"good first issue","easy"' in search else 2
        return httpx.Response(200, json=issue_page([issue_node(number)]))

    settings = IssueSettings(max_per_repository=1, beginner_labels=("good first issue", "easy"))
    found = await discover_issues(make_client(handler), "a/b", settings, metrics, NOW)
    assert [issue.number for issue in found] == [1, 2]


def test_star_limit_and_topics_shape_the_searches():
    settings = RepositorySettings(
        topics=("cli",), max_stars=9000, beginner_languages=("python", "java")
    )
    queries = [query for query, _ in build_queries(settings, NOW)]
    assert len(queries) == 3
    assert all("topic:cli" in query and "..9000" in query for query in queries)
    assert "language:python language:java stars:500..9000" in queries[-1]
