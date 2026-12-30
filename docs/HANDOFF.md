# Agent Handoff State

- **Stage:** PR #1 Merged (`fix/e2e-seller-polish`) + CI & GHCR Green → Ready for **Stage 5 Part B** (Controlled VPS Deployment to `217.30.10.236` on explicit user go-ahead)
- **Branch / HEAD:** `main` synced with `origin/main` (PR #1 merge `261a6d3` + docs update)
- **Working Tree:** Clean

## Where We Left Off
- Merged **PR #1** (`https://github.com/4NARCHIS7/anomaly-desk/pull/1`, 3 atomic commits: `490ee6d`, `dd6204d`, `6b5c6db`) closing all 6 real seller UX/logic bugs from live E2E testing with **0 new deps** and **0 new DB migrations**:
  1. CoW deduplication in `GET /api/v1/overview` + base `Регистрация → Новый` audit trail inheritance on CoW clone (`backend/app/hitl/service.py`).
  2. Persisted `GET /api/v1/sandboxes/batches` + regenerated `frontend/src/api/schema.d.ts`, `SandboxScreen` hydration, immediate CSV anomalies in `CoW-дифф`, and live header incident badge sync.
  3. Russian `413` (`2 МБ`) / `MISSING_REQUIRED_HEADERS` (found headers + `дата, артикул, размер, склад, заказы, цена`) rendered inline inside the CSV dropzone card; honest `90 дн.` empty-baseline copy; `sandbox_max_per_ip=3` (global cap `25`); Russian warehouse names, pluralizations, compact `360px` drawer header, and `Roadmap v1.1` in `README.md`.
- Verified locally & in GitHub Actions: **162/162** live PG 16 pytest, **34/34** Eval gates (`p95=2ms`, `$0`), **`109.64 KB` gz** (`<= 120 KB`, `0` CDN, `0` any), clean `uv run alembic check` (`0` FLOAT), and rebuilt `ghcr.io/4narchis7/anomaly-desk:latest`.

## Done / Remaining Scope
- [x] Stages 0–4 + Stage 5 Part A + Mineral Ledger Redesign + GitHub Publish (`4NARCHIS7/anomaly-desk`).
- [x] PR #1 (`fix/e2e-seller-polish`): all 6 live E2E seller bugs fixed, regression-tested, merged to `main`, CI + GHCR rebuilt.
- [ ] Stage 5 Part B (Explicit User Gate): Flip GHCR package to Public → controlled SSH deploy to `217.30.10.236` via `deploy/VPS_DEPLOY.md` (zero impact on Meeting Copilot) → add live demo URL & tag `v1.0.0` GitHub Release.

## Decisions Not To Reopen
- Mineral Ledger tokens (`#F4F3EF`, `#FFFFFF` 0 shadows, `#0D4F55` accent, `Inter tabular-nums` for `₽`, `JetBrains Mono` for IDs/SQL/HMAC); zero `#4F46E5`, `IconSparkles`, external CDNs, `FLOAT` money, or banned runtime deps.
- Sandbox quotas: `sandbox_max_per_ip=3`, global `sandbox_max_active=25`, `sandbox_ttl_minutes=60`, `sandbox_max_csv_bytes=2097152`.
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM (`PG 256m + API 192m + Worker 128m`), `127.0.0.1:8088` loopback behind isolated `deploy/Caddyfile.anomalydesk`.

## Blockers / Known Gaps
1. Flip GHCR package visibility to **Public** (or provide read-only `read:packages` token on VPS) before passwordless `docker pull`.
2. Confirm domain/subdomain on `217.30.10.236` for Caddy + `.env.prod` choice (`LLM_PROVIDER=disabled` vs DeepSeek/OpenRouter key, optional Telegram bot token).

## Immediate Next Step
On explicit user go-ahead for Stage 5 Part B: follow `deploy/VPS_DEPLOY.md` step-by-step on `217.30.10.236` without touching Meeting Copilot, verify live URL at `1440px` & `360px`, and publish GitHub Release `v1.0.0`.
