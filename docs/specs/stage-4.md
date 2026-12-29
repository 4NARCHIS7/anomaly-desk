# Stage 4 Specification — `SKIP LOCKED` Outbox Worker, HITL State Machine, Telegram/SSE, HMAC Webhooks & Export

- **Status:** Approved (Stage 4)
- **Depends on:** Stage 3 (`8c1b7b9`), [ADR-0001](../decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](../decisions/ADR-0002-deterministic-math-and-fact-ledger.md), [stage-3.md](stage-3.md)
- **Out of scope (Stage 5):** React + TypeScript + Vite + Tailwind v4 SPA, `openapi-typescript`, GHCR multi-stage builds, Caddy/VPS deployment (`217.30.10.236`), final `AUDIT.md`.

---

## 1. Non-Negotiable Constraints

- **Zero new third-party dependencies:** uses already-installed `httpx>=0.28.0` (Telegram Bot API & allowlisted webhook delivery), FastAPI native `StreamingResponse` + PostgreSQL 16 `LISTEN/NOTIFY` (zero-Redis cross-process SSE), and pure Python 3.12 stdlib `zipfile` + minimal OOXML XML (valid `.xlsx`).
- **Zero `FLOAT` anywhere:** all monetary amounts remain `NUMERIC(14,2)` / `Decimal` strings in OpenAPI and numeric `<c t="n">` Decimal literals in `.xlsx`.
- **No Celery/Redis/RabbitMQ:** background execution runs strictly via a lightweight `asyncio` worker (`python -m backend.app.worker`) backed by PostgreSQL 16 **`FOR UPDATE SKIP LOCKED`** + Transactional Outbox.
- **Public demo safety:** base 6 incidents (`sandbox_id IS NULL`) stay immutable to visitors; HITL mutations clone CoW state into the caller's sandbox; webhooks default strictly to local `inspector_sink` (zero SSRF); Telegram has **zero** write tokens to WB/Ozon/1C.
- **VPS budget (128 MB worker / 192 MB API):** SSE shares **one** dedicated `LISTEN` connection in the FastAPI process (`sse_hub`) fanning out to bounded per-sandbox `asyncio.Queue`s (max 3 streams/sandbox, max 50 streams globally), never 1 PG connection per browser tab.

---

## 2. Database Migration (`0003_stage4_hitl_integrations`) — Approved

Minimal additive migration revising `0002_llm_usage_daily` (zero breaking changes to Stages 1–3, zero `FLOAT` columns):

