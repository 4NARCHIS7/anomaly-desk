# AGENTS.md — AnomalyDesk Constitution

Original full-stack project: **AnomalyDesk** (`anomaly-desk`) — business metrics control center, deterministic anomaly investigation, and safe HITL approval for Russian e-commerce (`WB`, `Ozon`) and `B2B-Опт (1С)`.

## Quick Commands (Run Before Every Commit)
```bash
uv sync --group dev             # Install/sync Python 3.12 dependencies
make check                      # Run ruff check, ruff format --check, mypy, pytest
uv run ruff check .             # Lint
uv run ruff format --check .    # Format check
uv run mypy backend eval        # Strict type check
uv run pytest -q                # Unit & integration tests
docker compose up -d db         # Start tuned local PostgreSQL 16
```

## Session Start & Handoff Protocol
1. Always read `docs/HANDOFF.md` and `docs/PROGRESS.md` before making changes.
2. Read relevant ADRs in `docs/decisions/` before touching architecture, math, DB, or AI.
3. Keep each chat focused on **one stage**. Before closing a chat or when context exceeds ~65%, invoke the `session-handoff` skill to overwrite `docs/HANDOFF.md` (≤ 60 lines).
4. Before finishing a stage, invoke the `stage-review` skill (`make check`, secrets check, update `docs/PROGRESS.md` & `CHANGELOG.md`).

## Non-Negotiable Architecture & Hard VETOs
See `docs/decisions/ADR-0001-architecture-and-vps-budget.md` and `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`.

### Always
- **0% LLM on numbers:** all anomaly detection, decomposition, loss totals, and audits run strictly in SQL + Python (`NUMERIC(14,2)` / `Decimal`).
- **PostgreSQL 16 + Alembic + `FOR UPDATE SKIP LOCKED` + Transactional Outbox** for persistence, HITL state machine (`version` optimistic locking), and background worker.
- **Additive P&L Waterfall + 3-factor Shapley** (`Orders × AOV × Buyout`) + Robust MAD/DOW (with `MAD=0` floor/IQR fallback & OOS exclusion) + **6 RF business invariants**.
- **Two-contour accounting:** `daily_ops` (estimated) vs `weekly_settlement` (settled, 14–21d buyout cohort lag) + `ops_events` changelog in a `Channel-Agnostic Ledger` (`WB`, `Ozon`, `B2B-Опт`).
- **Copy-on-Write sandbox:** read-only 90-day base + `sandbox_overrides` merged via SQL CTE with TTL and quotas.
- **Deterministic-First AI & Fail-Closed Verifier:** LLM emits `{{F_id}}` placeholders + `exact_substring` quotes (`Q_id`) + strict `proposed_action` enum; code substitutes numbers from `FactLedger`. Support honest `Abstention` (`insufficient_evidence`).
- **Small logical commits** (`chore:`, `docs:`, `feat:`, `fix:`, `test:`, `ci:`) with green `make check`.

### Ask First
- Changing database schema contracts after Stage 1, adding new third-party dependencies, changing VPS/Caddy deployment configuration, or touching live production infrastructure.

### Never (Hard VETOs)
- **NEVER** use `FLOAT` for money (strictly `NUMERIC(14,2)` / `Decimal`).
- **NEVER** use `LMDI` for profit decomposition (breaks on zeros and negative margins).
- **NEVER** add `Celery`, `Redis`, `RabbitMQ`, `SQLite`, `DuckDB`, `pandas`, or `scipy` to production runtime.
- **NEVER** run `Ollama` or `npm build` on the 7 GB VPS (Ollama = local macOS dev only; frontend/Docker builds = GitHub Actions → GHCR only).
- **NEVER** allow arbitrary user-supplied webhook URLs in public demo (SSRF risk — use built-in HMAC Webhook Inspector; self-hosted uses explicit allowlist + private IP DNS block).
- **NEVER** add external CDN links (fonts, JS, CSS) to frontend (must work in RF without VPN, 0 external CDNs).
- **NEVER** commit `.env`, API keys, bot tokens, or touch the neighboring `Meeting Copilot` deployment on VPS.
- **NEVER** implement auto-write price tokens to WB/Ozon/1C from Telegram (HITL uses bounded blast-radius enum actions only).

## Repository Map
- `backend/app/` — FastAPI app, domain logic, analytics engine, worker, AI/verifier, MCP
- `backend/tests/` — pytest unit & integration suites
- `eval/` — 30–35 case deterministic + LLM/security eval harness (Stage 3)
- `frontend/` — React + TS + Vite + Tailwind v4 static SPA, 3 screens, 360px (Stage 5)
- `docs/decisions/` — Architecture Decision Records (`ADR-*.md`)
- `docs/PROGRESS.md` — Stage 0–5 roadmap and completion ledger
- `docs/HANDOFF.md` — Dynamic single-page session handoff checkpoint
- `.agents/` — Workspace skills (`session-handoff`, `stage-review`) and lifecycle hooks
