# Security & Operational Audit (`AUDIT.md`)

Living security and operational checklist for **AnomalyDesk**. Updated as each stage introduces new attack surfaces or controls.

## Threat Model & Hard Controls

| Area | Threat | Control | Target Stage | Status |
|---|---|---|---|---|
| **Secrets Hygiene** | Leakage of LLM API keys, Telegram token, DB password, HMAC secret in Git or logs | `.gitignore` blocks `.env*`; `SecretStr` in `pydantic-settings`; `.agents/hooks/pre_tool_guard.py` blocks staging `.env` or raw keys; CI check | Stage 0 | Implemented |
| **Monetary Integrity** | Floating-point drift or LLM numerical hallucination in P&L reports | PostgreSQL `NUMERIC(14,2)` + Python `Decimal` (zero `FLOAT` verified via `information_schema.columns` & OpenAPI zero-`number` test); 0% LLM math; reconciled Waterfall/Shapley + `FactLedger` SHA-256 hash; `{{F_id}}` Fail-Closed Verifier (Stage 3) | Stage 1–3 | Partial (Stage 1–2 schema, math & `FactLedger` done; Stage 3 Verifier pending) |
| **Indirect Prompt Injection** | Adversarial instructions hidden in WB/Ozon buyer reviews, SKU titles, or uploaded CSV cells | Zero LLM write/SQL tools; random-nonce delimiters around untrusted text; strict `proposed_action` enum allowlist; 8-case adversarial CI eval (`100%` gate) | Stage 3 | Planned |
| **SSRF on Webhooks** | Public demo visitor pointing outgoing webhook to internal VPS/cloud metadata IPs (`127.0.0.1`, `169.254.169.254`, Docker network) | Public demo routes only to built-in local **Webhook Inspector** sink; self-hosted mode enforces `WEBHOOK_ALLOWED_HOSTS` allowlist + private/loopback IP block post-DNS | Stage 4 | Planned |
| **Public Sandbox DoS / Disk Fill** | Bots filling 7 GB VPS disk/RAM via CSV uploads or cross-sandbox IDOR | Copy-on-Write (`sandbox_overrides` CTE, read-only 90d base), hashed token/IP, TTL 60m, max 25 active sandboxes, streaming CSV cutoff at `SANDBOX_MAX_CSV_BYTES + 1` → `413` (0 `python-multipart`), 1 session/IP, strict sandbox ownership anti-IDOR checks on anomalies & batches, cascading TTL GC, Docker log rotation (`10m × 3`) | Stage 1, 2 & 4 | Partial (Stage 1–2 CoW/quotas/streaming/IDOR/GC done; Stage 4 worker loop pending) |
| **LLM Budget Exhaustion** | Public traffic draining API balance | Deterministic-First Routing (`$0` when SQL explains anomaly); pre-cached demo incidents by `(evidence_hash, prompt_version)`; IP rate-limit + DB daily cap (`$0.50`) + template fallback | Stage 3 | Planned |
| **HITL Blast Radius** | Accidental or malicious Telegram click corrupting live marketplace prices/1C | No direct write tokens to WB/Ozon/1C; HITL actions strictly bounded enum (quarantine, ad-pause proposal, dispute draft, stop-list task); optimistic locking (`version`) + immutable `anomaly_audit_log` | Stage 4 | Planned |
| **VPS Neighbor Isolation** | Affecting live Meeting Copilot on `217.30.10.236` | Dedicated Docker Compose project & network, strict `mem_limit` (`≤576 MB` total peak), `max_wal_size=256MB`, zero `npm build`/Ollama on VPS, Caddy route isolation | Stage 0 & 5 | Planned |
| **RF Accessibility (No VPN)** | Blocked assets or slow loads from Russia | Zero external CDN links in frontend; self-hosted `.woff2` fonts; static bundle `<120 KB` gzip | Stage 5 | Planned |

## Audit Log
- **2026-12-29 (Stage 0):** Initial threat model established; `.gitignore`, `.env.example`, `SecretStr` settings policy, and `PreToolUse` safety hook active.
- **2026-12-29 (Stage 1):** Verified 13 PostgreSQL 16 tables with 0 `FLOAT` columns, SHA-256 token + salted IP hashing, 2 MB / 10k row CSV caps, 2-tier Circuit Breaker (`hard_blocked` vs `soft_quarantine` with `staged_rows` cleanup), CoW isolation, and cascading TTL GC across all sandbox child tables (`sandbox_overrides`, `ingest_batches`, `anomalies`, `outbox_jobs`, `webhook_deliveries`).
- **2026-12-29 (Stage 2):** Verified 0 `type: number` float fields across full FastAPI OpenAPI schema, streaming `request.stream()` CSV upload hard cutoff (`413`) without `python-multipart`, anti-IDOR sandbox ownership checks (`404`) on `/api/v1/anomalies/{id}` and `/api/v1/sandboxes/batches/{batch_id}/confirm|reject`, deterministic `FactLedger` SHA-256 hashes, and 0 DB schema drift (`alembic check`).