| Change | Columns / Constraints | Why Needed in PG (not RAM) |
|---|---|---|
| `anomaly_audit_log` (add columns) | `idempotency_key VARCHAR(160) NULL`, `sandbox_id UUID NULL FK sandboxes(id) ON DELETE CASCADE`; partial unique index `uq_anomaly_audit_log_sandbox_idem ON (sandbox_id, idempotency_key) WHERE idempotency_key IS NOT NULL` (`NULLS NOT DISTINCT`) | DB-level atomic idempotency for double-clicks & Telegram double-taps, scoped per sandbox so visitor A cannot probe/block visitor B's key |
| `sandboxes` (add column) | `webhook_inspector_mode VARCHAR(20) NOT NULL DEFAULT 'normal'`, `CHECK (webhook_inspector_mode IN ('normal', 'fail_500', 'timeout'))` | Per-sandbox failure simulation toggle persisted across FastAPI and separate worker container |
| `sandbox_telegram_links` (new table) | `sandbox_id UUID PK FK sandboxes(id) ON DELETE CASCADE`, `link_token_hash VARCHAR(64) UNIQUE NOT NULL`, `telegram_chat_id BIGINT UNIQUE NULL`, `telegram_username VARCHAR(64) NULL`, `linked_at TIMESTAMPTZ NULL`, `expires_at TIMESTAMPTZ NOT NULL` | Strict 1:1 mapping of a personal `t.me/<bot>?start=sbx_tg_<token>` chat to one active sandbox; raw token never stored |
| `runtime_circuit_breakers` (new table) | `target_key VARCHAR(128) PK`, `sandbox_id UUID NULL FK sandboxes(id) ON DELETE CASCADE`, `state VARCHAR(16) NOT NULL DEFAULT 'closed'` (`CHECK IN ('closed','open','half_open')`), `consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (>= 0)`, `opened_until TIMESTAMPTZ NULL`, `half_open_probe_in_flight BOOLEAN NOT NULL DEFAULT false`, `last_error TEXT NULL`, `worker_id VARCHAR(64) NULL`, `last_heartbeat_at TIMESTAMPTZ NULL`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`; `INDEX ix_runtime_circuit_breakers_sandbox_id (sandbox_id)` | Cross-process source of truth so `GET /api/v1/runtime/status` displays live CB state and worker heartbeat without Redis; per-sandbox `webhook_inspector:{sandbox_id}` keys isolate visitor A's `fail_500` from visitor B and cascade-delete on TTL GC |

- **New optional settings (`backend/app/config.py`, all masked):**
  - `telegram_webhook_secret: SecretStr = SecretStr("")`
  - `worker_poll_interval_seconds: float = 1.0`
  - `worker_lease_seconds: int = 60`
  - `worker_gc_interval_seconds: int = 60`
  - `worker_cb_failure_threshold: int = 3`
  - `worker_cb_recovery_seconds: int = 30`
  - `sse_max_connections: int = 50`
  - `sse_max_per_sandbox: int = 3`

*(Note: `anomalies` already has `UNIQUE (sandbox_id, incident_key) NULLS NOT DISTINCT` and `version >= 1`, so CoW cloning needs no extra column on `anomalies`.)*

---

## 3. HITL State Machine, Optimistic Locking & Public Demo Isolation (`backend/app/hitl/`)

### 3.1 Canonical Transitions & Guardrails
| From Status | Allowed To Status | Extra Guard |
|---|---|---|
| `new` | `notified`, `approved`, `dismissed` | `approved` blocked if `is_abstention` or `proposed_action == 'insufficient_evidence'` → `409 Conflict` |
| `notified` | `approved`, `dismissed` | Same abstention guard |
| `approved` | `resolved` | Terminal after `resolved` |
| `abstained` | `dismissed` | **`approved` / `resolved` strictly rejected → `409 Conflict`** |
| `dismissed` | *(terminal)* | Any transition → `409 Conflict` |
| `resolved` | *(terminal)* | Any transition → `409 Conflict` |

- `proposed_action` validated strictly against `ProposedAction` enum; action override cannot substitute an arbitrary value (must match incident's `proposed_action` when approving).

### 3.2 CoW Isolation for Base 6 Incidents (No-Login Public Demo)
- `POST /api/v1/anomalies/{anomaly_id}/actions` **requires active `X-Sandbox-Token`** (`401`/`410` without valid token).
- Foreign sandbox `anomaly_id` → **`404 Not Found`** (anti-IDOR).
- Own sandbox `anomaly_id` → updates row in place via optimistic lock.
- Base incident (`sandbox_id IS NULL`):
  1. Never mutates the base row.
  2. Checks idempotency first inside `(sandbox.id, idempotency_key)`.
  3. Checks `expected_version` against existing clone (if already cloned by `(sandbox.id, incident_key)`) or against base row's `version` (if first mutation).
  4. On first mutation, atomically clones the base row into `anomalies` with `sandbox_id = sandbox.id`, same `incident_key`, copied `fact_ledger_json`, `evidence_hash`, `ai_cache_payload`, `estimated_impact_rub`, `version = 1` (`ON CONFLICT (sandbox_id, incident_key) DO NOTHING` handles concurrent first-click race; loser reloads clone and verifies `expected_version` → `409 Conflict`).
- `GET /api/v1/anomalies` with `X-Sandbox-Token` performs a **CoW merge by `incident_key`**: if a sandbox clone exists for a base `incident_key`, the clone replaces the base row in the list so visitor A sees their own `status`/`version` while visitor B continues to see untouched base incidents.
- Response returns the updated `anomaly` (with the clone's `id`, `version`, `status`), `audit_entry`, `outbox_job_ids`, and `idempotent_replay: bool`.

### 3.3 Single ACID Transaction
1. Look up `(sandbox_id, idempotency_key)` in `anomaly_audit_log`; on hit return stored response snapshot (`200 OK`, `idempotent_replay=True`, zero new rows).
2. Resolve target row (CoW clone if base).
3. Validate state machine transition & `abstained` / `ProposedAction` guard (`409 Conflict`).
4. Optimistic lock UPDATE: `UPDATE anomalies SET status=:to, version=version+1, updated_at=now() WHERE id=:id AND version=:expected_version RETURNING *` (`409 Conflict` if 0 rows).
5. Insert `anomaly_audit_log` (with `idempotency_key`, `sandbox_id`, `metadata_json` snapshot for exact replay).
6. Insert `outbox_jobs` (`webhook.deliver` always; `telegram.update_card` if sandbox has linked `telegram_chat_id`) with deterministic `idempotency_key` (`ON CONFLICT DO NOTHING`).
7. Emit `SELECT pg_notify('anomalydesk_events', :payload)` (delivered strictly on `COMMIT`).
8. `COMMIT`.

- Accepts `Idempotency-Key` HTTP header or `body.idempotency_key` (8–128 chars; header wins if both provided).

---

## 4. Background `asyncio` Worker (`backend/app/worker/`)

Entrypoint: `python -m backend.app.worker` (supports `--once` for deterministic CI/tests and graceful `SIGTERM`/`SIGINT`).

- **Claim query (`FOR UPDATE SKIP LOCKED`):**
  ```sql
  WITH next_job AS (
      SELECT id FROM outbox_jobs
      WHERE status IN ('pending', 'failed') AND next_run_at <= now()
      ORDER BY next_run_at ASC, created_at ASC
      LIMIT :batch_size
      FOR UPDATE SKIP LOCKED
  )
  UPDATE outbox_jobs AS j
  SET status = 'processing',
      locked_by = :worker_id,
      locked_at = now(),
      attempts = j.attempts + 1,
      updated_at = now()
  FROM next_job
  WHERE j.id = next_job.id
  RETURNING j.*;
  ```
- **Short claim/finish transactions:** DB transaction commits immediately after claim so external HTTP/network I/O never holds row locks.
- **Retry / Exponential Backoff / DLQ:**
  - Base backoff `2s`, factor `2`, capped at `300s`, small bounded jitter (configurable for fast tests).
  - On handler failure: if `attempts >= max_attempts` → `status = 'dlq'`, mark matching `webhook_deliveries` row `'dlq'`, emit `pg_notify`; else `status = 'failed'`, `next_run_at = now() + backoff`.
- **Lease recovery:** each tick requeues stuck rows (`status = 'processing' AND locked_at <= now() - :lease_seconds`) to `'failed'` (or `'dlq'` if `attempts >= max_attempts`).
- **Circuit Breaker (`CLOSED` / `OPEN` / `HALF_OPEN`) in `runtime_circuit_breakers`:**
  - `target_key`: per-sandbox `webhook_inspector:{sandbox_id}` (with `sandbox_id` FK `ON DELETE CASCADE`, so visitor A's `fail_500` never trips visitor B's inspector CB and cleans up automatically on TTL GC); global (`sandbox_id IS NULL`) keys: `webhook_allowlisted`, `telegram_bot`, plus `worker_heartbeat` row for worker liveness.
  - Consecutive failures `>= threshold` (default `3`) → `OPEN` for `recovery_seconds` (default `30s`).
  - While `OPEN`, jobs defer cleanly (`next_run_at = opened_until`, without burning `attempts` unless explicitly past `max_attempts`, resetting lock) so outages don't prematurely drain retries.
  - Once `opened_until <= now()`, one atomic probe enters `HALF_OPEN`: success → `CLOSED` (`consecutive_failures = 0`); failure → back to `OPEN`.
- **TTL GC tick:** calls existing `purge_expired_sandboxes(session)` every `worker_gc_interval_seconds` and updates worker heartbeat timestamp.
- **Runtime status endpoint (`GET /api/v1/runtime/status`):** returns Alembic revision (read directly from `alembic_version`), `outbox_counts` by status, `circuit_breakers` rows, `active_sandboxes_count`, worker `last_heartbeat_at`, and recent `webhook_deliveries` (global count + sandbox-scoped recent rows when `X-Sandbox-Token` is passed, never leaking other visitors' payloads!).

---

## 5. SSRF-Safe HMAC-SHA256 Webhook Inspector (`backend/app/integrations/webhooks.py`)

- **Signed headers on every delivery:**
  - `X-AnomalyDesk-Signature: sha256=<hex>` where digest is `HMAC-SHA256(webhook_hmac_secret, f"{timestamp}.{canonical_json_body}")`
  - `X-AnomalyDesk-Timestamp: <unix_epoch_seconds>`
  - `X-AnomalyDesk-Idempotency-Key: <outbox_job.idempotency_key>`
  - `X-AnomalyDesk-Event: <event_type>`
- **Mode 1 — `inspector_sink` (default public demo, 0 outbound HTTP):**
  - Reads owning sandbox's `webhook_inspector_mode`:
    - `normal` → writes `webhook_deliveries` row with `http_status=200`, `status='delivered'`, `response_excerpt='{"ok":true,"sink":"inspector"}'`.
    - `fail_500` → writes `http_status=500`, `status='failed'`, raises retryable delivery error to exercise backoff, CB, and DLQ live.
    - `timeout` → writes `http_status=None`, `status='failed'`, `response_excerpt='Simulated sink timeout'`, raises retryable timeout error immediately (no 30s sleep blocking worker).
- **Mode 2 — `allowlisted_host` (self-hosted only):**
  - Rejects empty `WEBHOOK_ALLOWED_HOSTS` (disabled in public demo).
  - Requires `https://` scheme (except explicit test override disabled in `production`), no URL userinfo (`user:pass@`), exact lowercase hostname match against `WEBHOOK_ALLOWED_HOSTS` (no wildcards or suffix bypass).
  - Resolves all A/AAAA addresses via `socket.getaddrinfo`; rejects any IP where `is_private`, `is_loopback`, `is_link_local`, `is_multicast`, `is_reserved`, `is_unspecified` (including IPv4-mapped IPv6 `::ffff:127.0.0.1` / `::ffff:169.254.169.254`).
  - `httpx.AsyncClient(follow_redirects=False, timeout=5.0)`.
