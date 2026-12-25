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
    """Return the most recently updated issues, newest first. Raises GitHubError."""
    found: dict[int, Issue] = {}  # by number: windows and shifting pages can overlap
    # Newest window last, because the end of the list is popped first.
    windows = [(now - timedelta(days=settings.updated_within_days), now)]
    while windows and len(found) < settings.max_per_repository:
        start, end = windows.pop()
        cursor: str | None = None
        while True:
            wanted = settings.max_per_repository - len(found)
            data = await client.graphql(
                ISSUE_SEARCH,
                {
                    "search": build_search(repository, settings, start, end),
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
    return list(found.values())


def build_search(repository: str, settings: IssueSettings, start: datetime, end: datetime) -> str:
    parts = [
        f"repo:{repository} is:issue is:open no:assignee archived:false",
        f"updated:{_timestamp(start)}..{_timestamp(end)}",
        "sort:updated-desc",
    ]
    if settings.exclude_linked_prs:
        parts.append("-linked:pr")
    parts += [f'-label:"{label}"' for label in settings.exclude_labels]
    return " ".join(parts)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
