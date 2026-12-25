"""Fetches the extra facts that filtering and scoring need, reusing recent results."""

import asyncio
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from itertools import batched
from statistics import median
from typing import Any

from pydantic import ValidationError

from scout.ai_policy import classify
from scout.claims import is_claim, is_confirmation, is_doubt, is_hold, opened_prs
from scout.config import EnrichmentSettings
from scout.github import GitHubClient, GitHubError
from scout.models import Issue, IssueFacts, RepositoryFacts, StageFailure
from scout.observability import RunMetrics
from scout.storage import Store

TEAM = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
ISSUES_PER_QUERY = 20

REPOSITORY_QUERY = """
query RepositoryFacts($owner: String!, $name: String!) {
  rateLimit { cost }
  repository(owner: $owner, name: $name) {
    diskUsage
    contributingGuidelines { url body }
    latestRelease { publishedAt }
    pullRequests(last: 50, states: MERGED) {
      nodes { createdAt mergedAt authorAssociation author { login __typename } }
    }
    aiPolicy: object(expression: "HEAD:AI_POLICY.md") { ...Text }
    aiPolicyHidden: object(expression: "HEAD:.github/AI_POLICY.md") { ...Text }
    agents: object(expression: "HEAD:AGENTS.md") { ...Text }
    template: object(expression: "HEAD:.github/PULL_REQUEST_TEMPLATE.md") { ...Text }
  }
}
fragment Text on Blob { text }
"""

ISSUE_FRAGMENT = """
fragment Facts on Issue {
  state updatedAt
  assignees(first: 1) { totalCount }
  reactions { totalCount }
  comments(last: 50) {
    totalCount
    nodes { createdAt authorAssociation author { __typename } body }
  }
  timelineItems(last: 30, itemTypes: [CROSS_REFERENCED_EVENT]) {
    nodes {
      ... on CrossReferencedEvent {
        willCloseTarget
        source { __typename ... on PullRequest { number state repository { nameWithOwner } } }
      }
    }
  }
}
"""


async def enrich_repositories(
    client: GitHubClient,
    store: Store,
    names: Iterable[str],
    settings: EnrichmentSettings,
    metrics: RunMetrics,
    now: datetime,
) -> tuple[dict[str, RepositoryFacts], list[StageFailure]]:
    facts: dict[str, RepositoryFacts] = {}
    failures: list[StageFailure] = []
    fresh_after = now - timedelta(hours=settings.cache_hours)

    async def enrich(full_name: str) -> None:
        cached = store.repository_facts(full_name)
        if cached and cached.fetched_at >= fresh_after and cached.ai_policy is not None:
            metrics.cache_hits += 1
            facts[full_name] = cached
            return
        owner, name = full_name.split("/")
        try:
            data = await client.graphql(REPOSITORY_QUERY, {"owner": owner, "name": name})
            facts[full_name] = parse_repository(full_name, data["repository"], now)
        except (GitHubError, ValidationError, KeyError, TypeError) as exc:
            failures.append(_failure("repository_enrichment", full_name, exc))
            return
        store.save_repository_facts(facts[full_name])

    await asyncio.gather(*(enrich(name) for name in names))
    return facts, failures


async def enrich_issues(
    client: GitHubClient,
    store: Store,
    issues: Iterable[Issue],
    settings: EnrichmentSettings,
    metrics: RunMetrics,
    now: datetime,
) -> tuple[dict[str, IssueFacts], list[StageFailure]]:
    facts: dict[str, IssueFacts] = {}
    failures: list[StageFailure] = []
    fresh_after = now - timedelta(hours=settings.cache_hours)
    pending: dict[str, list[int]] = defaultdict(list)
    for issue in issues:
        cached = store.issue_facts(issue.key)
        if (
            cached
            and cached.fetched_at >= fresh_after
            and cached.issue_updated_at >= issue.updated_at
            and cached.comments_read is not None
        ):
            metrics.cache_hits += 1
            facts[issue.key] = cached
        else:
            pending[issue.repository].append(issue.number)

    async def enrich(repository: str, numbers: tuple[int, ...]) -> None:
        owner, name = repository.split("/")
        aliases = " ".join(f"i{int(n)}: issue(number: {int(n)}) {{ ...Facts }}" for n in numbers)
        query = (
            "query IssueFacts($owner: String!, $name: String!) { rateLimit { cost } "
            f"repository(owner: $owner, name: $name) {{ {aliases} }} }}\n{ISSUE_FRAGMENT}"
        )
        try:
            # One transferred or deleted issue must not lose the rest of the batch.
            data = await client.graphql(query, {"owner": owner, "name": name}, allow_partial=True)
            nodes = data["repository"]
            parsed = []
            for number in numbers:
                node = nodes.get(f"i{number}")
                if node is None:
                    metrics.malformed_records += 1
                else:
                    parsed.append(parse_issue(f"{repository}#{number}", node, now))
        except (GitHubError, ValidationError, KeyError, TypeError, AttributeError) as exc:
            failures.append(_failure("issue_enrichment", repository, exc))
            return
        store.save_issue_facts(parsed)
        facts.update({item.key: item for item in parsed})

    await asyncio.gather(
        *(
            enrich(repository, batch)
            for repository, numbers in pending.items()
            for batch in batched(numbers, ISSUES_PER_QUERY)
        )
    )
    metrics.issues_enriched = len(facts)
    return facts, failures


