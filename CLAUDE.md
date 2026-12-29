# CLAUDE.md

Single Source of Truth: read and strictly follow [`AGENTS.md`](./AGENTS.md).

## Session Checklist
1. Read `AGENTS.md`, `docs/HANDOFF.md`, and `docs/PROGRESS.md`.
2. Verify `git status -sb` and `git log -n 5 --oneline`.
3. Run `make check` (`uv run ruff check . && uv run ruff format --check . && uv run mypy backend && uv run pytest -q`) before every commit.
4. Update `docs/HANDOFF.md` before ending a session or switching context.
