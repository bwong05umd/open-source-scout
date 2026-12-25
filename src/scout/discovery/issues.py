"""Issue discovery: recently updated, unassigned open issues for one repository."""

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from scout.config import IssueSettings
from scout.github import GitHubClient
from scout.models import Issue
from scout.observability import RunMetrics

PAGE_SIZE = 50
# GitHub search never returns more than this many results for one query.
SEARCH_RESULT_CAP = 1000
MIN_WINDOW = timedelta(hours=1)

ISSUE_SEARCH = """
query IssueSearch($search: String!, $first: Int!, $after: String) {
  rateLimit { cost }
  search(type: ISSUE, query: $search, first: $first, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes {
      ... on Issue {
        number title url body createdAt updatedAt
        author { login __typename }
        labels(first: 20) { nodes { name } }
        comments { totalCount }
      }
    }
  }
}
"""


async def discover_issues(
    client: GitHubClient,
    repository: str,
    settings: IssueSettings,
    metrics: RunMetrics,
    now: datetime,
) -> list[Issue]:
    """Return beginner issues, then the most recently updated ones. Raises GitHubError."""
    found: dict[int, Issue] = {}
    if settings.beginner_labels:
        found = await _search(client, repository, settings, metrics, now, settings.beginner_labels)
    recent = await _search(client, repository, settings, metrics, now)
    return list((found | recent).values())


async def _search(
    client: GitHubClient,
    repository: str,
    settings: IssueSettings,
    metrics: RunMetrics,
    now: datetime,
    labels: tuple[str, ...] = (),
) -> dict[int, Issue]:
    found: dict[int, Issue] = {}  # by number: windows and shifting pages can overlap
    # Newest window last, because the end of the list is popped first.
    days = settings.beginner_updated_within_days if labels else settings.updated_within_days
    windows = [(now - timedelta(days=days), now)]
    while windows and len(found) < settings.max_per_repository:
        start, end = windows.pop()
        cursor: str | None = None
        while True:
            wanted = settings.max_per_repository - len(found)
            data = await client.graphql(
                ISSUE_SEARCH,
                {
                    "search": build_search(repository, settings, start, end, labels),
                    "first": min(PAGE_SIZE, wanted),
                    "after": cursor,
                },
            )
            page = data["search"]
            if (
                cursor is None
                and min(page["issueCount"], wanted) > SEARCH_RESULT_CAP
                and end - start > MIN_WINDOW
            ):
                middle = start + (end - start) / 2
                windows += [(start, middle), (middle, end)]
                break
            for node in page["nodes"]:
                try:
                    issue = Issue.from_graphql(node, repository)
                except (ValidationError, KeyError, TypeError):
                    metrics.malformed_records += 1
                    continue
                found.setdefault(issue.number, issue)
            if not page["pageInfo"]["hasNextPage"] or len(found) >= settings.max_per_repository:
                break
            cursor = page["pageInfo"]["endCursor"]
    return found


def build_search(
    repository: str,
    settings: IssueSettings,
    start: datetime,
    end: datetime,
    labels: tuple[str, ...] = (),
) -> str:
    parts = [
        f"repo:{repository} is:issue is:open no:assignee archived:false",
        f"updated:{_timestamp(start)}..{_timestamp(end)}",
        "sort:updated-desc",
    ]
    if settings.exclude_linked_prs:
        parts.append("-linked:pr")
    if labels:  # a comma means any of these
        parts.append("label:" + ",".join(f'"{label}"' for label in labels))
    parts += [f'-label:"{label}"' for label in settings.exclude_labels]
    return " ".join(parts)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
