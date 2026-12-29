# Stage 5 Specification — React/TS Control Center SPA, Multi-Stage Docker/GHCR, Caddy VPS Kit & Final Portfolio Polish

- **Status:** Approved (Stage 5 Part A)
- **Depends on:** Stage 4 (`485a631`), [ADR-0001](../decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](../decisions/ADR-0002-deterministic-math-and-fact-ledger.md), [stage-4.md](stage-4.md)
- **Execution boundary:**
  - **Part A (this spec, local + CI):** `frontend/`, multi-stage `Dockerfile`, `docker-compose.prod.yml`, `.github/workflows/ci.yml` + `release.yml`, `deploy/Caddyfile.anomalydesk`, `deploy/VPS_DEPLOY.md`, live local browser acceptance (`1440px` + `360px`), screenshots, and final portfolio docs (`README.md`, `AUDIT.md`, `CHANGELOG.md`, `PROGRESS.md`, `HANDOFF.md`).
  - **Part B (explicitly gated):** Live SSH deployment to `217.30.10.236` is **STRICTLY OUT OF SCOPE** until separate explicit user confirmation. Neighboring **Meeting Copilot** deployment must never be touched.

---

## 1. Non-Negotiable Constraints & Design Decisions

| Constraint | Decision | Rationale / Gate |
|---|---|---|
| **Runtime bundle budget** | **JS + CSS ≤ 120 KB gzip** (CI hard fail; target ~70–90 KB gzip) | Instant 3G/mobile load in RF; enforced by `frontend/scripts/check-bundle.mjs` in CI |
| **External CDNs** | **0 external CDN/asset URLs** in `dist/` (HTML, JS, CSS, SVG); zero Google Fonts / CDNJS / unpkg / jsDelivr (allowlist explicit user-action navigation like `https://t.me/` deep-link only) | Accessible from Russia without VPN; CI script fails on any external asset/CDN URL reference |
| **Charts** | **Custom zero-dependency typed Inline SVG** (rejected `uPlot`) | Saves ~15–20 KB gzip JS + CSS; 30–90 daily points render in `<1 ms`; crisp Retina scaling at `1440px` and `360px`; native CSS tokens, ARIA labels, keyboard focusable anomaly pins, promo bands, diverging Waterfall & Shapley bars |
| **Fonts** | **Self-hosted subsetted `.woff2` (Cyrillic + Latin, SIL OFL 1.1)** in `frontend/public/fonts/` (`Inter` variable + `JetBrains Mono` variable) with `font-display: swap` and `tabular-nums` | Offline reproducible Docker/CI builds; zero external font requests; excluded subsets (Greek/Vietnamese) dropped to keep total font assets lean (~100–130 KB binary, already WOFF2-compressed) |
| **Type safety & Money** | TypeScript `strict: true`, **zero `any`**, `openapi-typescript` generated `frontend/src/api/schema.d.ts` from exported `backend.app.main:app` OpenAPI JSON | Exact contract match across all **29 paths (27 `/api/v1/*` + 2 `/health*`)**; money stays string-typed `Decimal` (`formatRub`, `formatPct`, `BigInt` kopek comparisons only — **no `parseFloat` on currency arithmetic**) |
| **No Node.js on VPS** | Multi-stage `Dockerfile`: `node:22-alpine` builds `dist/`, copies static output into `python:3.12-slim` (~180 MB) | VPS (`7 GB` disk) only pulls pre-built GHCR images; zero `npm build` / zero `Ollama` on VPS |
| **No extra services** | Still 3 containers (`db`, `api`, `worker`) + existing host `Caddy` | Total `mem_limit`: PG `256m` + API `192m` + Worker `128m` = **576 MB peak**; log rotation `10m × 3` |
| **Lazy sandbox** | **0 `POST /api/v1/sandboxes` writes** on read-only browsing of all 3 screens | Visitor DB quota (`25` active sandboxes) preserved until first mutating action (HITL click, simulate, CSV upload, webhook mode/test-ping) |

---

## 2. Visual Direction & Layout Architecture

