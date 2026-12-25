"""The scheduled job end to end: rank, queue, save state, restore it elsewhere, deliver."""

import gzip
import sqlite3
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from builders import candidate
from conftest import NOW
from scout import cli
from scout.config import Config
from scout.delivery import DeliveryError
from scout.ranking import assess
from scout.reporting import build_report
from scout.snapshot import KEEP_BACKUPS, pack, unpack
from scout.storage import MIGRATIONS, Status, Store

SCRIPT = Path(__file__).parents[2] / "scripts" / "state.sh"


def report(day):
    return build_report([], [], 0, Config(), NOW).model_copy(update={"day": day})


def test_one_report_per_day_and_one_unsent_at_a_time():
    with Store(":memory:") as store:
        assert store.add_report(report("2026-12-24"), {"a/b#1": "sig"}, NOW)
        assert store.blocked() == {"a/b#1": "sig"}
        # The next day's report waits, and its issues stay available.
        assert not store.add_report(report("2026-12-25"), {"a/b#2": "sig"}, NOW)
        assert "a/b#2" not in store.blocked()
        store.mark_sent("2026-12-24", NOW)
        assert store.unsent_report() is None
        assert not store.add_report(report("2026-12-24"), {}, NOW)
        assert store.add_report(report("2026-12-25"), {}, NOW)


def test_phase_2_database_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript(MIGRATIONS[0] + "PRAGMA user_version = 1;")
    db.execute("INSERT INTO statuses VALUES ('a/b#1', 'dismissed', '', '2026-01-01')")
    db.commit()
    db.close()
    with Store(path) as store:
        assert store.blocked() == {"a/b#1": ""}
        assert store.unsent_report() is None


def test_snapshot_round_trip_is_stable_and_keeps_a_week_of_backups(tmp_path):
    database, folder = tmp_path / "a.db", tmp_path / "state"
    with Store(database) as store:
        store.set_status("a/b#1", Status.DISMISSED, NOW)
    pack(database, folder, NOW)
    first = (folder / "scout.db.gz").read_bytes()
    for day in range(10):
        pack(database, folder, NOW + timedelta(days=day))
    assert (folder / "scout.db.gz").read_bytes() == first
    assert len(list((folder / "backups").iterdir())) == KEEP_BACKUPS

    restored = tmp_path / "new" / "b.db"
    assert unpack(folder, restored)
    with Store(restored) as store:
        assert store.blocked() == {"a/b#1": ""}
    assert not unpack(tmp_path / "missing", restored)


@pytest.mark.parametrize("damage", [b"not gzip", gzip.compress(b"not sqlite" * 500)])
def test_damaged_snapshot_stops_the_run_and_keeps_existing_state(tmp_path, damage):
    folder, database = tmp_path / "state", tmp_path / "a.db"
    folder.mkdir()
    (folder / "scout.db.gz").write_bytes(damage)
    database.write_bytes(b"existing")
    args = ["snapshot", "unpack", str(folder), "--state", str(database)]
    assert cli.main(args) == cli.EXIT_FAILED
    assert database.read_bytes() == b"existing"


@pytest.fixture
def job(tmp_path, monkeypatch):
    """Runs CLI commands with ranking and Discord replaced by fakes."""

    class Job:
        ranked = [assess(candidate(n), Config(), NOW) for n in (1, 2)]
        sent = []
        discord_up = True

        def run(self, *args):
            config = tmp_path / "config.toml"
            config.write_text("[ranking]\nthreshold = 30\n")
            shared = [
                "--config",
                str(config),
                "--state",
                str(tmp_path / "s.db"),
                "--data",
                str(tmp_path / "none"),
            ]
            return cli.main([*args, *shared])

    state = Job()
    state.sent = []

    async def rank(config, token, store, now):
        store.finish_run(store.start_run(now), now, {"api_units": 7})
        return state.ranked, []

    async def deliver(webhook, item):
        if not state.discord_up:
            raise DeliveryError("Discord did not accept the report: HTTP 503")
        state.sent.append(item)

    monkeypatch.setattr(cli, "_rank", rank)
    monkeypatch.setattr(cli, "_deliver", deliver)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/a")
    return state


def test_job_reports_once_a_day(job, tmp_path, capsys):
    out = tmp_path / "reports"
    assert job.run("run", "--output", str(out)) == cli.EXIT_OK
    assert "| api units | 7 |" in capsys.readouterr().out
    assert {p.suffix for p in out.iterdir()} == {".md", ".json"}
    assert job.run("deliver") == cli.EXIT_OK
    assert [i.key for i in job.sent[0].items] == ["acme/db#1", "acme/db#2"]

    assert job.run("run") == cli.EXIT_OK
    assert "No new report" in capsys.readouterr().out
    assert job.run("deliver") == cli.EXIT_OK
    assert len(job.sent) == 1


def test_failed_delivery_is_kept_for_the_next_run(job):
    job.discord_up = False
    job.run("run")
    assert job.run("deliver") == cli.EXIT_FAILED
    job.discord_up = True
    assert job.run("deliver") == cli.EXIT_OK
    assert len(job.sent) == 1


def test_dry_run_remembers_nothing(job):
    assert job.run("run", "--dry-run") == cli.EXIT_OK
    assert job.run("deliver") == cli.EXIT_OK
    assert job.sent == []


def test_failed_discovery_does_not_use_up_the_day(job):
    ranked, job.ranked = job.ranked, []
    assert job.run("run") == cli.EXIT_FAILED
    job.ranked = ranked
    job.run("run")
    job.run("deliver")
    assert len(job.sent) == 1


def git(folder, *args):
    result = subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def state(folder, action):
    return subprocess.run(
        ["bash", str(SCRIPT), action, "work"], cwd=folder, capture_output=True, text=True
    )


@pytest.fixture
def clones(tmp_path):
    git(tmp_path, "init", "--quiet", "--bare", "remote.git")
    for name in ("one", "two"):
        git(tmp_path, "clone", "--quiet", "remote.git", name)
    return tmp_path / "one", tmp_path / "two"


def test_state_branch_round_trip_keeps_a_single_commit(clones):
    one, two = clones
    assert state(one, "pull").returncode == 0  # no branch yet
    for text in ("first", "second"):
        (one / "work" / "file").write_text(text)
        assert state(one, "push").returncode == 0
    assert "unchanged" in state(one, "push").stdout
    assert state(two, "pull").returncode == 0
    assert (two / "work" / "file").read_text() == "second"
    assert (
        git(two, "rev-list", "--count", git(two, "ls-remote", "origin", "state").split()[0]) == "1"
    )


@pytest.mark.parametrize("branch_exists", [False, True])
def test_state_push_never_overwrites_someone_elses_change(clones, branch_exists):
    one, two = clones
    if branch_exists:
        state(one, "pull")
        (one / "work" / "file").write_text("base")
        state(one, "push")
    for clone in clones:
        assert state(clone, "pull").returncode == 0
        (clone / "work" / "file").write_text(clone.name)
    assert state(one, "push").returncode == 0
    assert state(two, "push").returncode != 0
    state(two, "pull")
    assert (two / "work" / "file").read_text() == "one"


def test_unreachable_remote_is_not_mistaken_for_empty_state(clones):
    one, _ = clones
    git(one, "remote", "set-url", "origin", "/nowhere")
    assert state(one, "pull").returncode != 0
    assert state(one, "push").returncode != 0
