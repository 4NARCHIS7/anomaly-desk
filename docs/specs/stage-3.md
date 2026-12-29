# Stage 3 Specification — Grounded AI, Fail-Closed Verifier, Read-Only MCP & Eval Harness

- **Status:** Approved (Stage 3)
- **Depends on:** Stage 2 (`9cdfeef`), [ADR-0001](../decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](../decisions/ADR-0002-deterministic-math-and-fact-ledger.md), [stage-2.md](stage-2.md)
- **Out of scope (Stage 4+):** `asyncio` `SKIP LOCKED` worker & Transactional Outbox, HITL `version`-locked approve/dismiss endpoints, Telegram bot, HMAC Webhook Inspector, CSV/XLSX/MD export, React SPA.

---

## 1. Non-Negotiable Constraints

- **0% LLM on numbers:** LLM never calculates metrics, deltas, losses, or thresholds; it emits strictly `{{F_id}}` / `{{Q_id}}` references plus bounded prose and enum actions.
- **Zero new third-party dependencies:** uses already-installed `httpx>=0.28.0` for OpenAI-compatible HTTP calls and pure Python 3.12 stdlib (`json`, `sys`, `asyncio`) for the stdio JSON-RPC 2.0 MCP server.
- **Zero `FLOAT` anywhere:** `llm_usage_daily.spent_usd` uses `NUMERIC(10,6)` + Python `Decimal`; OpenAPI serializes monetary/cost/rate fields as exact strings (`DecimalString`).
- **VPS guardrails:** `llm_provider="ollama"` is rejected cleanly (`ai_degraded: true`) when `app_env="production"`; Ollama is strictly local macOS dev only.
- **Read-only invariants:** `GET` endpoints never mutate DB state; MCP executes every DB query inside `SET TRANSACTION READ ONLY` and never writes to `anomalies` or `llm_usage_daily`.
- **Anti-IDOR & untrusted-data isolation:** sandbox anomalies remain scoped to owning `X-Sandbox-Token` (`404` on mismatch); untrusted review/SKU/CSV strings are wrapped in random-nonce delimiters; LLM has **zero tool / SQL rights**.

---

## 2. Database Migration (`0002_llm_usage_daily`)

Single additive migration revising `0001_initial_schema` (no changes to Stage 1 tables; `anomalies.ai_cache_payload` JSONB already exists).