- **Inspector API endpoints (all sandbox-scoped):**
  - `GET /api/v1/webhooks/inspector` — current `mode`, recent `webhook_deliveries`, sandbox DLQ jobs.
  - `POST /api/v1/webhooks/inspector/mode` — sets `normal` / `fail_500` / `timeout` for caller's sandbox only.
  - `POST /api/v1/webhooks/test-ping` — enqueues a `webhook.deliver` outbox job (signed test event) to demonstrate retries/CB/DLQ on demand.
  - `POST /api/v1/webhooks/dlq/{job_id}/replay` — anti-IDOR sandbox-scoped replay of a `dlq` job back to `pending` (`attempts=0`, `next_run_at=now()`).

---

## 6. Two-Mode Telegram HITL & Real-Time SSE (`backend/app/integrations/telegram.py`, `sse.py`)

- **Mode 1 — In-App Telegram Preview (default when `TELEGRAM_BOT_TOKEN` is empty):**
  - `GET /api/v1/telegram/status` → `{mode: "preview_only"|"live_bot", bot_username, is_linked, deep_link_url?}`.
  - `GET /api/v1/telegram/preview/{anomaly_id}` → exact Russian Telegram card text (grounded strictly in `FactLedger` formatted strings + abstention warning + «0 write-токенов в WB/Ozon/1С» badge) and inline keyboard buttons wired directly to `POST /api/v1/anomalies/{id}/actions` with `actor_channel="telegram_preview"`.
