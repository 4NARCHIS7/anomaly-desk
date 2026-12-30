# AnomalyDesk — Project Progress & Roadmap

Tracks stage-by-stage delivery, accepted ADRs, and verification status.

## Accepted Architecture Decisions
- [ADR-0001](decisions/ADR-0001-architecture-and-vps-budget.md) — Core stack (`FastAPI`, `PG 16`, `Alembic`, `SKIP LOCKED` Outbox, CoW sandbox, static React/TS via CI, 7 GB VPS budget).
- [ADR-0002](decisions/ADR-0002-deterministic-math-and-fact-ledger.md) — Deterministic math (Additive Waterfall + Shapley, MAD/DOW floor, 6 RF invariants, 2-tier Circuit Breaker, `FactLedger` + `{{F_id}}` Fail-Closed Verifier, MCP, 2-layer Eval).

## Stages Overview

| Stage | Scope | Mode Recommendation | Status | Key Commits |
|---|---|---|---|---|
| **Stage 0** | Repo structure, `AGENTS.md`/`CLAUDE.md`, `.agents/` skills & hooks, `ADR-0001/0002`, `uv`/FastAPI skeleton, PG 16 Compose, GitHub CI | Focused chat | **Done (2026-12-29)** | `0801160`, `cbfd804`, `46637f9`, `02acbec` |
| **Stage 1** | Alembic migrations (13 tables), 90-day RF seed (`WB` + `Ozon` + `B2B-Опт`, 5 anomalies + 1 Abstention), CSV ingest (`UTF-8`/`BOM`/`cp1251`), 2-tier Circuit Breaker, CoW sandbox + TTL GC | Fresh chat (`/plan`) | **Done (2026-12-29)** | `ff3378b`, `0e0d5ab`, `89b047c`, `fbae051`, `d8f7728` |
| **Stage 2** | Deterministic analytics engine (Waterfall, 3-factor Shapley, MAD/DOW floor + OOS filter, 6 RF invariants, SQL Period Audit, `FactLedger`), FastAPI REST API + OpenAPI | Fresh chat | **Done (2026-12-29)** | `e1d3d2f`, `137ad7e`, `caf0f71`, `01da6d4` |
| **Stage 3** | Grounded AI (`Deterministic-First Routing`, OpenAI-compatible client + fallback + cache/budget), Fail-Closed `{{F_id}}` Verifier, read-only stdio MCP server, 34-case Eval suite | Fresh chat (`/goal` for Eval gates) | **Done (2026-12-29)** | `d5cc5fe`, `60098b8`, `e4b1b4c`, `ec98953` |
| **Stage 4** | `asyncio` `SKIP LOCKED` worker + Transactional Outbox (retries/DLQ/CB), HITL state machine (`version` lock + audit log), Telegram bot (deep-link + SSE), HMAC Webhook Inspector, CSV/XLSX/MD export | Fresh chat (`/plan`) | **Done (2026-12-29)** | `5945a98`, `4ce809c`, `59334c5`, `354131f`, `485a631` |
| **Stage 5 (Part A)** | React 19 + TS + Vite + Tailwind v4 + Inline SVG + `openapi-typescript` (3 screens, Mineral Ledger redesign + authentic Telegram Night Preview, 15 QA bugs fixed, `-92.5 KB` `.woff2` ruble subset, 0 CDN, `1440`/`1024`/`360` verified), Docker/GHCR CI, prod Compose + Caddy kit, Russian `README.md` & GitHub publish (`4NARCHIS7/anomaly-desk`, public GHCR) | Fresh chat + `/browser` | **Done (2026-12-30)** | `064471e`..`0a2cce8`, `a1bd7bb` |
| **PR #1 (E2E Polish)** | Live A-to-Z WB/1C seller E2E test + 6 UX/logic fixes merged via [PR #1](https://github.com/4NARCHIS7/anomaly-desk/pull/1): CoW overview dedup & clone audit inheritance, `GET /sandboxes/batches`, inline RU `413`/header errors, honest `90 дн.` baseline, `3/IP` quota, RU warehouse labels/plurals (`162/162` tests, `109.64 KB` gz) | Fresh chat (PR) | **Done (2026-12-30)** | `490ee6d`, `dd6204d`, `6b5c6db`, `261a6d3` |
| **Stage 5 (Part B)** | Controlled SSH deployment to VPS `217.30.10.236` (`https://anomalydesk.217-30-10-236.sslip.io`, public GHCR pull, `168.4 MiB` RAM, `2.7 GB` free disk, HTTP/2+3 TLS & strict CSP, zero impact on Meeting Copilot), live HTTPS browser QA, worker heartbeat healthcheck & Caddyfile fix, **PR #2**, and **GitHub Release `v1.0.0`** | Controlled + Live QA | **Done (2026-12-30)** | PR #2, `v1.0.0` |