- **Aesthetic:** Executive FinOps / Ops Control Center — calm, crisp light surface (`#F7F8FA` canvas, `#FFFFFF` cards, `#E2E6EC` hairline borders, `#0F172A` ink, tabular numerals for ₽), restrained semantic accents (emerald settled/ok, amber operational/quarantine/warning, crimson loss/hard_blocked/OPEN CB, slate abstention/neutral, indigo interactive `{{F_id}}` chips & active tabs).
- **Zero-spinner first paint:** Pre-warmed backend cache + structured skeleton placeholders only on cold transition; key P&L metrics and incident list readable in **< 30 seconds**.
- **Desktop (`1440px`) + Mobile (`360px`):**
  - Strictly **3 top-level navigation tabs** (top bar on desktop, sticky bottom bar on mobile `360px`):
    1. `Инциденты` — «Инциденты и расследование»
    2. `Песочница` — «Песочница и CSV»
    3. `Eval & Runtime` — «Eval & Runtime»
  - Wide tables collapse cleanly into structured cards on `< 768px`.
  - Incident investigation opens as a **right-hand slide-over Drawer** on desktop (`≥ 1024px`) and a full-height swipeable-feeling **Bottom Sheet** on mobile (`360px`).
  - Zero horizontal overflow at `360px`.
- **Frontend Constitution (`frontend/AGENTS.md`):** Documents zero-`any`, zero-CDN, ≤ 120 KB gzip, decimal-string formatting, 3-screen cap, lazy sandbox rule, and `openapi-typescript` regeneration command.

---

## 3. Exact API Surface Mapping (Verified Against Live `backend.app.main:app`)

| Screen | Endpoint | Method | Purpose |
|---|---|---|---|
| Global | `/health`, `/health/ready` | `GET` | Liveness/readiness indicator |
| Global | `/api/v1/events/stream` | `GET` | Real-time SSE (`?sandbox_token=...` query param; auto-reconnect + fallback refresh) |
| Global / Lazy | `/api/v1/sandboxes` | `POST` | Created **only** on first mutating action |
| Screen 1 | `/api/v1/overview` | `GET` | 4 P&L rows, `accounting_badge`, `open_cohort_share_pct`, daily timeseries + promo/anomaly markers, `top_bleeders` |
| Screen 1 | `/api/v1/anomalies` | `GET` | CoW-merged incident feed with `channel`, `status`, `severity`, `include_abstentions` |
| Screen 1 | `/api/v1/anomalies/export` | `GET` | List export (`csv`, `xlsx`, `md`) |
| Screen 1 | `/api/v1/anomalies/{id}` | `GET` | Full card: `fact_ledger`, `waterfall`, `shapley`, `ops_events`, `reviews`, `audit_trail`, `cached_explanation` |
| Screen 1 | `/api/v1/anomalies/{id}/explain` | `POST` | Grounded AI explain (uses DB cache when available; `{{F_id}}`/`{{Q_id}}` segments) |
| Screen 1 | `/api/v1/anomalies/{id}/export` | `GET` | Single-incident export (`csv`, `xlsx`, `md`) |
| Screen 1 | `/api/v1/anomalies/{id}/actions` | `POST` | ACID HITL state transition (`Idempotency-Key`, `expected_version`, CoW clone on base incidents) |
| Screen 1 | `/api/v1/telegram/status` | `GET` | `preview_only` vs `live_bot`, linked status |
| Screen 1 | `/api/v1/telegram/preview/{id}` | `GET` | Grounded Telegram card text + inline HITL buttons |
| Screen 1 | `/api/v1/telegram/link` | `POST` | Optional personal `t.me/<bot>?start=sbx_tg_...` deep-link (when `mode === "live_bot"`) |
| Screen 2 | `/api/v1/sandboxes/simulate` | `POST` | 4 one-click anomaly presets |
| Screen 2 | `/api/v1/sandboxes/sample-csv/{preset}` | `GET` | Download / 1-click re-upload sample CSV presets (`normal_wb`, `promo_11_11_soft`, `broken_below_cogs_hard`, `cp1251_semicolon`) |
| Screen 2 | `/api/v1/sandboxes/csv` | `POST` | Streaming raw-byte CSV upload (`Content-Type: text/csv`, `channel_code`, `filename`; **no multipart**) |
| Screen 2 | `/api/v1/sandboxes/batches/{batch_id}/confirm` | `POST` | Confirm `soft_quarantine` batch & re-scan |
| Screen 2 | `/api/v1/sandboxes/batches/{batch_id}/reject` | `POST` | Reject `soft_quarantine` batch & clear `staged_rows` |
| Screen 3 | `/api/v1/eval/report` | `GET` | CI Eval report (8 Release Gates, metrics, categories, 8 prompt-injection traces) |
| Screen 3 | `/api/v1/eval/test-verifier` | `POST` | Live `$0` 4-gate Fail-Closed Verifier playground (5 presets + custom payload) |
| Screen 3 | `/api/v1/runtime/status` | `GET` | Alembic `0003`, worker heartbeat, outbox counts, active sandboxes, CB states, recent webhook deliveries |
| Screen 3 | `/api/v1/webhooks/inspector` | `GET` | Sandbox-scoped inspector mode, CB, deliveries, DLQ jobs |
| Screen 3 | `/api/v1/webhooks/inspector/mode` | `POST` | Set `normal` / `fail_500` / `timeout` |
| Screen 3 | `/api/v1/webhooks/test-ping` | `POST` | Enqueue signed HMAC test webhook job |
| Screen 3 | `/api/v1/webhooks/dlq/{job_id}/replay` | `POST` | Replay sandbox DLQ job to `pending` |

