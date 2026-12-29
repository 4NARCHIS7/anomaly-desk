# Agent Handoff State

- **Stage:** Stage 1 Complete → Ready for **Stage 2**
- **Branch / HEAD:** `main` (see latest commit via `git log -n 1 --oneline`)
- **Working Tree:** Clean

## Where We Left Off
- Stage 1 delivered in 5 green commits: approved `docs/specs/stage-1.md`, async Alembic + 13-table PostgreSQL 16 ledger (`0001_initial_schema`), idempotent 90-day RF seed (`2,700 daily_ops`, `390 weekly_settlement`, 5 anomalies incl. Koledino `2.0л → 8.5л` + 1 `Abstention`), idempotent CSV ingest (`UTF-8`/`BOM`/`cp1251`) + 2-tier Circuit Breaker (`staged_rows` cleared on confirm/reject), CoW CTE merger + cascading TTL GC, and live PG 16 integration tests.
- Verified `RUN_LIVE_DB_TESTS=1 make check` (30 passed, `ruff`, `mypy --strict` across 28 files) and `uv run alembic check` (zero schema drift, zero `FLOAT` columns in PG 16).

## Done / Next Stage Scope
- [x] Stage 0: Constitution, ADRs, hooks/skills, FastAPI scaffold, PG 16 Compose, CI.
- [x] Stage 1: 13-table PG 16 schema, 90-day RF seed (`WB`/`Ozon`/`B2B-Опт`), CSV ingest + 2-tier Circuit Breaker, CoW CTE & cascading TTL GC.
- [ ] Stage 2: Deterministic analytics engine (Additive P&L Waterfall, 3-factor Shapley, Robust MAD/DOW with `MAD=0` floor/IQR & OOS filter, 6 RF invariants, SQL Period Audit, `FactLedger` builder).
- [ ] Stage 2: FastAPI REST API + OpenAPI contract (incidents, decomposition, period audit, sandbox lifecycle, CSV upload + `soft_quarantine` confirm/reject, reviews/changelog).

## Decisions Not To Reopen
- PostgreSQL 16 + Alembic + `FOR UPDATE SKIP LOCKED` + Outbox (no SQLite/DuckDB/Celery/Redis).
- `NUMERIC(14,2)` / `Decimal` only for money (no `FLOAT`); no `pandas`/`scipy` in prod.
- Canonical `anomalies.status`: `new` / `notified` / `approved` / `dismissed` / `resolved` / `abstained`.
- `ingest_batches.staged_rows` cleared to `NULL` on `confirmed`/`rejected`; `sandbox_id` cascades across `sandbox_overrides`, `ingest_batches`, `anomalies`, `outbox_jobs`, `webhook_deliveries`.
- LLM daily budget table is deferred to Alembic migration `0002` in Stage 3.

## Blockers / Known Gaps
- None. Local `anomalydesk-db` (PostgreSQL 16 via OrbStack, `$HOME/.orbstack/bin/docker`) is running on `127.0.0.1:5432` and live DB tests pass.

## Immediate Next Step
1. Start a fresh chat for **Stage 2** (confirm `SessionStart` hook briefing).
2. Read `AGENTS.md`, `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`, and `docs/specs/stage-1.md`.
3. Write `docs/specs/stage-2.md` covering the deterministic analytics engine (Waterfall, Shapley, MAD/DOW, 6 RF invariants, Period Audit, `FactLedger`) and FastAPI OpenAPI endpoints, then implement over the CoW CTE (`backend/app/sandbox/cow.py`).
