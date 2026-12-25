# Architecture

```mermaid
flowchart LR
  R[Repository discovery] --> I[Issue discovery] --> E1[Repository facts]
  E1 --> P[First pass: filter + score] --> E2[Issue facts for the top 200]
  E2 --> F[Final filter + score] --> S[Select up to 5]
  DB[(SQLite)] --- E1
  DB --- E2
  DB --- S
  S --> Q[Queued report] --> D[Discord]
  DB <--> G[(state branch)]
```

| Module | Responsibility |
|---|---|
| `config.py` | Validates settings before any network call |
| `github/client.py` | Retries, rate limits, concurrency and the API budget |
| `discovery/repositories.py` | Watchlist and topic searches, deduplication, selection |
| `discovery/issues.py` | Recent, open, unassigned issues for one repository |
| `enrichment.py` | Pull request activity, comments, claims, competing pull requests |
| `eligibility.py` | Hard filters with reasons |
| `ranking.py` | Pure scoring functions and recommendation selection |
| `storage.py` | SQLite state and migrations |
| `reporting.py`, `delivery.py` | Daily report, and sending it to Discord |
| `snapshot.py`, `scripts/state.sh` | Carrying state between runners |
| `labeling.py`, `evaluation.py` | Blind labeling and ranking metrics |
| `pipeline.py` | Runs stages, isolates failures, collects metrics |
| `models.py` | Contracts between stages |
| `observability.py` | JSON logs, secret redaction, counters |

## Selecting repositories

Each topic runs three searches: established projects, projects created in the last year with a
lower star threshold, and projects with open beginner issues in chosen languages. GitHub allows 30
searches a minute, so the example config uses nine topics. An optional star limit leaves out the
largest projects, whose easy issues go quickly. Beginner results are sorted by recent updates, so
the mix changes from day to day.

Selection takes the watchlist first, then beginner projects up to a limit, then one result from
each topic search in turn, so one busy topic cannot fill every slot.

## Selecting issues

Each repository contributes its most recently updated issues up to `max_per_repository`. GitHub
returns at most 1,000 results per search, so if a larger cap is configured the date range is
split in half until each part fits.

## Two passes

Comments and pull requests are fetched only for the 200 most promising issues. The first pass uses
the same filter and scoring functions with those facts unknown. An issue that was never enriched
cannot be recommended.

## Saved state

SQLite holds run history, daily star counts, cached facts, the latest scores and issue statuses.
Each write is one transaction, so an interrupted run keeps finished work and the next run reuses
it. Facts expire after 24 hours, and an issue's facts also expire when the issue is updated.

A recommended issue comes back only if its title changes or a maintainer comments for the first
time. A dismissed, active, completed or merged issue never comes back.

## Known limitations

- Stars are used as a search threshold and a small part of credibility. They are easy to inflate.
- `-linked:pr` also hides issues whose only linked pull request was abandoned.
- Issues beyond `max_per_repository` are not seen.
- Claims are detected by phrasing, in English only.
- Employees with private membership look like outside contributors.
