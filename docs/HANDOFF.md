# Agent Handoff State

- **Stage:** PR #1 Merged (`fix/e2e-seller-polish`) + Public GitHub/GHCR Green → Ready for **Stage 5 Part B** (Controlled VPS Deployment to `217.30.10.236` on explicit user go-ahead)
- **Branch / HEAD:** `main` synced with `origin/main` (`https://github.com/4NARCHIS7/anomaly-desk`)
- **Working Tree:** Clean

## Where We Left Off
- All development stages (0–5 Part A), **Mineral Ledger** UI redesign (`15/15` audit bugs closed), Russian `README.md` & repo metadata (`4NARCHIS7/anomaly-desk`), live A-to-Z WB/1C E2E test, and **PR #1** (`https://github.com/4NARCHIS7/anomaly-desk/pull/1`, merge `261a6d3`) are merged on `main`.
- Verified locally & in GitHub Actions: **162/162** live PG 16 tests, **34/34** Eval Release Gates (`p95=2ms`, `$0`), **`109.64 KB` gz** JS+CSS (`<= 120 KB`, `0` CDN, `0` any), `uv run alembic check` clean (`0` FLOAT), and **public** GHCR image `ghcr.io/4narchis7/anomaly-desk:latest` (verified anonymous `HTTP/2 200` manifest pull — no token needed on VPS).
- PR #1 closed all 6 real seller E2E findings: CoW overview dedup + clone audit inheritance, `GET /api/v1/sandboxes/batches` + immediate CSV anomalies in CoW diff, inline RU `413`/`MISSING_REQUIRED_HEADERS` errors at dropzone, honest `90 дн.` empty baseline copy, `sandbox_max_per_ip=3` (global cap `25`), RU warehouse labels/plurals, compact `360px` drawer, and `Roadmap v1.1` in `README.md`.

## Done / Remaining Scope
- [x] Stages 0–4 + Stage 5 Part A + Mineral Ledger Redesign + Russian GitHub Publish + Public GHCR.
- [x] Live WB/1C E2E User Test + PR #1 (`fix/e2e-seller-polish`) merged with green CI & GHCR rebuild.
- [ ] Stage 5 Part B (Explicit User Gate): Controlled SSH deploy to `217.30.10.236` via `deploy/VPS_DEPLOY.md` (zero impact on Meeting Copilot) → verify live URL (`1440px` & `360px`) → PR #2 with live demo URL in `README.md` + GitHub Release `v1.0.0`.

## Decisions Not To Reopen
- Mineral Ledger (`#F4F3EF`, `#FFFFFF` 0 shadows, `#0D4F55`, `Inter tabular-nums` for `₽`, `JetBrains Mono` for IDs/SQL/HMAC) + authentic Telegram Night Preview (`#0E1621`/`#17212B`/`#182533`/`#243447`); zero `#4F46E5`, `IconSparkles`, external CDNs, `FLOAT` money, or banned runtime deps.
- Sandbox quotas: `sandbox_max_per_ip=3`, global `sandbox_max_active=25`, `sandbox_ttl_minutes=60`, `sandbox_max_csv_bytes=2097152`.
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM (`PG 256m + API 192m + Worker 128m`), `127.0.0.1:8088` loopback behind isolated `deploy/Caddyfile.anomalydesk`.
- Workflow preference: when creating new chats via `ConversationService`, create them **empty/idle** (omit `prompt`) so the user can toggle **Turbo** before sending the prompt.

## Prerequisites Needed From User Before VPS Deploy
1. Domain/subdomain (or route) on `217.30.10.236` for `deploy/Caddyfile.anomalydesk`.
2. `.env.prod` choice: `LLM_PROVIDER=disabled` (`$0`) vs DeepSeek/OpenRouter API key, plus optional separate Telegram bot token.

## Immediate Next Step
On explicit user go-ahead for Stage 5 Part B: follow `deploy/VPS_DEPLOY.md` step-by-step on `217.30.10.236` (verify free disk/RAM first, never touch Meeting Copilot), smoke-test live URL (`1440px` & `360px`), and publish live link + GitHub Release `v1.0.0`.