*(Backend-only endpoints not called directly by browser: `POST /api/v1/analytics/decompose`, `GET /api/v1/analytics/audit`, `POST /api/v1/integrations/telegram/webhook` — included in generated `schema.d.ts`.)*

---

## 4. Screen-by-Screen Functional Specification

### Screen 1: «Инциденты и расследование»
- **Header Controls:** Channel segmented control (`Все` / `WB` / `Ozon` / `B2B-Опт 1С`), period selector (`7` / `14` / `30` / `90` дн.), `accounting_badge` (`Оперативно` / `Подтверждено отчётом` / `Смешанно` + `%` open cohort tooltip), active sandbox TTL chip (only visible when sandbox exists), SSE status dot (`Live` when connected).
- **4-Row Classic P&L Facade:** `Выручка (нетто)`, `Себестоимость (COGS)`, `Расходы канала и налоги`, `Чистая прибыль` — strictly preserving COGS vs channel costs separation, showing current ₽, delta ₽ / %, margin %, and expandable cost breakdown (`logistics`, `storage`, `commission`, `fines`, `ad_spend`, `tax_est`).
- **Profit Timeseries (Inline SVG):** Dual metric view (`Чистая прибыль` + subtle `Выручка` baseline), shaded vertical promo bands (`11.11`, Black Friday, `23.02`, `08.03`), clickable severity-colored anomaly markers opening the corresponding incident drawer, interactive hover/tap tooltip.
- **Incident Feed:** Cards/rows sorted by RUB loss (honest `Abstention` styled distinctly in neutral slate: *«Причина не подтверждена данными»*). Each card shows severity, two-layer tags (`invariant_code` + channel/SKU/warehouse), RUB impact (`tabular-nums`), HITL status, CoW badge if cloned in sandbox, and a list export button (`CSV` / `XLSX` / `MD`).
- **Investigation Drawer (Desktop) / Bottom Sheet (Mobile 360px):**
  1. **Header:** Title, SKU/size/warehouse, dates, `version`, status, CoW badge, export (`CSV` / `XLSX` / `MD`).
  2. **Additive P&L Waterfall (Inline SVG):** Diverging bar bridge reconciling exact base → profit deltas → current (`Σ == Δ`).
  3. **3-Factor Shapley (`Orders × AOV × Buyout`):** Compact horizontal SVG attribution bars with exact ₽ strings.
  4. **Grounded AI Block:** Renders `rendered_segments` (auto-shows `cached_explanation` with 0 spinner; button to run `/explain` for fresh sandbox incidents). **Clickable `{{F_id}}` chips** open an inline popover showing `metric`, `raw_value`, `formula`, `sql_filter`, and `row_count`. **Clickable `{{Q_id}}` chips** highlight the exact-substring quote inside the reviews list. Shows `E_id` `ops_events` badges, `ai_degraded` deterministic fallback notice when triggered, and honest `Abstention` banner (Approve disabled).
  5. **4-Step Execution & Audit Trail:** `1. Обнаружено (SQL)` → `2. Верифицировано (FactLedger)` → `3. HITL решение` → `4. Outbox / Webhook`, plus full immutable `audit_trail` entries (`actor_channel`, `idempotency_key`, timestamp).
  6. **In-App Telegram Preview:** Authentic dark-accented Telegram message card from `/api/v1/telegram/preview/{id}` showing grounded summary, «0 write-токенов в WB/Ozon/1С» badge, real inline HITL buttons (`Подтвердить действие`, `Отклонить`, `Отметить решённым`) firing `POST /api/v1/anomalies/{id}/actions` with `Idempotency-Key` (creates sandbox lazily on first click; handles `409 Conflict` by reloading detail and showing banner). Shows optional `t.me/<bot>?start=...` deep-link button when `mode === "live_bot"`.

