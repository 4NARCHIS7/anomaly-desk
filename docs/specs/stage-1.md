# Stage 1 Specification — PostgreSQL 16 Schema, 90-Day RF Seed, CSV Ingest & CoW Sandbox

- **Status:** Approved (Stage 1)
- **Depends on:** Stage 0, [ADR-0001](../decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](../decisions/ADR-0002-deterministic-math-and-fact-ledger.md)
- **Out of scope (Stage 2+):** Waterfall/Shapley/MAD analytics engine, REST endpoints beyond existing health checks, LLM/Verifier/MCP, async worker loop, Telegram/Webhooks UI, frontend.

---

## 1. Non-Negotiable Constraints

- **PostgreSQL 16 only** (`postgres:16-alpine`, `psycopg` 3 async, Alembic async `env.py`). Zero SQLite/DuckDB/pandas/scipy/Redis/Celery.
- **Zero `FLOAT` / `DOUBLE PRECISION`:** money = `NUMERIC(14,2)` (`Decimal`), rates/ratios = `NUMERIC(6,4)` or `NUMERIC(8,4)`, dimensions/volumes = `NUMERIC(8,2)` / `NUMERIC(10,3)`. Enforced by a live test scanning `information_schema.columns`.
- **Single-tenant base + CoW sandbox:** the 90-day base dataset (`sandbox_id IS NULL`) is immutable to visitor uploads; overrides live strictly in `sandbox_overrides`.
- **VPS budget:** compact 90-day seed (~5–7k `daily_ops` rows, <10 MB DB size); expired sandboxes cascade-deleted by TTL GC.

## 2. Database Schema (13 Tables, Alembic `0001_initial_schema`)

| # | Table | Role & Key Constraints |
|---|---|---|
| 1 | `channels` | Channel-Agnostic registry: `wb`, `ozon`, `b2b_1c`. Unique `code`, `settlement_lag_days`, `tax_scheme`, `tax_rate NUMERIC(6,4)`, `vat_rate NUMERIC(6,4)`, `currency` (`RUB`). |
| 2 | `skus` | Master catalog (`sku_code` UNIQUE), `cogs_rub NUMERIC(14,2) >= 0`, `base_retail_price_rub > 0`, `base_b2b_price_rub > 0`, declared dimensions (`cm`) & volume (`l`), `core_sizes JSONB`. |
| 3 | `sandboxes` | CoW visitor sessions: `id UUID`, `token_hash` UNIQUE, `client_ip_hash`, `status` (`active`/`expired`/`deleted`), `override_row_count`, `total_upload_bytes`, `expires_at`, `last_seen_at`. |
| 4 | `ingest_batches` | CSV import audit & Circuit Breaker log: `sandbox_id` FK (`ON DELETE CASCADE`, nullable), `channel_code`, `filename`, `detected_encoding`, `file_sha256`, `status` (`accepted`/`soft_quarantine`/`hard_blocked`/`confirmed`/`rejected`), `breaker_reasons JSONB`, `promo_context`, **`staged_rows JSONB`** (nullable; holds normalized rows during `soft_quarantine`, cleared to `NULL` on `confirmed`/`rejected`). **`UNIQUE NULLS NOT DISTINCT (sandbox_id, file_sha256)`**. |
| 5 | `daily_ops` | **Contour 1 (estimated daily ops):** `(op_date, channel_id, sku_id, size_code, warehouse_code)` UNIQUE. Counts (`orders`, `buyouts_est`, `returns`, `stock_qty`), money `NUMERIC(14,2)` (`orders_revenue_rub`, `net_sales_rub`, `cogs_rub`, `logistics_rub`, `storage_rub`, `commission_rub`, `fines_rub`, `ad_spend_rub`, `tax_est_rub`, `avg_price_rub`), `discount_pct`, `localization_index`, `measured_volume_l`, `drr_pct`, `is_oos`, `source_batch_id`. Non-negative `CHECK`s. |
| 6 | `weekly_settlement` | **Contour 2 (settled cohorts, 14–21d lag):** `(order_cohort_week, settlement_date, channel_id, sku_id, size_code, warehouse_code)` UNIQUE. `is_cohort_closed BOOLEAN`, `ordered_units`, `settled_buyout_units`, `settled_return_units`, `settled_buyout_rate`, settled cost/sales columns, **`settled_payout_rub`** (signed — may be negative on fine-heavy weeks). |
| 7 | `sandbox_overrides` | Sparse CoW deltas merged over `daily_ops` via SQL CTE. `sandbox_id` FK (`ON DELETE CASCADE`), `batch_id` FK (`ON DELETE SET NULL`), `override_op` (`upsert`/`delete`), nullable metric override columns mirroring `daily_ops`. UNIQUE `(sandbox_id, op_date, channel_id, sku_id, size_code, warehouse_code)`. |
| 8 | `ops_events` | Append-only operational changelog (`price_change`, `spp_change`, `promo_auto_join`, `dimension_remeasure`, `tariff_change`, `ad_bid_change`, `stock_receipt`, `b2b_discount_override`, `quality_alert`). `dedup_key` UNIQUE for idempotent seeding. |
| 9 | `customer_reviews` | Russian buyer reviews, return reasons, PVZ claims, B2B notes (`rating 1..5`, `ticket_kind`, `text_ru`, `external_ref` UNIQUE). Feeds `Q_id` exact-substring verification in Stage 3. |
| 10 | `anomalies` | Incidents & HITL state machine: `sandbox_id` FK (`ON DELETE CASCADE`, nullable), `incident_key`, `anomaly_kind`, `invariant_code` (`INV-1`..`INV-6`, `MAD_DOW`), `severity`, canonical HITL `status` (`new`/`notified`/`approved`/`dismissed`/`resolved`/`abstained`), `proposed_action` enum, `channel_id` FK, `sku_id` FK (nullable), `size_code`, `warehouse_code`, `period_start`, `period_end`, `estimated_impact_rub NUMERIC(14,2)` (nullable on abstention), `is_abstention`, `evidence_hash`, **`fact_ledger_json JSONB`** (nullable), `ai_cache_payload JSONB`, **`version INT >= 1`** (optimistic locking). **`UNIQUE NULLS NOT DISTINCT (sandbox_id, incident_key)`**. |
| 11 | `anomaly_audit_log` | Append-only HITL transition history (`anomaly_id` FK cascade, `from_status`, `to_status`, `action_enum`, `actor`, `actor_channel`, `reason`, `metadata_json`). |
| 12 | `outbox_jobs` | Transactional Outbox for Stage 4 `FOR UPDATE SKIP LOCKED` worker (`sandbox_id` FK `ON DELETE CASCADE` nullable for TTL GC, `idempotency_key` UNIQUE, `status`: `pending`/`processing`/`succeeded`/`failed`/`dlq`, `attempts`, `max_attempts`, `next_run_at`, `locked_by`, `locked_at`, `last_error`). Partial index on `(next_run_at) WHERE status IN ('pending', 'failed')`. |
| 13 | `webhook_deliveries` | SSRF-safe HMAC Webhook Inspector & delivery log (`sandbox_id` FK `ON DELETE CASCADE` nullable for TTL GC, `target_mode`: `inspector_sink`/`allowlisted_host`, `signature_hmac_sha256`, `request_payload`, `http_status`, `response_excerpt`, `attempt_number`, `status`). |

