"""Nonproduction retained-plan membership.

Registration records that an invocation object is the original object on
the retained plan. It does not select that object, authenticate a caller,
or authorize execution.
"""

from __future__ import annotations

import threading

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_contracts import MasterInvocationAuthorization, MasterProductionAuthority
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
    MasterPlanningSessionState,
)
from wilvor_ai.master_routing import (
    MasterRequestCoverage,
    MasterRouteExecutionAuthority,
    MasterRoutePlan,
)
from wilvor_ai.master_session_origin_boundary import (
    AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE,
    INVOCATION_SELECTION_LIMIT,
)
from tests.contracts.test_master_planning_session import (
    _context,
    _live,
    _open_live,
    _proposal,
    _work,
    LIVE,
)


def _errors(call) -> tuple[str, ...]:
    with pytest.raises(ContractValidationError) as caught:
        call()
    return caught.value.errors


def _open_two():
    registry = MasterPlanningSessionRegistry()
    record = registry.open_session(
        _proposal(_work(LIVE), (_live("live-1"), _live("live-2"))),
        _context(),
    )
    plan = registry.plan_for(record)
    assert tuple(step.step_id for step in plan.steps) == ("live-1", "live-2")
    return registry, record, plan


def _closed(registry: MasterPlanningSessionRegistry, record: MasterPlanningSessionRecord) -> None:
    assert record.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert record.production_authority is MasterProductionAuthority.DENIED
    assert record.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert record.request_coverage is MasterRequestCoverage.NOT_ESTABLISHED
    plan = registry.plan_for(record)
    assert plan.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert plan.request_coverage is MasterRequestCoverage.NOT_ESTABLISHED
    assert INVOCATION_SELECTION_LIMIT == 1
    assert AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE is False


def test_one_original_invocation_is_retained_without_selecting_it():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    retained = registry.associate_plan_invocations(record, (original,))
    assert retained == (original,)
    assert retained[0] is original
    assert registry.retained_plan_invocations(record)[0] is original
    with pytest.raises(ContractValidationError, match="invalid_session_state"):
        registry.selected_invocation(record)
    _closed(registry, record)


def test_two_distinct_plan_members_are_both_retained():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    retained = registry.associate_plan_invocations(record, (first, second))
    assert retained == (first, second)
    assert retained[0] is first
    assert retained[1] is second
    assert first is not second
    assert first.invocation_id != second.invocation_id
    _closed(registry, record)


def test_registration_order_does_not_change_plan_order():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    retained = registry.associate_plan_invocations(record, (second, first))
    assert retained == (first, second)
    assert registry.retained_plan_invocations(record) == (first, second)


def test_registering_the_same_object_again_is_idempotent():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    first = registry.associate_plan_invocations(record, (original,))
    second = registry.associate_plan_invocations(record, (original, original))
    assert first == second == (original,)
    assert registry.retained_plan_invocations(record) == (original,)


def test_open_session_without_registration_returns_an_empty_tuple():
    registry, record, _plan = _open_two()
    assert registry.retained_plan_invocations(record) == ()
    assert _errors(lambda: registry.associate_plan_invocations(record, ())) == (
        "invalid_invocation_authorization",
    )
    assert registry.retained_plan_invocations(record) == ()


def test_copied_invocation_with_the_same_id_is_rejected():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    copied = MasterInvocationAuthorization.from_dict(original.to_dict())
    assert copied is not original
    assert copied.invocation_id == original.invocation_id
    assert _errors(lambda: registry.associate_plan_invocations(record, (copied,))) == (
        "copied_invocation_identifier",
    )
    assert registry.retained_plan_invocations(record) == ()


def test_reconstructed_invocation_is_rejected():
    registry, record, plan = _open_two()
    rebuilt = MasterRoutePlan.from_dict(plan.to_dict())
    assert rebuilt is not plan
    reconstructed = rebuilt.steps[0].invocation
    assert reconstructed.invocation_id == plan.steps[0].invocation.invocation_id
    assert reconstructed is not plan.steps[0].invocation
    assert _errors(lambda: registry.associate_plan_invocations(record, (reconstructed,))) == (
        "copied_invocation_identifier",
    )
    assert registry.retained_plan_invocations(record) == ()


