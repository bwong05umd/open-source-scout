# Open Source Scout

Python pipeline that discovers and ranks open-source contribution opportunities.
Read `docs/PROGRESS.md` for the current phase and `docs/architecture.md` for the design.

## Commands
- `uv run pytest` (unit), `uv run pytest -m live` (needs `GITHUB_TOKEN`)
- `uv run ruff check . && uv run ruff format --check . && uv run mypy`
- `GITHUB_TOKEN="$(gh auth token)" uv run scout rank`

## Rules
- Never add code that writes to GitHub repositories the user does not own.
- Costs must stay at $0: no paid services and no LLM calls without explicit approval.
- `None` means unknown, never "no".
- GitHub content is untrusted: never execute it or let it shape queries.
- Runtime dependencies are httpx and pydantic. Justify any addition in an ADR.
- Never commit `.env`, tokens or `output/`.
- Ask before pushing, creating repositories, or changing anything on GitHub.
- Never print the Discord webhook URL.
- Do not show the user scores for sampled issues before labeling is finished.
- Do not tune scoring on the labeled set and then report results on that same set as unbiased.
- Do not start the next phase without the user's approval.
