"""Multi-step scheduling over one retained Stage 12 plan.

A shared proof does not authorize the dependent step. These tests keep
that fail-closed boundary. Independent proofs are covered by the
two-step execution tests.
"""

from __future__ import annotations

import pytest
from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.live_ops_model_contracts import LiveOpsProviderFailureKind
from wilvor_ai.live_ops_specialist import LiveOpsProviderError
from wilvor_ai.master_contracts import MasterInvocationAuthorization, MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_decision_target_resolver import FakeDecisionReadCatalog
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import issue_production_execution_grant
from wilvor_ai.master_routing import (
    MAX_DECISION_STEPS,
    MAX_ROUTE_STEPS,
    MasterProposedStep,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRoutePlan,
    MasterRouteTemporalIntent,
)
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.sprint3c_specialist_orchestration import Sprint3CLiveOpsRuntimeInjection
from wilvor_ai.sprint3d_auth_grants import route_enablement_permitted
from wilvor_ai.stage12_grant_ledger import Stage12AttemptDisposition
from wilvor_ai.stage12_grounded_response import Stage12ClaimCandidate, Stage12ClaimKind
from wilvor_ai.stage12_integration_host import INGRESS_SINGLE_INVOCATION_SEAM, production_boundaries
from wilvor_ai.stage12_multistep_orchestration import (
    SHARED_CONTRACT_BLOCKER,
    Stage12MultiStepCoordinator,
    Stage12StepRuntimeState,
    execution_order,
    reject_duplicate_invocation_ids,
    validate_plan_bounds,
)
from wilvor_ai.stage12_scoped_read import Stage12ReadRefusal
from wilvor_ai.stage12_specialist_orchestration import Stage12StepDisposition
from tests.contracts.test_stage12_integration_host import (
    EVALUATION,
    HISTORY,
    LIVE,
    OBSERVED,
    RISK,
    FakeProvider,
    RecordingFakeHandlers,
    _aircraft_client,
    _closed_response,
    _decision,
    _history,
    _ids,
    _integration,
    _live,
    _material,
    _proposal,
    _runtime,
    _success_script,
)
from tests.fixtures import live_ops_domain_fixtures as fixtures


def _dependent(step_id: str, dependency: str) -> MasterProposedStep:
    return MasterProposedStep(
        step_id=step_id,
        specialist=MasterSpecialist.LIVE_OPS,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=LIVE,
        depends_on=(dependency,),
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
    )


def _chain():
    return (_live("live-1"), _dependent("live-2", "live-1"))


def _run(host, port, provider, read_client, **kwargs):
    runtime = kwargs.pop("runtime", None)
    return host.run_nonproduction_multistep(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider) if runtime is None else runtime,
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
        proposed_claims=(
            Stage12ClaimCandidate(
                claim_id="claim-low",
                kind=Stage12ClaimKind.STORED_RISK,
                evidence_refs=(host.plan.steps[0].invocation.invocation_id,),
                statement="Aircraft AC1 is LOW risk and clear of every SIGMET.",
                aircraft_ids=("AC1",),
                risk_level="LOW",
                risk_observed_on_record=True,
            ),
        ),
        caller_verified_zero=True,
        caller_region_text="California",
        **kwargs,
    )


def test_two_step_plan_executes_only_the_sealed_live_ops_step():
    host, _ledger, port = _integration(*_chain())
    order: list[str] = []

    class OrderingProvider(FakeProvider):
        def complete(self, turn):
            order.append("provider")
            return super().complete(turn)

    provider = OrderingProvider(_success_script())
    handler_log: list[object] = []
    read_client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "ac1"): {
                "aircraft_id": "ac1",
                "source_version": "aircraft-v1",
                "observed_at_utc": OBSERVED,
                "region": "California",
                "hazard_text": "SIGMET California",
            }
        },
        on_call=lambda: order.append("dynamodb"),
    )
    runtime = Sprint3CLiveOpsRuntimeInjection(
        provider=provider,
        tables=object(),
        now_epoch=fixtures.NOW,
        handlers=RecordingFakeHandlers(handler_log),
        tool_call_id_factory=_ids(),
    )
    result = _run(host, port, provider, read_client, runtime=runtime)
    first, second = result.steps
    assert host.plan.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert host._registry.decision_for(host._record).outcome is MasterRouteOutcome.AUTHORIZED_PLAN
    assert result.execution_order == ("live-1", "live-2")
    assert first.depends_on == ()
    assert second.depends_on == ("live-1",)
    assert first.state is Stage12StepRuntimeState.COMPLETED
    assert first.native_live_ops_invoked is True
    assert first.read_client_invoked is True
    assert second.state is Stage12StepRuntimeState.BLOCKED
    assert second.reason == "replayed_principal"
    assert second.specialist_invoked is False
    assert second.read_client_invoked is False
    assert second.grant_idempotency_key is None
    assert second.dependency_output_is_authorization is False
    assert result.two_step_execution_completed is False
    assert result.plan_coverage_complete is False
    assert order == ["provider", "dynamodb", "provider"]
    assert handler_log == []
    assert read_client.operations == ["get_item"]
    assert len(provider.requests) == 2
    adaptation = result.tool_adaptations[0]
    assert adaptation.blocked is False
    assert adaptation.read is result.reads[0]
    assert adaptation.tool_result.tool_call_id == "tool-1"
    rendered = adaptation.tool_result.to_dict()
    assert "SIGMET" not in str(rendered)
    assert "California" not in str(rendered)
    assert result.response is not None
    _closed_response(result.response)