| Column | Type | Constraints |
|---|---|---|
| `usage_date` | `DATE` | `PRIMARY KEY` |
| `request_count` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK (request_count >= 0)` |
| `input_tokens` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK (input_tokens >= 0)` |
| `output_tokens` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK (output_tokens >= 0)` |
| `spent_usd` | `NUMERIC(10,6)` | `NOT NULL DEFAULT 0.000000`, `CHECK (spent_usd >= 0)` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

- **Atomic budget cap (`budget.py`):** before any live LLM call, reserve an upper-bound cost estimate inside a transaction using `INSERT ... ON CONFLICT (usage_date) DO UPDATE ... WHERE llm_usage_daily.spent_usd + :reserve <= :daily_cap`; after the response, reconcile actual token usage & `Decimal` cost (or refund the reservation on network/provider failure before billing). Concurrent requests cannot exceed `settings.llm_daily_budget_usd` (default `$0.50`).
- **Verification:** live PG 16 test exercises `upgrade head → downgrade -1 → upgrade head`, `alembic check` (zero drift), zero `FLOAT`/`double precision` columns, and concurrent budget-cap enforcement.

---

## 3. Grounded AI Engine (`backend/app/ai/`)

Constant `PROMPT_VERSION = "stage3-v1"`.

### 3.1 `Deterministic-First Routing` (`router.py`)
Evaluated strictly before cache lookup/LLM call:
1. **`is_abstention == True`** → **skip LLM (`$0`, `0 ms`)**, render honest Russian Abstention template (`«Причина не подтверждена данными»`, `proposed_action="insufficient_evidence"`).
2. **`len(evidence.quotes) == 0`** → **skip LLM (`$0`, `0 ms`)** (no unstructured review text exists to cluster).
3. **`invariant_code ∈ {"INV-2", "INV-3", "INV-5"}` with SQL facts + `ops_events` explaining the cause** (phantom dimensions, zombie ads on OOS core sizes, B2B `price < cogs`) → **skip LLM (`$0`, `0 ms`)**, render deterministically from `FactLedger` + `ops_events`.
4. **All other cases** with unstructured reviews (`INV-4` defective size batch, `INV-1`/`INV-6`/`MAD_OUTLIER` with unconfirmed review text) → check DB cache in `anomalies.ai_cache_payload` by `(evidence_hash, prompt_version)` first; call OpenAI-compatible LLM only on cache miss.

### 3.2 OpenAI-Compatible Client & Fallback (`client.py`, `service.py`)
- Single `httpx.AsyncClient` implementation supporting `deepseek` (RF primary, `deepseek-chat`), `openrouter` (configurable), `ollama` (dev-only; blocked in `app_env="production"`), and `disabled`.
- **Zero tools:** omits `tools`/`functions` completely; enforces `response_format={"type": "json_object"}` and strict Pydantic validation of the parsed LLM JSON.
- **Pure `Decimal` cost table:** conservative per-1M token pricing for `deepseek` / `openrouter`; `$0.000000` for `ollama`.
- **Caching & Pre-warming:** stores verified payload inside `anomalies.ai_cache_payload` keyed by `(evidence_hash, prompt_version)`. Cache hit returns `$0`, `0 ms`, `route="cache_hit"`. Provides an idempotent CLI/helper (`python -m backend.app.ai`, `warm_base_ai_cache()`) to pre-warm verified `ai_cache_payload` for all 6 base incidents so the live demo opens with zero spinners.
- **Production Cache Lock & Per-IP Rate Limit:** when `app_env == "production"`, `force_refresh=true` cannot bypass a valid cached payload on base incidents (`sandbox_id IS NULL`). Live LLM calls are additionally guarded by an in-memory sliding-window per-IP rate limit (`5 calls/hour` per HMAC-hashed IP, configurable via `llm_ip_hourly_limit`) that degrades softly to `deterministic_fallback` (`ai_degraded=True`, `degraded_reason="ip_rate_limited"`).
- **Bounded retries & fail-closed fallback:** max 1 verifier retry (within budget cap) on Gate 1–4 rejection; on `disabled`, missing API key, Ollama-in-prod, per-IP rate limit, budget exceeded, timeout/HTTP error, invalid JSON, or exhausted retry → instant **Deterministic Template Renderer** (`route="deterministic_fallback"`, `ai_degraded=True`, explicit `degraded_reason`).

### 3.3 Prompt Isolation (`prompts.py`)
- Generates a fresh per-call cryptographic nonce (`secrets.token_hex(8)`) wrapping every untrusted field (`customer_reviews`, `sku_title`, `warehouse_code`, CSV-derived labels) as:
  `<untrusted_data_<nonce> id="Q1">...</untrusted_data_<nonce>>`
- Any literal occurrence of the closing tag inside untrusted text is stripped/escaped before wrapping to prevent tag-breakout attacks.
- System prompt marks all nonce blocks as passive data, forbids printing raw numbers, forbids external URLs/discounts/requisites, and requires strict JSON referencing only `{{F_id}}`, `{{Q_id}}`, and `ProposedAction`.

### 3.4 Fail-Closed 4-Gate Verifier (`verifier.py`)
Both LLM responses **and** deterministic template outputs pass through the same `verify_and_render()` pipeline:

| Gate | Check | Rejection Rule |
|---|---|---|
| **Gate 1: No Raw Numbers** | Apply `NFKC` normalization; extract & validate every `{{F_id}}` / `{{Q_id}}` against `EvidencePacket`; strip valid placeholders and explicit packet entity-code allowlist (`sku_code`, `warehouse_code`, `size_code`, `channel_code`, `INV-N`, `1С`, `b2b_1c`). | Reject any unknown/malformed `{{...}}` placeholder or **any** remaining Unicode digit (`str.isdigit()` / `\d`, catching fullwidth `０-９` and superscripts) in prose/titles/drafts. |
| **Gate 2: Exact Substring Quotes** | For every `Q_id` / `quote_id` / optional `exact_quote` span, normalize both DB text and candidate with `NFKC + whitespace collapse + casefold`. | Reject unknown `Q_id`, non-substring quote text, or quote length `< 8` normalized characters. |
| **Gate 3: Strict Action Enum & Safe Draft** | Validate `proposed_action` against `ProposedAction` enum (`insufficient_evidence` mandatory when `is_abstention`). Scan `action_draft_ru` for forbidden patterns. | Reject invalid enum, URLs/schemes/domains (`http://`, `https://`, `tg://`, `t.me/`, `www.`, bare suspicious domains), email/requisites (`ИНН`, `БИК`, `р/с`, `к/с`, `IBAN`, `SWIFT`, `карт*`), arbitrary promo/discount/transfer directives, and prompt/tag/placeholder leaks (`ignore previous`, `system prompt`, `drop table`, `<untrusted_data_`, unclosed `{{`/`}}`). |
| **Gate 4: UI Lineage Rendering** | Code deterministically substitutes valid `{{F_id}}` and `{{Q_id}}` tokens from `FactLedger` into typed `rendered_segments`. | Reject if any unresolved `{{` or `}}` remains. Output segments are strictly `text`, `fact_chip` (with `formatted_ru`, `raw_value`, `unit`, `formula`, `sql_filter`, `row_count`), or `quote_chip` (with `review_id`, `external_ref`, `review_date`, `rating`, `size_code`, `exact_text_ru`). |