### Screen 2: «Песочница и CSV»
- **Lazy Sandbox Status Bar:** Before any mutation shows *"Режим просмотра — 0 записей в БД"* with limits (`TTL 60 мин`, `≤ 2 МБ / 10 000 строк`). Once created, shows CoW override count, live TTL countdown, and *"Сбросить вид (выйти из песочницы)"* button (clears local token; server expires via GC).
- **4 One-Click Anomaly Simulation Cards:** `phantom_dims_spike` (WB Казань), `zombie_ads_oos` (WB Электросталь), `b2b_price_below_cogs` (B2B-Опт 1С), `ozon_loc_collapse` (Ozon Екатеринбург). Running a preset creates sandbox if needed, shows description & detected count, and offers 1-click jump straight into the new incident drawer.
- **4 One-Click Sample CSV Cards:** For each preset (`normal_wb`, `promo_11_11_soft`, `broken_below_cogs_hard`, `cp1251_semicolon`): **«Скачать»** link + **«Загрузить в песочницу»** (fetches raw bytes from `/sample-csv/{preset}` and immediately POSTs raw bytes to `/csv`).
- **Custom Raw-Byte CSV Uploader:** File picker / dropzone + channel selector (`wb`, `ozon`, `b2b_1c`) + UTF-8/cp1251 hint; sends raw `File` bytes via `fetch` (`Content-Type: text/csv`) with clear `413` / `422` handling.
- **Ingest Result & 2-Tier Circuit Breaker Card:** Shows `accepted` / `soft_quarantine` / `hard_blocked` badge, `promo_context` annotation (e.g., `11.11`), violation table (`row_number`, `rule_code`, `message_ru`), and **«Подтвердить импорт»** / **«Отклонить»** buttons for `soft_quarantine` batches.

### Screen 3: «Eval & Runtime»
- **CI Eval Summary & 8 Release Gates:** Displays `passed_cases / total_cases`, `all_gates_passed`, `git_sha`, `prompt_version`, `mode`, `p95` latency, 8 gate cards (actual vs threshold, PASS/FAIL), and category summary bars.
- **8 Prompt-Injection Case Inspector:** Filterable/expandable accordion showing adversarial cases (filter `category` = injection / adversarial), attack snippet, expected vs actual outcome, triggered verifier gate, and fail-closed trace.
- **Live `$0` «Проверить Verifier» Playground:** 5 preset buttons (`valid_grounded`, `raw_number_mutation`, `fake_quote_hallucination`, `prompt_injection_url`, `invalid_action_enum`) + editable `summary_template`, `proposed_action`, `action_draft_ru`, `root_causes`, `quotes_cited` JSON fields, `abstention` toggle, and optional incident selector; renders 4-gate PASS/FAIL matrix (`no_raw_numbers`, `exact_quotes`, `action_enum`, `injection_safe`), exact violations, `verifier_status`, and rendered/fallback output.
- **Runtime Health Card:** Alembic revision (`0003_stage4_hitl_integrations`), worker heartbeat (`worker_id` + freshness age), outbox queue counts (`pending`, `processing`, `completed`, `failed`, `dlq`), active sandboxes, and `runtime_circuit_breakers` cards (`CLOSED` / `OPEN` / `HALF_OPEN`, failures, `opened_until`, `last_error`).
- **HMAC Webhook Inspector:** Mode toggle (`normal` / `fail_500` / `timeout`), **«Отправить test-ping»**, live auto-refreshing signed deliveries list (HTTP status, attempt `#`, `sha256=...` signature preview, response excerpt, SSE live indicator), and **DLQ list** with 1-click **«Replay»**.

---

## 5. Backend Optional Static Serving, Multi-Stage Docker, GHCR & VPS Kit

- **Minimal backend hook (`backend/app/config.py`, `backend/app/main.py`):**
  - Add optional `static_dir: str = ""` setting (`STATIC_DIR`).
  - When non-empty and pointing to an existing directory with `index.html`, mount `/assets` and `/fonts` and serve SPA fallback (`index.html`, `include_in_schema=False` so the OpenAPI schema stays strictly unchanged) for non-`/api/*`, non-`/health*` GET routes with path-traversal guard (`resolve().is_relative_to(root)`). Unset in dev/tests → zero change to existing API/OpenAPI contracts.
- **Multi-stage `Dockerfile` + `.dockerignore`:**
  - Stage 1 (`frontend-build`): `node:22-alpine` → `npm ci` → `npm run build` → `node scripts/check-bundle.mjs`.
  - Stage 2 (`runtime`): `python:3.12-slim` + `uv` (frozen non-dev sync), copy `backend/`, `alembic.ini`, `eval/`, and built `dist/` into `/app/static`. Non-root `appuser` (`uid 10001`), `STATIC_DIR=/app/static`. Target image size ~180–220 MB, **0 Node.js / npm / Ollama in final image**.