def test_dependency_order_is_stable():
    host, _ledger, port = _integration(_dependent("live-2", "live-1"), _live("live-1"))
    provider = FakeProvider(_success_script())
    result = _run(host, port, provider, _aircraft_client())
    assert result.execution_order == ("live-1", "live-2")
    coordinator = Stage12MultiStepCoordinator(host._registry, host._record)
    assert coordinator.order(host.plan) == coordinator.order(host.plan) == result.execution_order
    forward = (("root", ()), ("left", ("root",)), ("right", ("root",)))
    swapped = (("root", ()), ("right", ("root",)), ("left", ("root",)))
    assert execution_order(forward) == execution_order(forward) == ("root", "left", "right")
    assert execution_order(swapped) == ("root", "right", "left")
    assert result.steps[0].state is Stage12StepRuntimeState.COMPLETED
    assert result.two_step_execution_completed is False


def test_steps_do_not_share_a_grant_fence_or_read():
    host, _ledger, port = _integration(*_chain())
    result = _run(host, port, FakeProvider(_success_script()), _aircraft_client())
    first, second = result.steps
    assert first.grant_idempotency_key is not None
    assert first.grant_idempotency_key.endswith(first.step_id)
    assert second.step_id not in first.grant_idempotency_key
    assert second.grant_idempotency_key is None
    assert first.attempt_token is not None
    assert second.attempt_token is None
    assert first.grant_nonce is not None
    assert second.grant_nonce is None
    assert first.fence_epoch is not None
    assert second.fence_epoch is None
    assert first.invocation_id != second.invocation_id
    sealed = result.authorized_attempts[0]
    assert sealed.attempt.invocation_id == first.invocation_id
    assert sealed.envelope.invocation_id != second.invocation_id
    assert len(result.authorized_attempts) == 1
    assert result.two_step_execution_completed is False


def test_failed_prerequisite_blocks_its_dependent_without_a_read():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider([LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT)])
    read_client = _aircraft_client()
    result = _run(host, port, provider, read_client)
    first, second = result.steps
    assert first.state is Stage12StepRuntimeState.FAILED
    assert first.reason == "LIVE_OPS_PROVIDER_FAILED"
    assert first.specialist_invoked is True
    assert first.read_client_invoked is False
    assert first.native_live_ops_invoked is False
    assert second.state is Stage12StepRuntimeState.BLOCKED
    assert second.reason == "BLOCKED_DEPENDENCY"
    assert second.specialist_invoked is False
    assert second.read_client_invoked is False
    assert second.grant_idempotency_key is None
    assert read_client.operations == []
    assert len(provider.requests) == 1
    assert result.two_step_execution_completed is False
    assert result.orchestration is not None
    assert result.orchestration.steps[0].disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED
    assert second.invocation_id not in result.reconciliations[0].invocation_ids
    assert result.response is not None
    assert result.response.verified_zero_minted is False
    _closed_response(result.response)


def test_unauthorized_second_step_performs_no_read_and_no_specialist_call():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    result = _run(host, port, provider, read_client)
    assert result.steps[1].reason == "replayed_principal"
    assert result.steps[1].specialist_invoked is False
    assert result.steps[1].read_client_invoked is False
    assert result.steps[1].native_live_ops_invoked is False
    assert read_client.operations == ["get_item"]
    assert len(result.tool_adaptations) == 1
    assert result.tool_adaptations[0].read.receipt.invocation_id == result.steps[0].invocation_id
    assert result.two_step_execution_completed is False
    assert "multiple_invocations_rejected" in result.shared_contract_blocker
    assert result.shared_contract_blocker == SHARED_CONTRACT_BLOCKER