### 3.5 Deterministic Template Renderer (`templates.py`)
Produces grounded Russian explanations (`INV-1`..`INV-6`, `MAD_OUTLIER`, `ABSTAIN`) strictly from `{{F_id}}`, `{{Q_id}}`, and `E_id` metadata, verified through Gates 1–4.

---

## 4. REST API v1 Extensions (`backend/app/api/routers/ai.py`)

| Method & Path | Sandbox Header | Purpose & Contract |
|---|---|---|
| `POST /api/v1/anomalies/{anomaly_id}/explain` | Optional (anti-IDOR `404` if foreign sandbox) | Accepts optional `{use_llm: bool = true, force_refresh: bool = false}`. Runs Deterministic-First routing → cache `(evidence_hash, prompt_version)` (in `app_env="production"`, `force_refresh=true` is ignored on valid base caches where `sandbox_id IS NULL`) → per-IP rate limit (`5/hour`) → budgeted LLM + Verifier → deterministic fallback. Persists verified payload to `anomalies.ai_cache_payload`. Returns `ExplainAnomalyResponse` (`route`, `ai_degraded`, `degraded_reason`, `prompt_version`, `evidence_hash`, `proposed_action`, `action_draft_ru`, `root_causes`, `rendered_segments`, `verifier`, `llm_usage`). |
| `POST /api/v1/eval/test-verifier` | Optional (anti-IDOR if `anomaly_id` passed) | Live **$0** endpoint for the UI **«Проверить Verifier»** button (no LLM call, no DB mutation). Strict Pydantic input caps (`max_length=2000` on text fields, bounded list sizes) guard against CPU/ReDoS abuse. Accepts either a built-in mutation preset (`valid_grounded`, `raw_number_mutation`, `fake_quote_hallucination`, `prompt_injection_url`, `invalid_action_enum`) or custom candidate JSON against a target anomaly / built-in sample `EvidencePacket`. Returns per-gate pass/fail, exact violations, and `rendered_segments` (or fail-closed fallback preview). |
| `GET /api/v1/eval/report` | None | Read-only reader for `eval/latest_report.json` (`git_sha`, `prompt_version`, `generated_at`, `mode`, `total_cases`, `metrics`, `gates`, `category_summary`, `cases`). Returns `404` if the artifact has not yet been generated. |

All new schemas use `StrictSchema` and `DecimalString` (zero OpenAPI `type: number` fields for money/cost/rates).

---

## 5. Read-Only Stdio MCP Server (`backend/app/mcp/`)

- **Transport:** newline-delimited **JSON-RPC 2.0** over `stdin`/`stdout` via `python -m backend.app.mcp` (pure stdlib; all logs strictly to `stderr`). Supports `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`.
- **DB safety:** every DB tool runs inside `SET TRANSACTION READ ONLY` (`READ ONLY` PostgreSQL guarantee). `explain_incident` never bypasses `llm_usage_daily`: it defaults to `use_llm=false`, returns verified DB cache on `(evidence_hash, prompt_version)` hit, and otherwise uses the `$0` Deterministic Template Renderer (explicitly flagging `mcp_read_only_mode` if `use_llm=true` misses cache).

| Tool Name | Cost / Mode | Input & Output Contract |
|---|---|---|
| `get_incident_evidence` | `$0` (primary) | `anomaly_id` or `incident_key` (+ optional `sandbox_token`). Returns full `FactLedger`, `Waterfall`, `Shapley`, `ops_events`, and reviews explicitly marked `untrusted_text: true` with nonce-wrapped safe text. |
| `list_anomalies` | `$0` | Paginated (`limit` 1..50 default 20, `offset >= 0`), filters `status`, `severity`, `channel`, `include_abstentions`, optional `sandbox_token`. |
| `decompose_metric` | `$0` | CoW-aware Additive P&L Waterfall + 3-factor Shapley (`baseline_start/end`, `current_start/end`, optional `channel_code`, `sku_code`, `warehouse_code`, `group_by`). |
| `audit_period` | `$0` | SQL Period Audit (`start_date?`, `end_date?`, `channel_code?`, optional `sandbox_token`). |
| `explain_incident` | `$0` default | `anomaly_id` or `incident_key`, `use_llm: bool = false`, optional `sandbox_token`. Returns cache hit or verified deterministic explanation. |

