"""Finds open-source contribution opportunities."""

import argparse
import asyncio
import gzip
import hashlib
import os
import sqlite3
import sys
import tomllib
import zlib
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import ValidationError

from scout.config import Config, load_config
from scout.delivery import DeliveryError, send_report
from scout.evaluation import (
    Dataset,
    Label,
    Scorer,
    evaluate,
    load_labels,
    sample,
    threshold_table,
)
from scout.github import GitHubClient, build_http_client
from scout.labeling import label_dataset
from scout.models import Assessment, DiscoveryResult, Report, StageFailure
from scout.observability import RunMetrics, configure_logging
from scout.pipeline import run_discovery, run_ranking
from scout.ranking import assess, select, signature
from scout.reporting import build_report, render_markdown, summary
from scout.snapshot import pack, unpack
from scout.storage import Status, Store
from scout.text import printable

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
MIN_LABELS = 40


class UsageError(Exception):
    """Something the user can fix. The message is shown without a traceback."""


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
        print(f"Invalid config {args.config}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        exit_code: int = args.run(args, config)
    except UsageError as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    except (sqlite3.Error, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        print(f"State database {args.state}: {exc}", file=sys.stderr)
        return EXIT_FAILED
    return exit_code


def _discover_command(args: argparse.Namespace, config: Config) -> int:
    token = _prepare(args)
    result = asyncio.run(_discover(config, token))
    if args.output:
        _write(args.output, result.model_dump_json(indent=2))
    print(render(result, limit=args.limit))
    # Partial results are useful; finding no repositories means the run itself failed.
    return EXIT_OK if result.repositories else EXIT_FAILED


def _require_labels_first(args: argparse.Namespace) -> None:
    remaining = _unlabeled(args)
    if remaining and not args.unblind:
        raise UsageError(
            f"{remaining} sampled issues are not labeled yet. Seeing scores first would bias your "
            "labels.\nRun `scout label` to finish, or pass --unblind to see scores anyway."
        )


def _rank_command(args: argparse.Namespace, config: Config) -> int:
    _require_labels_first(args)
    token = _prepare(args)
    now = datetime.now(UTC)
    with Store(args.state) as store:
        ranked, failures = asyncio.run(_rank(config, token, store, now))
        chosen = select(ranked, config.ranking, store.blocked())
    print(render_ranking(ranked, chosen, failures, config))
    return EXIT_OK if ranked else EXIT_FAILED


def _run_command(args: argparse.Namespace, config: Config) -> int:
    """The scheduled job: rank, then queue at most one report per day. Sends nothing."""
    _require_labels_first(args)
    token = _prepare(args)
    now = datetime.now(UTC)
    with Store(args.state) as store:
        ranked, failures = asyncio.run(_rank(config, token, store, now))
        if not ranked:
            print("No issues were found, so no report was created.", file=sys.stderr)
            return EXIT_FAILED
        chosen = select(ranked, config.ranking, store.blocked())
        report = build_report(ranked, chosen, len(failures), config, now)
        if args.dry_run:
            outcome = "Dry run: nothing was queued."
        elif store.add_report(
            report, {item.key: signature(item.candidate) for item in chosen}, now
        ):
            outcome = f"Queued the report for {report.day}."
        else:
            outcome = "No new report: today's exists already, or an earlier one is still unsent."
        metrics = store.last_run_metrics()
    if args.output:
        _write(args.output / f"{report.day}.md", render_markdown(report))
        _write(args.output / f"{report.day}.json", report.model_dump_json(indent=2))
    lines = [f"## {outcome}", "", summary(report), "", "| Metric | Value |", "|---|---:|"]
    lines += [f"| {name.replace('_', ' ')} | {value:g} |" for name, value in metrics.items()]
    print("\n".join(lines))
    return EXIT_OK


def _deliver_command(args: argparse.Namespace, config: Config) -> int:
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        raise UsageError("DISCORD_WEBHOOK_URL is not set.")
    configure_logging(verbose=args.verbose, secrets=[webhook])
    with Store(args.state) as store:
        report = store.unsent_report()
        if report is None:
            print("Nothing to deliver.")
            return EXIT_OK
        try:
            asyncio.run(_deliver(webhook, report))
        except DeliveryError as exc:
            print(exc, file=sys.stderr)
            return EXIT_FAILED
        store.mark_sent(report.day, datetime.now(UTC))
    print(f"Delivered the report for {report.day}.")
    return EXIT_OK


async def _deliver(webhook: str, report: Report) -> None:
    async with httpx.AsyncClient(timeout=30) as http:
        await send_report(http, webhook, report)


def _snapshot_command(args: argparse.Namespace, config: Config) -> int:
    if args.action == "pack":
        pack(args.state, args.folder, datetime.now(UTC))
    elif not unpack(args.folder, args.state):
        print("No snapshot found, starting with empty state.")
    return EXIT_OK


def _sample_command(args: argparse.Namespace, config: Config) -> int:
    path = _dataset_path(args)
    if path.exists():
        raise UsageError(f"{path} already exists. Delete it and labels.json to start over.")
    token = _prepare(args)
    now = datetime.now(UTC)
    with Store(args.state) as store:
        ranked, _ = asyncio.run(_rank(config, token, store, now))
    dataset = sample(ranked, count=args.count, seed=args.seed, now=now)
    _write(path, dataset.model_dump_json())
    print(f"Saved {len(dataset.candidates)} issues to {path}. Next: scout label")
    return EXIT_OK if dataset.candidates else EXIT_FAILED


def _label_command(args: argparse.Namespace, config: Config) -> int:
    remaining = label_dataset(_load_dataset(args), _labels_path(args))
    print("All done. Next: scout evaluate" if not remaining else f"Saved. {remaining} to go.")
    return EXIT_OK


def _evaluate_command(args: argparse.Namespace, config: Config) -> int:
    dataset, labels = _load_dataset(args), load_labels(_labels_path(args))
    items = [
        (assess(candidate, config, dataset.sampled_at), labels[candidate.issue.key])
        for candidate in dataset.candidates
        if candidate.issue.key in labels
    ]
    if len(items) < MIN_LABELS:
        raise UsageError(f"Only {len(items)} labels. Label at least {MIN_LABELS} first.")
    print(render_evaluation(items))
    return EXIT_OK


def _mark_command(args: argparse.Namespace, config: Config) -> int:
    with Store(args.state) as store:
        if not store.is_known(args.issue):
            raise UsageError(f"{args.issue} has not been discovered. Use owner/repo#number.")
        store.set_status(args.issue, Status(args.status), datetime.now(UTC))
    print(f"{args.issue}: {args.status}")
    return EXIT_OK


async def _discover(config: Config, token: str) -> DiscoveryResult:
    metrics = RunMetrics()
    async with build_http_client(token, config.github) as http:
        client = GitHubClient(http, config.github, metrics)
        return await run_discovery(client, config, metrics, datetime.now(UTC))


async def _rank(
    config: Config, token: str, store: Store, now: datetime
) -> tuple[list[Assessment], list[StageFailure]]:
    metrics = RunMetrics()
    async with build_http_client(token, config.github) as http:
        client = GitHubClient(http, config.github, metrics)
        return await run_ranking(client, store, config, metrics, now)


def render(result: DiscoveryResult, *, limit: int) -> str:
    counts = Counter(issue.repository for issue in result.issues)
    lines = [f"{len(result.issues)} issues in {len(result.repositories)} repositories", ""]
    for repo in result.repositories:
        lines.append(
            f"{counts[repo.name]:>4}  {repo.name}  "
            f"({repo.language or 'unknown language'}, {repo.stars:,} stars, {repo.source})"
        )
    newest = sorted(result.issues, key=lambda issue: issue.updated_at, reverse=True)[:limit]
    if newest:
        lines += ["", "Most recently updated (not ranked):"]
        lines += [f"  {issue.key}  {printable(issue.title)}\n    {issue.url}" for issue in newest]
    lines += _render_failures(result.failures)
    m = result.metrics
    lines += [
        "",
        f"{m['api_requests']:.0f} requests, {m['api_units']:.0f} API units, "
        f"{m['duration_seconds']:.1f}s",
    ]
    return "\n".join(lines)


def render_ranking(
    ranked: Sequence[Assessment],
    chosen: Sequence[Assessment],
    failures: Sequence[StageFailure],
    config: Config,
) -> str:
    eligible = sum(item.eligible for item in ranked)
    lines = [
        f"{len(ranked)} issues, {eligible} eligible, {len(chosen)} recommended "
        f"(threshold {config.ranking.threshold:g})"
    ]
    for place, item in enumerate(chosen, 1):
        issue, score = item.candidate.issue, item.score
        lines += [
            "",
            f"{place}. {issue.key}  {printable(issue.title)}",
            f"   {issue.url}",
            f"   score {score.adjusted:.0f}  (raw {score.raw:.0f}, "
            f"confidence {score.confidence:.0%})",
        ]
        for dimension in score.dimensions:
            lines.append(f"   {dimension.name:<12} {dimension.points:>4.1f}/{dimension.weight:g}")
            lines += [f"      [{e.kind}] {printable(e.text)}" for e in dimension.evidence]
    rules = Counter(rule for item in ranked for rule in {r.rule for r in item.rejections})
    if rules:
        lines += ["", "Filtered out: " + ", ".join(f"{r} {n}" for r, n in rules.most_common())]
    lines += _render_failures(failures)
    return "\n".join(lines)


def render_evaluation(items: Sequence[tuple[Assessment, Label]]) -> str:
    def scout(item: Assessment) -> float:
        return item.score.adjusted if item.eligible else -1

    def shuffled(item: Assessment) -> float:
        return int(hashlib.sha256(item.key.encode()).hexdigest(), 16)

    rankers: dict[str, Scorer] = {
        "Scout": scout,
        "Most stars": lambda item: item.candidate.repository.stars,
        "Newest": lambda item: item.candidate.issue.created_at.timestamp(),
        "Arbitrary": shuffled,
    }
    counts = Counter(label for _, label in items)
    lines = [
        f"{len(items)} labels: " + ", ".join(f"{counts[label]} {label}" for label in Label),
        "",
        f"{'ranking':<12} {'precision@5':<20} ndcg@5   (mean, 95% interval)",
    ]
    for name, scorer in rankers.items():
        cells = [
            f"{middle:.2f} [{low:.2f}, {high:.2f}]"
            for middle, low, high in evaluate(items, scorer).values()
        ]
        lines.append(f"{name:<12} {cells[0]:<20} {cells[1]}")
    lines += ["", "threshold  recommended  strong"]
    for threshold, passed, strong in threshold_table(items, range(50, 91, 5)):
        lines.append(f"{threshold:>9}  {passed:>11}  {strong:>6}")
    missed = [a for a, label in items if label is Label.STRONG and not a.eligible]
    if missed:
        lines += ["", "Strong issues the filters rejected:"]
        lines += [f"  {a.key}: {'; '.join(r.reason for r in a.rejections)}" for a in missed]
    return "\n".join(lines)


def _render_failures(failures: Sequence[StageFailure]) -> list[str]:
    if not failures:
        return []
    details = [f"  {printable(f.target)}: {printable(f.error)}" for f in failures]
    return ["", f"Incomplete: {len(failures)} lookups failed", *details]


def _prepare(args: argparse.Namespace) -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise UsageError("GITHUB_TOKEN is not set. See .env.example.")
    configure_logging(verbose=args.verbose, secrets=[token])
    return token


def _dataset_path(args: argparse.Namespace) -> Path:
    return Path(args.data) / "dataset.json"


def _labels_path(args: argparse.Namespace) -> Path:
    return Path(args.data) / "labels.json"


def _load_dataset(args: argparse.Namespace) -> Dataset:
    path = _dataset_path(args)
    if not path.exists():
        raise UsageError("No dataset yet. Run `scout sample` first.")
    return Dataset.model_validate_json(path.read_text("utf-8"))


def _unlabeled(args: argparse.Namespace) -> int:
    if not _dataset_path(args).exists():
        return 0
    labels = load_labels(_labels_path(args))
    return sum(c.issue.key not in labels for c in _load_dataset(args).candidates)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=Path("config/example.toml"))
    common.add_argument("--state", type=Path, default=Path("state/scout.db"))
    common.add_argument("--data", type=Path, default=Path("evals/data"), help="labeling folder")
    common.add_argument("--verbose", action="store_true", help="log debug events")
    parser = argparse.ArgumentParser(prog="scout", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, summary: str) -> argparse.ArgumentParser:
        return commands.add_parser(name, help=summary, parents=[common])

    discover = add("discover", "list repositories and open issues, unranked")
    discover.add_argument("--output", type=Path, help="also write full results as JSON")
    discover.add_argument("--limit", type=int, default=10, help="issues to print (default: 10)")
    discover.set_defaults(run=_discover_command)

    rank = add("rank", "score issues and show recommendations")
    rank.add_argument("--unblind", action="store_true", help="allow this before labeling is done")
    rank.set_defaults(run=_rank_command)

    runner = add("run", "scheduled job: rank and queue today's report")
    runner.add_argument("--output", type=Path, help="folder for Markdown and JSON copies")
    runner.add_argument("--dry-run", action="store_true", help="queue and remember nothing")
    runner.add_argument("--unblind", action="store_true", help="allow this before labeling is done")
    runner.set_defaults(run=_run_command)

    add("deliver", "send the queued report to Discord").set_defaults(run=_deliver_command)

    snapshot = add("snapshot", "save or restore state between scheduled runs")
    snapshot.add_argument("action", choices=["pack", "unpack"])
    snapshot.add_argument("folder", type=Path)
    snapshot.set_defaults(run=_snapshot_command)

    sampler = add("sample", "save a varied set of issues to label")
    sampler.add_argument("--count", type=int, default=100)
    sampler.add_argument("--seed", type=int, default=0)
    sampler.set_defaults(run=_sample_command)

    add("label", "label sampled issues as strong, weak or unsure").set_defaults(run=_label_command)
    add("evaluate", "measure the ranking against your labels").set_defaults(run=_evaluate_command)

    mark = add("mark", "record what you did with an issue")
    mark.add_argument("issue", help="owner/repo#number")
    mark.add_argument("status", choices=[s.value for s in Status if s is not Status.RECOMMENDED])
    mark.set_defaults(run=_mark_command)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