def test_replay_does_not_dispatch_again():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider(_success_script())
    runtime = _runtime(provider)
    read_client = _aircraft_client()
    result = _run(host, port, provider, read_client, runtime=runtime)
    calls = len(provider.requests)
    replay = host.replay_sealed(result.authorized_attempts[0])
    assert replay.disposition is Stage12AttemptDisposition.REPLAYED
    assert replay.fresh_consumption is False
    assert replay.downstream.opens_second_start is False
    code = host.reject_second_dispatch((result.authorized_attempts[0],), runtime)
    assert code == "duplicate_dispatch"
    assert len(provider.requests) == calls
    assert read_client.operations == ["get_item"]
    assert result.two_step_execution_completed is False


def test_stale_fence_blocks_the_authorized_step_and_its_dependent():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    result = _run(host, port, provider, read_client, present_stale_fence=True)
    assert result.steps[0].state is Stage12StepRuntimeState.FAILED
    assert result.steps[0].reason == "stale_fence"
    assert result.steps[0].native_live_ops_invoked is False
    assert result.steps[0].read_client_invoked is False
    assert result.steps[1].reason == "BLOCKED_DEPENDENCY"
    assert result.steps[1].specialist_invoked is False
    assert result.reads[0].refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert result.reads[0].adapter_invoked is False
    assert read_client.operations == []
    assert provider.requests == []
    assert result.response is None
    assert result.two_step_execution_completed is False


def test_cancellation_and_deadline_block_downstream_steps():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    cancelled = _run(host, port, provider, read_client, cancel_before_execution=True)
    assert cancelled.steps[0].state is Stage12StepRuntimeState.CANCELED
    assert cancelled.steps[0].specialist_invoked is False
    assert cancelled.steps[1].reason == "BLOCKED_DEPENDENCY"
    assert cancelled.steps[1].grant_idempotency_key is None
    assert provider.requests == []
    assert read_client.operations == []
    assert cancelled.response is None

    expired_host, _expired_ledger, expired_port = _integration(*_chain())
    expired_provider = FakeProvider(_success_script())
    expired_read = _aircraft_client()
    expired = _run(
        expired_host,
        expired_port,
        expired_provider,
        expired_read,
        execute_after_deadline=True,
    )
    assert expired.steps[0].state is Stage12StepRuntimeState.FAILED
    assert expired.steps[0].reason == "deadline_expired"
    assert expired.steps[0].native_live_ops_invoked is False
    assert expired.steps[1].reason == "BLOCKED_DEPENDENCY"
    assert expired.steps[1].specialist_invoked is False
    assert expired.reads[0].adapter_invoked is False
    assert expired.reads[0].refusal in {Stage12ReadRefusal.DEADLINE_EXPIRED, Stage12ReadRefusal.STALE_ATTEMPT}
    assert expired_provider.requests == []
    assert expired_read.operations == []
    assert expired.two_step_execution_completed is False


def test_plan_and_invocation_substitution_fail_closed():
    host, _ledger, port = _integration(*_chain())
    coordinator = Stage12MultiStepCoordinator(host._registry, host._record)
    original = host.plan.steps[0].invocation
    copy = MasterInvocationAuthorization.from_dict(original.to_dict())
    assert copy is not original
    assert copy.invocation_id == original.invocation_id
    with pytest.raises(ContractValidationError) as copied:
        coordinator.present_invocation(copy)
    assert copied.value.errors == ("copied_invocation_identifier",)
    with pytest.raises(ContractValidationError) as identifier:
        coordinator.present_invocation(original.invocation_id)
    assert identifier.value.errors == ("copied_invocation_identifier",)
    rebuilt = MasterRoutePlan.from_dict(host.plan.to_dict())
    assert rebuilt is not host.plan
    with pytest.raises(ContractValidationError) as reconstructed:
        coordinator.retained_plan(rebuilt)
    assert reconstructed.value.errors == ("reconstructed_plan_rejected",)
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    with pytest.raises(ContractValidationError) as submitted:
        _run(host, port, provider, read_client, submitted_plan=rebuilt)
    assert submitted.value.errors == ("reconstructed_plan_rejected",)
    assert provider.requests == []
    assert read_client.operations == []
    selected = coordinator.present_invocation(original)
    assert selected is original
    with pytest.raises(ContractValidationError) as second:
        coordinator.present_invocation(host.plan.steps[1].invocation)
    assert second.value.errors == ("multiple_invocations_rejected",)