def parse_repository(name: str, data: dict[str, Any], now: datetime) -> RepositoryFacts:
    merged = [pr for pr in data["pullRequests"]["nodes"] if not _is_bot(pr)]
    merge_times = [datetime.fromisoformat(pr["mergedAt"]) for pr in merged]
    outside = [pr for pr in merged if pr["authorAssociation"] not in TEAM]
    hours = [
        (
            datetime.fromisoformat(pr["mergedAt"]) - datetime.fromisoformat(pr["createdAt"])
        ).total_seconds()
        / 3600
        for pr in outside
    ]
    guide = data["contributingGuidelines"] or {}
    files = (data.get(name) or {} for name in ("aiPolicy", "aiPolicyHidden", "agents", "template"))
    documents = [guide.get("body"), *(file.get("text") for file in files)]
    policy, quote = classify(text for text in documents if text)
    return RepositoryFacts(
        name=name,
        fetched_at=now,
        size_gb=round(data["diskUsage"] / 1024**2, 2),
        contributing_url=guide.get("url"),
        last_release_at=(data["latestRelease"] or {}).get("publishedAt"),
        merged_sample=len(merged),
        merged_last_30_days=sum(time >= now - timedelta(days=30) for time in merge_times),
        last_merged_at=max(merge_times, default=None),
        distinct_authors=len(_logins(merged)),
        outside_authors=len(_logins(outside)),
        outside_median_merge_hours=round(median(hours), 1) if hours else None,
        ai_policy=policy,
        ai_policy_quote=quote,
    )


def parse_issue(key: str, node: dict[str, Any], now: datetime) -> IssueFacts:
    comments = [comment for comment in node["comments"]["nodes"] if not _is_bot(comment)]
    claims = [c["createdAt"] for c in comments if is_claim(c["body"])]
    open_prs = [
        (event["source"]["number"], event["willCloseTarget"])
        for event in node["timelineItems"]["nodes"]
        if event["source"]["__typename"] == "PullRequest"
        and event["source"]["state"] == "OPEN"
        # Forks and unrelated projects can mention the issue too, with numbers of their own.
        and event["source"]["repository"]["nameWithOwner"].lower() == key.split("#")[0].lower()
    ]
    holds = [c["createdAt"] for c in comments if is_hold(c["body"])]
    doubts = [c["createdAt"] for c in comments if is_doubt(c["body"])]
    confirmations = [c["createdAt"] for c in comments if is_confirmation(c["body"])]
    announced = {number for c in comments for number in opened_prs(c["body"])}
    # GitHub only links a pull request that uses its closing keywords. Comments fill the gap.
    closing = {number for number, closes in open_prs if closes or number in announced}
    return IssueFacts(
        key=key,
        fetched_at=now,
        issue_updated_at=node["updatedAt"],
        is_open=node["state"] == "OPEN",
        assigned=node["assignees"]["totalCount"] > 0,
        reactions=node["reactions"]["totalCount"],
        comments=node["comments"]["totalCount"],
        maintainer_commented=any(c["authorAssociation"] in TEAM for c in comments),
        last_claim_at=max(claims, default=None),
        last_hold_at=max(holds, default=None),
        last_doubt_at=max(doubts, default=None),
        last_confirmed_at=max(confirmations, default=None),
        comments_read=len(node["comments"]["nodes"]),
        open_closing_prs=tuple(sorted(closing)),
        open_mentioning_prs=tuple(sorted({number for number, _ in open_prs} - closing)),
    )


def _is_bot(node: dict[str, Any]) -> bool:
    return (node["author"] or {}).get("__typename") == "Bot"


def _logins(prs: list[dict[str, Any]]) -> set[str]:
    return {pr["author"]["login"] for pr in prs if pr["author"]}


def _failure(stage: str, target: str, exc: Exception) -> StageFailure:
    error = str(exc) if isinstance(exc, GitHubError) else f"unexpected data: {type(exc).__name__}"
    return StageFailure(stage=stage, target=target, error=error)
