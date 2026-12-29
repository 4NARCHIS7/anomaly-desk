"""Canonical HITL state machine transitions, abstention guard, and bounded action checks."""

from __future__ import annotations

from backend.app.domain.enums import AnomalyStatus, ProposedAction

ALLOWED_TRANSITIONS: dict[AnomalyStatus, frozenset[AnomalyStatus]] = {
    AnomalyStatus.NEW: frozenset(
        {AnomalyStatus.NOTIFIED, AnomalyStatus.APPROVED, AnomalyStatus.DISMISSED}
    ),
    AnomalyStatus.NOTIFIED: frozenset({AnomalyStatus.APPROVED, AnomalyStatus.DISMISSED}),
    AnomalyStatus.APPROVED: frozenset({AnomalyStatus.RESOLVED}),
    AnomalyStatus.ABSTAINED: frozenset({AnomalyStatus.DISMISSED}),
    AnomalyStatus.DISMISSED: frozenset(),
    AnomalyStatus.RESOLVED: frozenset(),
}


class HitlError(Exception):
    """Base error for HITL domain operations."""

    def __init__(self, detail: str, *, code: str = "hitl_error") -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code


class HitlNotFoundError(HitlError):
    """Raised when the target anomaly does not exist or belongs to another sandbox."""

    def __init__(self, detail: str = "Anomaly not found.") -> None:
        super().__init__(detail, code="not_found")


class HitlConflictError(HitlError):
    """Raised on version mismatch, invalid transition, or abstained action attempt (409)."""


class HitlBadRequestError(HitlError):
    """Raised on malformed HITL inputs (400/422)."""


def validate_transition(
    *,
    current_status: AnomalyStatus,
    target_status: AnomalyStatus,
    is_abstention: bool,
    incident_proposed_action: str | None,
    requested_action: ProposedAction | None = None,
) -> ProposedAction | None:
    """Validate a canonical HITL state transition and bounded blast-radius action enum.

    Returns the effective ProposedAction recorded in the audit log (or None for dismiss).
    Raises HitlConflictError (mapped to HTTP 409) when the transition or action is forbidden.
    """
    # Hard guardrail: abstained / insufficient_evidence incidents can NEVER be approved or resolved
    if target_status in (AnomalyStatus.APPROVED, AnomalyStatus.RESOLVED) and (
        is_abstention
        or current_status == AnomalyStatus.ABSTAINED
        or incident_proposed_action == ProposedAction.INSUFFICIENT_EVIDENCE.value
        or requested_action == ProposedAction.INSUFFICIENT_EVIDENCE
    ):
        raise HitlConflictError(
            "Abstained / insufficient-evidence incidents cannot be approved or resolved.",
            code="abstained_action_forbidden",
        )

    allowed = ALLOWED_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise HitlConflictError(
            f"Transition from '{current_status.value}' to '{target_status.value}' is not allowed.",
            code="invalid_transition",
        )

    effective_incident_action: ProposedAction | None = None
    if incident_proposed_action is not None:
        try:
            effective_incident_action = ProposedAction(incident_proposed_action)
        except ValueError as exc:
            raise HitlConflictError(
                f"Incident has unsupported proposed_action '{incident_proposed_action}'.",
                code="invalid_proposed_action",
            ) from exc

    if target_status == AnomalyStatus.APPROVED:
        if effective_incident_action is None:
            raise HitlConflictError(
                "Incident has no bounded proposed_action to approve.",
                code="missing_proposed_action",
            )
        if requested_action is not None and requested_action != effective_incident_action:
            raise HitlConflictError(
                f"Requested action '{requested_action.value}' does not match incident action "
                f"'{effective_incident_action.value}'.",
                code="action_mismatch",
            )
        return effective_incident_action

    if requested_action is not None:
        return requested_action
    return effective_incident_action
