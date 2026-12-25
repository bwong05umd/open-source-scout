"""Command-line entry point."""

import argparse
import asyncio
import os
import sys
import tomllib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from scout.config import Config, load_config
from scout.github import GitHubClient, build_http_client
from scout.models import DiscoveryResult
from scout.observability import RunMetrics, configure_logging
from scout.pipeline import run_discovery

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
        print(f"Invalid config {args.config}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("GITHUB_TOKEN is not set. See .env.example.", file=sys.stderr)
        return EXIT_USAGE

    configure_logging(verbose=args.verbose, secrets=[token])
    result = asyncio.run(_discover(config, token))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    print(render(result, limit=args.limit))
    # Partial results are useful; finding no repositories means the run itself failed.
    return EXIT_OK if result.repositories else EXIT_FAILED


async def _discover(config: Config, token: str) -> DiscoveryResult:
    metrics = RunMetrics()
    async with build_http_client(token, config.github) as http:
        client = GitHubClient(http, config.github, metrics)
        return await run_discovery(client, config, metrics, datetime.now(UTC))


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
        lines += ["", "Most recently updated (not ranked yet):"]
        lines += [f"  {issue.key}  {_printable(issue.title)}\n    {issue.url}" for issue in newest]
    if result.failures:
        lines += ["", f"Incomplete: {len(result.failures)} lookups failed"]
        lines += [f"  {_printable(f.target)}: {_printable(f.error)}" for f in result.failures]
    m = result.metrics
    lines += [
        "",
        f"{m['api_requests']:.0f} requests, {m['api_units']:.0f} API units, "
        f"{m['duration_seconds']:.1f}s",
    ]
    return "\n".join(lines)


def _printable(text: str) -> str:
    """Drop control characters so an issue title cannot send terminal escape codes."""
    return "".join(char for char in text if char.isprintable())


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="scout", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    discover = commands.add_parser("discover", help="find repositories and open issues")
    discover.add_argument("--config", type=Path, default=Path("config/example.toml"))
    discover.add_argument("--output", type=Path, help="also write full results as JSON")
    discover.add_argument("--limit", type=int, default=10, help="issues to print (default: 10)")
    discover.add_argument("--verbose", action="store_true", help="log debug events")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
