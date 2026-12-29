# Agent Handoff State

- **Stage:** Stage 0 Complete → Ready for **Stage 1**
- **Branch / HEAD:** `main` (see latest commit via `git log -n 1 --oneline`)
- **Working Tree:** Clean

## Where We Left Off
- Stage 0 completed with 4 green commits: repo guardrails & `.agents/` hooks, `ADR-0001/0002`, FastAPI + `uv` backend skeleton (`/health`, `/health/ready`), tuned PG 16 `docker-compose.yml`, and GitHub Actions CI.
- Verified `make check`: `ruff check`, `ruff format --check`, `mypy backend` (strict), and `pytest` (12 passed, 1 skipped live PG test).

## Done / Next Stage Scope
- [x] Stage 0: Constitution, ADRs, hooks/skills, FastAPI scaffold, PG 16 Compose, CI.
- [ ] Stage 1: Alembic init + ~12 tables (`Channel-Agnostic Ledger`: `WB`, `Ozon`, `B2B-Опт`, two-contour `daily_ops` + `weekly_settlement`, `ops_events`, CoW `sandboxes`/`sandbox_overrides`, `ingest_batches`, `anomalies`, `anomaly_audit_log`, `outbox_jobs`, `webhook_deliveries`).
- [ ] Stage 1: Idempotent 90-day RF seed generator (5 anomalies + 1 Abstention + reviews/changelog).
- [ ] Stage 1: Idempotent CSV ingest (`UTF-8`/`cp1251`/BOM) + 2-tier Circuit Breaker (`hard_blocked` vs `soft_quarantine` with RF promo calendar) + CoW sandbox TTL GC.

## Decisions Not To Reopen
- PostgreSQL 16 + Alembic + `FOR UPDATE SKIP LOCKED` + Outbox (no SQLite, DuckDB, Celery, Redis).
- `NUMERIC(14,2)` / `Decimal` only for money (no `FLOAT`); no `pandas`/`scipy` in prod.
- Additive P&L Waterfall + 3-factor Shapley (no LMDI); 0% LLM on numbers.
- No Ollama or `npm build` on VPS; no Google Sheets OAuth; no arbitrary SSRF webhooks.

## Blockers / Prerequisites
- Local macOS host had no `docker` binary in `PATH` during Stage 0. Before running live PostgreSQL integration tests in Stage 1, confirm `docker` (e.g. OrbStack) is running and run `docker compose up -d db`.

## Immediate Next Step
1. Start a fresh chat (prefer `/plan` for Stage 1 schema).
2. Read `AGENTS.md`, `docs/decisions/ADR-0001-architecture-and-vps-budget.md`, and `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`.
3. Verify `docker compose up -d db && RUN_LIVE_DB_TESTS=1 uv run pytest -v`, then write `docs/specs/stage-1.md` and initialize Alembic.
