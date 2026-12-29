# Agent Handoff State

- **Stage:** Stage 2 Complete → Ready for **Stage 3**
- **Branch / HEAD:** `main` (see latest commit via `git log -n 1 --oneline`)
- **Working Tree:** Clean (after final Stage 2 commit)

## Where We Left Off
- Stage 2 delivered in 5 green commits: approved `docs/specs/stage-2.md`, pure `Decimal` Additive P&L Waterfall + 3-factor Shapley + Robust MAD/DOW (with `MAD=0` IQR/floor, OOS filter, 0 FP on weekends/`11.11`/Black Friday), 6 RF invariants (`INV-1`..`INV-6`) + honest `Abstention`, SQL Period Audit, deterministic `FactLedger` (`F1..Fn`, `Q1..Qm`, `E1..Ek`, SHA-256 `evidence_hash`), CoW scanner (`python -m backend.app.analytics`), and FastAPI REST API v1 (`overview`, `anomalies`, `analytics`, `sandboxes`).
- Verified `RUN_LIVE_DB_TESTS=1 make check` (54 passed, 0 warnings, `ruff`, `mypy --strict` across 53 files), `uv run alembic check` (zero schema drift, zero new migrations), zero `type: number` float fields in OpenAPI, and zero new third-party dependencies.

## Done / Next Stage Scope
- [x] Stage 0: Constitution, ADRs, hooks/skills, FastAPI scaffold, PG 16 Compose, CI.
- [x] Stage 1: 13-table PG 16 schema, 90-day RF seed, CSV ingest + Circuit Breaker, CoW CTE & GC.
- [x] Stage 2: Deterministic analytics engine (Waterfall, Shapley, MAD/DOW, 6 RF invariants, Audit, `FactLedger`), FastAPI REST API v1 + OpenAPI contract, live PG 16 suite.
- [ ] Stage 3: Grounded AI (`Deterministic-First Routing`, OpenAI-compatible client for DeepSeek V3/OpenRouter + Ollama dev-only, DB cache by `(evidence_hash, prompt_version)` + Alembic `0002` LLM daily budget cap `$0.50`).
- [ ] Stage 3: Fail-Closed `{{F_id}}` + `Q_id` Exact-Substring Verifier + random-nonce delimiters + deterministic template fallback (`ai_degraded: true`), read-only stdio MCP server, 30–35 case CI Eval harness & `/api/v1/anomalies/{id}/explain` + live `$0` Test Verifier endpoint.

## Decisions Not To Reopen
- Zero `FLOAT` in DB, Python math, and OpenAPI (`Decimal` strings only); zero `pandas`/`scipy`/`celery`/`redis`/`python-multipart`.
- Raw streaming CSV upload on `POST /api/v1/sandboxes/csv` with `request.stream()` hard cutoff at `SANDBOX_MAX_CSV_BYTES + 1` → `413`.
- Overview P&L strictly separates 4 classic rows: `net_sales_rub`, `cogs_rub`, `channel_and_tax_costs_rub` (with 6-item breakdown), `net_profit_rub` (+ `net_margin_pct`).
- All 6 base incidents have persisted `fact_ledger_json` + SHA-256 `evidence_hash`; GET endpoints never mutate DB state; anti-IDOR enforced on sandbox anomalies/batches.

## Blockers / Known Gaps
- None. Local `anomalydesk-db` (PostgreSQL 16 via OrbStack) is running on `127.0.0.1:5432`, seeded, and enriched via `python -m backend.app.analytics`.

## Immediate Next Step
1. Start a fresh chat for **Stage 3** (confirm `SessionStart` hook briefing; `/goal` recommended for Eval gates).
2. Read `AGENTS.md`, `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`, `docs/specs/stage-2.md`, and `backend/app/analytics/fact_ledger.py`.
3. Write `docs/specs/stage-3.md` covering `Deterministic-First Routing`, Alembic `0002` LLM budget table, `{{F_id}}`/`Q_id` Fail-Closed Verifier, read-only stdio MCP server, and the 30–35 case Eval benchmark.
