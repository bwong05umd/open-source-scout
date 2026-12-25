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

## Phase 2: Ranking and persistence (code built 2026-12-24, calibration pending)

**Built:** enrichment, eligibility filters, explainable scoring with confidence, SQLite state and
migrations, repeat prevention, issue statuses, star snapshots, blind labeling, evaluation metrics.

**Tested:** 103 unit tests on Python 3.12 and 3.13 (93% line coverage), one live test, Ruff, and
mypy in strict mode. Covers interrupted runs, partial batches, cache expiry and input order.

**Measured** (local runs of `config/example.toml`, now 150 issues per repository):

| Run | Issues | Enriched | Rejected | API units | Duration |
|---|---:|---:|---:|---:|---:|
| Empty cache | 2,456 | 200 | 907 | 158 | 20-42s |
| Warm cache | 2,456 | 200 | 889 | 99 | 16s |

The warm run predates a GPU filter fix, which is why its rejected count differs.

**Changed from the plan**
- No per-repository "last seen" marker. Rescanning costs about 100 units, so a higher issue cap
  was simpler and also catches older issues.
- First-time contributors are not counted. GitHub's label changes once a pull request is merged.

**Remaining before Phase 2 is done**
1. The user labels the 96 sampled issues (`scout label`).
2. Run `scout evaluate`, report the baseline whatever it shows, and calibrate the threshold.

**Known gaps**
- Scores are untested against real preferences. Several dimensions sit near their maximum for the
  top issues, so they may separate the best ones poorly.
- The live `rank` output has not been reviewed with the user, to keep labeling blind.

**Skills demonstrated:** ranking design, uncertainty handling, transactional storage and
migrations, caching, crash recovery, offline evaluation with confidence intervals.
