"""Structured logging with secret redaction, plus run counters."""

import json
import logging
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

_STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


@dataclass
class RunMetrics:
    repositories_discovered: int = 0
    issues_discovered: int = 0
    issues_enriched: int = 0
    issues_rejected: int = 0
    cache_hits: int = 0
    malformed_records: int = 0
    api_requests: int = 0
    api_units: int = 0  # REST requests plus GraphQL points
    api_failures: int = 0
    rate_limit_waits: int = 0
    duration_seconds: float = 0.0

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Known secrets are replaced in the final string."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(secret for secret in secrets if secret)

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        entry.update({k: v for k, v in vars(record).items() if k not in _STANDARD_FIELDS})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        line = json.dumps(entry, default=str)
        for secret in self._secrets:
            line = line.replace(secret, "[REDACTED]")
        return line


def configure_logging(*, verbose: bool, secrets: Iterable[str]) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter(secrets))
    logger = logging.getLogger("scout")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
