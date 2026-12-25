"""Async GitHub client: retries, rate limits, bounded concurrency and a spending cap.

It can only read. The public methods are GET and GraphQL ``query`` operations.
"""

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from scout.config import GitHubSettings
from scout.github.errors import BudgetExceededError, GitHubError, RateLimitedError
from scout.observability import RunMetrics

logger = logging.getLogger(__name__)

API_URL = "https://api.github.com"
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 30.0
# GitHub's guidance when a secondary limit arrives without a Retry-After header.
SECONDARY_LIMIT_SECONDS = 60.0

Resource = Literal["core", "search", "graphql"]


@dataclass
class _Quota:
    """Last known primary rate-limit state for one resource."""

    remaining: int
    resets_at: float


def build_http_client(token: str, settings: GitHubSettings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=API_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "open-source-scout",
        },
        timeout=settings.timeout_seconds,
        # Renamed repositories answer with a 301. httpx drops Authorization across origins.
        follow_redirects=True,
    )


class GitHubClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: GitHubSettings,
        metrics: RunMetrics,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._http = http
        self._settings = settings
        self._metrics = metrics
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)
        self._quotas: dict[Resource, _Quota] = {}
        self._paused_until = 0.0  # secondary limits apply to every resource

    async def get(
        self, path: str, *, params: Mapping[str, str | int] | None = None, resource: Resource
    ) -> Any:
        return _decode(await self._send("GET", path, resource, params=params))

    async def paginate(
        self, path: str, *, params: Mapping[str, str | int], resource: Resource, max_items: int
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield up to ``max_items`` records from a search endpoint, following Link headers."""
        response = await self._send("GET", path, resource, params=params)
        yielded = 0
        while True:
            for item in _decode(response)["items"]:
                yield item
                yielded += 1
                if yielded >= max_items:
                    return
            next_url = response.links.get("next", {}).get("url")
            if next_url is None:
                return
            # The token goes with this request, so never follow a link to another host.
            if httpx.URL(next_url).host != self._http.base_url.host:
                raise GitHubError("pagination link points to an unexpected host")
            response = await self._send("GET", next_url, resource)

    async def graphql(
        self, query: str, variables: Mapping[str, Any], *, allow_partial: bool = False
    ) -> dict[str, Any]:
        """Run a read-only query. Select ``rateLimit { cost }`` so its cost is counted.

        With ``allow_partial``, data returned next to errors is kept, and failed fields are null.
        """
        if not query.lstrip().startswith("query"):
            raise ValueError("only GraphQL query operations are allowed")
        body = {"query": query, "variables": dict(variables)}
        for _ in range(self._settings.max_attempts):
            payload = _decode(await self._send("POST", "/graphql", "graphql", json=body))
            errors = payload.get("errors") or []
            if any(error.get("type") in {"RATE_LIMIT", "RATE_LIMITED"} for error in errors):
                self._metrics.api_failures += 1
                self._pause_for_graphql_limit()
                continue
            data = payload.get("data")
            if data is None or (errors and not allow_partial):
                messages = "; ".join(str(error.get("message")) for error in errors)
                raise GitHubError(f"GraphQL query failed: {messages or 'no data returned'}")
            # One unit was charged when the request was sent.
            self._metrics.api_units += max((data.get("rateLimit") or {}).get("cost", 1) - 1, 0)
            return dict(data)
        raise RateLimitedError("GraphQL rate limit did not clear")

    async def _send(
        self,
        method: str,
        url: str,
        resource: Resource,
        *,
        params: Mapping[str, str | int] | None = None,
        json: Any = None,
    ) -> httpx.Response:
        attempt = 1
        while True:
            await self._wait_for_quota(resource)
            async with self._semaphore:
                self._charge(resource)
                try:
                    response = await self._http.request(method, url, params=params, json=json)
                except httpx.TransportError as exc:
                    error = GitHubError(f"{type(exc).__name__} calling {method} {url}")
                    delay: float | None = self._backoff(attempt)
                else:
                    self._record_quota(resource, response)
                    if response.is_success:
                        return response
                    error = GitHubError(
                        f"HTTP {response.status_code} from {method} {url}: {_message(response)}",
                        status=response.status_code,
                    )
                    delay = self._retry_delay(response, attempt)

            self._metrics.api_failures += 1
            if delay is None or attempt >= self._settings.max_attempts:
                raise error
            if delay > self._settings.max_wait_seconds:
                raise RateLimitedError(f"{error} (would need to wait {delay:.0f}s)")
            logger.warning(
                "api_retry", extra={"error": str(error), "attempt": attempt, "delay": delay}
            )
            await self._sleep(delay)
            attempt += 1

    def _charge(self, resource: Resource) -> None:
        if self._metrics.api_units >= self._settings.api_budget:
            raise BudgetExceededError(f"API budget of {self._settings.api_budget} is used up")
        self._metrics.api_requests += 1
        self._metrics.api_units += 1
        # Count in-flight requests so concurrent tasks don't all spend the last one.
        if quota := self._quotas.get(resource):
            quota.remaining -= 1

    async def _wait_for_quota(self, resource: Resource) -> None:
        while True:
            now = self._clock()
            quota = self._quotas.get(resource)
            until = self._paused_until
            if quota and quota.remaining <= 0:
                until = max(until, quota.resets_at)
            if until <= now:
                if quota and quota.resets_at <= now:
                    del self._quotas[resource]  # the window rolled over
                return
            delay = until - now + self._jitter()
            if delay > self._settings.max_wait_seconds:
                raise RateLimitedError(f"{resource} quota resets in {delay:.0f}s")
            self._metrics.rate_limit_waits += 1
            logger.info("rate_limit_wait", extra={"resource": resource, "delay": delay})
            await self._sleep(delay)

    def _record_quota(self, resource: Resource, response: httpx.Response) -> None:
        try:
            remaining = int(response.headers["x-ratelimit-remaining"])
            resets_at = float(response.headers["x-ratelimit-reset"])
        except (KeyError, ValueError):
            return
        current = self._quotas.get(resource)
        if current and current.resets_at == resets_at:
            # Responses can arrive out of order; keep the most pessimistic count.
            current.remaining = min(current.remaining, remaining)
        elif current is None or resets_at > current.resets_at:
            self._quotas[resource] = _Quota(remaining, resets_at)

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or None if a retry cannot help."""
        if response.status_code >= 500:
            return self._backoff(attempt)
        if response.status_code not in (403, 429):
            return None
        now = self._clock()
        retry_after = response.headers.get("retry-after", "")
        if retry_after.isdigit():
            delay = float(retry_after)
        elif response.headers.get("x-ratelimit-remaining") == "0":
            # Only this resource is exhausted, and its quota already records that.
            reset = float(response.headers.get("x-ratelimit-reset", now))
            return max(reset - now, 0) + self._jitter()
        elif response.status_code == 429 or "secondary rate limit" in _message(response).lower():
            delay = SECONDARY_LIMIT_SECONDS * 2 ** (attempt - 1)
        else:
            return None  # an ordinary permission error
        self._paused_until = max(self._paused_until, now + delay)
        return delay + self._jitter()

    def _pause_for_graphql_limit(self) -> None:
        quota = self._quotas.get("graphql")
        if quota is None or quota.remaining > 0:
            self._paused_until = max(self._paused_until, self._clock() + SECONDARY_LIMIT_SECONDS)

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with full jitter."""
        ceiling: float = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
        return ceiling * self._jitter()


def _decode(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise GitHubError("GitHub returned a response that is not JSON") from exc


def _message(response: httpx.Response) -> str:
    try:
        return str(response.json()["message"])[:200]
    except (ValueError, KeyError, TypeError):
        return "no details"