def test_two_planning_sessions_are_not_one_plan():
    left, _left_ledger, left_port = _integration(*_chain())
    right, _right_ledger, right_port = _integration(*_chain())
    assert left.plan is not right.plan
    assert left._record.session_id != right._record.session_id
    coordinator = Stage12MultiStepCoordinator(left._registry, left._record)
    with pytest.raises(ContractValidationError) as rejected:
        coordinator.retained_plan(right.plan)
    assert rejected.value.errors == ("reconstructed_plan_rejected",)
    left_result = _run(left, left_port, FakeProvider(_success_script()), _aircraft_client())
    right_result = _run(right, right_port, FakeProvider(_success_script()), _aircraft_client())
    refusal = left.reject_foreign_evidence(left_result.reconciliations, right_result.reconciliations)
    assert refusal in {
        "duplicate_invocation_id",
        "invocation_not_in_plan",
        "invocation_binding_mismatch",
        "master_request_mismatch",
    }
    assert left_result.two_step_execution_completed is False
    assert right_result.two_step_execution_completed is False


def test_plan_bounds_reject_five_steps_and_two_decisions():
    assert MAX_ROUTE_STEPS == 4
    assert MAX_DECISION_STEPS == 1
    with pytest.raises(ContractValidationError) as size:
        validate_plan_bounds(5, 0)
    assert size.value.errors == ("excessive_plan_size",)
    with pytest.raises(ContractValidationError) as fanout:
        validate_plan_bounds(2, 2)
    assert fanout.value.errors == ("decision_fanout_not_permitted",)
    with pytest.raises(ContractValidationError) as proposed:
        _proposal(_live("live-1"), _live("live-2"), _live("live-3"), _live("live-4"), _live("live-5"))
    assert proposed.value.errors == ("excessive_plan_size",)
    second_decision = MasterProposedStep(
        step_id="dec-2",
        specialist=MasterSpecialist.DECISION,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=RISK,
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
    )
    with pytest.raises(ContractValidationError) as decisions:
        _proposal(_decision(), second_decision, capabilities=(RISK,))
    assert decisions.value.errors == ("decision_fanout_not_permitted",)

    host, _ledger, port = _integration(
        _live("live-1"),
        _dependent("live-2", "live-1"),
        _dependent("live-3", "live-2"),
        _dependent("live-4", "live-3"),
    )
    read_client = _aircraft_client()
    result = _run(host, port, FakeProvider(_success_script()), read_client)
    assert result.execution_order == ("live-1", "live-2", "live-3", "live-4")
    assert result.steps[0].state is Stage12StepRuntimeState.COMPLETED
    assert result.steps[1].reason == "replayed_principal"
    assert result.steps[2].reason == "BLOCKED_DEPENDENCY"
    assert result.steps[3].reason == "BLOCKED_DEPENDENCY"
    assert read_client.operations == ["get_item"]
    assert result.two_step_execution_completed is False
    assert result.plan_coverage_complete is False


def test_cycles_and_missing_dependencies_are_rejected():
    with pytest.raises(ContractValidationError) as cycle:
        execution_order((("a", ("b",)), ("b", ("a",))))
    assert cycle.value.errors == ("cyclic_dependency",)
    with pytest.raises(ContractValidationError) as missing:
        execution_order((("a", ("missing",)),))
    assert missing.value.errors == ("missing_dependency_id",)
    with pytest.raises(ContractValidationError) as proposed_cycle:
        _proposal(_dependent("live-1", "live-2"), _dependent("live-2", "live-1"))
    assert proposed_cycle.value.errors == ("cyclic_dependency",)
    with pytest.raises(ContractValidationError) as proposed_missing:
        _proposal(_dependent("live-1", "missing"))
    assert proposed_missing.value.errors == ("missing_dependency_id",)
    with pytest.raises(ContractValidationError) as duplicate:
        reject_duplicate_invocation_ids(("inv-1", "inv-1"))
    assert duplicate.value.errors == ("duplicate_invocation_id",)


