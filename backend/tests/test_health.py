"""Stage 0 tests: health/readiness endpoints, settings secret masking, and workspace hooks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from backend.app import APP_NAME, APP_VERSION
from backend.app.config import Settings
from backend.app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


async def test_health_liveness_returns_ok() -> None:
    app = create_app(settings=Settings(app_env="test"))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": APP_NAME,
        "version": APP_VERSION,
        "env": "test",
    }


async def test_health_ready_returns_200_when_db_connected() -> None:
    async def _ok_probe() -> bool:
        return True

    app = create_app(settings=Settings(app_env="test"), db_probe=_ok_probe)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": APP_NAME,
        "version": APP_VERSION,
        "database": "connected",
    }


async def test_health_ready_returns_503_when_db_unavailable() -> None:
    async def _down_probe() -> bool:
        return False

    app = create_app(settings=Settings(app_env="test"), db_probe=_down_probe)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "service": APP_NAME,
        "version": APP_VERSION,
        "database": "unavailable",
    }


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_DB_TESTS") != "1",
    reason="Set RUN_LIVE_DB_TESTS=1 with running PostgreSQL 16 to verify live readiness probe.",
)
async def test_health_ready_live_postgresql() -> None:
    app = create_app(settings=Settings(app_env="test"))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["database"] == "connected"


def test_settings_mask_secrets_and_use_decimal_budget() -> None:
    cfg = Settings(
        app_env="test",
        database_url=SecretStr("postgresql+psycopg://user:super_secret_pw@localhost/db"),
        llm_api_key=SecretStr("sk-test-secret-value-1234567890"),
        telegram_bot_token=SecretStr("123456:ABC-DEF-secret-token"),
        webhook_hmac_secret=SecretStr("hmac-top-secret-key"),
        webhook_allowed_hosts="hooks.bitrix24.ru, api.moysklad.ru ",
    )

    rendered = f"{cfg!r} {cfg!s}"
    assert "super_secret_pw" not in rendered
    assert "sk-test-secret-value" not in rendered
    assert "ABC-DEF-secret-token" not in rendered
    assert "hmac-top-secret-key" not in rendered
    assert isinstance(cfg.llm_daily_budget_usd, Decimal)
    assert cfg.allowed_webhook_host_list == ("hooks.bitrix24.ru", "api.moysklad.ru")


@pytest.mark.parametrize(
    ("command", "expected_decision"),
    [
        ("uv run pytest -q", "allow"),
        ("git add .env.example", "allow"),
        ("git add .env", "deny"),
        ("git push --force origin main", "deny"),
        ("git reset --hard HEAD~1", "deny"),
        ("docker restart meeting-copilot", "deny"),
        ("curl -H 'Authorization: Bearer sk-or-v1-abc123'", "deny"),
    ],
)
def test_pre_tool_guard_hook(command: str, expected_decision: str) -> None:
    hook = REPO_ROOT / ".agents" / "hooks" / "pre_tool_guard.py"
    payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": command}}})
    proc = subprocess.run(
        [sys.executable, str(hook)],
        input=payload,
        text=True,
        capture_output=True,
        check=True,
    )
    output = json.loads(proc.stdout)
    assert output["decision"] == expected_decision


def test_session_start_hook_outputs_valid_schema() -> None:
    hook = REPO_ROOT / ".agents" / "hooks" / "session_start.py"
    payload = json.dumps({"cwd": str(REPO_ROOT)})
    proc = subprocess.run(
        [sys.executable, str(hook)],
        input=payload,
        text=True,
        capture_output=True,
        check=True,
    )
    output = json.loads(proc.stdout)
    assert "injectSteps" in output
    assert len(output["injectSteps"]) == 1
    msg = output["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[AnomalyDesk SessionStart Briefing]" in msg
    assert "docs/HANDOFF.md" in msg
