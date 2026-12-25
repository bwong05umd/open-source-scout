"""Pattern matching over untrusted issue text."""

import re
from collections.abc import Iterable
from functools import lru_cache

# Logs, stack traces and environment dumps mention everything, so they are not evidence.
_NOISE = re.compile(r"```.*?(?:```|\Z)|<!--.*?(?:-->|\Z)|<details>.*?(?:</details>|\Z)", re.DOTALL)

FILE_PATH = re.compile(
    r"(?<![\w/.:-])(?:[\w.-]+/)+[\w-]+\.(?:py|java|go|rs|ts|tsx|js|cc|cpp|c|h|hpp)\b"
)


def prose(body: str) -> str:
    """Issue text without code blocks, template comments and collapsed sections."""
    return _NOISE.sub(" ", body)


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    words = r"[\s_-]".join(re.escape(word) for word in re.split(r"[\s_-]+", term))
    return re.compile(rf"(?<![A-Za-z0-9]){words}(?![A-Za-z0-9])", re.IGNORECASE)


def has_term(text: str, terms: Iterable[str]) -> bool:
    """Whole-word match, treating spaces, hyphens and underscores alike."""
    return any(_term_pattern(term).search(text) for term in terms)


def printable(text: str, *, keep_newlines: bool = False) -> str:
    """Drop control characters so issue text cannot send terminal escape codes."""
    return "".join(c for c in text if c.isprintable() or (keep_newlines and c == "\n"))
