"""Packs the state database into a folder that can be stored between scheduled runs."""

import gzip
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from scout.storage import Store

SNAPSHOT = "scout.db.gz"
BACKUPS = "backups"
KEEP_BACKUPS = 7


def pack(database: Path, folder: Path, now: datetime) -> None:
    """Write the current snapshot, plus one backup per day for the last seven days with runs."""
    backups = folder / BACKUPS
    backups.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        copy = Path(temporary) / "copy.db"
        with Store(database) as store:
            store.backup_to(copy)
        _check(copy)
        # mtime=0 keeps the bytes identical when nothing changed.
        with (
            copy.open("rb") as source,
            (folder / SNAPSHOT).open("wb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as target,
        ):
            shutil.copyfileobj(source, target)
    shutil.copyfile(folder / SNAPSHOT, backups / f"scout-{now:%Y-%m-%d}.db.gz")
    for old in sorted(backups.glob("scout-*.db.gz"))[:-KEEP_BACKUPS]:
        old.unlink()


def unpack(folder: Path, database: Path) -> bool:
    """Restore the snapshot. Returns False if there is none. Raises if it is damaged."""
    snapshot = folder / SNAPSHOT
    if not snapshot.exists():
        return False
    database.parent.mkdir(parents=True, exist_ok=True)
    partial = database.with_suffix(".partial")
    with gzip.open(snapshot, "rb") as source, partial.open("wb") as target:
        shutil.copyfileobj(source, target)
    _check(partial)
    partial.replace(database)
    return True


def _check(path: Path) -> None:
    db = sqlite3.connect(path)
    try:
        result = db.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        db.close()
    if result != "ok":
        raise sqlite3.DatabaseError(f"snapshot failed its integrity check: {result}")