- **Mode 2 — Live Personal Bot (when `TELEGRAM_BOT_TOKEN` is set):**
  - `POST /api/v1/telegram/link` (requires `X-Sandbox-Token`) → generates `sbx_tg_<random>`, stores SHA-256 in `sandbox_telegram_links`, returns `https://t.me/<bot>?start=sbx_tg_<random>`.
  - Only `chat.type == "private"` is accepted for `/start` linking (group chats explicitly rejected).
  - `POST /api/v1/integrations/telegram/webhook` — validates `X-Telegram-Bot-Api-Secret-Token` via `hmac.compare_digest` (`403` on missing/invalid secret when configured; rejects in `production` if secret missing), parses compact `callback_data` (`≤ 64 bytes`), invokes the exact same ACID HITL state machine (`actor_channel="telegram_bot"`, `idempotency_key=f"tg_cb:{cb_id}"`), calls `answerCallbackQuery`, and enqueues `telegram.edit_card` outbox job.
  - Optional local-dev long-polling helper (`python -m backend.app.integrations.telegram --poll`, never runs in `production`).
- **SSE (`GET /api/v1/events/stream`):**
  - Accepts `X-Sandbox-Token` header or `?sandbox_token=...` query param (for native browser `EventSource`; documented in Stage 5 `AUDIT.md` as an anonymous short-lived sandbox token with query-string log scrubbing).
  - Shared single PG `LISTEN anomalydesk_events` loop inside FastAPI `lifespan` (`sse_hub`) fanning out strictly to matching `sandbox_id` queues (zero cross-visitor leakage).
  - Events: `hitl.updated`, `webhook.delivery`, `outbox.dlq`, `telegram.linked`, plus `: keepalive\n\n` every `15s`.
  - Graceful fallback: if PG `LISTEN` listener drops, automatically reconnects with backoff while keeping HTTP API healthy.

---

## 7. Incident & List Export (`backend/app/integrations/exports.py`)

