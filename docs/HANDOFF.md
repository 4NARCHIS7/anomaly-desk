# Agent Handoff State

- **Stage:** **v1.0.2 Hardening Release** (`Stage 0–5B` + `PR #1`..`PR #4` + `Release v1.0.2`)
- **Live Demo:** `https://anomalydesk.217-30-10-236.sslip.io` (RF no-VPN, HTTP/2 + HTTP/3 Let's Encrypt TLS, strict same-origin CSP, `0` external CDNs)
- **Branch / HEAD:** `fix/v1.0.2-audit-p1-hardening` → merging to `main` (`https://github.com/4NARCHIS7/anomaly-desk`)
- **Working Tree:** Clean upon PR #4 merge

## Where We Left Off
- Closed **all 20 P1-A + 4 P1-B findings** from the independent 360° audit (`full_audit_v1.0.1.md`) across 5 logical commits with **`0` new DB migrations** (`0003_stage4_hitl_integrations`, `alembic check` clean), **`0` new runtime deps**, **`0` FLOAT**, and **`0` external CDNs**.
- Key fixes: DoS date caps (`422`), `uvicorn --no-access-log`, fail-closed `WEBHOOK_HMAC_SECRET`, repo Caddyfile HSTS + TG secret scrub, CI-gated `release.yml`, hardened spreadsheet exports, IP-pinned port-`{443}` webhooks (`3s` async DNS), Verifier pre-NFKC Roman/`Cf`/`.рф`, `prompts.py` `Cf`/unclosed tags, one-time TG `/start`, CoW NULL coalescing + DB-aligned CSV + streaming outside DB pool (`408`), SHA-256 HITL idempotency + replay `409`, advisory-locked quotas, deadlock-free `sandboxes → ingest_batches` + separate batched GC, lease-fenced worker + `half_open_probe_in_flight` release + SSE close on delete, read-only MCP `touch=False` + SQL pushdown + bounded stdin, honest `INV-4` (`−76 416.19 ₽`, `2026-11-30..2026-12-13`) & `INV-6` (`−42 325.12 ₽`, merged `−53 945.12 ₽`) + `INV-1`/`INV-2`/`size_code` dedup, calibrated `38/38` Eval gates, responsive/A11y SPA + `<ErrorBoundary>` + `tsconfig.test.json`.
- **Verified gates:** `181/181` live PG 16 tests, `25/25` Node 22 frontend tests (`tsc` on `src` + `tests`), `38/38` deterministic Eval gates (`p95=2ms`, `$0`, `raw_llm_pass_rate` split in `--live-llm`), `111.57 KB` gz JS+CSS (`<= 120 KB`, `0` CDN, `0` any), version `1.0.2` synced everywhere.

## Done / Remaining Scope
- [x] Stages 0–5B + PR #1 (E2E seller polish) + PR #2 (VPS prod & `v1.0.0`) + PR #3 (MIT & FE tests `v1.0.1`) + **PR #4 (360° Audit P1-A/B hardening `v1.0.2`)**.
- [ ] P2 Backlog (future): migration `0004` FK/partial indexes + `BIGINT total_upload_bytes`, `docker-compose.prod.yml` container hardening + VPS `pg_dump`/disk cron, WCAG AA contrast & `44px` touch polish, GitHub Actions SHA pinning, `Roadmap v1.1` features.

## Decisions Not To Reopen
- Mineral Ledger (`#F4F3EF`, `#FFFFFF` 0 shadows, `#0D4F55`, `Inter tabular-nums`, `JetBrains Mono`) + Telegram Night Preview; zero `#4F46E5`, `IconSparkles`, external CDNs, `FLOAT` money, or banned runtime deps.
- VPS hard caps: `≤0.8 GB` disk, `≤576 MB` peak RAM, `127.0.0.1:8088`, isolated `anomalydesk-prod` stack; never touch neighboring Meeting Copilot deployment or its Caddy container.
- Workflow preference: user switched chats to **Turbo** mode.

## Immediate Next Step
Verify live HTTPS prod (`version: "1.0.2"`, honest `INV-4`/`INV-6`, `active_sandboxes_count: 0`), then optionally tackle P2 backlog (`0004` indexes, backup cron, WCAG AA polish) or `Roadmap v1.1`.
