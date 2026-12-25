# Open Source Scout

Finds open-source issues that are worth an engineer's time. Most aggregators list
`good first issue` labels. Scout aims to rank open work by technical depth, project
credibility and career relevance, and to show the evidence behind each score.

**Status: Phase 2 of 5.** Discovery, filtering, scoring and saved state work. The scoring is not
calibrated against labels yet, and nothing is scheduled or delivered. See
[progress](docs/PROGRESS.md).

## Run it

Requires [uv](https://docs.astral.sh/uv/) and a GitHub token. Public read-only access is enough.

```sh
uv sync
cp .env.example .env    # then add your token
uv run --env-file .env scout rank
```

With the GitHub CLI, you can skip the file:

```sh
GITHUB_TOKEN="$(gh auth token)" uv run scout rank
```

| Command | Purpose |
|---|---|
| `scout discover` | List repositories and open issues, unranked |
| `scout rank` | Filter, score and recommend. `--record` avoids repeats next time |
| `scout mark owner/repo#1 dismissed` | Record a decision: saved, dismissed, active, completed, merged |
| `scout sample`, then `scout label` | Build a labeled set without seeing scores |
| `scout evaluate` | Measure the ranking against your labels |

Exit codes: `0` success (possibly partial, with failures listed), `1` nothing found, `2` something
to fix, such as a bad config or missing token.

## Configure it

Copy [config/example.toml](config/example.toml) and pass it with `--config`. It sets the
watchlist, topics, your profile, filters, score weights and API limits. Unknown keys are rejected.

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
- [Scoring and evaluation](docs/scoring.md)
- [ADR 1: GraphQL and REST](docs/adr/0001-graphql-and-rest.md)
- [ADR 2: Failure and rate-limit policy](docs/adr/0002-failure-policy.md)
- [ADR 3: Public code, private operations](docs/adr/0003-private-ops-repo.md)
