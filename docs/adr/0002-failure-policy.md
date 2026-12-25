# ADR 2: Failure and rate-limit policy

**Status:** accepted

| Situation | Response |
|---|---|
| Network error or 5xx | Retry with exponential backoff and full jitter |
| `Retry-After` header | Wait that long; pause all requests |
| Primary quota exhausted | Wait for the reset; pause only that resource |
| Secondary limit, no header | Wait 60s, doubling each time; pause all requests |
| 401, 404, 422, ordinary 403 | Fail at once, since retrying cannot help |
| Wait exceeds `max_wait_seconds` | Fail that lookup instead of hanging the run |
| `api_budget` reached | Send nothing more and keep what was found |

A failed lookup is recorded in the result and the run continues. A malformed record is skipped and
counted.

**Why.** Scheduled runs are unattended, so a partial result with visible gaps beats no result.
Jitter stops concurrent tasks from retrying at the same moment.

**Tradeoff.** GraphQL cost is known only after a response, so concurrent queries can overshoot the
budget slightly.
