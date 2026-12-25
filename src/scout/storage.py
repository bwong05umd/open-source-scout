"""SQLite state: run history, repository snapshots, cached facts and issue statuses.

Every public write is one transaction, so an interrupted run keeps whatever it finished and the
next run reuses it.
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from scout.models import Assessment, Issue, IssueFacts, Report, Repository, RepositoryFacts

# Append only: entry N upgrades a database from version N to N + 1.
MIGRATIONS = (
    """
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL CHECK (status IN ('running', 'finished', 'interrupted'))
    );
    CREATE TABLE repository_snapshots (
        name TEXT NOT NULL, day TEXT NOT NULL, stars INTEGER NOT NULL,
        PRIMARY KEY (name, day)
    );
    CREATE TABLE issues (
        key TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT NOT NULL,
        first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL
    );
    CREATE TABLE repository_facts (name TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE issue_facts (key TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE scores (
        key TEXT PRIMARY KEY, scored_at TEXT NOT NULL, adjusted REAL NOT NULL,
        eligible INTEGER NOT NULL, data TEXT NOT NULL
    );
    CREATE TABLE statuses (
        key TEXT PRIMARY KEY, status TEXT NOT NULL, signature TEXT NOT NULL,
        changed_at TEXT NOT NULL
    );
    """,
    """
    ALTER TABLE runs ADD COLUMN metrics TEXT;
    CREATE TABLE reports (
        day TEXT PRIMARY KEY, data TEXT NOT NULL, created_at TEXT NOT NULL, sent_at TEXT
    );
    """,
)
# Cached facts and scores for issues that stopped appearing are dropped after this long.
RETENTION = timedelta(days=30)


class Status(StrEnum):
    RECOMMENDED = "recommended"
    SAVED = "saved"
    DISMISSED = "dismissed"
    ACTIVE = "active"
    COMPLETED = "completed"
    MERGED = "merged"


# These can come back if the issue changes. Every other status hides it for good.
_REVISITABLE = (Status.RECOMMENDED, Status.SAVED)


class Store:
    def __init__(self, path: Path | str) -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        try:
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._db.close()

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(f"state database version {version} is newer than this program")
        for number in range(version, len(MIGRATIONS)):
            # executescript would commit early, so the script carries its own transaction.
            self._db.executescript(
                f"BEGIN; {MIGRATIONS[number]} PRAGMA user_version = {number + 1}; COMMIT;"
            )

    def start_run(self, now: datetime) -> int:
        with self._db:
            self._db.execute("UPDATE runs SET status = 'interrupted' WHERE status = 'running'")
            cursor = self._db.execute(
                "INSERT INTO runs (started_at, status) VALUES (?, 'running')", (now.isoformat(),)
            )
        assert cursor.lastrowid is not None  # noqa: S101 - always set after an INSERT
        return cursor.lastrowid

    def finish_run(self, run_id: int, now: datetime, metrics: Mapping[str, float]) -> None:
        with self._db:
            self._db.execute(
                "UPDATE runs SET status = 'finished', finished_at = ?, metrics = ? WHERE id = ?",
                (now.isoformat(), json.dumps(metrics), run_id),
            )
            cutoff = (now - RETENTION).isoformat()
            self._db.execute("DELETE FROM scores WHERE scored_at < ?", (cutoff,))
            self._db.execute(
                "DELETE FROM issue_facts WHERE key IN "
                "(SELECT key FROM issues WHERE last_seen_at < ?)",
                (cutoff,),
            )

    def run_statuses(self) -> list[str]:
        return [row["status"] for row in self._db.execute("SELECT status FROM runs ORDER BY id")]

    def last_run_metrics(self) -> dict[str, float]:
        row = self._db.execute(
            "SELECT metrics FROM runs WHERE metrics IS NOT NULL ORDER BY id DESC"
        ).fetchone()
        return dict(json.loads(row["metrics"])) if row else {}

    def save_discovery(
        self, repositories: Iterable[Repository], issues: Iterable[Issue], now: datetime
    ) -> None:
        with self._db:
            self._db.executemany(
                "INSERT INTO repository_snapshots VALUES (?, ?, ?) "
                "ON CONFLICT DO UPDATE SET stars = excluded.stars",
                [(repo.name, now.date().isoformat(), repo.stars) for repo in repositories],
            )
            self._db.executemany(
                "INSERT INTO issues VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
                "title = excluded.title, url = excluded.url, last_seen_at = excluded.last_seen_at",
                [(i.key, i.title, i.url, now.isoformat(), now.isoformat()) for i in issues],
            )

    def repository_facts(self, name: str) -> RepositoryFacts | None:
        row = self._db.execute(
            "SELECT data FROM repository_facts WHERE name = ?", (name,)
        ).fetchone()
        return RepositoryFacts.model_validate_json(row["data"]) if row else None

    def save_repository_facts(self, facts: RepositoryFacts) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO repository_facts VALUES (?, ?)",
                (facts.name, facts.model_dump_json()),
            )

    def issue_facts(self, key: str) -> IssueFacts | None:
        row = self._db.execute("SELECT data FROM issue_facts WHERE key = ?", (key,)).fetchone()
        return IssueFacts.model_validate_json(row["data"]) if row else None

    def save_issue_facts(self, facts: Iterable[IssueFacts]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO issue_facts VALUES (?, ?)",
                [(item.key, item.model_dump_json()) for item in facts],
            )

    def save_scores(self, assessments: Iterable[Assessment], now: datetime) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO scores VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        item.key,
                        now.isoformat(),
                        item.score.adjusted,
                        item.eligible,
                        item.score.model_dump_json(),
                    )
                    for item in assessments
                ],
            )

    def set_status(self, key: str, status: Status, now: datetime, signature: str = "") -> None:
        with self._db:
            if status in _REVISITABLE and not signature:
                # Keep the signature from when it was recommended, if there is one.
                row = self._db.execute(
                    "SELECT signature FROM statuses WHERE key = ?", (key,)
                ).fetchone()
                signature = row["signature"] if row else ""
            self._db.execute(
                "INSERT OR REPLACE INTO statuses VALUES (?, ?, ?, ?)",
                (key, status, signature, now.isoformat()),
            )

    def add_report(self, report: Report, signatures: Mapping[str, str], now: datetime) -> bool:
        """Queue a report and mark its issues as recommended, together or not at all.

        Does nothing if this day already has a report or an older one is still unsent, so a
        broken webhook delays one report instead of piling up many.
        """
        with self._db:
            if self._db.execute(
                "SELECT 1 FROM reports WHERE day = ? OR sent_at IS NULL", (report.day,)
            ).fetchone():
                return False
            self._db.execute(
                "INSERT INTO reports (day, data, created_at) VALUES (?, ?, ?)",
                (report.day, report.model_dump_json(), now.isoformat()),
            )
            self._db.executemany(
                "INSERT OR REPLACE INTO statuses VALUES (?, ?, ?, ?)",
                [
                    (key, Status.RECOMMENDED, signature, now.isoformat())
                    for key, signature in signatures.items()
                ],
            )
        return True

    def unsent_report(self) -> Report | None:
        row = self._db.execute("SELECT data FROM reports WHERE sent_at IS NULL").fetchone()
        return Report.model_validate_json(row["data"]) if row else None

    def mark_sent(self, day: str, now: datetime) -> None:
        with self._db:
            self._db.execute("UPDATE reports SET sent_at = ? WHERE day = ?", (now.isoformat(), day))

    def backup_to(self, path: Path) -> None:
        """Copy a consistent snapshot to a new file."""
        target = sqlite3.connect(path)
        try:
            self._db.backup(target)
        finally:
            target.close()

    def is_known(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM issues WHERE key = ?", (key,)).fetchone() is not None

    def blocked(self) -> dict[str, str]:
        """Issue keys not to recommend, in the form ``ranking.select`` expects."""
        rows = self._db.execute("SELECT key, status, signature FROM statuses")
        return {r["key"]: r["signature"] if r["status"] in _REVISITABLE else "" for r in rows}
