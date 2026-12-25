"""Small factories for enriched candidates."""

from datetime import timedelta
from typing import Any

from conftest import NOW, issue_node, repo_json
from scout.models import (
    Candidate,
    DiscoverySource,
    Issue,
    IssueFacts,
    Repository,
    RepositoryFacts,
)

BODY = (
    "Under load the scheduler hits a race condition and throughput drops 40%. Steps to reproduce: "
    "start two workers. Root cause: the lock is released before the cache is updated."
)


def repository(name: str = "acme/db", **overrides: Any) -> Repository:
    return Repository.from_rest(repo_json(name, **overrides), DiscoverySource.WATCHLIST)


def issue(number: int = 1, repo: str = "acme/db", **overrides: Any) -> Issue:
    fields = {"title": "Race condition in scheduler", "body": BODY} | overrides
    return Issue.from_graphql(issue_node(number, **fields), repo)


def repository_facts(name: str = "acme/db", **overrides: Any) -> RepositoryFacts:
    fields: dict[str, Any] = {
        "name": name,
        "fetched_at": NOW,
        "size_gb": 0.2,
        "contributing_url": "https://github.com/acme/db/blob/main/CONTRIBUTING.md",
        "last_release_at": NOW - timedelta(days=20),
        "merged_sample": 45,
        "merged_last_30_days": 40,
        "last_merged_at": NOW - timedelta(days=1),
        "distinct_authors": 18,
        "outside_authors": 9,
        "outside_median_merge_hours": 48.0,
    }
    return RepositoryFacts(**(fields | overrides))


def issue_facts(key: str = "acme/db#1", **overrides: Any) -> IssueFacts:
    fields: dict[str, Any] = {
        "key": key,
        "fetched_at": NOW,
        "issue_updated_at": NOW,
        "is_open": True,
        "assigned": False,
        "reactions": 5,
        "comments": 4,
        "maintainer_commented": True,
        "last_claim_at": None,
        "open_closing_prs": (),
        "open_mentioning_prs": (),
    }
    return IssueFacts(**(fields | overrides))


def candidate(number: int = 1, repo: str = "acme/db", **overrides: Any) -> Candidate:
    fields: dict[str, Any] = {
        "repository": repository(repo),
        "issue": issue(number, repo),
        "repository_facts": repository_facts(repo),
        "issue_facts": issue_facts(f"{repo}#{number}"),
    }
    return Candidate(**(fields | overrides))
