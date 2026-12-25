"""Sends a report to a Discord webhook as one message, so it arrives whole or not at all."""

import asyncio
import json
import logging
import random
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from scout.models import Report
from scout.reporting import escape, render_markdown, summary

logger = logging.getLogger(__name__)

_WEBHOOK = re.compile(r"https://(?:discord|discordapp)\.com/api(?:/v\d+)?/webhooks/\d+/[\w-]+")
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 60.0
# Discord allows 10 embeds and 6,000 characters across all embeds in one message.
MAX_EMBEDS = 10
MAX_EMBED_TOTAL = 6000


class DeliveryError(Exception):
    """The report was not confirmed as delivered. Never contains the webhook URL."""


def validate_webhook(url: str) -> str:
    if not _WEBHOOK.fullmatch(url):
        raise DeliveryError("DISCORD_WEBHOOK_URL is not a Discord webhook address")
    return url


def discord_payload(report: Report) -> dict[str, Any]:
    items = report.items[:MAX_EMBEDS]
    # Titles are cut to 200 and other text to fit, which keeps the total under the limit.
    budget = (MAX_EMBED_TOTAL - 200) // max(len(items), 1) - 200
    embeds = []
    for place, item in enumerate(items, 1):
        details = (
            f"**{item.score.adjusted:.0f}/100** ({item.score.confidence:.0%} confidence) · "
            f"{escape(item.key)}\n{', '.join(item.concepts)}\n"
            f"Rough guess: {item.difficulty_guess}, {item.effort_guess}\n"
            f"{escape(item.availability)}\n"
            f"{escape(item.doubt)}\n\n"
        )
        room = max(min(budget - len(details), 600), 1)
        problem = escape(item.problem)
        if len(problem) > room:
            problem = problem[: room - 1].rstrip("\\ ") + "…"
        embeds.append(
            {
                "title": f"{place}. {escape(item.title)}"[:200].rstrip("\\"),
                "url": item.url,
                "description": details + problem,
            }
        )
    return {
        "content": f"**Open Source Scout, {report.day}**\n{summary(report)}",
        "embeds": embeds,
        # Issue text must never be able to ping anyone.
        "allowed_mentions": {"parse": []},
    }


async def send_report(
    http: httpx.AsyncClient,
    webhook_url: str,
    report: Report,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    jitter: Callable[[], float] = random.random,
) -> None:
    """Return once Discord confirms the message. Raises DeliveryError otherwise.

    A timeout after Discord accepted the message leads to a second copy. That is deliberate: a
    duplicate is better than a lost report.
    """
    validate_webhook(webhook_url)
    payload = json.dumps(discord_payload(report))
    attachment = (f"scout-{report.day}.md", render_markdown(report).encode(), "text/markdown")
    problem = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        delay = 2 ** (attempt - 1) * (1 + jitter())
        try:
            response = await http.post(
                webhook_url,
                params={"wait": "true"},
                data={"payload_json": payload},
                files={"files[0]": attachment},
            )
        except httpx.TransportError as exc:
            problem = type(exc).__name__  # the message could include the URL
        else:
            if response.is_success:
                return
            problem = f"HTTP {response.status_code}"
            if response.status_code == 429:
                delay = max(delay, _retry_after(response))
            elif response.status_code < 500:
                break  # a deleted webhook or rejected message will not fix itself
        if attempt == MAX_ATTEMPTS or delay > MAX_WAIT_SECONDS:
            break
        logger.warning("delivery_retry", extra={"error": problem, "delay": delay})
        await sleep(delay)
    raise DeliveryError(f"Discord did not accept the report: {problem}")


def _retry_after(response: httpx.Response) -> float:
    try:
        return float(response.headers.get("retry-after", 1))
    except ValueError:
        return 1.0
