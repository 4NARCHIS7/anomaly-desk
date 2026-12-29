"""PostgreSQL-backed asyncio FOR UPDATE SKIP LOCKED Outbox worker and Circuit Breaker."""

from backend.app.worker.circuit_breaker import (
    TELEGRAM_BOT_CB_KEY,
    WEBHOOK_ALLOWLISTED_CB_KEY,
    WORKER_HEARTBEAT_KEY,
    CircuitBreakerDecision,
    allow_request,
    inspector_cb_key,
    record_failure,
    record_success,
    record_worker_heartbeat,
)
from backend.app.worker.outbox import (
    claim_due_jobs,
    compute_backoff_seconds,
    mark_job_deferred_by_cb,
    mark_job_failed_or_dlq,
    mark_job_succeeded,
    recover_stale_leases,
)
from backend.app.worker.runner import (
    NonRetryableJobError,
    OutboxWorker,
    RetryableJobError,
    WorkerTickSummary,
)

__all__ = [
    "TELEGRAM_BOT_CB_KEY",
    "WEBHOOK_ALLOWLISTED_CB_KEY",
    "WORKER_HEARTBEAT_KEY",
    "CircuitBreakerDecision",
    "NonRetryableJobError",
    "OutboxWorker",
    "RetryableJobError",
    "WorkerTickSummary",
    "allow_request",
    "claim_due_jobs",
    "compute_backoff_seconds",
    "inspector_cb_key",
    "mark_job_deferred_by_cb",
    "mark_job_failed_or_dlq",
    "mark_job_succeeded",
    "record_failure",
    "record_success",
    "record_worker_heartbeat",
    "recover_stale_leases",
]
