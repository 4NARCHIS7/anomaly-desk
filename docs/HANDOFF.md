# Agent Handoff State

- **Stage:** Stage 0 (Bootstrap — in progress)
- **Branch / HEAD:** `main` (updating upon Stage 0 completion)
- **Working Tree:** In progress

## Where We Left Off
- Senior 4-agent 2-round debate completed; stack, RF domain invariants, and VPS 7 GB budget locked in `ADR-0001` and `ADR-0002`.
- Repo constitution (`AGENTS.md`, `CLAUDE.md`), workspace skills (`session-handoff`, `stage-review`), and `.agents/hooks.json` committed.

## Decisions Not To Reopen
- PostgreSQL 16 + Alembic + `FOR UPDATE SKIP LOCKED` + Transactional Outbox (no SQLite, DuckDB, Celery, Redis).
- Additive P&L Waterfall + 3-factor Shapley (no LMDI), `NUMERIC(14,2)` only (no `FLOAT`), no `pandas`/`scipy` in prod.
- No Ollama or `npm build` on VPS; no Google Sheets OAuth; no arbitrary SSRF webhook URLs.
- React + TS + Vite + Tailwind v4 static SPA built in CI → GHCR (0 external CDNs, 3 screens, 360px).

## Immediate Next Step
Finish Stage 0 backend scaffold, PG 16 Compose, and GitHub CI, then update this file with final commit SHA for Stage 1.
