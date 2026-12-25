import json

import httpx
import pytest

from builders import BODY, candidate, issue, issue_facts, repository
from conftest import NOW
from scout.config import Config, ReportSettings
from scout.delivery import DeliveryError, discord_payload, send_report, validate_webhook
from scout.models import Report
from scout.ranking import assess
from scout.reporting import build_report, escape, render_markdown, report_day, summary

pytestmark = pytest.mark.anyio

HOOK = "https://discord.com/api/webhooks/123/s3cret-token"
HOSTILE = "@everyone [free](https://evil.example) ![x](https://evil.example/p.png) | `x`"


def report(*candidates):
    config = Config()
    items = [assess(item, config, NOW) for item in candidates]
    return build_report(items, items, 0, config, NOW)


def test_day_follows_the_configured_timezone():
    config = Config(report=ReportSettings(timezone="America/New_York"))
    assert report_day(NOW, Config()) == "2026-12-24"
    assert report_day(NOW, config) == "2026-12-23"


def test_unknown_timezone_is_rejected():
    with pytest.raises(ValueError, match="unknown timezone"):
        ReportSettings(timezone="Mars/Base")


def test_report_explains_each_item_and_round_trips_as_json():
    body = f"{BODY} See src/db/lock.py and https://x.test/a/b.py"
    built = report(candidate(issue=issue(body=body)))
    item = built.items[0]
    assert item.mentioned_files == ("src/db/lock.py",)
    assert "concurrency" in item.concepts
    assert Report.model_validate_json(built.model_dump_json()) == built
    text = render_markdown(built)
    for expected in ("https://github.com/a/b/issues/1", "| depth |", "not checked", "(fact)"):
        assert expected in text


def test_resume_template_never_invents_a_result():
    bullet = report(candidate()).items[0].resume_bullet_template
    assert "[measured result once merged]" in bullet
    assert not any(char.isdigit() for char in bullet)


def test_blockers_come_from_facts():
    quiet = candidate(
        repository=repository(license={"spdx_id": "NOASSERTION"}),
        issue_facts=issue_facts(maintainer_commented=False, open_mentioning_prs=(5,)),
    )
    assert len(report(quiet).items[0].blockers) == 3
    assert report(candidate()).items[0].blockers == ()


def test_empty_report_is_honest():
    assert "Nothing cleared the bar today" in summary(report())
    assert discord_payload(report())["embeds"] == []


def test_untrusted_text_cannot_add_markup_or_pings():
    built = report(candidate(issue=issue(title=HOSTILE, body=HOSTILE * 5)))
    markdown = render_markdown(built)
    assert "](https://evil" not in markdown
    payload = discord_payload(built)
    assert payload["allowed_mentions"] == {"parse": []}
    assert "](https://evil" not in json.dumps(payload)
    assert escape("a|b\nc") == "a\\|b c"


@pytest.mark.parametrize("count", [1, 5, 10, 12])
def test_payload_fits_discord_limits(count):
    name = "organization-name/" + "r" * 90
    worst = [
        candidate(n, name, issue=issue(n, name, title="*" * 250, body="_|" * 5000))
        for n in range(count)
    ]
    payload = discord_payload(report(*worst))
    assert len(payload["content"]) <= 2000
    assert len(payload["embeds"]) == min(count, 10)
    assert all(len(e["title"]) <= 256 for e in payload["embeds"])
    assert sum(len(e["title"]) + len(e["description"]) for e in payload["embeds"]) <= 6000


async def deliver(clock, *responses):
    queue, requests = list(responses), []

    def handler(request):
        requests.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await send_report(http, HOOK, report(candidate()), sleep=clock.sleep, jitter=lambda: 0)
    return requests


async def test_delivery_is_one_confirmed_request_with_the_full_report(clock):
    (request,) = await deliver(clock, httpx.Response(200))
    assert request.url.params["wait"] == "true"
    assert b'filename="scout-2026-12-24.md"' in request.content
    assert b'"allowed_mentions"' in request.content


async def test_delivery_retries_temporary_failures(clock):
    limited = httpx.Response(429, headers={"retry-after": "9"})
    requests = await deliver(
        clock, httpx.ReadTimeout("x"), httpx.Response(503), limited, httpx.Response(200)
    )
    assert len(requests) == 4
    assert clock.sleeps == [1, 2, 9]


async def test_delivery_failure_never_reveals_the_webhook(clock):
    with pytest.raises(DeliveryError, match="HTTP 404") as caught:
        await deliver(clock, httpx.Response(404))
    assert "s3cret" not in str(caught.value)
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "url",
    [
        "http://discord.com/api/webhooks/1/a",
        "https://evil.example/api/webhooks/1/a",
        HOOK + "?x",
    ],
)
def test_only_discord_webhooks_are_accepted(url):
    with pytest.raises(DeliveryError) as caught:
        validate_webhook(url)
    assert url not in str(caught.value)
