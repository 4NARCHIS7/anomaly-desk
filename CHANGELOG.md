# Changelog

All notable changes to **AnomalyDesk** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- **Stage 1 — PostgreSQL 16 ledger schema, 90-day RF seed, CSV ingest & CoW sandbox:**
  - Approved specification (`docs/specs/stage-1.md`) and async Alembic setup (`alembic.ini`, `backend/migrations/env.py`, `0001_initial_schema.py`) with 13 PostgreSQL 16 tables (`NUMERIC(14,2)` money, zero `FLOAT` verified via `information_schema.columns`, `UNIQUE NULLS NOT DISTINCT`, canonical HITL statuses `new`/`notified`/`approved`/`dismissed`/`resolved`/`abstained`, optimistic lock `version`, `fact_ledger_json`, `staged_rows`, and cascading `sandbox_id` on `outbox_jobs`/`webhook_deliveries`).
  - Pure Python RF promo calendar (`backend/app/domain/promo_calendar.py`: `11.11`, Black Friday, `23.02`, `08.03`) and idempotent 90-day RF seed generator (`python -m backend.app.seed`, 2,700 `daily_ops`, 390 `weekly_settlement`, 10 `ops_events`, 13 Russian `customer_reviews`, 5 planted anomalies including Koledino phantom re-measurement `2.0л → 8.5л` + 1 honest `Abstention` cohort-lag incident).
  - Idempotent CSV ingest pipeline (`utf-8-sig` BOM / `utf-8` / `cp1251`, `;`/`,` auto-detect, Russian decimals, SHA-256 dedup, 2 MB / 10k row caps) with 2-tier Circuit Breaker (`hard_blocked` vs promo-aware `soft_quarantine` with `staged_rows` cleared to `NULL` on confirm/reject).
  - Copy-on-Write sandbox manager (`token_hash`, salted `client_ip_hash`, 1 active/IP & global quotas), SQLAlchemy Core CoW CTE merger (`daily_ops` + `sandbox_overrides` including `delete` tombstones), cascading TTL GC (`purge_expired_sandboxes`), and live PostgreSQL 16 integration test suite (30 tests total).
- **Stage 0 — Spec-driven foundation & backend scaffold:**
  - Agent constitution (`AGENTS.md`, `CLAUDE.md`), workspace skills (`session-handoff`, `stage-review`), and Antigravity lifecycle hooks (`SessionStart` handoff briefing, `PreToolUse` secrets/safety guard).
  - Architecture Decision Records: `ADR-0001` (stack, `SKIP LOCKED` Outbox, CoW sandbox, 7 GB VPS budget) and `ADR-0002` (0% LLM calculations, Additive Waterfall + Shapley, 6 RF invariants, `FactLedger` + `{{F_id}}` Fail-Closed Verifier).
  - FastAPI backend skeleton (`backend/app/`) with Python 3.12 (`uv`), `SecretStr`-masked `Settings`, async SQLAlchemy 2.0 + `psycopg` 3 pool, `/health` & `/health/ready`, `Makefile`, strict `ruff`/`mypy`/`pytest` gates.
  - Tuned `postgres:16-alpine` `docker-compose.yml` (`256m` RAM cap, `max_wal_size=256MB`, loopback-only bind) and GitHub Actions CI workflow (`.github/workflows/ci.yml`) with live PostgreSQL 16 service container.
  - Governance templates: `docs/PROGRESS.md`, `docs/HANDOFF.md`, `AUDIT.md`.