*Notes:*
- RF promo calendar (`11.11`, Black Friday, `23.02`, `08.03`) lives in a pure Python module (`backend/app/domain/promo_calendar.py`) to avoid unnecessary DB state drift and allow zero-DB unit testing.
- The LLM daily budget tracking table is intentionally deferred to migration `0002` in Stage 3.

## 3. Idempotent 90-Day RF Seed Generator

- **Brand:** *Северный Трикотаж* (`WB`, `Ozon`, `B2B-Опт 1С`), 6 SKUs across apparel categories, sizes `S/M/L/XL` (and `LOT` for B2B), 6 warehouses (`koledino`, `kazan`, `elektrostal`, `ozon_khorugvino`, `ozon_ekb`, `b2b_main_1c`).
- **Window:** fixed deterministic 90 days (`2026-09-29 .. 2026-12-27`), fixed PRNG seed (`random.Random(20261229)`), strictly `Decimal` arithmetic (`ROUND_HALF_UP`). Includes **real `11.11` and Black Friday (`2026-11-27`) promo peaks** marked in `ops_events` (zero false-positive baseline for Stages 2–3).
- **Idempotency:** `python -m backend.app.seed` uses natural/dedup keys (`ON CONFLICT ... DO UPDATE/NOTHING`); running twice yields identical row counts and monetary sums.
- **6 Planted Cases (5 anomalies + 1 honest `Abstention`):**
  1. **Фантомные габариты Коледино** (`wb`, `INV-2`, `phantom_dimensions`): `measured_volume_l` jumps **2.0 л → 8.5 л** (+325% phantom laser-gate re-measurement on `koledino`), logistics/unit surges >2.5× + storage spikes + `dimension_remeasure` event → `draft_mp_dimension_dispute`.
  2. **Битая партия размера L** (`wb`, `INV-4`, `defective_size_batch`): closed `weekly_settlement` buyout rate drops >18 pp specifically for `size_code='L'` + Russian reviews citing seam/sizing defects.
  3. **Автоакция + обвал локализации** (`ozon`, `INV-1`/`INV-2`, `auto_promo_loc_drop`): auto-promo discount + `localization_index` drops `0.86 → 0.42` → negative net margin despite higher order count (LMDI failure case).
  4. **Зомби-реклама на выбитую сетку** (`wb`, `INV-3`, `zombie_ads_oos`): core sizes `M`/`L` hit `stock_qty = 0` (`is_oos = true`) while `ad_spend_rub` continues burning → `pause_ads_or_cap_bid`.
  5. **Кривой B2B/1С-прайс** (`b2b_1c`, `INV-5`/`INV-6`, `b2b_price_error`): 4-week gradual off-list discount erosion (`< -3 pp`) ending with an erroneous below-COGS row (`avg_price_rub < cogs_rub`) → `draft_price_stoplist_and_task`.
  6. **Незакрытый лаг выкупа** (`ozon`, `cohort_lag_abstention`, `is_abstention = true`, `status = 'abstained'`, `proposed_action = 'insufficient_evidence'`): recent 10–12 day cohort still open (`is_cohort_closed = false`, lag < 14d), reviews clean — honest abstention.

