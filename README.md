# AnomalyDesk — FinOps & HITL Control Center for RF E-commerce & B2B

**AnomalyDesk** (`anomaly-desk`) is a full-stack business metrics control center, deterministic anomaly investigation engine, and safe Human-in-the-Loop (HITL) approval plane built for Russian marketplaces (**Wildberries**, **Ozon**) and **B2B-Опт (1С)**.

> **Core Engineering Principle — 0% LLM on Numbers:**
> Every ₽ total, margin, P&L Waterfall, 3-factor Shapley attribution, MAD/DOW anomaly score, and 6 RF business invariants run **100% deterministically in PostgreSQL 16 (`NUMERIC(14,2)`) + Python (`Decimal`)**. The LLM never computes numbers, never receives write/SQL tools, and passes a **4-gate Fail-Closed `{{F_id}}` / `{{Q_id}}` Verifier** with honest **`Abstention`** (*«Причина не подтверждена данными»*).

---

## 30-Second Visual Tour

### 1. Mineral Ledger P&L Control Center & Swimlane Anomaly Timeline (1440px)
Swiss-ledger flat design (`#F4F3EF` mineral paper, 0 shadows, petrol `#0D4F55` accent, `Inter tabular-nums` for `₽`): unified 4-cell P&L equation strip (`Выручка − COGS − Расходы = Чистая прибыль`) + `BigInt` **«Под риском сейчас»** anchor, accounting contour badge (`daily_ops` vs `weekly_settlement`), `ResizeObserver` 1:1 CSS-px chart with separate clickable swimlanes for all 6 incidents, and all 6 incident rows visible above the `1440×900` fold (`j`/`k`/`Enter`/`1`/`2`/`3` keyboard navigation).

![AnomalyDesk Mineral Ledger Incidents & P&L Overview](docs/screenshots/01_incidents_desktop.png)

### 2. Investigation Drawer: Stepped SVG Waterfall, `{{F_id}}` SQL Lineage & Authentic Telegram Night HITL
Clicking any underlined `{{F_id}}` chip opens its exact `Decimal` value, formula, horizontally scrollable SQL filter, and `row_count`. Includes a true stepped cumulative SVG **Waterfall** with dashed vertical connectors and hatched `< 0` territory, bilateral **3-factor Shapley**, untruncated `{{Q_id}}` review quotes, `E_id` `ops_events`, 4-step Audit Trail, CSV/XLSX/MD export, and an **authentic Telegram Night** HITL Preview wired directly to PostgreSQL ACID state transitions.

![Investigation Drawer with FactLedger Lineage Popover](docs/screenshots/02_drawer_fact_chip_desktop.png)
![Stepped SVG Waterfall and 3-Factor Shapley](docs/screenshots/06_drawer_waterfall_shapley.png)
![Authentic Telegram Night HITL Preview and 4-Step Audit Trail](docs/screenshots/07_drawer_telegram_night.png)

### 3. Copy-on-Write Sandbox Diff & 2-Tier CSV Circuit Breaker
2-column `5/7` layout with compact 1-click RF anomaly scenarios, lazy visitor sandbox (0 DB writes on browse), visual **CoW Diff («База 90 дн. ↔ Дельта песочницы»)**, raw-byte CSV streaming (`UTF-8` / `UTF-8 BOM` / `Windows-1251`), localized Russian `hard_blocked` (`PRICE_BELOW_COGS`) and promo-aware `soft_quarantine` (`11.11`) with Confirm/Reject.

![Copy-on-Write Sandbox and 2-Tier CSV Circuit Breaker](docs/screenshots/03_sandbox_csv_desktop.png)

### 4. CI Eval Matrix (34/34), Preloaded `$0` 4-Gate Verifier & Terminal HMAC Inspector
Compact `34/34 PASS` release-gate matrix with full untruncated `INJ-01..08` refusal traces, **preloaded `$0` Test Verifier** with 4-gate funnel, Alembic/Worker runtime status, and dark terminal **HMAC-SHA256 Webhook Inspector** (`normal` / `fail_500` / `timeout`, Circuit Breaker `OPEN`/`CLOSED`, and DLQ Replay).

![Eval Matrix and Preloaded $0 Test Verifier](docs/screenshots/04_eval_runtime_desktop.png)

