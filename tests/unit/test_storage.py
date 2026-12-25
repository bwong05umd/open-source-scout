import sqlite3
from datetime import timedelta

import pytest

from builders import candidate, issue, issue_facts, repository, repository_facts
from conftest import NOW
from scout.config import Config
from scout.ranking import assess
from scout.storage import MIGRATIONS, Status, Store


@pytest.fixture
def path(tmp_path):
    return tmp_path / "state" / "scout.db"


def test_facts_and_discoveries_survive_reopening(path):
    with Store(path) as store:
        store.save_repository_facts(repository_facts())
        store.save_issue_facts([issue_facts()])
        store.save_discovery([repository()], [issue()], NOW)
        store.save_scores([assess(candidate(), Config(), NOW)], NOW)
    with Store(path) as store:
        assert store.repository_facts("acme/db") == repository_facts()
        assert store.issue_facts("acme/db#1") == issue_facts()
        assert store.issue_facts("acme/db#2") is None
        assert store.is_known("acme/db#1")
        assert not store.is_known("acme/db#2")


def test_rediscovery_keeps_first_seen_and_one_snapshot_per_day(path):
    with Store(path) as store:
        store.save_discovery([repository()], [issue()], NOW)
        later = NOW + timedelta(hours=5)
        store.save_discovery([repository(stargazers_count=9)], [issue(title="New")], later)
    db = sqlite3.connect(path)
    assert db.execute("SELECT title, first_seen_at FROM issues").fetchall() == [
        ("New", NOW.isoformat())
    ]
    assert db.execute("SELECT stars FROM repository_snapshots").fetchall() == [(9,)]
    db.close()


def test_failed_write_changes_nothing(path):
    def broken():
        yield issue_facts("acme/db#1")
        raise RuntimeError("stop")

    with Store(path) as store:
        with pytest.raises(RuntimeError):
            store.save_issue_facts(broken())
        assert store.issue_facts("acme/db#1") is None


def test_statuses_block_recommendations():
    with Store(":memory:") as store:
        store.set_status("a/b#1", Status.RECOMMENDED, NOW, "sig")
        store.set_status("a/b#2", Status.RECOMMENDED, NOW, "sig")
        store.set_status("a/b#1", Status.SAVED, NOW)
        store.set_status("a/b#2", Status.DISMISSED, NOW)
        assert store.blocked() == {"a/b#1": "sig", "a/b#2": ""}


def test_newer_database_is_refused(path):
    Store(path).__exit__(None, None, None)
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    db.close()
    with pytest.raises(RuntimeError, match="newer than this program"):
        Store(path)
