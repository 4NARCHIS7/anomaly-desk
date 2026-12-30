# Agent Handoff State

- **Stage:** GitHub Published + CI & GHCR Green → Ready for **Stage 5 Part B** (Controlled VPS Deployment to `217.30.10.236` on explicit user go-ahead)
- **Branch / HEAD:** `main` synced with `origin/main` (`https://github.com/4NARCHIS7/anomaly-desk`)
- **Working Tree:** Clean

## Where We Left Off
- Rewrote `README.md` and GitHub repo metadata in Russian for RF e-commerce (`WB`, `Ozon`, `B2B-Опт 1С`) and hh.ru portfolio (`a1bd7bb`), pushed `main` (40+ atomic commits) to `https://github.com/4NARCHIS7/anomaly-desk` with 10 topics.
- Verified GitHub Actions on `a1bd7bb`: **CI** (`Backend Lint, Typecheck, PG 16 Tests & Eval` in 1m34s + `Frontend Typecheck, Vite Build & Bundle/Zero-CDN Gate` in 19s) = **SUCCESS**; **Release Container (GHCR)** (`ghcr.io/4narchis7/anomaly-desk:latest`) = **SUCCESS**.
- Checked anonymous `docker manifest inspect ghcr.io/4narchis7/anomaly-desk:latest` → package is currently **Private** (needs 1-click **Change visibility → Public** at `github.com/users/4NARCHIS7/packages/container/anomaly-desk/settings` before passwordless VPS `docker pull`).

## Done / Remaining Scope
- [x] Stages 0–4: Constitution, ADRs, PG 16 (16 tables, Alembic `0003`, 0 `FLOAT`), 90d RF seed, deterministic analytics, Grounded AI + 4-gate Verifier, stdio MCP, 34-case Eval, `SKIP LOCKED` Outbox worker, ACID HITL, HMAC Webhook Inspector, 2-mode Telegram + SSE, CSV/XLSX/MD export.
- [x] Stage 5 Part A + Mineral Ledger Redesign: 3-screen SPA (`108.63 KB` gz, `-92.5 KB` fonts, 0 CDN, `1440`/`1024`/`360`), Telegram Night Preview, 15/15 audit bugs closed, 100% RU UI/README/messages, Docker/GHCR CI, prod Compose + Caddy kit.
- [x] GitHub Publish: public repo `4NARCHIS7/anomaly-desk`, Russian description & README, green CI (`ci.yml`) & GHCR build (`release.yml`).
- [ ] Stage 5 Part B (Explicit User Gate): Flip GHCR package to Public → controlled SSH deploy to `217.30.10.236` via `deploy/VPS_DEPLOY.md` (zero impact on Meeting Copilot) → add live demo URL PR + `v1.0.0` GitHub Release.

## Decisions Not To Reopen
- Mineral Ledger tokens (`#F4F3EF`, `#FFFFFF` 0 shadows, `#0D4F55` accent, `Inter tabular-nums` for `₽`, `JetBrains Mono` for IDs/SQL/HMAC); zero `#4F46E5`, `IconSparkles`, external CDNs, `FLOAT` money, or banned runtime deps.
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM (`PG 256m + API 192m + Worker 128m`), `127.0.0.1:8088` loopback behind isolated `deploy/Caddyfile.anomalydesk`.

## Blockers / Prerequisites for VPS Deploy
1. Flip GHCR package visibility to **Public** (or provide read-only `read:packages` token on VPS).
2. Confirm domain/subdomain on `217.30.10.236` for Caddy + `.env.prod` choice (`LLM_PROVIDER=disabled` vs DeepSeek/OpenRouter key, optional Telegram bot token).

## Immediate Next Step
On explicit user go-ahead for Stage 5 Part B: follow `deploy/VPS_DEPLOY.md` step-by-step on `217.30.10.236` without touching Meeting Copilot, verify live URL in browser (`1440px` & `360px`), and cut PR #1 with live demo link + GitHub Release `v1.0.0`.
