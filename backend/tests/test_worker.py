"""Unit tests for OutboxWorker exponential backoff and per-sandbox CB target routing."""

from __future__ import annotations

import uuid

from backend.app.domain.enums import OutboxJobType, WebhookTargetMode
from backend.app.models import OutboxJob
from backend.app.worker.circuit_breaker import (
    TELEGRAM_BOT_CB_KEY,
    WEBHOOK_ALLOWLISTED_CB_KEY,
    inspector_cb_key,
)
from backend.app.worker.outbox import compute_backoff_seconds
from backend.app.worker.runner import resolve_cb_target


def test_exponential_backoff_progression_and_cap() -> None:
    assert compute_backoff_seconds(1, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 2.0
    assert compute_backoff_seconds(2, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 4.0
    assert compute_backoff_seconds(3, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 8.0
    assert compute_backoff_seconds(4, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 16.0
    assert compute_backoff_seconds(5, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 30.0
    assert compute_backoff_seconds(9, base_seconds=2.0, cap_seconds=30.0, jitter=False) == 30.0

    # With jitter enabled, stays within [base, base + min(1.0, base*0.15)]
    with_j = compute_backoff_seconds(2, base_seconds=2.0, cap_seconds=30.0, jitter=True)
    assert 4.0 <= with_j <= 4.6


def test_cb_target_key_isolates_per_sandbox_inspector_and_keeps_global_external_targets() -> None:
    sbx_a = uuid.uuid4()
    sbx_b = uuid.uuid4()

    job_insp_a = OutboxJob(
        sandbox_id=sbx_a,
        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
        idempotency_key="k1",
        payload_json={"target_mode": WebhookTargetMode.INSPECTOR_SINK.value},
    )
    job_insp_b = OutboxJob(
        sandbox_id=sbx_b,
        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
        idempotency_key="k2",
        payload_json={"target_mode": WebhookTargetMode.INSPECTOR_SINK.value},
    )
    job_allowlisted = OutboxJob(
        sandbox_id=sbx_a,
        job_type=OutboxJobType.WEBHOOK_DELIVER.value,
        idempotency_key="k3",
        payload_json={"target_mode": WebhookTargetMode.ALLOWLISTED_HOST.value},
    )
    job_tg = OutboxJob(
        sandbox_id=sbx_a,
        job_type=OutboxJobType.TELEGRAM_SEND_CARD.value,
        idempotency_key="k4",
        payload_json={},
    )

    assert resolve_cb_target(job_insp_a) == (inspector_cb_key(sbx_a), sbx_a)
    assert resolve_cb_target(job_insp_b) == (inspector_cb_key(sbx_b), sbx_b)
    assert resolve_cb_target(job_insp_a)[0] != resolve_cb_target(job_insp_b)[0]
    assert resolve_cb_target(job_allowlisted) == (WEBHOOK_ALLOWLISTED_CB_KEY, None)
    assert resolve_cb_target(job_tg) == (TELEGRAM_BOT_CB_KEY, None)
