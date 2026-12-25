"""Opt-in checks against the real API: GITHUB_TOKEN=... uv run pytest -m live"""

import os
from datetime import UTC, datetime

import pytest

from scout.config import Config, IssueSettings, RepositorySettings
from scout.github import GitHubClient, build_http_client
from scout.observability import RunMetrics
from scout.pipeline import run_discovery

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_discovery_against_github():
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        pytest.skip("GITHUB_TOKEN is not set")
    config = Config(
        repositories=RepositorySettings(
            watchlist=("astral-sh/uv",), topics=("database",), results_per_topic=2
        ),
        issues=IssueSettings(max_per_repository=5),
    )
    metrics = RunMetrics()
    async with build_http_client(token, config.github) as http:
        client = GitHubClient(http, config.github, metrics)
        result = await run_discovery(client, config, metrics, datetime.now(UTC))
    assert result.failures == ()
    assert metrics.malformed_records == 0
    assert len(result.repositories) >= 2
    assert any(issue.repository == "astral-sh/uv" for issue in result.issues)
