# Architecture

```mermaid
flowchart LR
  C[config.toml] --> R[Repository discovery]
  R --> I[Issue discovery]
  I --> O[DiscoveryResult JSON]
  O -.-> E[Enrichment] -.-> F[Eligibility] -.-> S[Scoring] -.-> D[Report + Discord]
  G[GitHubClient] --- R
  G --- I
```

Solid lines exist today. Dotted stages are planned.

| Module | Responsibility |
|---|---|
| `config.py` | Validates settings before any network call |
| `github/client.py` | Retries, rate limits, concurrency and the API budget |
| `discovery/repositories.py` | Watchlist and topic searches, deduplication, selection |
| `discovery/issues.py` | Recent, open, unassigned issues for one repository |
| `pipeline.py` | Runs stages, isolates failures, collects metrics |
| `models.py` | Contracts between stages |
| `observability.py` | JSON logs, secret redaction, counters |

## Selecting repositories

Each topic runs two searches: established projects, and projects created in the last year with a
lower star threshold. Selection takes the watchlist first, then one result from each search in
turn, so one busy topic cannot fill every slot.

## Selecting issues

Each repository contributes its most recently updated issues up to `max_per_repository`. GitHub
returns at most 1,000 results per search, so if a larger cap is configured the date range is
split in half until each part fits.

## Known limitations

- Topic search also returns study guides and "awesome" lists. Phase 2 filters should remove them.
- Stars are used only as a search threshold and sort order. They are easy to inflate.
- `-linked:pr` also hides issues whose only linked PR was abandoned.
- No state is saved between runs yet, so every run starts from scratch.