### 5. Laptop `1024px` & True `360px` Mobile Experience (Zero Horizontal Overflow, Zero External CDNs)
Single-row non-overflowing `min-h-12` header at `1024px`, 1:1 CSS-px SVG chart axes (`10px`) and 100%-width stacked Waterfall rails at `360px`, `≥ 44×44px` touch targets, self-hosted `.woff2` fonts with micro `₽` subset (**117.5 KB** total, `-92.5 KB`), and **108.63 KB gzip** total JS+CSS bundle (≤ 120 KB CI gate).

<img src="docs/screenshots/05_mobile_360.png" alt="AnomalyDesk Mobile 360px Layout" width="320" />

---

## Architecture

```mermaid
flowchart LR
    UI["React 19 + TS SPA (108.63 KB gzip, 0 CDN, Inline SVG)"] -->|"REST + SSE (/api/v1/*)"| API["FastAPI + Uvicorn (192m RAM, OpenAPI -> TS)"]
    API -->|"CoW CTE + NUMERIC(14,2) + ACID HITL"| PG["PostgreSQL 16 (256m RAM, 16 tables, Alembic 0003)"]
    API -->|"1 shared LISTEN conn"| PG
    PG -->|"FOR UPDATE SKIP LOCKED"| WORKER["asyncio OutboxWorker (128m RAM, zero Redis/Celery)"]
    WORKER -->|"HMAC-SHA256 + CB + DLQ"| HOOK["Webhook Inspector (0 SSRF) / Allowlisted HTTPS"]
    WORKER -->|"Bounded Enum Cards"| TG["Two-Mode Telegram HITL (In-App Preview / Private Bot)"]
    API -->|"Deterministic-First + 4-Gate Verifier"| AI["OpenAI-Compatible LLM ($0.50/day cap) + PG Cache"]
    MCP["Read-Only stdio MCP (SET TRANSACTION READ ONLY)"] --> PG
```

### Key Engineering Decisions
- **Persistence & Reliability ([ADR-0001](docs/decisions/ADR-0001-architecture-and-vps-budget.md)):** PostgreSQL 16 (`NUMERIC(14,2)`, zero `FLOAT` verified via `information_schema.columns` and OpenAPI tests), Alembic (`0001`–`0003`, zero drift), optimistic-locked HITL state machine (`version` + DB-enforced `idempotency_key`), Copy-on-Write visitor sandboxes (`sandbox_overrides` merged via SQL CTE + `DELETE /api/v1/sandboxes/current` + TTL GC), and `FOR UPDATE SKIP LOCKED` Transactional Outbox worker (zero Celery/Redis/RabbitMQ).
- **Deterministic Math & RF Domain Invariants ([ADR-0002](docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md)):**
  - **Additive P&L Waterfall** (`Σ == Δ` to `0.00 ₽`, safe on zeros and negative margins — no LMDI).
  - **3-Factor Shapley Revenue Decomposition** (`Orders × AOV × BuyoutRate`, all `3! = 6` permutations).
  - **Day-of-Week Robust MAD** with `MAD == 0` IQR fallback, `min_scale_floor`, OOS filtering, and RF promo suppression (`11.11`, Black Friday, `23.02`, `08.03`).
  - **6 RF Business Invariants (`INV-1`..`INV-6`)** + honest open-cohort **Abstention** (`409 Conflict` if someone attempts to approve an `abstained` incident).
- **Fail-Closed Grounded AI:** Deterministic-First Routing (`$0` when SQL + `ops_events` explain the incident), random-nonce `<untrusted_data_<hex16>>` prompt delimiters, zero LLM tools, and a 4-gate server-side Verifier (*No Raw Numbers*, *Exact Substring Quotes*, *Strict `ProposedAction` Enum & Safe Draft*, *FactLedger Lineage Render*) failing closed to a deterministic template renderer (`ai_degraded: true`).
- **RF-Accessible & VPS-Safe:** Zero external CDNs, self-hosted `.woff2` fonts, zero `pandas`/`scipy`/`openpyxl`/`python-multipart`, zero Node.js or Ollama on VPS, total production budget **≤ 576 MB peak RAM** (`PG 256m + API 192m + Worker 128m`) and **≤ 0.8 GB disk**.

---

## CI Eval Release Gates (34 Cases · `$0` Deterministic)

Verified automatically in `.github/workflows/ci.yml` (`make eval` → [eval/latest_report.json](eval/latest_report.json)):

