"""Runs the stages in order and isolates failures to the repository that caused them."""

import asyncio
import logging
import time
from datetime import UTC, datetime

from scout.config import Config
from scout.discovery.issues import discover_issues
from scout.discovery.repositories import discover_repositories
from scout.enrichment import enrich_issues, enrich_repositories
from scout.github import GitHubClient, GitHubError
from scout.models import Assessment, Candidate, DiscoveryResult, Issue, StageFailure
from scout.observability import RunMetrics
from scout.ranking import assess, is_beginner, rank
from scout.storage import Store

logger = logging.getLogger(__name__)


async def run_discovery(
    client: GitHubClient, config: Config, metrics: RunMetrics, now: datetime
) -> DiscoveryResult:
    started = time.monotonic()
    repositories, failures = await discover_repositories(client, config.repositories, metrics, now)

    async def issues_for(name: str) -> list[Issue]:
        try:
            return await discover_issues(client, name, config.issues, metrics, now)
        except GitHubError as exc:
            failures.append(StageFailure(stage="issue_discovery", target=name, error=str(exc)))
            return []

    per_repository = await asyncio.gather(*(issues_for(repo.name) for repo in repositories))
    issues = tuple(issue for group in per_repository for issue in group)
    metrics.issues_discovered = len(issues)
    metrics.duration_seconds = round(time.monotonic() - started, 2)
    for failure in failures:
        logger.warning("stage_failure", extra=failure.model_dump())
    logger.info("discovery_finished", extra=metrics.as_dict())
    return DiscoveryResult(
        started_at=now,
        repositories=tuple(repositories),
        issues=issues,
        failures=tuple(failures),
        metrics=metrics.as_dict(),
    )


async def run_ranking(
    client: GitHubClient, store: Store, config: Config, metrics: RunMetrics, now: datetime
) -> tuple[list[Assessment], list[StageFailure]]:
    """Discover, enrich, filter and score. Returns every issue, best first, rejected included."""
    started = time.monotonic()
    run_id = store.start_run(now)
    found = await run_discovery(client, config, metrics, now)
    failures = list(found.failures)
    store.save_discovery(found.repositories, found.issues, now)

    with_issues = {issue.repository for issue in found.issues}
    repositories = {repo.name: repo for repo in found.repositories if repo.name in with_issues}
    repository_facts, failed = await enrich_repositories(
        client, store, repositories, config.enrichment, metrics, now
    )
    failures += failed

    # First pass without issue details, to choose which issues deserve the extra requests.
    candidates = [
        Candidate(
            repository=repositories[issue.repository],
            issue=issue,
            repository_facts=repository_facts.get(issue.repository),
        )
        for issue in found.issues
    ]
    first_pass = rank(assess(candidate, config, now) for candidate in candidates)
    promising = [item.candidate.issue for item in first_pass if item.eligible]
    # Beginner issues first. The sort is stable, so score still decides within each group.
    promising.sort(key=lambda issue: not is_beginner(issue.labels))
    issue_facts, failed = await enrich_issues(
        client, store, promising[: config.enrichment.max_issues], config.enrichment, metrics, now
    )
    failures += failed

    ranked = rank(
        assess(item.candidate.model_copy(update={"issue_facts": facts}), config, now)
        if (facts := issue_facts.get(item.key))
        else item
        for item in first_pass
    )
    store.save_scores(ranked, now)
    metrics.issues_rejected = sum(not item.eligible for item in ranked)
    metrics.duration_seconds = round(time.monotonic() - started, 2)
    store.finish_run(run_id, datetime.now(UTC), metrics.as_dict())
    for failure in failures:
        if failure not in found.failures:
            logger.warning("stage_failure", extra=failure.model_dump())
    logger.info("ranking_finished", extra=metrics.as_dict())
    return ranked, failures