- `GET /api/v1/anomalies/export?format=csv|xlsx|md` — **MUST be declared before `GET /api/v1/anomalies/{anomaly_id}`** so FastAPI does not parse `"export"` as `uuid.UUID` (CoW-merged list using same filters as `GET /api/v1/anomalies`).
- `GET /api/v1/anomalies/{anomaly_id}/export?format=csv|xlsx|md` (anti-IDOR for sandbox anomalies).
- **`csv`:** `UTF-8 BOM` (`\ufeff`) + `;` delimiter for Russian Excel, exact `Decimal` strings, **formula injection guard** (prefix `'` when text starts with `=`, `+`, `-`, `@`, `\t`, `\r`).
- **`xlsx`:** pure Python stdlib `zipfile` + minimal valid OOXML (`[Content_Types].xml`, `_rels/.rels`, `xl/workbook.xml`, `xl/_rels/workbook.xml.rels`, `xl/styles.xml`, `xl/worksheets/sheet*.xml`). Text cells use `t="inlineStr"` with XML escaping + formula injection guard; numeric cells use `t="n"` with exact `Decimal` string representation. Single-incident export includes 3 sheets (`Сводка`, `FactLedger`, `Аудит`); list export includes 1 sheet (`Инциденты`).
- **`md`:** grounded Russian Markdown report with metadata, `FactLedger` table (`id`, `metric`, `formatted_ru`, `raw_value`, `formula`, `sql_filter`, `row_count`), `Waterfall` / `Shapley` summary, exact `customer_reviews` quotes, `ops_events`, and `audit_trail`.
- Safe headers: sanitized ASCII filename in `Content-Disposition: attachment` + `X-Content-Type-Options: nosniff`.

---

## 8. Commit Plan (5 Logical Commits)

1. `docs: add Stage 4 HITL, SKIP LOCKED worker, webhooks, Telegram/SSE, and export spec` (`docs/specs/stage-4.md`).
2. `feat: add Alembic 0003 Stage 4 schema and ACID HITL state machine with CoW cloning` (`config.py`, `models.py`, `0003_stage4_hitl_integrations.py`, `backend/app/hitl/`, `POST /api/v1/anomalies/{id}/actions` + CoW merge in `GET /api/v1/anomalies` + unit & PG concurrency tests).
3. `feat: add asyncio FOR UPDATE SKIP LOCKED Outbox worker, Circuit Breaker, and runtime status API` (`backend/app/worker/`, `GET /api/v1/runtime/status` + two-worker `SKIP LOCKED`, lease recovery, backoff→DLQ, CB & GC tests).
4. `feat: add SSRF-safe HMAC Webhook Inspector, two-mode Telegram HITL, and PG LISTEN/NOTIFY SSE` (`backend/app/integrations/webhooks.py`, `telegram.py`, `sse.py`, API routers, `main.py` lifespan hook + SSRF IPv4/IPv6/mapped tests, preview & signed webhook tests, SSE isolation tests).
5. `feat: add stdlib CSV/XLSX/MD exports, live PG 16 Stage 4 tests, and stage review` (`backend/app/integrations/exports.py`, export routes, `test_stage4_pg_integration.py` covering full end-to-end flows + `.xlsx` OOXML validation, `RUN_LIVE_DB_TESTS=1 make check && make eval`, `alembic check`, `stage-review`, `session-handoff`).

---

## 9. End-of-Stage Verification Gate

- `uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head && uv run alembic check` (zero drift, zero `FLOAT` columns).
- Live PG 16 tests verify:
  - 2 concurrent workers grabbing `outbox_jobs` via `FOR UPDATE SKIP LOCKED` with **zero double-processing**.
  - Concurrent HITL `version` race → exact one `200 OK` + one `409 Conflict`.
  - Duplicate `idempotency_key` replay → zero duplicate `anomaly_audit_log` or `outbox_jobs`.
  - `abstained` incident → `409 Conflict` on `approved`/`resolved`; CoW base incident isolation (visitor A's click leaves base & visitor B untouched).
  - SSRF guard blocks `127.0.0.1`, `169.254.169.254`, `::1`, `::ffff:127.0.0.1`, `10.0.0.1`, redirects, and unallowlisted hosts.
  - `fail_500` / `timeout` simulator drives retries → exponential backoff → `CB OPEN` → `HALF_OPEN` → `DLQ` → replay.
  - `.xlsx` opens cleanly via `zipfile` + `xml.etree.ElementTree`, has zero broken XML and escapes formula payloads; CSV starts with UTF-8 BOM.
  - `RUN_LIVE_DB_TESTS=1 make check && make eval` green (0 new dependencies in `pyproject.toml`/`uv.lock`, zero OpenAPI float fields).
- `stage-review` (secrets check, `PROGRESS.md`, `CHANGELOG.md`) and `session-handoff` (`docs/HANDOFF.md` ≤ 60 lines).
