# Changelog

All notable changes to **AnomalyDesk** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- **Stage 0 — Spec-driven foundation & backend scaffold:**
  - Agent constitution (`AGENTS.md`, `CLAUDE.md`), workspace skills (`session-handoff`, `stage-review`), and Antigravity lifecycle hooks (`SessionStart` handoff briefing, `PreToolUse` secrets/safety guard).
  - Architecture Decision Records: `ADR-0001` (stack, `SKIP LOCKED` Outbox, CoW sandbox, 7 GB VPS budget) and `ADR-0002` (0% LLM calculations, Additive Waterfall + Shapley, 6 RF invariants, `FactLedger` + `{{F_id}}` Fail-Closed Verifier).
  - FastAPI backend skeleton (`backend/app/`) with Python 3.12 (`uv`), `SecretStr`-masked `Settings`, async SQLAlchemy 2.0 + `psycopg` 3 pool, `/health` & `/health/ready`, `Makefile`, strict `ruff`/`mypy`/`pytest` gates.
  - Tuned `postgres:16-alpine` `docker-compose.yml` (`256m` RAM cap, `max_wal_size=256MB`, loopback-only bind) and GitHub Actions CI workflow (`.github/workflows/ci.yml`) with live PostgreSQL 16 service container.
  - Governance templates: `docs/PROGRESS.md`, `docs/HANDOFF.md`, `AUDIT.md`.
