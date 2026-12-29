"""ACID Human-in-the-Loop (HITL) state machine, optimistic locking, and CoW sandbox isolation."""

from backend.app.hitl.service import (
    EVENT_CHANNEL,
    HitlActionResult,
    apply_hitl_action,
    emit_realtime_event,
    merge_cow_anomalies,
)
from backend.app.hitl.state_machine import (
    ALLOWED_TRANSITIONS,
    HitlBadRequestError,
    HitlConflictError,
    HitlError,
    HitlNotFoundError,
    validate_transition,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "EVENT_CHANNEL",
    "HitlActionResult",
    "HitlBadRequestError",
    "HitlConflictError",
    "HitlError",
    "HitlNotFoundError",
    "apply_hitl_action",
    "emit_realtime_event",
    "merge_cow_anomalies",
    "validate_transition",
]
