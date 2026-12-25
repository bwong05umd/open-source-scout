# Deployment

Scheduled runs live in a **private** repository, `scout-ops`, which holds the schedule, your
profile, the Discord secret and the saved state. It downloads the code from this public repository.

## Set up once

1. **Set a $0 budget.** In GitHub, open Settings > Billing and licensing > Budgets, and set Actions
   to $0 with usage stopped at the limit. Private runs use the free monthly allowance, and this
   makes them stop rather than bill you if it runs out.
2. **Publish this repository** as `open-source-scout` and check that CI passes.
3. **Create the private repository** `scout-ops` from `deploy/ops-repo/`, and copy
   `config/example.toml` into it as `profile.toml`. Set `report.timezone`.
4. **Create a Discord webhook** (channel settings > Integrations > Webhooks) and store it. The
   command prompts for the value, so it stays out of your shell history:

   ```sh
   gh secret set DISCORD_WEBHOOK_URL --repo <you>/scout-ops
   ```

5. **Test it:** run the Discover workflow with `dry_run`, then without.

No personal access token is needed. The built-in token reads public data, and its write permission
covers only `scout-ops`.

## Everyday use

- **Report:** arrives after the 8:17 run. The 18:43 run refreshes data, and reports only if the
  morning run did not.
- **Dismiss or save an issue:** run the Feedback workflow from the GitHub site or app, or:

  ```sh
  gh workflow run feedback.yml --repo <you>/scout-ops -f issue=owner/repo#123 -f status=dismissed
  ```

- **Change what it looks for:** edit `profile.toml`.

## When something breaks

| Symptom | What to do |
|---|---|
| "Scout run failed" in Discord | Open the linked run. The next run retries by itself |
| "failed its integrity check" | Restore a backup (below) |
| "stale info" while saving state | Another job saved first. Run it again |
| No message at all | Check that the webhook still exists and the workflow is enabled |

To restore a backup from the `state` branch, inside a clone of `scout-ops`:

```sh
<path-to-scout>/scripts/state.sh pull work/state
ls work/state/backups
cp work/state/backups/scout-<date>.db.gz work/state/scout.db.gz
<path-to-scout>/scripts/state.sh push work/state
```
