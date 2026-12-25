# Open Source Scout

Finds open-source issues that are worth an engineer's time. Most aggregators list
`good first issue` labels. Scout aims to rank open work by technical depth, project
credibility and career relevance, and to show the evidence behind each score.

**Status: Phase 1 of 5.** Discovery works. Filtering, scoring, scheduling and Discord delivery
are not built yet, so results are currently unranked. See [progress](docs/PROGRESS.md).

## Run it

Requires [uv](https://docs.astral.sh/uv/) and a GitHub token. Public read-only access is enough.

```sh
uv sync
cp .env.example .env    # then add your token
uv run --env-file .env scout discover --output output/run.json
```

With the GitHub CLI, you can skip the file:

```sh
GITHUB_TOKEN="$(gh auth token)" uv run scout discover
```

Exit codes: `0` success (possibly partial, with failures listed), `1` no repositories found,
`2` bad config or missing token.

## Configure it

Copy [config/example.toml](config/example.toml) and pass it with `--config`. It sets the
watchlist, topics, star thresholds, issue filters and API limits. Unknown keys are rejected.

## Develop

```sh
uv run pytest            # unit tests, no network
uv run pytest -m live    # opt-in, calls GitHub, needs GITHUB_TOKEN
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

## Safety

- The GitHub client only sends GET requests and GraphQL queries. It cannot comment, claim
  issues or open pull requests.
- Issue text is treated as untrusted data. It is never executed, and control characters are
  stripped before printing.
- Tokens come from the environment and are redacted from logs.

## Documentation

- [Architecture](docs/architecture.md)
- [ADR 1: GraphQL and REST](docs/adr/0001-graphql-and-rest.md)
- [ADR 2: Failure and rate-limit policy](docs/adr/0002-failure-policy.md)
- [ADR 3: Public code, private operations](docs/adr/0003-private-ops-repo.md)
