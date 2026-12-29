# ADR-0001: Core Architecture, Stack Choices, and 7 GB VPS Resource Budget

- **Status:** Accepted
- **Date:** 2026-12-29
- **Deciders:** Principal Backend & Data Architect, Senior RF E-commerce Lead, Staff AI Engineer, Staff Product & Frontend Reviewer

## Context

AnomalyDesk (`anomaly-desk`) is a full-stack business metrics control center, anomaly investigation engine, and Human-in-the-Loop (HITL) approval plane built from scratch for Russian e-commerce (`WB`, `Ozon`) and `B2B-Опт (1С)`.

Hard constraints:
1. Must complement the author's first flagship project (Meeting Copilot, which uses SQLite) by demonstrating server-grade **PostgreSQL 16 + Alembic + ACID transactions + reliable background workers**.
2. Production demo deploys to a shared Linux VPS (`217.30.10.236`, Docker + Caddy) with **~7 GB free disk**, CPU-only, alongside a live Meeting Copilot deployment that **must never be disturbed or OOM-killed**.
3. Must open in Russia **without VPN** (zero external CDNs for fonts/JS/CSS), read clearly within **30 seconds** on desktop and **360px** mobile, and withstand public no-login traffic safely.

## Decisions

### 1. Backend & Persistence
- **FastAPI + Pydantic v2 + Uvicorn (1–2 workers)** on **Python 3.12** managed via **`uv`**.
- **PostgreSQL 16 (`postgres:16-alpine`) + Alembic + SQLAlchemy 2.0 async (`psycopg` 3)**.
  - ORM is scoped to OLTP entities (incidents, HITL state machine with optimistic locking `version`, audit log, outbox, sandboxes).
  - Analytics and window queries use **pure SQL / SQLAlchemy Core**.
  - All monetary amounts use **`NUMERIC(14,2)`** (Python `Decimal`); `FLOAT` is strictly banned for currency.
- **No `pandas` or `scipy` in production runtime:** 90 days × dozens of SKUs compute in milliseconds in SQL + Python stdlib, keeping the slim backend image ~180 MB instead of ~800 MB.

### 2. Background Worker & Reliability
- **PostgreSQL `FOR UPDATE SKIP LOCKED` + Transactional Outbox** driven by a lightweight **`asyncio` worker** with `idempotency_key`, exponential backoff, Dead-Letter Queue (DLQ), and Circuit Breaker.
- **VETO on Celery + Redis/RabbitMQ:** eliminates ~300 MB RAM overhead, an extra service, and dual-write consistency bugs between PG and a broker.

### 3. Multi-Channel Data Model & Copy-on-Write Sandbox (~12 Tables)
- **Channel-Agnostic Ledger** covering `WB`, `Ozon`, and `B2B-Опт (1С)` in a single brand without UI bloat.
- **Two-contour accounting:** `daily_ops` (estimated daily operational metrics, stock by `sku × size × warehouse`, localization index, DRR) + `weekly_settlement` (settled marketplace financial statements accounting for 14–21 day order-to-buyout lag) + `ops_events` (append-only operational changelog for price/SPP/promo/dimension/tariff changes).
- **Copy-on-Write (CoW) visitor sandbox:** the 90-day base dataset is read-only. Visitor CSV uploads and anomaly simulations write only deltas into `sandbox_overrides` (with TTL 30–120 min, max 25 active sandboxes, CSV ≤ 2 MB / 10k rows, 1 active session/IP, background GC) merged at query time via SQL CTE.

### 4. Frontend & Deployment Boundary
- **React + TypeScript + Vite + Tailwind v4 + uPlot/SVG + `openapi-typescript`**, bundled to static assets (<120 KB gzip, self-hosted `.woff2`, **0 external CDNs**), strictly 3 screens + 360px mobile card/bottom-sheet layout.
- **Zero Node.js on VPS:** frontend and multi-stage Docker images build exclusively in **GitHub Actions → GHCR**; the VPS only pulls pre-built images and serves static files via Caddy.

### 5. Integrations, Security & Scope Cuts
- **Cut Google Sheets OAuth from MVP:** unstable in RF, OAuth verification friction, weak hiring signal. Replaced with **CSV/XLSX + Markdown export** and an **HMAC-SHA256 Webhook Inspector** (local sink with 500/timeout failure toggle in public demo to eliminate SSRF; self-hosted mode supports explicit `WEBHOOK_ALLOWED_HOSTS` + private/loopback IP blocking after DNS resolution).
- **Two-mode Telegram HITL:** interactive **In-App Telegram Preview** wired to the real PG state machine by default (zero drop-off for recruiters) + optional personal deep-link `t.me/<bot>?start=sbx_<token>` syncing back to browser via SSE.
- **Bounded blast-radius HITL actions only:** no direct write tokens to WB/Ozon/1C pricing.

### 6. VPS Resource Budget (Target ≤ 0.8 GB disk / ≤ 576 MB peak RAM)
- **Disk:** `postgres:16-alpine` (~240 MB) + backend/worker slim image (~180 MB) + static assets (<5 MB) + WAL/sandboxes (`max_wal_size=256MB`, capped overrides <150 MB) + Docker log rotation (`10m × 3`, 30 MB) ≈ **~0.8 GB of 7 GB**.
- **RAM (`mem_limit`):** PG `256m` (`shared_buffers=96MB`) + FastAPI `192m` + Worker `128m` = **≤ 576 MB peak** (~200 MB idle).

## Consequences

- **Positive:** High senior engineering signal (ACID, Alembic, `SKIP LOCKED`, Outbox, CoW CTEs, OpenAPI→TS, zero-SSRF webhook delivery), safe coexistence with Meeting Copilot, instant RF load times.
- **Trade-offs:** No local GPU/Ollama on VPS (covered by API + deterministic fallback per ADR-0002); frontend builds require CI/Node locally rather than editing raw HTML on the server.
