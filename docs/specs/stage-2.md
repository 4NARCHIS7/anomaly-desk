# Stage 2 Specification — Deterministic Analytics Engine & FastAPI REST API v1

- **Status:** Approved (Stage 2)
- **Depends on:** Stage 1 (`d8f7728`), [ADR-0001](../decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](../decisions/ADR-0002-deterministic-math-and-fact-ledger.md), [stage-1.md](stage-1.md)
- **Out of scope (Stage 3+):** LLM client/cache/budget (`0002` migration), `{{F_id}}` Fail-Closed Verifier, stdio MCP server, eval harness, `SKIP LOCKED` worker, Telegram bot, HMAC Webhook Inspector, React SPA.

---

## 1. Non-Negotiable Constraints

- **0% LLM on numbers:** every calculation, anomaly flag, loss total, and period audit runs deterministically in SQL + Python using `Decimal` (`ROUND_HALF_UP`).
- **Zero `FLOAT` / `math` / `statistics` / `pandas` / `scipy`:** money = `0.01`, rates/ratios = `0.0001`, volumes = `0.001`. JSON/OpenAPI serializes `Decimal` as exact strings (`"type": "string"`) so `openapi-typescript` preserves kopek precision.
- **CoW Read Boundary:** all `daily_ops` analytics read exclusively through `build_effective_daily_ops_cte(sandbox_id, ...)` in [cow.py](../../backend/app/sandbox/cow.py). Base rows (`sandbox_id IS NULL`) are never mutated by visitor sandboxes.
- **Zero new DB migrations:** `anomalies.fact_ledger_json` and `anomalies.evidence_hash` already exist in `0001_initial_schema`; `alembic check` remains clean.
- **Zero external CDN / SSRF surface / hidden writes on GET:** read endpoints never mutate DB state.

---

## 2. Deterministic Analytics Engine (`backend/app/analytics/`)

