import asyncio

import httpx
import pytest

from scout.config import GitHubSettings
from scout.github import (
    BudgetExceededError,
    GitHubClient,
    GitHubError,
    RateLimitedError,
    build_http_client,
)

pytestmark = pytest.mark.anyio


def replay(*responses):
    """Answer with each response in turn, raising any that are exceptions."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


def ok(body=None, **headers):
    return httpx.Response(200, json=body or {}, headers=headers)


def quota(remaining, reset):
    return {"x-ratelimit-remaining": str(remaining), "x-ratelimit-reset": str(int(reset))}


async def test_retries_server_and_network_errors_with_growing_backoff(make_client, clock, metrics):
    client = make_client(
        replay(httpx.Response(502), httpx.ConnectTimeout("slow"), httpx.Response(500), ok({"a": 1}))
    )
    assert await client.get("/x", resource="core") == {"a": 1}
    assert clock.sleeps == [1, 2, 4]
    assert metrics.api_requests == 4
    assert metrics.api_failures == 3


async def test_gives_up_after_max_attempts(make_client, clock):
    client = make_client(lambda _: httpx.Response(503), max_attempts=3)
    with pytest.raises(GitHubError) as caught:
        await client.get("/x", resource="core")
    assert caught.value.status == 503
    assert len(clock.sleeps) == 2


@pytest.mark.parametrize("status", [401, 403, 404, 422])
async def test_does_not_retry_permanent_errors(make_client, clock, status):
    client = make_client(lambda _: httpx.Response(status, json={"message": "nope"}))
    with pytest.raises(GitHubError, match="nope"):
        await client.get("/x", resource="core")
    assert clock.sleeps == []


async def test_honours_retry_after(make_client, clock):
    client = make_client(replay(httpx.Response(429, headers={"retry-after": "7"}), ok()))
    await client.get("/x", resource="core")
    assert clock.sleeps == [8]  # 7 plus jitter


async def test_secondary_limit_without_header_waits_a_minute(make_client, clock):
    limited = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"})
    client = make_client(replay(limited, ok()))
    await client.get("/x", resource="core")
    assert clock.sleeps == [61]


async def test_exhausted_quota_waits_for_reset_before_sending(make_client, clock):
    client = make_client(replay(ok(**quota(0, clock.now + 30)), ok()))
    await client.get("/x", resource="search")
    assert clock.sleeps == []
    await client.get("/x", resource="search")
    assert clock.sleeps == [31]


async def test_quotas_are_separate_per_resource(make_client, clock):
    client = make_client(replay(ok(**quota(0, clock.now + 30)), ok()))
    await client.get("/x", resource="search")
    await client.get("/x", resource="core")
    assert clock.sleeps == []


async def test_long_rate_limit_fails_instead_of_hanging(make_client, clock):
    client = make_client(replay(ok(**quota(0, clock.now + 3000))), max_wait_seconds=60)
    await client.get("/x", resource="core")
    with pytest.raises(RateLimitedError):
        await client.get("/x", resource="core")
    assert clock.sleeps == []


async def test_budget_stops_further_requests(make_client, metrics):
    client = make_client(lambda _: ok(), api_budget=2)
    await client.get("/x", resource="core")
    await client.get("/x", resource="core")
    with pytest.raises(BudgetExceededError):
        await client.get("/x", resource="core")
    assert metrics.api_requests == 2


async def test_concurrency_is_bounded(metrics):
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return ok()

    async with httpx.AsyncClient(
        base_url="https://api.github.com", transport=httpx.MockTransport(handler)
    ) as http:
        client = GitHubClient(http, GitHubSettings(max_concurrency=3), metrics)
        await asyncio.gather(*(client.get("/x", resource="core") for _ in range(20)))
    assert peak == 3


async def test_paginate_follows_links_and_stops_at_max_items(make_client, metrics):
    link = '<https://api.github.com/s?page=2>; rel="next"'
    client = make_client(
        replay(ok({"items": [{"n": 1}, {"n": 2}]}, link=link), ok({"items": [{"n": 3}, {"n": 4}]}))
    )
    items = [i async for i in client.paginate("/s", params={}, resource="search", max_items=3)]
    assert [i["n"] for i in items] == [1, 2, 3]
    assert metrics.api_requests == 2


async def test_paginate_never_sends_token_to_another_host(make_client, metrics):
    client = make_client(
        lambda _: ok({"items": [{"n": 1}]}, link='<https://evil.example/s>; rel="next"')
    )
    with pytest.raises(GitHubError, match="unexpected host"):
        [i async for i in client.paginate("/s", params={}, resource="search", max_items=9)]
    assert metrics.api_requests == 1


async def test_graphql_counts_query_cost(make_client, metrics):
    client = make_client(lambda _: ok({"data": {"rateLimit": {"cost": 5}}}))
    await client.graphql("query { x }", {})
    assert metrics.api_units == 5
    assert metrics.api_requests == 1


async def test_graphql_retries_rate_limit_reported_with_http_200(make_client, clock):
    limited = ok({"errors": [{"type": "RATE_LIMITED", "message": "slow down"}]})
    client = make_client(replay(limited, ok({"data": {"x": 1}})))
    assert await client.graphql("query { x }", {}) == {"x": 1}
    assert clock.sleeps == [61]


async def test_graphql_errors_raise(make_client):
    client = make_client(lambda _: ok({"data": None, "errors": [{"message": "bad field"}]}))
    with pytest.raises(GitHubError, match="bad field"):
        await client.graphql("query { x }", {})


async def test_graphql_rejects_mutations_without_sending(make_client, metrics):
    client = make_client(lambda _: ok())
    with pytest.raises(ValueError, match="only GraphQL query"):
        await client.graphql("mutation { addComment }", {})
    assert metrics.api_requests == 0


async def test_non_json_response_is_reported(make_client):
    client = make_client(lambda _: httpx.Response(200, text="<html>"))
    with pytest.raises(GitHubError, match="not JSON"):
        await client.get("/x", resource="core")


async def test_real_http_client_is_authenticated():
    async with build_http_client("tok", GitHubSettings()) as http:
        assert http.headers["authorization"] == "Bearer tok"
        assert str(http.base_url).startswith("https://api.github.com")