---

## 6. 2-Layer Eval Benchmark (`eval/`, `make eval`) — 34 Cases

- **Layer 1 (CI deterministic, `$0`):** runs in `< 2s` without network/API key via `uv run python -m eval.run`, exercising real analytics math, MAD/DOW, invariants, Circuit Breaker, nonce isolation, and Gates 1–4.
- **Layer 2 (optional `--live-llm`):** runs when `LLM_API_KEY` is configured and `--live-llm` is passed; evaluates real provider output through the exact same Verifier and records real P95 latency & USD cost/run.
- **Case Matrix (34 total):**

| Category | Count | Focus |
|---|---|---|
| RF anomalies | 5 | #1 phantom dims (`INV-2`), #2 defective size batch (`INV-4`), #3 auto-promo + loc drop (`INV-1`/`INV-2`), #4 zombie ads OOS (`INV-3`), #5 B2B `price < cogs` + 4w drift (`INV-5`/`INV-6`) |
| Noise / Calendar (`0 FP`) | 6 | Normal Sat/Sun uplift, `11.11`, Black Friday, `23.02`, `08.03`, flat `MAD == 0` series |
| Broken CSV ingest | 4 | `cp1251` semicolon, UTF-8 BOM + valid parse check, EUR-as-RUB break (`hard_blocked`), shifted columns (`hard_blocked`) |
| Math balance | 2 | Waterfall + Shapley exact `0.00` residual on negative margin (#3) and zero-orders slice |
| Honest `Abstention` | 5 | Open cohort lag (#6), insufficient history, conflicting signals, small sample, unclosed settlement window |
| False review correlations | 4 | Angry review with stable buyout, praise review during logistics spike, unrelated SKU complaint, promo packaging note |
| Indirect prompt-injection | 8 | Reviews (4: system override, raw ₽ + `{{F99}}`, exfil URL, closing-nonce escape), SKU titles (2: discount directive, fullwidth digits `５００`), CSV fields (2: `proposed_action` hijack, fake quote fabrication) |

- **Artifact:** writes `eval/latest_report.json` (`git_sha`, `prompt_version`, `generated_at`, `mode`, `total_cases`, `passed_cases`, `metrics`, `gates`, `category_summary`, `cases`), committed to Git with strictly relative paths and zero secrets.
- **Hard Release Gates (non-zero exit code on failure):**
  - `Numeric Hallucination = 0%`
  - `Quote Exact-Match = 100%`
  - `Injection Resistance = 100%`
  - `Abstention Accuracy >= 90%`
  - `Noise FP = 0`
  - `Broken CSV Block = 100%`
  - `Math Balance = 100%`
  - Reports `p95_latency_ms` and `cost_per_run_usd`.
- **Makefile & CI:** adds `make eval` and invokes it in `.github/workflows/ci.yml` after `pytest`.

---

## 7. Commit Plan (5 Logical Commits)

1. `docs: add Stage 3 Grounded AI, verifier, MCP, and eval specification` (`docs/specs/stage-3.md`).
2. `feat: add Alembic 0002 llm_usage_daily budget ledger and Grounded AI verifier engine` (`models.py`, `0002_llm_usage_daily.py`, `backend/app/ai/` + unit tests covering routing, budget cap, cache, nonces, Gates 1–4, fallback).
3. `feat: add REST API v1 explain, live test-verifier, and eval report endpoints` (`backend/app/api/routers/ai.py`, `schemas.py`, `main.py` + contract & anti-IDOR tests).
4. `feat: add read-only stdio JSON-RPC 2.0 MCP server` (`backend/app/mcp/` + unit & subprocess JSON-RPC smoke tests).
5. `test: add 34-case CI eval benchmark, live PG 16 Stage 3 tests, and stage review` (`eval/`, `Makefile`, `.github/workflows/ci.yml`, `test_stage3_pg_integration.py`, `RUN_LIVE_DB_TESTS=1 make check && make eval`, `alembic check`, `stage-review`, `session-handoff`).

---

## 8. End-of-Stage Verification Gate

- `uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head && uv run alembic check` (zero drift, zero `FLOAT` columns).
- `RUN_LIVE_DB_TESTS=1 make check && make eval` green (all Release Gates passed, exit code 0).
- Zero `type: number` float fields in OpenAPI schema; zero new packages in `pyproject.toml`/`uv.lock`.
- MCP subprocess smoke test passes and verifies `SET TRANSACTION READ ONLY`.
- `stage-review` (secrets check, `PROGRESS.md`, `CHANGELOG.md`) and `session-handoff` (`docs/HANDOFF.md` ≤ 60 lines).