## 4. CSV Ingest, 2-Tier Circuit Breaker & CoW Sandbox

- **Parser:** auto-detects `utf-8-sig` (BOM) → strict `utf-8` → `cp1251`; handles `,` or `;` delimiters and Russian decimal formatting (`"1 234,50"` → `Decimal("1234.50")`). Enforces `SANDBOX_MAX_CSV_BYTES` (2 MB) and `SANDBOX_MAX_CSV_ROWS` (10,000).
- **Idempotency:** SHA-256 of raw bytes + `UNIQUE NULLS NOT DISTINCT (sandbox_id, file_sha256)` returns existing batch result without duplicating rows.
- **2-Tier Circuit Breaker:**
  - **`hard_blocked`** (blocks merge, records structured `breaker_reasons`): shifted columns / missing required headers, negative price/qty/COGS, non-numeric money, `avg_price_rub < cogs_rub`, non-`RUB` currency marker, invalid VAT rate outside `{0, 5, 7, 10, 20, 22}`.
  - **`soft_quarantine`** (held in `ingest_batches.staged_rows` until explicit human confirmation, never blindly rejected): `>30%` jump in `orders_count` / `orders_revenue_rub` / `avg_price_rub` vs 28-day median baseline, tagged with `promo_context` when matching RF promo calendar (`11.11`, Black Friday, `23.02`, `08.03`). Confirming merges `staged_rows` into `sandbox_overrides` atomically and sets `staged_rows = NULL`; rejecting sets `status = 'rejected'` and clears `staged_rows = NULL`.
- **CoW Sandbox & GC:** hashed session token + hashed IP (`1 active / IP`, `max 25 active`, TTL `60 min` default); SQLAlchemy Core CTE helper merges `daily_ops` + `sandbox_overrides` (`override_op = 'upsert' | 'delete'`) without mutating base data; `purge_expired_sandboxes()` cleans expired rows.

## 5. Commit Plan (5 Logical Commits)

1. `docs: add Stage 1 schema and ingest specification` (`docs/specs/stage-1.md`).
2. `feat: initialize Alembic and create 13-table PostgreSQL 16 ledger schema` (SQLAlchemy 2.0 models, async Alembic config + `0001_initial_schema`, zero-float schema contract tests).
3. `feat: add idempotent 90-day RF seed generator with 5 anomalies and abstention` (`promo_calendar.py`, `backend/app/seed/`, CLI entrypoint, seed unit + idempotency tests).
4. `feat: add idempotent CSV ingest, 2-tier Circuit Breaker, and CoW sandbox GC` (`backend/app/ingest/`, `backend/app/sandbox/`, CSV fixtures, parser/breaker/CoW unit tests).
5. `test: add PostgreSQL 16 integration tests and complete Stage 1 review` (live PG 16 suite, green `make check`, `stage-review` + `session-handoff` updates).

## 6. Verification Gate (End of Stage 1)

- `alembic upgrade head && alembic downgrade base && alembic upgrade head` passes on PostgreSQL 16.
- `information_schema.columns` check confirms **0** `real`/`double precision`/`float` columns.
- Double-running `python -m backend.app.seed` produces identical row counts & exact `Decimal` totals across `daily_ops`, `weekly_settlement`, `ops_events`, `customer_reviews`, and `anomalies`.
- CoW CTE merge reflects sandbox overrides & deletes while base `daily_ops` remains unchanged; TTL GC removes expired sandboxes and cascaded rows.
- `hard_blocked` vs `soft_quarantine` (including `11.11`/Black Friday annotation) and `UTF-8`/`BOM`/`cp1251` CSV idempotency verified.
- `RUN_LIVE_DB_TESTS=1 make check` passes cleanly (0 lint/format/mypy/test errors).
