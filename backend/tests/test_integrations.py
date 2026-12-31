"""Unit tests for HMAC webhook signing, SSRF IPv4/IPv6 guards, Telegram HITL, and SSE hub."""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from backend.app.api.deps import get_db_session
from backend.app.config import Settings
from backend.app.domain.enums import AnomalyStatus, ProposedAction
from backend.app.integrations.sse import SseCapacityError, SseHub
from backend.app.integrations.telegram import (
    BLAST_RADIUS_NOTICE_RU,
    build_telegram_card,
    build_telegram_inline_keyboard,
    encode_callback_data,
    parse_callback_data,
    verify_webhook_secret_token,
)
from backend.app.integrations.webhooks import (
    WebhookSecurityError,
    canonical_webhook_body,
    is_forbidden_ip,
    sign_webhook_payload,
    validate_allowlisted_url,
    verify_webhook_signature,
)
from backend.app.main import create_app
from backend.app.models import Anomaly


def test_hmac_sha256_sign_and_verify_tamper_resistance() -> None:
    body = canonical_webhook_body({"event_type": "anomaly.approved", "amount": "-184210.00"})
    sig = sign_webhook_payload(secret="top-secret", timestamp=1735500000, body_bytes=body)
    assert sig.startswith("sha256=")
    assert len(sig) == len("sha256=") + 64
    assert verify_webhook_signature(
        secret="top-secret",
        timestamp=1735500000,
        body_bytes=body,
        signature_header=sig,
    )
    assert not verify_webhook_signature(
        secret="wrong-secret",
        timestamp=1735500000,
        body_bytes=body,
        signature_header=sig,
    )
    assert not verify_webhook_signature(
        secret="top-secret",
        timestamp=1735500001,
        body_bytes=body,
        signature_header=sig,
    )


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "127.0.0.2",
        "169.254.169.254",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.10",
        "100.64.0.1",
        "0.0.0.0",
        "::1",
        "::",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:10.0.0.5",
    ],
)
def test_ssrf_forbidden_ips_blocked_ipv4_ipv6_and_mapped(ip: str) -> None:
    assert is_forbidden_ip(ip) is True


@pytest.mark.parametrize(
    "public_ip", ["93.184.216.34", "1.1.1.1", "2606:2800:220:1:248:1893:25c8:1946"]
)
def test_ssrf_allows_globally_routable_public_ips(public_ip: str) -> None:
    assert is_forbidden_ip(public_ip) is False


def test_ssrf_validate_allowlisted_url_guards() -> None:
    # 1. Empty allowlist always fails (public demo default)
    with pytest.raises(WebhookSecurityError):
        validate_allowlisted_url(
            "https://hooks.example.com/in",
            allowed_hosts=(),
            resolver=lambda _h, _p: ["93.184.216.34"],
        )

    # 2. Non-allowlisted host & suffix bypass rejected
    for bad_url in (
        "https://evil.example.com/hook",
        "https://evil-hooks.example.com/hook",
        "http://hooks.example.com/hook",
        "https://user:pass@hooks.example.com/hook",
    ):
        with pytest.raises(WebhookSecurityError):
            validate_allowlisted_url(
                bad_url,
                allowed_hosts=("hooks.example.com",),
                resolver=lambda _h, _p: ["93.184.216.34"],
            )

    # 3. DNS resolving to private / metadata / loopback IPv4 or IPv6 rejected (even mixed)
    for bad_dns in (
        ["127.0.0.1"],
        ["169.254.169.254"],
        ["::1"],
        ["::ffff:169.254.169.254"],
        ["93.184.216.34", "10.0.0.2"],
    ):
        with pytest.raises(WebhookSecurityError):
            validate_allowlisted_url(
                "https://hooks.example.com/hook",
                allowed_hosts=("hooks.example.com",),
                resolver=lambda _h, _p, ips=bad_dns: ips,  # type: ignore[misc]
            )

    # 4. Valid allowlisted HTTPS host resolving strictly to public IP passes
    ok_url, ips = validate_allowlisted_url(
        "https://hooks.example.com/hook",
        allowed_hosts=("hooks.example.com",),
        resolver=lambda _h, _p: ["93.184.216.34"],
    )
    assert ok_url == "https://hooks.example.com/hook"
    assert ips == ["93.184.216.34"]


def test_telegram_card_callback_budget_and_abstention_safety() -> None:
    anom_normal = Anomaly(
        id=uuid.uuid4(),
        sandbox_id=uuid.uuid4(),
        incident_key="inc_dims",
        title_ru="Фантомные габариты на WB Коледино",
        anomaly_kind="phantom_dimensions",
        invariant_code="INV-2",
        severity="critical",
        status=AnomalyStatus.NEW.value,
        proposed_action=ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value,
        channel_id=1,
        period_start=date(2026, 12, 14),
        period_end=date(2026, 12, 27),
        estimated_impact_rub=Decimal("-245100.00"),
        is_abstention=False,
        fact_ledger_json={
            "facts": [
                {
                    "id": "F1",
                    "metric": "estimated_impact_rub",
                    "formatted_ru": "\u2212245\u00a0100,00\u00a0₽",
                }
            ]
        },
        version=1,
    )
    card = build_telegram_card(anom_normal, channel_code="wb", sku_code="NT-JK-001")
    assert "\u2212245\u00a0100,00\u00a0₽" in card.card_text_ru
    assert BLAST_RADIUS_NOTICE_RU in card.card_text_ru
    assert any(b.target_status == "approved" and not b.disabled for b in card.buttons)
    for btn in card.buttons:
        assert len(btn.callback_data.encode("utf-8")) <= 64
        parsed = parse_callback_data(btn.callback_data)
        assert parsed == (anom_normal.id, 1, AnomalyStatus(btn.target_status))

    # Abstained incident MUST disable approve in preview and omit approve from live inline keyboard
    anom_abstain = Anomaly(
        id=uuid.uuid4(),
        sandbox_id=uuid.uuid4(),
        incident_key="inc_abstain",
        title_ru="Открытая когорта выкупа",
        anomaly_kind="cohort_lag_abstention",
        invariant_code="ABSTAIN",
        severity="info",
        status=AnomalyStatus.ABSTAINED.value,
        proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE.value,
        channel_id=1,
        period_start=date(2026, 12, 20),
        period_end=date(2026, 12, 27),
        estimated_impact_rub=None,
        is_abstention=True,
        version=1,
    )
    abstain_card = build_telegram_card(anom_abstain, channel_code="wb")
    assert all(b.disabled for b in abstain_card.buttons if b.target_status == "approved")
    kb = build_telegram_inline_keyboard(abstain_card)
    flat_cb = [btn["callback_data"] for row in kb["inline_keyboard"] for btn in row]
    assert not any(cb.endswith(":a") for cb in flat_cb)
    assert encode_callback_data(anom_abstain.id, 1, AnomalyStatus.DISMISSED) in flat_cb


