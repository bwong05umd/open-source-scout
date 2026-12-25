"""Shared fakes. No unit test touches the network or really sleeps."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from scout.config import GitHubSettings
from scout.github import GitHubClient
from scout.observability import RunMetrics

NOW = datetime(2026, 12, 24, tzinfo=UTC)
Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeClock:
    """Time that moves only when something sleeps."""

    def __init__(self) -> None:
        self.now = 1_000_000.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def metrics() -> RunMetrics:
    return RunMetrics()


@pytest.fixture
def make_client(clock: FakeClock, metrics: RunMetrics) -> Callable[..., GitHubClient]:
    def make(handler: Handler, **settings: Any) -> GitHubClient:
        http = httpx.AsyncClient(
            base_url="https://api.github.com", transport=httpx.MockTransport(handler)
        )
        return GitHubClient(
            http,
            GitHubSettings(**settings),
            metrics,
            sleep=clock.sleep,
            clock=clock.time,
            jitter=lambda: 1.0,
        )

    return make


def repo_json(name: str, **overrides: Any) -> dict[str, Any]:
    return {
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": "A project",
        "stargazers_count": 5000,
        "language": "Python",
        "license": {"spdx_id": "MIT"},
        "topics": ["database"],
        "created_at": "2024-01-01T00:00:00Z",
        "pushed_at": "2026-12-20T00:00:00Z",
        "archived": False,
        "fork": False,
    } | overrides


def issue_node(number: int, **overrides: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"Issue {number}",
        "url": f"https://github.com/a/b/issues/{number}",
        "body": "Details",
        "createdAt": "2026-12-01T00:00:00Z",
        "updatedAt": "2026-12-20T00:00:00Z",
        "author": {"login": "someone", "__typename": "User"},
        "labels": {"nodes": [{"name": "bug"}]},
        "comments": {"totalCount": 2},
    } | overrides


def issue_page(
    nodes: list[dict[str, Any]], *, count: int | None = None, cursor: str | None = None
) -> dict[str, Any]:
    return {
        "data": {
            "rateLimit": {"cost": 1},
            "search": {
                "issueCount": len(nodes) if count is None else count,
                "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
                "nodes": nodes,
            },
        }
    }