- **`docker-compose.prod.yml`:**
  - Dedicated project `anomalydesk-prod` & bridge network `anomalydesk-prod-net` (isolated from Meeting Copilot).
  - `db`: `postgres:16-alpine`, `mem_limit: 256m`, `shared_buffers=96MB`, `max_wal_size=256MB`, `max_connections=40`, no public port exposure, log rotation `10m × 3`.
  - `api`: GHCR image `ghcr.io/<owner>/anomaly-desk:latest`, `depends_on: { db: { condition: service_healthy } }`, `mem_limit: 192m`, `127.0.0.1:8088:8000` (local loopback only for host Caddy), `uvicorn --workers 1`, `STATIC_DIR=/app/static`, log rotation `10m × 3`.
  - `worker`: same GHCR image, `depends_on: { db: { condition: service_healthy } }`, command `python -m backend.app.worker`, `mem_limit: 128m`, log rotation `10m × 3`.
- **GitHub Actions:**
  - `.github/workflows/ci.yml`: keep `backend-check` job and add `frontend-check` job (`node 22`, `npm ci`, OpenAPI export & drift check optional/verify `tsc --noEmit`, `vite build`, `node scripts/check-bundle.mjs` asserting **JS+CSS gzip ≤ 120 KB** and **0 external CDN links**).
  - `.github/workflows/release.yml`: triggered on `v*` tags / manual `workflow_dispatch` / optional `main` push (buildx multi-stage Docker build + push to `ghcr.io/${{ github.repository }}` tagged with SHA & `latest`).
- **Isolated Host Caddy (`deploy/Caddyfile.anomalydesk`) & Runbook (`deploy/VPS_DEPLOY.md`):**
  - Proxies `/api/v1/events/stream` with `flush_interval -1` (instant SSE delivery, zero buffering).
  - Scrubs `?sandbox_token=` query strings from Caddy JSON access logs (`format filter { wrap json; fields { request>uri query { sandbox_token DELETE } } }`).
  - Sets security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`).
  - `deploy/VPS_DEPLOY.md`: exact copy-paste checklist verifying disk/RAM headroom before pull, keeping Meeting Copilot untouched, idempotent first-run initialization (`alembic upgrade head && python -m backend.app.seed && python -m backend.app.analytics && python -m backend.app.ai`), smoke-testing `/health/ready`, SSE, and rollback command.

---

## 6. Commit Plan (6 Logical Commits — Part A)

1. `docs: add Stage 5 frontend, Docker/GHCR, Caddy, and portfolio polish spec`
2. `feat: scaffold frontend SPA with OpenAPI types, local fonts, SVG design system, and AGENTS.md`
3. `feat: implement Incidents & Investigation screen with Waterfall, Shapley, F_id chips, and Telegram HITL`
4. `feat: implement Sandbox/CSV and Eval/Runtime screens with live Test Verifier and Webhook Inspector`
5. `ci: add multi-stage Dockerfile, prod Compose, GHCR release workflow, bundle/CDN gates, and Caddy config`
6. `docs: verify live browser acceptance (1440px/360px), capture screenshots, and finalize README/AUDIT`

---

## 7. Live Verification & Exit Criteria

- `frontend`: `npm run typecheck`, `npm run build`, `node scripts/check-bundle.mjs` (**JS+CSS gzip ≤ 120 KB**, **0 external CDN URLs**, zero `any`).
- Live local full-stack browser acceptance (`browser` subagent) against `anomalydesk-db` + FastAPI (`STATIC_DIR=frontend/dist`) + `python -m backend.app.worker`:
  - **1440px desktop & 360px mobile:** zero console errors, zero horizontal overflow at `360px`, zero external network requests (100% same-origin in Network).
  - Read-only navigation across all 3 screens leaves `sandboxes` table count unchanged (lazy creation verified).
  - Click `{{F_id}}` chip → inspect formula, `sql_filter`, `row_count` popover; inspect `Q_id` highlight and `Abstention` disabled Approve.
  - Simulate anomaly → jump to incident → approve via **In-App Telegram Preview** → verify SSE live update & Audit Trail.
  - Upload `promo_11_11_soft` CSV (`soft_quarantine` → confirm) and `broken_below_cogs_hard` (`hard_blocked`).
  - Switch Webhook Inspector to `fail_500` → send `test-ping` → watch retries / `CB OPEN` / `DLQ` → switch to `normal` → **Replay** → `delivered (200)`.
  - Run live `$0` **Test Verifier** (`raw_number_mutation` fails closed; `valid_grounded` passes).
  - Save clean screenshots into `docs/screenshots/`.
- Backend & eval regression: `RUN_LIVE_DB_TESTS=1 make check && make eval` green, `alembic check` clean, `stage-review` + `session-handoff` complete.
