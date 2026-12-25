"""Finds a project's rules about AI-written contributions. A heuristic over untrusted text."""

import re
from collections.abc import Iterable

from scout.models import AiPolicy

_AI = r"(?<![.\w-])(?:AI|LLMs?|Copilot|ChatGPT)\b"
_WORK = r"(?:contributions?|code|pull requests?|PRs?|patches|changes|content|submissions?)"
_REFUSE = (
    r"(?:do(?:es)? not|don't|cannot|can't|will not|won't|must not|may not|never|no longer)"
    r" (?:currently )?(?:accept|allow|permit|merge|submit|open|send|create|use)"
)
_BAN = re.compile(
    rf"{_REFUSE}\b.{{0,60}}{_WORK}.{{0,80}}(?:generated|assisted|written|created|authored)"
    rf".{{0,30}}{_AI}"
    rf"|{_REFUSE}\b.{{0,40}}{_AI}[- ](?:generated|assisted|written|created|authored)"
    rf".{{0,30}}\b{_WORK}"
    rf"|{_REFUSE}\b.{{0,20}}{_AI}(?: tools?)? (?:to|for|when) (?:writ|contribut|generat|creat)"
    rf"|{_AI}[- ](?:generated|assisted|written|created|authored) .{{0,30}}{_WORK}"
    r".{0,30}\b(?:not (?:be )?(?:accepted|allowed|permitted|welcome)|prohibited|forbidden|banned)"
    rf"|\bus(?:e|ing)\b.{{0,40}}{_AI}.{{0,60}}\b(?:is|are) (?:strictly )?"
    r"(?:prohibited|forbidden|banned|not (?:allowed|permitted|accepted))",
    re.IGNORECASE,
)
# "Do not submit unreviewed AI code" limits how AI is used. It is not a ban.
_QUALIFIED = re.compile(
    r"\b(?:unless|without|until|un(?:reviewed|tested|verified)|low[- ](?:effort|quality)|slop"
    r"|fully|entirely|solely|purely|autonomous\w*|blindly|comments?|you (?:have not|haven't)"
    r"|you (?:do not|don't|cannot|can't) (?:understand|explain|review|read|test)"
    r"|(?:not|never) (?:been )?(?:reviewed|tested|understood))\b",
    re.IGNORECASE,
)
_ALLOWED = re.compile(
    rf"{_AI}.{{0,80}}\b(?:welcome|allowed|permitted|disclos\w+|responsib\w+)\b"
    rf"|{_AI}[- ](?:assisted|assistance|generated)\b"
    rf"|\b(?:us(?:e|ed|ing)|support\w*|disclos\w+)\b.{{0,60}}{_AI}",
    re.IGNORECASE,
)


def classify(documents: Iterable[str]) -> tuple[AiPolicy, str | None]:
    """The policy and the sentence that shows it. One ban outweighs any permission."""
    allowed = None
    for document in documents:
        for sentence in _sentences(document):
            if _BAN.search(sentence) and not _QUALIFIED.search(sentence):
                return AiPolicy.BANNED, sentence[:200]
            # A heading names the topic without stating the rule.
            if allowed is None and not sentence.startswith("#") and _ALLOWED.search(sentence):
                allowed = sentence[:200]
    return (AiPolicy.ALLOWED, allowed) if allowed else (AiPolicy.NOT_FOUND, None)


def _sentences(document: str) -> list[str]:
    text = document.replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")
    # Blank lines, headings and list items end a sentence. Other line breaks are only wrapping.
    blocks = re.split(r"\n\s*\n|\n(?=\s*(?:#|[-+*] |\d+\. ))", text)
    return [
        sentence
        for block in blocks
        for sentence in re.split(r"(?<=[.!?])\s", " ".join(re.sub(r"[*`>]", "", block).split()))
    ]
