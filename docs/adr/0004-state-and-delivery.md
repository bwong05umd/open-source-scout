# ADR 4: Saving state and delivering reports

**Status:** accepted

## State

GitHub runners are erased after each run, so the SQLite database is compressed and stored as the
only commit on a `state` branch of the private repository.

- **Single commit:** each save replaces the last, so the repository does not grow by a copy per
  run. Seven dated backups sit next to the current snapshot.
- **Compare and swap:** `--force-with-lease` names the commit the run started from. If another job
  saved in between, the push fails instead of erasing its work. The workflows also share a queue.
- **Outage is not emptiness:** if GitHub cannot be reached, the restore fails. Treating that as
  "no state yet" would lose history.

## Delivery

1. Queue the report and mark its issues as recommended, in one transaction.
2. Save state.
3. Send to Discord and wait for confirmation.
4. Mark it sent and save state again.

A crash between steps 3 and 4 sends the report twice. The alternative order could lose it, and
Discord offers no way to make a webhook exactly-once. A duplicate is the cheaper mistake.

Only one report can be unsent at a time. If the webhook breaks for a week, one report waits instead
of seven arriving together, and issues are not used up by reports nobody saw.

The report is one Discord message with the full Markdown attached, because several messages could
arrive partially.
