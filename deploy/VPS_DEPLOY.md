# AnomalyDesk — Controlled VPS Deployment Runbook (`217.30.10.236`)

> **Hard Safety Rules (ADR-0001):**
> - **NEVER** modify, stop, or prune the neighboring **Meeting Copilot** stack or its Caddy block.
> - **NEVER** install Node.js, run `npm build`, or run `Ollama` on the 7 GB VPS.
> - Pull only the pre-built multi-stage image from **GHCR** (`<= 0.8 GB` total disk, `<= 576 MB` peak RAM).

---

## 1. Pre-Flight Check (Before Pulling Anything)

```bash
# Verify free disk (require >= 2.0 GB free) and free RAM (require >= 700 MB available)
df -h /
free -m
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
# Confirm port 127.0.0.1:8088 is unused
ss -tlnp | grep 8088 || echo "Port 8088 is free"
```

## 2. Create Isolated App Directory & Secrets

```bash
sudo mkdir -p /opt/anomalydesk /var/log/caddy
sudo chown "$USER:$USER" /opt/anomalydesk
cd /opt/anomalydesk

# Copy docker-compose.prod.yml and deploy/Caddyfile.anomalydesk from repository
# Create .env.prod (chmod 600, NEVER commit to Git)
cat <<'EOF' > .env.prod
ANOMALYDESK_IMAGE=ghcr.io/<github-owner>/anomaly-desk:latest
POSTGRES_DB=anomalydesk
POSTGRES_USER=anomalydesk
POSTGRES_PASSWORD=<generate-strong-32-char-secret>
WEBHOOK_HMAC_SECRET=<generate-strong-32-char-secret>
WEBHOOK_ALLOWED_HOSTS=
APP_LOG_LEVEL=INFO
LLM_PROVIDER=disabled
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
LLM_API_KEY=
LLM_DAILY_BUDGET_USD=0.50
TELEGRAM_BOT_TOKEN=
TELEGRAM_BOT_USERNAME=
TELEGRAM_WEBHOOK_SECRET=
SANDBOX_TTL_MINUTES=60
SANDBOX_MAX_PER_IP=3
SANDBOX_MAX_ACTIVE=25
EOF
chmod 600 .env.prod
```

*(Note: Leaving `LLM_API_KEY=""` runs cleanly in Deterministic-First + Pre-warmed Cache mode at `$0`; leaving `TELEGRAM_BOT_TOKEN=""` activates In-App Telegram Preview mode automatically.)*

## 3. Pull Image, Run Idempotent Bootstrap & Start Stack

```bash
cd /opt/anomalydesk

# Pull pre-built image from GHCR (if private repo, run `docker login ghcr.io` first)
docker compose -f docker-compose.prod.yml --env-file .env.prod pull

# Start PostgreSQL 16 first and wait until healthy
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d db

# Idempotent first-run initialization:
# Alembic migrations + 90-day RF seed + analytics scan + pre-warmed AI cache
docker compose -f docker-compose.prod.yml --env-file .env.prod --profile init run --rm -T init
# Equivalent explicit one-liner:
# docker compose -f docker-compose.prod.yml --env-file .env.prod run --rm api sh -c \
#   "alembic upgrade head && python -m backend.app.seed && python -m backend.app.analytics && python -m backend.app.ai"

# Start API (192m) and Outbox Worker (128m)
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d api worker
```

## 4. Wire Isolated Caddy Block (Without Touching Meeting Copilot)

```bash
# Edit hostname in deploy/Caddyfile.anomalydesk first, then install as separate drop-in
sudo mkdir -p /etc/caddy/sites-enabled
sudo cp /opt/anomalydesk/Caddyfile.anomalydesk /etc/caddy/sites-enabled/anomalydesk.caddy

# Ensure /etc/caddy/Caddyfile has: import /etc/caddy/sites-enabled/*.caddy
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

## 5. Production Smoke Verification

```bash
# Local loopback health & readiness (must return database: connected)
curl -fsS http://127.0.0.1:8088/health/ready
curl -fsS http://127.0.0.1:8088/api/v1/runtime/status | head -c 400
curl -fsS http://127.0.0.1:8088/api/v1/eval/report | head -c 250

# Confirm container memory footprint stays well within 576 MB cap
docker stats --no-stream anomalydesk-prod-db anomalydesk-prod-api anomalydesk-prod-worker

# Confirm ?sandbox_token= is scrubbed from /var/log/caddy/anomalydesk-access.log
grep -c "sandbox_token" /var/log/caddy/anomalydesk-access.log || echo "0 token leaks"
```

## 6. Clean Rollback

```bash
cd /opt/anomalydesk
# Pin ANOMALYDESK_IMAGE in .env.prod to previous sha-<commit> tag, then:
docker compose -f docker-compose.prod.yml --env-file .env.prod pull api worker
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d api worker
```
