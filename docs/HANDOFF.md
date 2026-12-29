# Agent Handoff State

- **Stage:** Stage 4 Complete → Ready for **Stage 5** (Frontend SPA, GHCR CI, VPS Deploy & Final Polish)
- **Branch / HEAD:** `main` (see latest commit via `git log -n 1 --oneline`)
- **Working Tree:** Clean (after final Stage 4 commit)

## Where We Left Off
- Stage 4 delivered in 5 green commits with **0 new third-party dependencies**: approved `docs/specs/stage-4.md`, Alembic `0003_stage4_hitl_integrations` (16 tables, 0 `FLOAT`), ACID HITL state machine with CoW base-incident cloning (`POST /api/v1/anomalies/{id}/actions`), `asyncio` `FOR UPDATE SKIP LOCKED` Outbox worker (`python -m backend.app.worker`) with exponential backoff/lease recovery/DLQ/per-sandbox CB (`webhook_inspector:{sandbox_id}`) & TTL GC + `GET /api/v1/runtime/status`, SSRF-safe HMAC Webhook Inspector (`normal`/`fail_500`/`timeout` + `allowlisted_host` DNS IPv4/IPv6/mapped guard), 2-mode Telegram HITL + single-connection PG `LISTEN/NOTIFY` SSE (`/api/v1/events/stream`), and pure-stdlib UTF-8 BOM CSV / OOXML `.xlsx` / Markdown exports.
- Verified `RUN_LIVE_DB_TESTS=1 make check && make eval` (**154/154** live PG 16 + unit tests passed, `ruff`, `mypy --strict` across 96 files, **34/34** Eval Release Gates PASS at `$0`, `p95=2ms`), `uv run alembic check` (zero drift after `upgrade→downgrade -1→upgrade`), and zero OpenAPI `type: number` float fields across all 26 endpoints.

## Done / Next Stage Scope
- [x] Stage 0: Constitution, ADRs, hooks/skills, FastAPI scaffold, PG 16 Compose, CI.
- [x] Stage 1: 13-table PG 16 schema, 90-day RF seed, CSV ingest + Circuit Breaker, CoW sandbox & GC.
- [x] Stage 2: Deterministic analytics engine (Waterfall, Shapley, MAD/DOW, 6 RF invariants, Audit, `FactLedger`), FastAPI REST API v1 + OpenAPI.
- [x] Stage 3: Alembic `0002`, Grounded AI + 4-gate Fail-Closed Verifier, `/explain`/`/test-verifier`/`/eval/report`, read-only stdio MCP, 34-case Eval.
- [x] Stage 4: Alembic `0003`, ACID HITL + CoW cloning, `SKIP LOCKED` Outbox worker + CB/DLQ/GC + `/runtime/status`, SSRF-safe HMAC Webhook Inspector, 2-mode Telegram + PG `LISTEN/NOTIFY` SSE, stdlib CSV/XLSX/MD export.
- [ ] Stage 5: React + TS + Vite + Tailwind v4 + uPlot + `openapi-typescript` (strictly 3 screens, 360px mobile, self-hosted `.woff2`, 0 external CDNs, `<120 KB` gzip).
- [ ] Stage 5: Multi-stage Docker/GHCR CI (zero Node.js / Ollama on VPS), isolated Caddy/Docker VPS deploy (`217.30.10.236`, scrub `?sandbox_token=` in Caddy logs, never touch Meeting Copilot), final `AUDIT.md` & `README.md`.

## Decisions Not To Reopen
- Zero `FLOAT` in DB (`NUMERIC(14,2)` & `NUMERIC(10,6)`), Python math, and OpenAPI (`Decimal` strings only); zero `pandas`/`scipy`/`celery`/`redis`/`openpyxl`/`python-multipart`.
- Base 6 incidents (`sandbox_id IS NULL`) stay immutable; HITL mutations CoW-clone into caller's sandbox (`X-Sandbox-Token`); inspector CB is isolated per sandbox (`webhook_inspector:{sandbox_id}`) and cascades on TTL GC.
- `GET /api/v1/anomalies/export` stays registered before `GET /api/v1/anomalies/{anomaly_id}`; SSE accepts `X-Sandbox-Token` or `?sandbox_token=` (short-lived anonymous token; scrub query strings in Caddy access logs).
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM (`PG 256m + API 192m + Worker 128m`), 0 CDN URLs, 0 write tokens to WB/Ozon/1C.

## Blockers / Known Gaps
- None. Local `anomalydesk-db` (PostgreSQL 16) is migrated (`0003_stage4_hitl_integrations`), seeded, scanned, and AI-cache pre-warmed.

## Immediate Next Step
1. Start a fresh chat for **Stage 5** (recommended `/teamwork` + `/browser`; verify `SessionStart` hook briefing).
2. Read `AGENTS.md`, `docs/decisions/ADR-0001-architecture-and-vps-budget.md`, `docs/specs/stage-4.md`, and export the live OpenAPI JSON from `backend.app.main:app` for `openapi-typescript`.
3. Write `docs/specs/stage-5.md` covering the 3-screen React/TS SPA (360px, self-hosted fonts, 0 CDN, SSE + In-App Telegram Preview + Webhook Inspector + Test Verifier), multi-stage GHCR Dockerfile/CI, isolated VPS Compose/Caddy config, and final README/AUDIT polish.
