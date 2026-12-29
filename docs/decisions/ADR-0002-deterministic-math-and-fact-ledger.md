# ADR-0002: Deterministic Analytics Engine (0% LLM), RF Domain Invariants, and Fail-Closed AI Verifier

- **Status:** Accepted
- **Date:** 2026-12-29
- **Deciders:** Principal Backend & Data Architect, Senior RF E-commerce Lead, Staff AI Engineer, Staff Product & Frontend Reviewer

## Context

Naive LLM-over-CSV analytics hallucinates numbers, while naive statistical detectors (`z-score` / `LMDI`) break on Russian e-commerce data:
1. Marketplace profit frequently crosses zero or goes negative during forced promos, fines, or return waves — **LMDI ($\ln(x_1/x_0)$) fails on zeros and negative values**.
2. On 90 days of daily history (~12–13 observations per day of week), out-of-stock periods or sparse fines cause **`MAD = 0`**, producing division-by-zero or false spikes.
3. Order-to-buyout lag on Wildberries/Ozon is **14–21 days**, and a flat `>30%` Circuit Breaker falsely blocks legitimate promo peaks (`11.11`, Black Friday, `23.02`, `08.03`).
4. Regex-based LLM number verifiers break on rounding (`−184 210 ₽` vs `−184 тыс.`), percentages vs percentage points, SKUs, and numbers inside buyer reviews.

## Decisions

### 1. Strict Boundary: 0% LLM on Calculations
All anomaly detection, profit decomposition, loss estimation in ₽, and period audits run **100% deterministically in SQL + Python (`Decimal`)**:
- **Profit decomposition (replaces LMDI):** **Additive P&L Waterfall** across revenue, COGS, channel costs (logistics, storage, commission, fines, DRR, USN+VAT), and `(sku, warehouse)` — reconciles to the exact kopek even on negative margins.
- **Revenue driver decomposition:** **3-factor Shapley decomposition** (`Orders × AOV × Buyout Rate`, $3! = 6$ permutations — symmetric, exact, safe at zero).
- **Statistical anomaly detection:** Day-of-week **Robust MAD** protected by `min_scale_floor`, **IQR fallback** when `MAD == 0`, OOS filtering, and `insufficient_history` flags.
- **6 Deterministic RF Business Invariants (layered over MAD):**
  1. `net_margin < floor` (margin breach / negative unit economics including USN + VAT 5–7%).
  2. `dimensions_delta > 15%` or `logistics_per_unit > 1.35×` (WB phantom dimension re-measurement / Ozon localization collapse).
  3. `core_size_oos + ad_spend > 0` (zombie ads burning budget while core sizes `M/L` are out of stock).
  4. `buyout_cohort_drop > 10 pp` by `SKU × size` (defective batch / sizing mismatch / PVZ swaps).
  5. `price < cogs` / shifted CSV columns / currency (EUR/USD/CNY as RUB) or VAT drop.
  6. `margin_drift_4w < -3 pp` (slow margin erosion invisible to daily z-score, e.g. B2B manager off-list discounts).

### 2. Two-Tier Circuit Breaker on Data Ingest
- **`hard_blocked`:** structural corruption (shifted columns, `price < cogs`, negative price/qty, currency/VAT break) — import is quarantined before entering analytics.
- **`soft_quarantine`:** legitimate-looking volume/price jumps `>30%` cross-checked against an RF promo calendar (`11.11`, Black Friday, `23.02`, `08.03`) — flagged for human confirmation rather than blindly rejected.

### 3. Deterministic-First AI Routing & `FactLedger` + `{{F_id}}` Fail-Closed Verifier
- **Deterministic-First Routing:** if an incident is fully explained by SQL + `ops_events` (e.g. dimension fine, stockout, tariff jump), **LLM is skipped ($0, 0 ms)**.
- **Scoped LLM role:** limited strictly to (1) semantic clustering of unstructured Russian buyer reviews / return tickets + `ops_events` into confirmed root causes OR honest **Abstention (`insufficient_evidence` — «Причина не подтверждена данными»)**, and (2) drafting bounded HITL operational artifacts (WB dimension dispute claim, supplier notice, manager stop-list task).
- **Fail-Closed `FactLedger` Verifier:**
  - The analytics engine builds a `FactLedger` (`F1..Fn`: raw `Decimal`, formatted RUB/%, formula, SQL filter, row count) and quote index (`Q1..Qm`).
  - LLM output is **forbidden from printing raw numeric literals**; it emits only placeholder references (`{{F1}}`) and exact-substring quote spans (`Q_id`).
  - Server-side verifier enforces: (a) **No Raw Numbers** outside valid `{{F_id}}` / entity ID allowlist, (b) **Exact Substring Match** (`NFKC + whitespace` normalized) against DB text, (c) random-nonce delimiters around untrusted review/CSV strings, and (d) strict **`proposed_action` enum allowlist** (`quarantine_import`, `pause_ads_or_cap_bid`, `draft_mp_dimension_dispute`, `draft_price_stoplist_and_task`).
  - On any verification failure (1 retry max), system fails closed to the **Deterministic Template Renderer** (`ai_degraded: true`).
  - In UI, each rendered `{{F_id}}` chip is clickable to inspect its exact formula and SQL lineage.

### 4. LLM Provider Strategy & Zero-Spinner Demo UX
- **VETO on Ollama on VPS** (7 GB disk, CPU-only). Ollama is supported exclusively for local macOS development.
- Production uses a single **OpenAI-compatible client**: **`deepseek-chat` (DeepSeek V3)** as RF-accessible primary (no VPN needed, strong Russian + strict JSON), configurable to **OpenRouter (`qwen-2.5-72b-instruct` / `claude-haiku`)**, plus instant deterministic fallback.
- Demo incidents are pre-cached in PostgreSQL by `(evidence_hash, prompt_version)` for **0 ms load without spinners**; sandbox AI runs asynchronously on button click with IP rate limiting and a DB-enforced daily budget cap (`$0.50`).

### 5. Read-Only MCP Contract & 2-Layer Eval Benchmark (30–35 Cases)
- Read-only stdio JSON-RPC 2.0 MCP server exposes `get_incident_evidence` (primary, `$0`, raw verified `FactLedger` + `EvidencePacket`), `list_anomalies`, `decompose_metric`, `audit_period`, and `explain_incident` (`use_llm=false` / cached by default).
- CI Eval gates: `Numeric Hallucination = 0%`, `Quote Exact-Match = 100%`, `Indirect Prompt Injection Resistance = 100%`, `Abstention Accuracy ≥ 90%`, Shapley/Waterfall balance `Σ == Δ`, `0 FP` on normal weekends/promos. Results render directly in the UI **Eval & Runtime** tab alongside a live `$0` **Test Verifier** button.

## Consequences

- **Positive:** Eliminates numerical hallucinations by construction, models real Russian WB/Ozon/B2B financial failure modes honestly, and provides verifiable proof of AI safety directly in CI and the live UI.
- **Trade-offs:** Requires careful schema modeling for `weekly_settlement` cohorts and `ops_events` in Stage 1, and strict structured prompt engineering for `{{F_id}}` placeholder generation in Stage 3.
