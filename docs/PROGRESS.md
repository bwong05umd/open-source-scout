# Progress

## Phase 1: Foundation (built 2026-12-24)

**Built:** validated TOML config, typed models, async GitHub client, repository and issue
discovery, `scout discover` command, JSON logs with secret redaction, CI workflow.

**Tested:** 41 unit tests on Python 3.12 and 3.13 (97% line coverage), one live test against
GitHub, Ruff, and mypy in strict mode.

**Measured** (one local run of `config/example.toml`, 8 concurrent requests):

| Repositories | Issues | API units | Failures | Duration |
|---:|---:|---:|---:|---:|
| 40 | 1,150 | 70 | 0 | 6.0s |

**Not verified**
- The CI workflow has not run, because nothing has been pushed to GitHub.
- The built-in Actions `GITHUB_TOKEN` has not been tried; runs so far used a personal token.
- Real rate limiting has not occurred. That behavior is tested only with simulated responses.

**Known gaps**
- 17 of 40 repositories hit the 50-issue cap, so older issues there were not seen.
- Results include study guides and "awesome" lists.

**Skills demonstrated:** async Python, bounded concurrency, retry and rate-limit design, API
integration, input validation, failure isolation, deterministic testing.

## Phase 2: Ranking and persistence (not started)

Enrichment, eligibility filters, deterministic scoring, SQLite state and deduplication, repository
snapshots, and about 100 issues labeled by the user before seeing any scores.
