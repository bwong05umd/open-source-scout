# ADR 1: GraphQL for issues, REST for repositories

**Status:** accepted

**Decision.** Search repositories with REST and issues with GraphQL.

**Why.** GraphQL returns an issue with exactly the fields needed, and Phase 2 can fetch a
repository's pull requests and issues in one call. REST repository search and `GET /repos/{name}`
return the same shape, so one parser serves both.

**Tradeoffs.** GraphQL requests cannot use ETags, so unchanged data still costs points. REST search
allows only 30 requests a minute. GraphQL can report errors with HTTP 200, which the client must
check for.

**Rejected.** GraphQL for everything (little gain for repositories) and PyGithub (synchronous,
and it hides the rate-limit behavior this project needs to control).