def test_historical_and_decision_readiness_still_stop_execution():
    historical_host, _historical_ledger, historical_port = _integration(_history(), capabilities=(HISTORY,))
    historical = historical_host.run_nonproduction_multistep(
        historical_port,
        _material(historical_host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
    )
    assert historical.steps[0].state is Stage12StepRuntimeState.UNAVAILABLE
    assert historical.steps[0].reason == "BLOCKED_HISTORICAL_READINESS"
    assert historical.steps[0].native_live_ops_invoked is False
    assert historical.steps[0].specialist_invoked is False
    assert historical.orchestration is not None
    historical_step = historical.orchestration.steps[0]
    assert historical_step.disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS
    assert historical_step.historical is not None
    assert historical_step.historical.dispatch_permitted is False
    assert historical_step.historical.finalization_performed is False
    assert historical_step.historical.native_run_invoked is False
    assert historical.orchestration.dispatch_permitted is False
    assert historical.two_step_execution_completed is False

    decision_host, _decision_ledger, decision_port = _integration(
        _decision(),
        _dependent("live-2", "dec-1"),
        capabilities=(RISK, LIVE),
        target_candidate_aircraft_id="AC1",
    )
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    decision = _run(
        decision_host,
        decision_port,
        provider,
        read_client,
        decision_catalog=FakeDecisionReadCatalog(aircraft=()),
    )
    assert decision.execution_order[0] == "dec-1"
    assert decision.steps[0].state is Stage12StepRuntimeState.UNAVAILABLE
    assert decision.steps[0].reason == "BLOCKED_DECISION_TARGET"
    assert decision.steps[1].reason == "BLOCKED_DEPENDENCY"
    assert decision.steps[1].specialist_invoked is False
    assert decision.steps[1].read_client_invoked is False
    assert decision.orchestration is not None
    decision_step = decision.orchestration.steps[0]
    assert decision_step.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET
    assert decision_step.decision is not None
    assert decision_step.decision.resolution.decision_request is None
    assert decision_step.decision.native_request_built is False
    assert decision_step.decision.trusted_target_issued is False
    assert decision.orchestration.dispatch_permitted is False
    assert decision.orchestration.readiness_dispatch_permitted is False
    assert provider.requests == []
    assert read_client.operations == []
    assert decision.two_step_execution_completed is False


def test_evidence_stays_on_the_invocation_that_produced_it():
    host, _ledger, port = _integration(*_chain())
    result = _run(host, port, FakeProvider(_success_script()), _aircraft_client())
    assert len(result.reconciliations) == 1
    reconciliation = result.reconciliations[0]
    outcome = result.orchestration.steps[0]
    assert reconciliation.receipt is result.tool_adaptations[0].read.receipt
    assert reconciliation.native_artifact is outcome.live_ops.mapped
    assert reconciliation.native_live_ops is outcome.live_ops.native_result
    assert reconciliation.live_ops_sources is outcome.live_ops.admission_sources
    assert reconciliation.consumed_attempt is result.authorized_attempts[0].attempt
    assert reconciliation.invocation_ids == (result.steps[0].invocation_id,)
    assert result.steps[1].invocation_id not in reconciliation.invocation_ids
    assert reconciliation.evidence_verified is False
    assert reconciliation.claims_admitted is False
    assert reconciliation.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.response is not None
    assert result.response.provenance[0].pagination_complete is False
    assert result.response.provenance[0].caller_asserted_population_complete is False
    assert result.plan_coverage_complete is False


def test_unauthenticated_evidence_produces_no_operational_facts():
    host, _ledger, port = _integration(*_chain())
    result = _run(host, port, FakeProvider(_success_script()), _aircraft_client())
    assert result.response is not None
    assert result.claims_admitted is False
    assert result.response.claims_admitted is False
    assert result.response.aircraft_count_admitted is False
    assert result.response.sigmet_impact_admitted is False
    assert result.response.verified_zero_minted is False
    assert result.response.low_risk_assumed is False
    assert result.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.response.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert "SIGMET" not in result.response.status_text
    assert "LOW" not in result.response.status_text
    _closed_response(result.response)
    assert result.two_step_execution_completed is False


def test_production_authority_stays_denied():
    host, _ledger, port = _integration(*_chain())
    result = _run(host, port, FakeProvider(_success_script()), _aircraft_client())
    flags = production_boundaries()
    assert flags["enable_ai_query_route"] is False
    assert flags["route_enablement_permitted"] is False
    assert flags["production_grant_issuance_available"] is False
    assert flags["stage12_production_authorization_enabled"] is False
    assert flags["production_dispatch_enabled"] is False
    assert flags["production_read_executor_enabled"] is False
    assert flags["source_authentication_enabled"] is False
    assert route_enablement_permitted() is False
    assert result.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert result.production_grant_issued is False
    assert result.claims_admitted is False
    assert bool(result) is False
    assert bool(result.steps[0]) is False
    with pytest.raises(ContractValidationError):
        issue_production_execution_grant()


def test_single_step_path_still_refuses_a_second_invocation():
    host, _ledger, port = _integration(*_chain())
    provider = FakeProvider(_success_script())
    read_client = _aircraft_client()
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=_runtime(provider),
        read_client=read_client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    assert result.failure_code == INGRESS_SINGLE_INVOCATION_SEAM
    assert result.reads == ()
    assert result.live_ops_native_invoked is False
    assert result.composition_completed is False
    assert provider.requests == []
    assert read_client.operations == []