def test_telegram_webhook_secret_verification() -> None:
    prod_no_secret = Settings(
        app_env="production",
        telegram_webhook_secret=SecretStr(""),
        webhook_hmac_secret=SecretStr("prod-test-hmac-secret-32-bytes!!"),
    )
    assert verify_webhook_secret_token(provided_header="anything", settings=prod_no_secret) is False

    with_secret = Settings(
        app_env="production",
        telegram_webhook_secret=SecretStr("sec-123"),
        webhook_hmac_secret=SecretStr("prod-test-hmac-secret-32-bytes!!"),
    )
    assert verify_webhook_secret_token(provided_header="sec-123", settings=with_secret) is True
    assert verify_webhook_secret_token(provided_header="wrong", settings=with_secret) is False
    assert verify_webhook_secret_token(provided_header=None, settings=with_secret) is False

    # Fail-closed WEBHOOK_HMAC_SECRET in production (P1-3)
    for bad_hmac in ("", "   ", "dev-only-webhook-secret"):
        with pytest.raises(ValueError, match="WEBHOOK_HMAC_SECRET"):
            Settings(app_env="production", webhook_hmac_secret=SecretStr(bad_hmac))


def test_ssrf_port_control_chars_and_ip_pinning() -> None:
    from backend.app.integrations.webhooks import _build_pinned_request_target

    for bad_url in (
        "https://hooks.example.com:8443/hook",
        "https://hooks.example.com:22/hook",
        "https://hooks.example.com/hook\r\nX-Injected: 1",
        "https://hooks.example.com/hook\x00",
        "https://hooks.example.com/a b",
    ):
        with pytest.raises(WebhookSecurityError):
            validate_allowlisted_url(
                bad_url,
                allowed_hosts=("hooks.example.com",),
                resolver=lambda _h, _p: ["93.184.216.34"],
            )

    pinned_url, host_hdr, sni_host = _build_pinned_request_target(
        "https://hooks.example.com/in?a=1", "93.184.216.34"
    )
    assert pinned_url == "https://93.184.216.34:443/in?a=1"
    assert host_hdr == "hooks.example.com"
    assert sni_host == "hooks.example.com"

    pinned_v6, host_v6, sni_v6 = _build_pinned_request_target(
        "https://hooks.example.com/in", "2606:2800:220:1:248:1893:25c8:1946"
    )
    assert pinned_v6 == "https://[2606:2800:220:1:248:1893:25c8:1946]:443/in"
    assert host_v6 == "hooks.example.com"
    assert sni_v6 == "hooks.example.com"


def test_sse_hub_strictly_isolates_sandboxes_and_enforces_capacity() -> None:
    hub = SseHub(max_connections=4, max_per_sandbox=2)
    sbx_a = uuid.uuid4()
    sbx_b = uuid.uuid4()

    qa1 = hub.subscribe(sbx_a)
    qa2 = hub.subscribe(sbx_a)
    qb1 = hub.subscribe(sbx_b)

    with pytest.raises(SseCapacityError):
        hub.subscribe(sbx_a)

    payload_a = json.dumps({"event": "hitl.updated", "sandbox_id": str(sbx_a), "data": {"v": 2}})
    delivered = hub.publish_raw(payload_a)
    assert delivered == 2
    assert not qa1.empty()
    assert not qa2.empty()
    assert qb1.empty()

    frame = qa1.get_nowait()
    assert "event: hitl.updated" in frame
    assert str(sbx_a) in frame

    hub.unsubscribe(sbx_a, qa1)
    hub.unsubscribe(sbx_a, qa2)
    hub.unsubscribe(sbx_b, qb1)
    assert hub.active_connections == 0


@pytest.mark.asyncio
async def test_telegram_webhook_route_rejects_bad_secret_with_403() -> None:
    cfg = Settings(app_env="test", telegram_webhook_secret=SecretStr("expected-secret"))
    app = create_app(cfg)

    async def _fake_session() -> object:
        yield None

    app.dependency_overrides[get_db_session] = _fake_session

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        resp_missing = await client.post("/api/v1/integrations/telegram/webhook", json={})
        assert resp_missing.status_code == 403

        resp_bad = await client.post(
            "/api/v1/integrations/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            json={},
        )
        assert resp_bad.status_code == 403

        resp_ok = await client.post(
            "/api/v1/integrations/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "expected-secret"},
            json={},
        )
        assert resp_ok.status_code == 200
        assert resp_ok.json()["handled"] == "ignored"
