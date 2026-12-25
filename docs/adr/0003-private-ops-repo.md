# ADR 3: Public code, private operations

**Status:** accepted, to be implemented in Phase 3

**Decision.** This public repository holds code and CI. A private repository will hold the schedule,
user profile, secrets and saved state (a SQLite snapshot on a dedicated branch).

**Why.** Saved and dismissed issues stay private. GitHub disables schedules after 60 days without
activity only in public repositories. There is one writer, so SQLite is enough and a hosted
database would add a credential and a failure mode for no benefit.

**Cost.** Private runs draw on GitHub Free's included $12 of monthly compute. At $0.006 per Linux
minute, two 10-minute runs a day use about $3.60. A $0 budget that stops usage must be set before
the schedule is enabled.

**Rejected.** Actions cache for state, because entries unused for 7 days are evicted.
