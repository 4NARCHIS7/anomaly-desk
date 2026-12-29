# Agent Handoff State

- **Stage:** Stage 3 Complete → Ready for **Stage 4**
- **Branch / HEAD:** `main` (see latest commit via `git log -n 1 --oneline`)
- **Working Tree:** Clean (after final Stage 3 commit)

## Where We Left Off
- Stage 3 delivered in 5 green commits with **0 new third-party dependencies**: approved `docs/specs/stage-3.md`, Alembic `0002_llm_usage_daily` (`NUMERIC(10,6)`, 0 `FLOAT`), Grounded AI engine (`Deterministic-First Routing`, zero-tool `httpx` OpenAI-compatible client for DeepSeek V3/OpenRouter + dev-only Ollama vetoed in prod, atomic `$0.50` daily cap, per-IP `5/hour` limiter, production base-cache lock, pre-warm CLI `python -m backend.app.ai`, 4-gate Fail-Closed Verifier with random-nonce tags), REST API v1 AI/Eval endpoints, pure-stdlib read-only stdio JSON-RPC 2.0 MCP server (`SET TRANSACTION READ ONLY`), and 34-case CI Eval harness (`make eval`, wired into `.github/workflows/ci.yml`).
- Verified `RUN_LIVE_DB_TESTS=1 make check && make eval` (**100/100** live PG 16 + unit tests passed, `ruff`, `mypy --strict` across 75 files, **34/34** Eval Release Gates PASS at `$0`, `p95=2ms`), `uv run alembic check` (zero drift after `upgrade→downgrade -1→upgrade`), zero OpenAPI float fields, and base AI cache pre-warmed across all 6 incidents.

## Done / Next Stage Scope
- [x] Stage 0: Constitution, ADRs, hooks/skills, FastAPI scaffold, PG 16 Compose, CI.
- [x] Stage 1: 13-table PG 16 schema, 90-day RF seed, CSV ingest + Circuit Breaker, CoW CTE & GC.
- [x] Stage 2: Deterministic analytics engine (Waterfall, Shapley, MAD/DOW, 6 RF invariants, Audit, `FactLedger`), FastAPI REST API v1 + OpenAPI contract.
- [x] Stage 3: Alembic `0002_llm_usage_daily`, Grounded AI + 4-gate Fail-Closed Verifier + cache pre-warm, `/explain` + live `$0` `/test-verifier` + `/eval/report`, read-only stdio MCP server (5 tools), 34-case CI Eval benchmark (`eval/latest_report.json`).
- [ ] Stage 4: `asyncio` `FOR UPDATE SKIP LOCKED` worker + Transactional Outbox (retries/backoff/DLQ/circuit breaker + sandbox TTL GC tick).
- [ ] Stage 4: HITL state machine (`version` optimistic lock + `anomaly_audit_log`), Telegram bot (deep-link + SSE preview/live, bounded actions only), SSRF-safe HMAC Webhook Inspector (`allowlisted_host` private-IP DNS guard), and CSV/XLSX/MD incident export.

## Decisions Not To Reopen
- Zero `FLOAT` in DB (`NUMERIC(14,2)` & `NUMERIC(10,6)`), Python math, and OpenAPI (`Decimal` strings only); zero `pandas`/`scipy`/`celery`/`redis`/`python-multipart`.
- `anomalies.ai_cache_payload` caches verified `(evidence_hash, prompt_version="stage3-v1")` payloads; in `app_env="production"`, `force_refresh=true` cannot bypass valid base caches (`sandbox_id IS NULL`).
- MCP executes exclusively inside `SET TRANSACTION READ ONLY` and defaults `explain_incident` to `use_llm=false` (never bypasses `llm_usage_daily`).
- Eval artifact `eval/latest_report.json` stays committed with strictly relative paths and zero secrets; CI fails on any Release Gate regression.

## Blockers / Known Gaps
- None. Local `anomalydesk-db` (PostgreSQL 16) is migrated (`0002_llm_usage_daily`), seeded, scanned, and AI-cache pre-warmed (6/6 base incidents verified).

## Immediate Next Step
1. Start a fresh chat for **Stage 4** (recommended `/plan` mode; verify `SessionStart` hook briefing).
2. Read `AGENTS.md`, `docs/decisions/ADR-0001-architecture-and-vps-budget.md`, `docs/specs/stage-3.md`, `backend/app/models.py` (`OutboxJob`, `WebhookDelivery`, `Anomaly`, `AnomalyAuditLog`), and `backend/app/domain/enums.py`.
3. Write `docs/specs/stage-4.md` covering `SKIP LOCKED` Outbox worker + TTL GC, HITL `version`-locked state machine, Telegram bot + SSE, SSRF-safe HMAC Webhook Inspector, and CSV/XLSX/MD export.
