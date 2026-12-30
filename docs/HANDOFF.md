# Agent Handoff State

- **Stage:** **v1.0.1 Live in Production** (`Stage 0–5B Complete` + `PR #1`, `PR #2`, `PR #3` Merged + `Release v1.0.1`)
- **Live Demo:** `https://anomalydesk.217-30-10-236.sslip.io` (RF no-VPN, HTTP/2 + HTTP/3 Let's Encrypt TLS, strict same-origin CSP, `0` external CDNs)
- **Branch / HEAD:** `main` synced with `origin/main` (`https://github.com/4NARCHIS7/anomaly-desk`)
- **Working Tree:** Clean

## Where We Left Off
- All 6 stages (`0`–`5B`), Mineral Ledger UI redesign + dark Telegram Night Preview, live WB/1C seller E2E test (`PR #1`), isolated VPS production deployment (`217.30.10.236`), live HTTPS browser acceptance, production hardening (`PR #2`), and **GitHub Release `v1.0.0`** are complete.
- **Production VPS footprint (`/opt/anomalydesk`):** `db` (`37.6 MiB`) + `api` (`72.5 MiB`) + `worker` (`58.3 MiB`) = **`168.4 MiB` RAM** (cap `576 MB`), **`2.7 GB`** free disk on `/` (cap `>= 2.0 GB`), zero impact on neighboring Meeting Copilot stack, `LLM_PROVIDER=disabled` (`$0`), In-App Telegram Night Preview, `SANDBOX_MAX_PER_IP=3`.
- **Verified gates:** `162/162` live PG 16 tests, `21/21` Node 22 frontend unit tests (`node --test`), `34/34` deterministic verifier & analytics CI gates (`no live LLM`, `p95=1–2ms`, `$0`), `109.64 KB` gz JS+CSS (`<= 120 KB`, `0` CDN, `0` any), MIT `LICENSE`, `alembic check` clean (`0` FLOAT), public `ghcr.io/4narchis7/anomaly-desk:latest`, live browser QA (`0` console errors, `0` 4xx/5xx, `0` external origins, `360px` clean, sandbox reset `204`).

## Done / Remaining Scope
- [x] Stages 0–4 + Stage 5A (SPA + Mineral Ledger + Docker/GHCR + Russian README) + PR #1 (6 E2E seller fixes).
- [x] Stage 5B: VPS deploy (`https://anomalydesk.217-30-10-236.sslip.io`), live browser QA, worker heartbeat healthcheck & Caddyfile `delete sandbox_token` fix, PR #2, repo homepage, and GitHub Release `v1.0.0`.
- [ ] Optional v1.1 Backlog (future): native WB/Ozon `.xlsx` auto-mapper, custom SKU sandbox onboarding, self-hosted configurable invariant thresholds, optional custom domain swap or DeepSeek/Telegram live keys.

## Decisions Not To Reopen
- Mineral Ledger (`#F4F3EF`, `#FFFFFF` 0 shadows, `#0D4F55`, `Inter tabular-nums`, `JetBrains Mono`) + Telegram Night Preview; zero `#4F46E5`, `IconSparkles`, external CDNs, `FLOAT` money, or banned runtime deps.
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM, `127.0.0.1:8088`, isolated `anomalydesk-prod` stack; never touch neighboring Meeting Copilot deployment.
- Workflow preference: create new chats **empty/idle** (omit `prompt`) so the user can toggle **Turbo** first.

## Immediate Next Step
Project `v1.0.0` is shipped and portfolio-ready (`https://anomalydesk.217-30-10-236.sslip.io` + `https://github.com/4NARCHIS7/anomaly-desk`). Start a new feature branch whenever picking up an item from `Roadmap v1.1`.