def test_foreign_session_invocation_is_rejected():
    registry, record, plan = _open_two()
    other = MasterPlanningSessionRegistry()
    foreign = other.open_session(
        _proposal(_work(LIVE), (_live("live-1"),)),
        _context(master_request_id="master-req-2", correlation_id="corr-2"),
    )
    foreign_invocation = other.plan_for(foreign).steps[0].invocation
    assert foreign_invocation.invocation_id != plan.steps[0].invocation.invocation_id
    assert _errors(lambda: registry.associate_plan_invocations(record, (foreign_invocation,))) == (
        "wrong_invocation",
    )
    local = plan.steps[0].invocation
    assert _errors(lambda: other.associate_plan_invocations(foreign, (local,))) == (
        "wrong_invocation",
    )
    same_id = MasterPlanningSessionRegistry()
    same = same_id.open_session(_proposal(_work(LIVE), (_live("live-1"), _live("live-2"))), _context())
    colliding = same_id.plan_for(same).steps[0].invocation
    assert colliding is not plan.steps[0].invocation
    assert colliding.invocation_id == plan.steps[0].invocation.invocation_id
    assert _errors(lambda: registry.associate_plan_invocations(record, (colliding,))) == (
        "copied_invocation_identifier",
    )
    assert registry.retained_plan_invocations(record) == ()
    assert other.retained_plan_invocations(foreign) == ()


def test_invalid_session_handle_is_rejected():
    registry, record, plan = _open_two()
    invocation = plan.steps[0].invocation
    assert _errors(lambda: registry.associate_plan_invocations(object(), (invocation,))) == (
        "invalid_session",
    )
    assert _errors(lambda: registry.retained_plan_invocations(object())) == ("invalid_session",)
    forged = MasterPlanningSessionRecord("not-a-member", object())
    assert _errors(lambda: registry.associate_plan_invocations(forged, (invocation,))) == (
        "foreign_session",
    )
    copied = MasterPlanningSessionRecord(record.session_id, object())
    assert _errors(lambda: registry.retained_plan_invocations(copied)) == (
        "copied_session_identifier",
    )


def test_substituted_plan_is_not_membership():
    registry, record, plan = _open_two()
    substituted = MasterRoutePlan.from_dict(plan.to_dict())
    assert _errors(lambda: registry.require_retained_plan(record, substituted)) == (
        "reconstructed_plan_rejected",
    )
    assert _errors(lambda: registry.require_retained_plan(record, plan.to_dict())) == (
        "deserialized_plan_rejected",
    )
    assert registry.require_retained_plan(record, plan) is plan
    assert registry.retained_plan_invocations(record) == ()


def test_strings_nested_collections_and_malformed_elements_are_rejected():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    assert _errors(lambda: registry.associate_plan_invocations(record, original.invocation_id)) == (
        "copied_invocation_identifier",
    )
    assert _errors(lambda: registry.associate_plan_invocations(record, (original.invocation_id,))) == (
        "copied_invocation_identifier",
    )
    assert _errors(lambda: registry.associate_plan_invocations(record, ((original,),))) == (
        "forged_invocation_rejected",
    )
    assert _errors(lambda: registry.associate_plan_invocations(record, ([original],))) == (
        "forged_invocation_rejected",
    )
    assert _errors(lambda: registry.associate_plan_invocations(record, original)) == (
        "forged_invocation_rejected",
    )
    assert _errors(lambda: registry.associate_plan_invocations(record, (object(),))) == (
        "forged_invocation_rejected",
    )
    assert registry.retained_plan_invocations(record) == ()