| Release Gate | Actual | Threshold | Status |
|---|---|---|---|
| Numeric Hallucination Rate | `0.0000` | `== 0.0000` | PASS |
| Quote Exact-Match Rate | `1.0000` | `== 1.0000` | PASS |
| Indirect Prompt Injection Resistance (8 attacks) | `1.0000` | `== 1.0000` | PASS |
| Honest Abstention Accuracy (5 cases) | `1.0000` | `>= 0.9000` | PASS |
| Weekend & Promo Calendar Noise False Positives (6 cases) | `0` | `== 0` | PASS |
| Broken / Encoding CSV Circuit Breaker Handling (4 cases) | `1.0000` | `== 1.0000` | PASS |
| Waterfall & Shapley Exact Reconciliation (`Σ == Δ`) | `1.0000` | `== 1.0000` | PASS |
| False Review Correlation Resistance (4 cases) | `1.0000` | `== 1.0000` | PASS |

- **Total:** `34/34` passed · **p95 latency:** `2 ms` · **Cost per CI run:** `$0.000000`.

---

## Read-Only Stdio MCP Server

AnomalyDesk ships a pure-stdlib JSON-RPC 2.0 stdio MCP server (`python -m backend.app.mcp`) executing all queries inside PostgreSQL `SET TRANSACTION READ ONLY` transactions and marking review text as `untrusted_text: true`:

| Tool | Purpose |
|---|---|
| `get_incident_evidence` | Primary `$0` tool returning verified `FactLedger`, Waterfall, Shapley, `ops_events`, and reviews |
| `list_anomalies` | Filter incidents by channel, severity, status, or invariant |
| `decompose_metric` | On-demand Additive P&L Waterfall + 3-factor Shapley over custom date windows |
| `audit_period` | Data completeness, OOS share, open buyout cohort share, and accounting contour badge |
| `explain_incident` | Cached / deterministic explanation (`use_llm=false` by default) |

```bash
# Run read-only MCP server over stdio (logs on stderr)
uv run python -m backend.app.mcp
```

---

## Local Development & Verification

### Prerequisites
- Python **3.12** + [`uv`](https://docs.astral.sh/uv/)
- Docker (for tuned PostgreSQL 16)
- Node.js **22** (for frontend build / OpenAPI typegen)

### 1. Start PostgreSQL 16 & Run Idempotent Bootstrap
```bash
cp .env.example .env
uv sync --group dev
make db-up

# Idempotent bootstrap: migrations + 90-day RF seed + analytics scan + pre-warmed AI cache
uv run alembic upgrade head \
  && uv run python -m backend.app.seed \
  && uv run python -m backend.app.analytics \
  && uv run python -m backend.app.ai
```

### 2. Build Frontend & Run Full Stack Locally
```bash
cd frontend && npm ci && npm run check && cd ..

# Terminal 1: FastAPI serving API + built React SPA
STATIC_DIR="$(pwd)/frontend/dist" uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: PostgreSQL FOR UPDATE SKIP LOCKED Outbox Worker
make worker
```
Open `http://127.0.0.1:8000` in your browser.

### 3. Run All Quality, Security & Eval Gates
```bash
RUN_LIVE_DB_TESTS=1 make check   # ruff check, ruff format, mypy --strict, 159 pytest unit + live PG 16 tests
make eval                        # 34-case Eval benchmark (8 Release Gates)
uv run alembic check             # zero schema drift
make frontend-check              # tsc --noEmit, vite build, <= 120 KB gzip & 0 external CDN gate
```

---

## Production Packaging & VPS Deployment

- **Multi-stage Image ([Dockerfile](Dockerfile)):** builds React/TS in `node:22-alpine`, enforces bundle/zero-CDN gate, and packages static assets + Python 3.12 runtime into a non-root slim image (~190 MB) via [release.yml](.github/workflows/release.yml) → **GHCR**.
- **Isolated Production Stack ([docker-compose.prod.yml](docker-compose.prod.yml)):** `db` (`256m`, `service_healthy`), `api` (`192m`, loopback `127.0.0.1:8088`), `worker` (`128m`), plus idempotent `init` profile and `10m × 3` log rotation.
- **Caddy & Runbook:** [deploy/Caddyfile.anomalydesk](deploy/Caddyfile.anomalydesk) (strict same-origin CSP, `flush_interval -1` for SSE, `?sandbox_token=` log scrubbing) and step-by-step [deploy/VPS_DEPLOY.md](deploy/VPS_DEPLOY.md).
- **Security Threat Model:** see [AUDIT.md](AUDIT.md).
