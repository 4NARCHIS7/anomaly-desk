"""Unit tests for HITL canonical state machine, abstention guards, and CoW list merge."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from backend.app.domain.enums import AnomalyStatus, ProposedAction
from backend.app.hitl.service import merge_cow_anomalies
from backend.app.hitl.state_machine import HitlConflictError, validate_transition
from backend.app.models import Anomaly


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (AnomalyStatus.NEW, AnomalyStatus.NOTIFIED),
        (AnomalyStatus.NEW, AnomalyStatus.APPROVED),
        (AnomalyStatus.NEW, AnomalyStatus.DISMISSED),
        (AnomalyStatus.NOTIFIED, AnomalyStatus.APPROVED),
        (AnomalyStatus.NOTIFIED, AnomalyStatus.DISMISSED),
        (AnomalyStatus.APPROVED, AnomalyStatus.RESOLVED),
        (AnomalyStatus.ABSTAINED, AnomalyStatus.DISMISSED),
    ],
)
def test_canonical_hitl_transitions_allowed(current: AnomalyStatus, target: AnomalyStatus) -> None:
    is_abstain = current == AnomalyStatus.ABSTAINED
    action_str = (
        ProposedAction.INSUFFICIENT_EVIDENCE.value
        if is_abstain
        else ProposedAction.PAUSE_ADS_OR_CAP_BID.value
    )
    effective = validate_transition(
        current_status=current,
        target_status=target,
        is_abstention=is_abstain,
        incident_proposed_action=action_str,
    )
    assert effective == ProposedAction(action_str)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (AnomalyStatus.NEW, AnomalyStatus.RESOLVED),
        (AnomalyStatus.NOTIFIED, AnomalyStatus.RESOLVED),
        (AnomalyStatus.DISMISSED, AnomalyStatus.APPROVED),
        (AnomalyStatus.DISMISSED, AnomalyStatus.NOTIFIED),
        (AnomalyStatus.RESOLVED, AnomalyStatus.DISMISSED),
        (AnomalyStatus.RESOLVED, AnomalyStatus.APPROVED),
        (AnomalyStatus.APPROVED, AnomalyStatus.DISMISSED),
    ],
)
def test_invalid_hitl_transitions_raise_conflict(
    current: AnomalyStatus, target: AnomalyStatus
) -> None:
    with pytest.raises(HitlConflictError) as exc_info:
        validate_transition(
            current_status=current,
            target_status=target,
            is_abstention=False,
            incident_proposed_action=ProposedAction.DRAFT_MP_DIMENSION_DISPUTE.value,
        )
    assert exc_info.value.code == "invalid_transition"


@pytest.mark.parametrize("target", [AnomalyStatus.APPROVED, AnomalyStatus.RESOLVED])
def test_abstained_incident_cannot_be_approved_or_resolved(target: AnomalyStatus) -> None:
    # 1. Status == abstained
    with pytest.raises(HitlConflictError) as exc_a:
        validate_transition(
            current_status=AnomalyStatus.ABSTAINED,
            target_status=target,
            is_abstention=True,
            incident_proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE.value,
        )
    assert exc_a.value.code == "abstained_action_forbidden"

    # 2. Even if status were somehow 'new', is_abstention=True still hard-blocks approval
    with pytest.raises(HitlConflictError) as exc_b:
        validate_transition(
            current_status=AnomalyStatus.NEW,
            target_status=target,
            is_abstention=True,
            incident_proposed_action=ProposedAction.DRAFT_PRICE_STOPLIST_AND_TASK.value,
        )
    assert exc_b.value.code == "abstained_action_forbidden"

    # 3. ProposedAction == insufficient_evidence hard-blocks approval
    with pytest.raises(HitlConflictError) as exc_c:
        validate_transition(
            current_status=AnomalyStatus.NEW,
            target_status=target,
            is_abstention=False,
            incident_proposed_action=ProposedAction.INSUFFICIENT_EVIDENCE.value,
        )
    assert exc_c.value.code == "abstained_action_forbidden"


def test_approve_blocks_action_substitution() -> None:
    with pytest.raises(HitlConflictError) as exc_info:
        validate_transition(
            current_status=AnomalyStatus.NEW,
            target_status=AnomalyStatus.APPROVED,
            is_abstention=False,
            incident_proposed_action=ProposedAction.PAUSE_ADS_OR_CAP_BID.value,
            requested_action=ProposedAction.DRAFT_MP_DIMENSION_DISPUTE,
        )
    assert exc_info.value.code == "action_mismatch"


def test_merge_cow_anomalies_shadows_base_incident_for_owning_sandbox() -> None:
    sbx_a = uuid.uuid4()
    sbx_b = uuid.uuid4()

    def _make(sbx: uuid.UUID | None, key: str, st: str, ver: int) -> Anomaly:
        return Anomaly(
            id=uuid.uuid4(),
            sandbox_id=sbx,
            incident_key=key,
            title_ru=f"Инцидент {key}",
            anomaly_kind="phantom_dimensions",
            invariant_code="INV-2",
            severity="critical",
            status=st,
            proposed_action="draft_mp_dimension_dispute",
            channel_id=1,
            period_start=date(2026, 12, 14),
            period_end=date(2026, 12, 27),
            estimated_impact_rub=Decimal("-100000.00"),
            is_abstention=False,
            version=ver,
        )

    base_1 = _make(None, "inc_1", "new", 1)
    base_2 = _make(None, "inc_2", "new", 1)
    clone_a_1 = _make(sbx_a, "inc_1", "approved", 2)
    extra_a = _make(sbx_a, "inc_sim", "new", 1)
    clone_b_1 = _make(sbx_b, "inc_1", "dismissed", 2)

    all_rows = [base_1, base_2, clone_a_1, extra_a, clone_b_1]

    # Anonymous sees only untouched base
    anon = merge_cow_anomalies(all_rows, sandbox_id=None)
    assert {a.id for a in anon} == {base_1.id, base_2.id}

    # Sandbox A sees its clone of inc_1 + untouched base_2 + its own simulated inc_sim
    view_a = merge_cow_anomalies(all_rows, sandbox_id=sbx_a)
    assert {a.id for a in view_a} == {clone_a_1.id, base_2.id, extra_a.id}

    # Sandbox B sees its own dismissed clone of inc_1 + untouched base_2
    view_b = merge_cow_anomalies(all_rows, sandbox_id=sbx_b)
    assert {a.id for a in view_b} == {clone_b_1.id, base_2.id}