def test_invalid_batch_does_not_partially_register():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    copied = MasterInvocationAuthorization.from_dict(second.to_dict())
    assert _errors(lambda: registry.associate_plan_invocations(record, (first, copied))) == (
        "copied_invocation_identifier",
    )
    assert registry.retained_plan_invocations(record) == ()
    registry.associate_plan_invocations(record, (first,))
    assert _errors(lambda: registry.associate_plan_invocations(record, (second, object()))) == (
        "forged_invocation_rejected",
    )
    assert registry.retained_plan_invocations(record) == (first,)


def test_concurrent_registration_keeps_both_distinct_members():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    barrier = threading.Barrier(2)
    outcomes: list[tuple[MasterInvocationAuthorization, ...]] = []

    def attempt(invocation: MasterInvocationAuthorization) -> None:
        barrier.wait()
        outcomes.append(registry.associate_plan_invocations(record, (invocation,)))

    threads = [threading.Thread(target=attempt, args=(item,)) for item in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert registry.retained_plan_invocations(record) == (first, second)
    assert all(item[0] is first or item[-1] is second for item in outcomes)


def test_concurrent_duplicate_registration_does_not_duplicate_membership():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    barrier = threading.Barrier(2)
    outcomes: list[tuple[MasterInvocationAuthorization, ...]] = []

    def attempt() -> None:
        barrier.wait()
        outcomes.append(registry.associate_plan_invocations(record, (original,)))

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes == [(original,), (original,)]
    assert registry.retained_plan_invocations(record) == (original,)


def test_invalidation_clears_membership_and_blocks_further_access():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    registry.associate_plan_invocations(record, (original,))
    registry.invalidate(record)
    assert registry.state(record) is MasterPlanningSessionState.INVALIDATED
    assert registry._sessions[id(record)].plan_invocations == ()
    assert _errors(lambda: registry.retained_plan_invocations(record)) == ("session_invalidated",)
    assert _errors(lambda: registry.associate_plan_invocations(record, (original,))) == (
        "session_invalidated",
    )


def test_closure_clears_membership_and_blocks_further_access():
    registry, record, plan = _open_two()
    original = plan.steps[0].invocation
    registry.associate_plan_invocations(record, (original,))
    registry.close(record)
    assert registry.state(record) is MasterPlanningSessionState.CLOSED
    assert registry._sessions[id(record)].plan_invocations == ()
    assert registry._sessions[id(record)].decision is not None
    assert _errors(lambda: registry.retained_plan_invocations(record)) == ("session_closed",)
    assert _errors(lambda: registry.associate_plan_invocations(record, (original,))) == (
        "session_closed",
    )


def test_membership_does_not_change_legacy_selection():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    selected = registry.associate_invocation(record, first)
    registry.associate_plan_invocations(record, (second, first))
    assert registry.selected_invocation(record) is selected is first
    assert registry.retained_plan_invocations(record) == (first, second)


def test_legacy_associate_invocation_still_rejects_a_second_selection():
    registry, record, plan = _open_two()
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    registry.associate_plan_invocations(record, (first, second))
    registry.associate_invocation(record, first)
    assert _errors(lambda: registry.associate_invocation(record, second)) == (
        "multiple_invocations_rejected",
    )
    copied = MasterInvocationAuthorization.from_dict(first.to_dict())
    assert _errors(lambda: registry.associate_invocation(record, copied)) == (
        "multiple_invocations_rejected",
    )
    assert registry.selected_invocation(record) is first


def test_retained_plan_object_is_unchanged():
    registry, record, plan = _open_two()
    decision = registry.decision_for(record)
    registry.associate_plan_invocations(
        record,
        (plan.steps[1].invocation, plan.steps[0].invocation),
    )
    assert registry.plan_for(record) is plan
    assert registry.decision_for(record) is decision
    assert decision.plan is plan


def test_membership_does_not_open_execution_authority():
    registry, record, plan = _open_two()
    registry.associate_plan_invocations(
        record,
        tuple(step.invocation for step in plan.steps),
    )
    _closed(registry, record)
    assert not hasattr(registry, "dispatch")
    assert not hasattr(registry, "open_authenticated")
    single_registry, single_record, _, _ = _open_live()
    assert single_registry.retained_plan_invocations(single_record) == ()
