import json
import logging
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from conftest import NOW, issue_node, repo_json
from scout import cli
from scout.config import Config, load_config
from scout.models import DiscoveryResult, DiscoverySource, Issue, Repository
from scout.observability import JsonFormatter

EXAMPLE = Path(__file__).parents[2] / "config" / "example.toml"


def test_example_config_is_valid():
    assert "vllm-project/vllm" in load_config(EXAMPLE).repositories.watchlist


@pytest.mark.parametrize(
    "bad",
    [
        {"repositories": {"watchlist": ["a/b stars:>1"]}},
        {"repositories": {"topics": ["db is:public"]}},
        {"issues": {"exclude_labels": ['x" is:closed']}},
        {"issues": {"max_per_repository": 0}},
        {"github": {"tokn": "typo"}},
    ],
)
def test_bad_config_is_rejected(bad):
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def result(**overrides):
    fields = {
        "started_at": NOW,
        "repositories": (Repository.from_rest(repo_json("a/b"), DiscoverySource.WATCHLIST),),
        "issues": (Issue.from_graphql(issue_node(1, title="\x1b[31mred\n"), "a/b"),),
        "failures": (),
        "metrics": {"api_requests": 1, "api_units": 1, "duration_seconds": 0.5},
    }
    return DiscoveryResult(**(fields | overrides))


def test_render_strips_terminal_escapes():
    text = cli.render(result(), limit=5)
    assert "\x1b" not in text
    assert "a/b#1  [31mred" in text


def test_cli_reports_missing_config_and_token(monkeypatch, capsys):
    assert cli.main(["discover", "--config", "nope.toml"]) == cli.EXIT_USAGE
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert cli.main(["discover", "--config", str(EXAMPLE)]) == cli.EXIT_USAGE
    assert "GITHUB_TOKEN is not set" in capsys.readouterr().err


def test_cli_writes_json_and_fails_when_nothing_was_found(monkeypatch, tmp_path):
    found = result()

    async def fake(config, token):
        return found

    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(cli, "_discover", fake)
    output = tmp_path / "nested" / "run.json"
    args = ["discover", "--config", str(EXAMPLE), "--output", str(output)]
    assert cli.main(args) == cli.EXIT_OK
    assert json.loads(output.read_text())["issues"][0]["number"] == 1
    found = result(repositories=(), issues=())
    assert cli.main(args) == cli.EXIT_FAILED


def test_logs_redact_secrets_everywhere():
    try:
        raise RuntimeError("leaked s3cret")
    except RuntimeError:
        record = logging.LogRecord("scout", 20, "f", 1, "msg s3cret", (), sys.exc_info())
    record.error = "extra s3cret"
    line = JsonFormatter(["s3cret"]).format(record)
    assert "s3cret" not in line
    assert json.loads(line)["error"] == "extra [REDACTED]"