### 2.1 Additive P&L Waterfall (`waterfall.py`)
Replaces `LMDI` (safe on zeros and negative margins, e.g., Scenario #3 `NT-JK-003` Ozon Khorugvino).

```text
net_profit = net_sales − cogs − logistics − storage − commission − fines − ad_spend − tax_est
```

Comparing Period A (`baseline`) vs Period B (`current`):
- Signed profit impact per line: `net_sales: +(B − A)`, each cost line: `−(B − A)`.
- **Exact kopek reconciliation:** `Σ components.delta_rub == net_profit_B − net_profit_A` (strict `Decimal("0.00")` residual).
- **Slice breakdown** by `group_by ∈ {channel, sku, warehouse, channel_sku_warehouse}`: sorted by `delta_profit_rub` ascending (worst bleeders first); missing slices in either period contribute `0.00`, guaranteeing `Σ slices.delta_profit_rub == total_delta_rub`.

### 2.2 3-Factor Shapley Revenue Decomposition (`shapley.py`)
Identity: `R = O × A × B`, where:
- `O = orders_count`
- `A = orders_revenue_rub / orders_count` (`0.00` if `O == 0`)
- `B = buyouts_est_count / orders_count` (`0.0000` if `O == 0`)

Computes exact marginal averages over all `3! = 6` permutations in full `Decimal` precision (zero intermediate rounding, zero division errors when `O == 0`):
- `phi_orders_rub`, `phi_aov_rub`, `phi_buyout_rub` quantized to `0.01`; any `≤ 0.01` rounding residue absorbed by the largest-magnitude factor so **`phi_orders_rub + phi_aov_rub + phi_buyout_rub == delta_model_rub` strictly to `0.00`**.
- Also reports `actual_net_sales_delta_rub` and `mix_price_residual_rub` (`actual_delta − delta_model_rub`) for multi-SKU aggregates (`0.00` on constant-price single-SKU slices).

### 2.3 Robust MAD/DOW Detector (`mad_dow.py`)
Evaluated per `(channel, sku, size_code, warehouse_code)` series across `net_profit`, `logistics_per_unit`, `buyout_rate`, `orders_count`, `avg_price_rub`, `ad_spend_rub`, `drr_pct`:
- **Baseline hygiene:** excludes `is_oos == True` rows and RF promo windows (`match_rf_promo(d)`) from historical `median`/`MAD`/`IQR`.
- **DOW grouping:** groups baseline by `op_date.weekday()` (absorbs normal weekend uplift naturally).
- **History guard:** requires `n ≥ 4` DOW baseline points (fallback: pooled non-OOS `n ≥ 14`); otherwise returns `status = "insufficient_history"`, `is_anomaly = False`.
- **`MAD == 0` protection:**
  1. `mad_scale = Decimal("1.4826") × MAD`
  2. If `MAD == 0`, **IQR fallback:** `iqr_scale = (Q3 − Q1) / Decimal("1.3490")` (pure `Decimal` linear interpolation)
  3. **`min_scale_floor`:** `effective_scale = max(primary_scale, |median| × 0.05, metric_abs_floor)` (`100.00 ₽` profit, `10.00 ₽` log/unit, `0.0300` buyout rate, `2.00` orders, `50.00 ₽` price, `100.00 ₽` ads, `0.0200` DRR).
  4. Records `scale_source ∈ {mad, iqr_fallback, floor}` and flags `|z| ≥ 3.5`.
- **Promo suppression:** on `11.11`, Black Friday, `23.02`, `08.03`, orders/revenue spikes within `expected_volume_multiplier × 1.25` are marked `is_promo_expected = True` (**0 false positives** on normal weekends, `11.11`, Black Friday).

### 2.4 6 RF Business Invariants (`invariants.py`) + Honest `Abstention`

| Code | Rule | Threshold / Source | Detects in 90d Seed |
|---|---|---|---|
| `INV-1` | `net_margin < floor` | `net_profit / net_sales < 0.0500` (negative = `critical`) | #3 `NT-JK-003` Ozon Khorugvino (negative margin) |
| `INV-2` | `dimensions_delta > 15%` or `logistics/unit > 1.35×` or Ozon `loc_index < 0.60` | vs `skus.declared_volume_l` / prior 28d non-OOS median | #1 `NT-HD-001` WB Koledino (`2.0л → 8.5л`, +325%) & #3 loc drop |
| `INV-3` | `core_size_oos + ad_spend > 0` | `size_code ∈ sku.core_sizes` & (`is_oos` or `stock_qty == 0`) & `ad_spend_rub > 0` | #4 `NT-TR-004` WB Kazan M/L zombie ads |
| `INV-4` | `buyout_cohort_drop > 10 pp` | **Closed** `weekly_settlement` (`is_cohort_closed = true`) vs prior closed baseline | #2 `NT-SW-002` WB Koledino `size='L'` (−24 pp) |
| `INV-5` | `price < cogs` / corrupt row | `orders_count > 0` & `avg_price_rub < sku.cogs_rub` | #5 `NT-KN-005` B2B 1C (`1 190 ₽ < 1 480 ₽`) |
| `INV-6` | `margin_drift_4w < −3 pp` | Week 4 vs Week 1 net margin erosion over trailing 28d non-OOS rows | #5 `NT-KN-005` B2B 1C 4-week off-list discount erosion |
| `ABSTAIN` | Open cohort lag (`is_cohort_closed = false`) | Apparent drop > 10 pp while `age < settlement_lag_days` → `status='abstained'`, `proposed_action='insufficient_evidence'`, `estimated_impact_rub=None` | #6 `NT-TS-006` Ozon Khorugvino |

### 2.5 SQL Period Audit (`audit.py`)
Single SQL pass over `build_effective_daily_ops_cte` + `weekly_settlement`:
- `expected_days`, `present_days`, `completeness_pct`, `missing_dates`
- `duplicate_grains` (base `daily_ops` / `sandbox_overrides` uniqueness verification)
- `negative_or_invalid_rows` (negative metrics, `avg_price_rub < cogs_rub`, zero price with `orders_count > 0`)
- `oos_rows`, `oos_share_pct`
- `total_cohorts`, `open_cohorts`, `open_cohort_share_pct` (drives `estimated` / `settled` / `mixed` badge)
- `promo_days_in_window`, `overridden_rows_count`, `audit_status ∈ {ok, warning, critical}`

### 2.6 `FactLedger` & `EvidencePacket` Builder (`fact_ledger.py`)
Ready for Stage 3 `{{F_id}}` Fail-Closed Verifier and Stage 5 clickable lineage chips:
- `FactEntry`: `id` (`F1..Fn`), `metric`, `raw_value` (exact decimal string), `unit` (`rub|pct|pp|liters|units|ratio|days`), `formatted_ru` (`−184 210,00 ₽`, `\u00a0` + `\u2212` + `,`), `formula`, `sql_filter`, `row_count`.
- `QuoteCandidate`: `id` (`Q1..Qm`), `review_id`, `external_ref`, `review_date`, `rating`, `ticket_kind`, `size_code`, `exact_text_ru`.
- `OpsEventEvidence`: `id` (`E1..Ek`), `event_date`, `event_type`, `actor`, `summary_ru`, `old_value_json`, `new_value_json`.
- `EvidencePacket`: metadata + `waterfall` + `shapley` + `facts` + `quotes` + `ops_events` + `audit_summary` + deterministic SHA-256 `evidence_hash` (`json.dumps(..., sort_keys=True, ensure_ascii=False)`).

### 2.7 Scanner Service (`scanner.py` + `python -m backend.app.analytics`)
- `run_analytics_scan(session, *, sandbox_id: uuid.UUID | None, persist: bool = True)`:
  - Reads CoW CTE + `weekly_settlement` + `ops_events` + `customer_reviews`.
  - Runs `INV-1..INV-6`, `Abstention`, `MAD/DOW`, and builds `EvidencePacket` + `evidence_hash` for each finding.
  - For `sandbox_id IS NULL`: enriches existing 6 canonical seeded anomalies' `fact_ledger_json` & `evidence_hash` (preserving seeded UUIDs, statuses, versions, and audit logs — zero duplicates).
  - For `sandbox_id IS NOT NULL`: upserts sandbox anomalies scoped to `sandbox_id` (cascade-deleted on TTL GC) and creates initial audit log entry.

---

## 3. FastAPI REST API v1 (`backend/app/api/`)

All schemas use strict Pydantic v2 models (`backend/app/api/schemas.py`) with string-typed decimals for clean `openapi-typescript` generation in Stage 5. Optional/required `X-Sandbox-Token` header resolves active sandboxes via `get_active_sandbox_by_token()` (401/404/410 on invalid/expired).

| Method & Path | Sandbox Header | Purpose & Key Response Contract |
|---|---|---|
| `GET /api/v1/overview` | Optional | 30-second facade: 4 classic P&L rows (`net_sales_rub` Выручка, `cogs_rub` Себестоимость, `channel_and_tax_costs_rub` = `logistics + storage + commission + fines + ad_spend + tax_est` with inner breakdown, and `net_profit_rub` + `net_margin_pct`), daily timeseries with promo + anomaly markers, `top_bleeders` in ₽, `accounting_badge` (`estimated`/`settled`/`mixed`), `open_cohort_share_pct`, `audit_status`. Query: `days` (7–90, default 30), `start_date`, `end_date`, `channel`. |
| `GET /api/v1/anomalies` | Optional | Incident list filtered by `status`, `severity`, `channel`, `invariant_code`, `include_abstentions`. Returns items + summary counts + `accounting_badge`. Scoped strictly to base (`sandbox_id IS NULL`) plus caller's own sandbox when token given. |
| `GET /api/v1/anomalies/{id}` | Optional (enforced if sandbox-owned) | Full incident detail: metadata, `fact_ledger` (`F_id`, `Q_id`, `E_id`), `waterfall`, `shapley`, `audit_trail`. Computes evidence read-only on the fly if `fact_ledger_json` is still `NULL`. |
| `POST /api/v1/analytics/decompose` | Optional | Interactive Waterfall + 3-factor Shapley over CoW CTE (`baseline_start/end`, `current_start/end`, `channel?`, `sku_code?`, `warehouse_code?`, `group_by`). |
| `GET /api/v1/analytics/audit` | Optional | SQL Period Audit (`start_date?`, `end_date?`, `channel?`). |
| `POST /api/v1/sandboxes` | None | Creates CoW sandbox (`create_sandbox`). Returns `sandbox_id`, one-time `sandbox_token`, `expires_at`, limits (`429` on quota). |
| `POST /api/v1/sandboxes/simulate` | Required | 1-click anomaly simulation (`preset ∈ {phantom_dims_spike, zombie_ads_oos, b2b_price_below_cogs, ozon_loc_collapse}`), writes `sandbox_overrides`, runs `run_analytics_scan`, returns detected sandbox anomalies + `override_row_count`. |
| `POST /api/v1/sandboxes/csv` | Required | Idempotent raw CSV upload (`Content-Type: text/csv` or `application/octet-stream`, query `channel_code` + `filename`, 0 new deps). Streams body via `request.stream()` with hard cutoff at `SANDBOX_MAX_CSV_BYTES + 1` → `413 Payload Too Large` (VPS RAM guard). Calls `ingest_sandbox_csv` and triggers `run_analytics_scan` when `accepted`. |
| `POST /api/v1/sandboxes/batches/{batch_id}/confirm` | Required (owner check) | Confirms `soft_quarantine` batch, clears `staged_rows = NULL`, runs `run_analytics_scan`. |
| `POST /api/v1/sandboxes/batches/{batch_id}/reject` | Required (owner check) | Rejects `soft_quarantine` batch, clears `staged_rows = NULL`. |
| `GET /api/v1/sandboxes/sample-csv/{preset}` | None | Downloads fixture CSV (`normal_wb`, `promo_11_11_soft`, `broken_below_cogs_hard`, `cp1251_semicolon`) with `Content-Disposition: attachment`. |

### Raw Streaming CSV Contract (0 New Dependencies)
- `POST /api/v1/sandboxes/csv?channel_code=wb&filename=upload.csv` accepts raw bytes (`Content-Type: text/csv` or `application/octet-stream`) without requiring `python-multipart`.
- Body is read incrementally via `request.stream()`, aborting immediately once accumulated bytes exceed `SANDBOX_MAX_CSV_BYTES` (`413 Payload Too Large`), keeping VPS memory strictly bounded and preserving `cp1251` bytes untouched.

### Security & Tenant Isolation Guards
- Ownership verification on `anomalies/{id}` and `batches/{batch_id}/confirm|reject` prevents cross-sandbox IDOR (`404` on mismatch).
- `sandbox_token` is never echoed after creation; only SHA-256 hash stored in DB.
- Structured JSON errors (`400`/`401`/`404`/`409`/`410`/`413`/`422`/`429`) without leaking stack traces or secrets.

---

## 4. Commit Plan (5 Logical Commits)

1. `docs: add Stage 2 analytics engine and REST API specification` (`docs/specs/stage-2.md`).
2. `feat: add Decimal P&L Waterfall, 3-factor Shapley, and MAD/DOW detector` (`waterfall.py`, `shapley.py`, `mad_dow.py` + thorough unit tests incl. zero/negative margin, `MAD=0`, IQR/floor, OOS exclusion, `11.11`/Black Friday 0 FP).
3. `feat: add 6 RF invariants, SQL Period Audit, FactLedger, and scanner` (`invariants.py`, `audit.py`, `fact_ledger.py`, `scanner.py`, `python -m backend.app.analytics` + unit tests for `INV-1..INV-6`, Abstention, SHA-256 hash stability, `format_ru`).
4. `feat: add FastAPI REST API v1 for overview, anomalies, analytics, and sandboxes` (`backend/app/api/`, strict OpenAPI Pydantic v2 schemas, `main.py` router wiring, sample CSV presets + API tests).
5. `test: add live PostgreSQL 16 Stage 2 tests and complete stage review` (`test_stage2_pg_integration.py` covering full 90-day CoW scan, all 5 anomalies + Abstention, 0 FP on weekends/`11.11`/Black Friday, API CRUD + sandbox simulation/CSV/quarantine/IDOR, OpenAPI 0-float check, `alembic check`, `RUN_LIVE_DB_TESTS=1 make check`, `stage-review`, `session-handoff`).

---

## 5. Verification Gate (End of Stage 2)

- Waterfall `Σ components == Δnet_profit` and `Σ slices == Δnet_profit` (`0.00` residual), including Scenario #3 negative margin.
- Shapley `phi_orders + phi_aov + phi_buyout == ΔR_model` (`0.00` residual), safe when `orders_count == 0`.
- MAD/DOW produces **0 false positives** on normal weekends, `11.11`, and Black Friday; safely handles `MAD == 0` via IQR/floor and excludes `is_oos == True`.
- Scanner detects all **5 planted RF anomalies** (`INV-1`..`INV-6`) and **1 honest `Abstention`** (`is_cohort_closed == false`), populates deterministic `fact_ledger_json` & SHA-256 `evidence_hash`.
- OpenAPI JSON schema exports cleanly with **0 numeric `float`/`number` money fields** (all exact decimal strings).
- `uv run alembic check` reports zero drift (no new migrations).
- `RUN_LIVE_DB_TESTS=1 make check` green across `ruff`, `format`, `mypy --strict`, unit & live PG 16 integration tests.
