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
1. The user labels the 89 sampled issues (`scout label`). Seven of the original 96 were removed
   because their scores had appeared in debug output.
2. Run `scout evaluate`, report the baseline whatever it shows, and calibrate the threshold.

**Known gaps**
- Scores are untested against real preferences. Several dimensions sit near their maximum for the
  top issues, so they may separate the best ones poorly.
- The live `rank` output has not been reviewed with the user, to keep labeling blind.

**Skills demonstrated:** ranking design, uncertainty handling, transactional storage and
migrations, caching, crash recovery, offline evaluation with confidence intervals.

## Phase 3: Automation and delivery (built 2026-12-24, deployed 2026-12-25)

**Built:** Markdown and JSON reports, Discord delivery, state snapshots with backups, scheduled and
feedback workflows, failure alerts, run metrics in each job summary, deployment guide.

**Tested:** 133 unit tests on Python 3.12 and 3.13 (94% line coverage), including the state script
against real local git remotes with competing writers. One rehearsal of the whole job used live
GitHub data, a fresh checkout per run and a local stand-in for the private repository:

| Run | Result | Cache hits | API units | Duration |
|---|---|---:|---:|---:|
| 1 | Queued a 5-item report | 0 | 157 | 20s |
| 2, new runner | Restored state, no duplicate report | 235 | 122 | 56s |

Saved state was 880 KB, counting one backup.

**Deployed:** CI passes on Python 3.12 and 3.13. Two manually started runs on GitHub Actions
succeeded with the built-in token:

| Run | Issues | Enriched | Result |
|---|---:|---:|---|
| Dry run | 2,455 | 200 | 157 API units, no failures, 24s; nothing saved or sent, as intended |
| First real run | 2,455 | 200 | State saved, report accepted by Discord |

**Not verified**
- No run started by the schedule has been observed yet.
- The feedback workflow has not run on GitHub.
- The MVP criterion of seven days of scheduled runs has only just started.

**Known gaps**
- The suggested approach, difficulty, resume bullet and interview questions are templates or rough
  guesses, and the report says so.
- The threshold is still a guess until the labels exist.

**Skills demonstrated:** idempotent job design, at-least-once delivery, optimistic concurrency
control, backup and recovery, CI/CD workflow security, untrusted-input handling.

## Scoring change: approachable, AI-friendly work (built 2026-12-25)

**Why:** 4 of the 5 issues in the first report were rated hard. The user wants work they can build
with AI help and understand.

**Built:** an approachability dimension, new weights, a filter for projects that refuse AI-written
code, a search for projects with open beginner issues, a separate beginner-label search, and wider
detection of comments that claim an issue, put it on hold or doubt that it is still a bug.

**Measured** (local runs, live data, empty cache):

| | Before | After |
|---|---:|---:|
| Repositories | 40 | 60 |
| Issues | 2,456 | 4,572 |
| Issues with a beginner label | 5 | 76 |
| Of those, passing every filter | 4 | 4 |
| API units | 156 | 293 |
| Duration | 21s | 34-41s |

**Tested:** 202 unit tests on Python 3.12 and 3.13, one live test, Ruff, and mypy in strict mode.

**Known gaps**
- Beginner issues were scarce in these projects. The next section changes where Scout looks. The
  "before" count of 4 used weaker claim checks, so the two counts are not directly comparable.
- Skipping every issue that an open pull request mentions removed 35 otherwise eligible issues. Some
  of those mentions are probably harmless.
- Claims and doubts are found by wording, so some will be missed or misread.
- AI rules are found by pattern matching. An early version misread one project's ban as permission.
- A maintainer's beginner label is trusted, although some labeled issues look hard.
- Whether the new ranking fits the user better is unmeasured until labels exist.

## Project mix change: mid-sized projects (built 2026-12-25)

**Why:** a manual read of one report's five picks found one worth considering. The others were
already fixed, probably fixed, patched by the reporter, or needed a different design. All came from
very large or complex systems.

**Built:** no fixed watchlist, a 20,000-star limit, beginner searches for every topic, a minimum
number of outside contributors, an approachability minimum, at most three picks, and more wording
for bugs that are already fixed.

**Evidence:** a sample of 196 mid-sized Python, Java and TypeScript projects, of which 170 were
checked, had 94 with open, unassigned beginner issues, 364 issues in total.

**Measured** (one local run, live data, empty cache): 3,483 issues in 60
projects, 268 API units and no failures in 30s. Of 39 issues with a beginner label, 7 passed every
filter. The last wording and scoring adjustments came after this run.

**Known gaps**
- Beginner projects are picked by recent activity, so results vary between runs.
- Smaller projects are less well known, which may matter less to recruiters. That is a deliberate
  trade for a better chance of a merged change.
- A maintainer preferring another solution, or a private plan for the work, is still not detected.
