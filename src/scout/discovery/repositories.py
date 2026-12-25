"""Repository discovery: the watchlist plus beginner, established and emerging searches."""

import asyncio
import logging
from datetime import datetime, timedelta
from itertools import chain, zip_longest

from pydantic import ValidationError

from scout.config import RepositorySettings
from scout.github import GitHubClient, GitHubError
from scout.models import DiscoverySource, Repository, StageFailure
from scout.observability import RunMetrics

logger = logging.getLogger(__name__)

STAGE = "repository_discovery"


async def discover_repositories(
    client: GitHubClient, settings: RepositorySettings, metrics: RunMetrics, now: datetime
) -> tuple[list[Repository], list[StageFailure]]:
    failures: list[StageFailure] = []

    async def watched(name: str) -> list[Repository]:
        try:
            data = await client.get(f"/repos/{name}", resource="core")
            return [Repository.from_rest(data, DiscoverySource.WATCHLIST)]
        except (GitHubError, ValidationError, KeyError, TypeError) as exc:
            failures.append(StageFailure(stage=STAGE, target=name, error=_describe(exc)))
            return []

    async def searched(query: str, source: DiscoverySource) -> list[Repository]:
        found: list[Repository] = []
        limit = settings.results_per_topic
        params: dict[str, str | int] = {
            "q": query,
            # Recently updated gives a changing mix, instead of the same largest projects each day.
            "sort": "updated" if source is DiscoverySource.BEGINNER else "stars",
            "order": "desc",
            "per_page": min(limit, 100),
        }
        try:
            async for item in client.paginate(
                "/search/repositories", params=params, resource="search", max_items=limit
            ):
                try:
                    found.append(Repository.from_rest(item, source))
                except (ValidationError, KeyError, TypeError):
                    metrics.malformed_records += 1
        except GitHubError as exc:
            failures.append(StageFailure(stage=STAGE, target=query, error=_describe(exc)))
        return found

    watchlist, searches = await asyncio.gather(
        asyncio.gather(*(watched(name) for name in settings.watchlist)),
        asyncio.gather(*(searched(q, source) for q, source in build_queries(settings, now))),
    )
    selected = select(list(chain.from_iterable(watchlist)), searches, settings)
    metrics.repositories_discovered = len(selected)
    return selected, failures


def build_queries(settings: RepositorySettings, now: datetime) -> list[tuple[str, DiscoverySource]]:
    pushed = (now - timedelta(days=settings.pushed_within_days)).date()
    created = (now - timedelta(days=settings.emerging_created_within_days)).date()
    common = f"archived:false fork:false pushed:>={pushed}"
    queries = []
    for topic in settings.topics:
        established = f"topic:{topic} {_stars(settings.min_stars, settings)} {common}"
        emerging = (
            f"topic:{topic} {_stars(settings.emerging_min_stars, settings)} "
            f"created:>={created} {common}"
        )
        queries.append((established, DiscoverySource.ESTABLISHED))
        queries.append((emerging, DiscoverySource.EMERGING))
    if settings.beginner_languages:
        # Several language qualifiers mean any of them.
        languages = " ".join(f"language:{name}" for name in settings.beginner_languages)
        beginner = (
            f"good-first-issues:>={settings.beginner_min_issues} {languages} "
            f"{_stars(settings.beginner_min_stars, settings)} {common}"
        )
        scopes = [f"topic:{topic} " for topic in settings.topics] or [""]
        queries += [(scope + beginner, DiscoverySource.BEGINNER) for scope in scopes]
    return queries


def _stars(minimum: int, settings: RepositorySettings) -> str:
    if settings.max_stars is None:
        return f"stars:>={minimum}"
    return f"stars:{minimum}..{settings.max_stars}"


def select(
    watchlist: list[Repository], searches: list[list[Repository]], settings: RepositorySettings
) -> list[Repository]:
    """Deduplicate and cap: the watchlist, then beginner projects, then topic results.

    Searches take turns, which stops one popular topic from filling every slot.
    """
    excluded = {name.lower() for name in settings.exclude}
    seen: set[str] = set()
    selected: list[Repository] = []
    in_turn = [repo for turn in zip_longest(*searches) for repo in turn if repo]
    beginner = [repo for repo in in_turn if repo.source is DiscoverySource.BEGINNER]
    topical = [repo for repo in in_turn if repo.source is not DiscoverySource.BEGINNER]
    beginner_places = settings.beginner_repositories
    for repo in chain(watchlist, beginner, topical):
        if repo.name.lower() in seen | excluded:
            continue
        if repo.source is DiscoverySource.BEGINNER:
            if beginner_places == 0:
                continue
            beginner_places -= 1
        seen.add(repo.name.lower())
        if repo.archived:
            logger.info("repository_archived", extra={"repository": repo.name})
            continue
        selected.append(repo)
        if len(selected) >= settings.max_repositories:
            break
    return selected


def _describe(exc: Exception) -> str:
    return str(exc) if isinstance(exc, GitHubError) else f"unexpected data: {type(exc).__name__}"
