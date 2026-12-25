"""Runs the stages in order and isolates failures to the repository that caused them."""

import asyncio
import logging
import time
from datetime import datetime

from scout.config import Config
from scout.discovery.issues import discover_issues
from scout.discovery.repositories import discover_repositories
from scout.github import GitHubClient, GitHubError
from scout.models import DiscoveryResult, Issue, StageFailure
from scout.observability import RunMetrics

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
