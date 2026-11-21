"""Genuine offline two-step Live Ops execution on one retained plan.

Each step brings its own proof, grant, native run, scoped read, receipt,
and reconciliation. A failed prerequisite admits nothing for the dependent.
"""

from __future__ import annotations

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.live_ops_model_contracts import LiveOpsProviderFailureKind
from wilvor_ai.live_ops_specialist import LiveOpsProviderError, LiveOpsSpecialist
from wilvor_ai.master_contracts import MasterInvocationAuthorization
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import issue_production_execution_grant
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.master_session_origin_boundary import (
    AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE,
    INVOCATION_SELECTION_LIMIT,
)
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.stage12_evidence_reconciliation import (
    Stage12CorrelationDefect,
    Stage12EvidenceReconciliationRequest,
    reconcile_stage12_evidence,
)
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.stage12_grant_ledger import Stage12AttemptDisposition, Stage12GrantLedgerBoundary
from wilvor_ai.stage12_ingress_principal import Stage12IngressPrincipalPort
from wilvor_ai.stage12_integration_host import production_boundaries
from wilvor_ai.stage12_specialist_orchestration import Stage12SpecialistOrchestrator
from wilvor_ai.stage12_multistep_orchestration import (
    SHARED_CONTRACT_BLOCKER,
    Stage12StepRuntimeState,
)
from wilvor_ai.stage12_scoped_read import Stage12ReadRefusal, Stage12ScopedRead
from tests.contracts.test_stage12_integration_host import (
    EVALUATION,
    OBSERVED,
    OWNER,
    _closed_response,
    _coverage_from_turn,
    _host_identity,
    _integration,
    _material,
    _runtime,
    _tools,
)
from tests.contracts.test_stage12_multistep_orchestration import _chain, _run


def _two_material(record):
    material = _material(record)
    material["step_host_identities"] = {
        "live-1": _host_identity(record, proof_id="proof-stage12-live-1"),
        "live-2": _host_identity(record, proof_id="proof-stage12-live-2"),
    }
    return material


def _two_script():
    return [
        _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
        _coverage_from_turn,
        _tools(("get_aircraft_operational_context", {"aircraft_id": "AC2"})),
        _coverage_from_turn,
    ]


def _aircraft_rows(on_call=None):
    rows = {
        ("aircraft", "ac1"): {
            "aircraft_id": "ac1",
            "source_version": "aircraft-v1",
            "observed_at_utc": OBSERVED,
        },
        ("aircraft", "ac2"): {
            "aircraft_id": "ac2",
            "source_version": "aircraft-v2",
            "observed_at_utc": OBSERVED,
        },
    }
    if on_call is None:
        return bind_offline_aws_read_client(get_items=rows)
    return bind_offline_aws_read_client(get_items=rows, on_call=on_call)


def _execute(host, port, script, client, **kwargs):
    from tests.contracts.test_stage12_integration_host import FakeProvider

    provider = kwargs.pop("provider", None)
    if provider is None:
        provider = FakeProvider(script)
    runtime = kwargs.pop("runtime", None)
    if runtime is None:
        runtime = _runtime(provider)
    result = host.run_nonproduction_multistep(
        port,
        _two_material(host._record),
        live_ops_runtime=runtime,
        read_client=client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1", "ac2"}),
        **kwargs,
    )
    return result, provider


def test_two_live_ops_steps_execute_with_independent_authority(monkeypatch: pytest.MonkeyPatch):
    host, _ledger, port = _integration(*_chain())
    sequence: list[str] = []
    legacy = {"evaluate": 0, "associate": 0}
    original_admit = Stage12IngressPrincipalPort.evaluate_retained_member
    original_evaluate = Stage12IngressPrincipalPort.evaluate
    original_associate = MasterPlanningSessionRegistry.associate_invocation
    original_run = LiveOpsSpecialist.run
    original_read = Stage12ScopedRead.execute

    def admit(self, **kwargs):
        if self is port:
            sequence.append("admit")
        return original_admit(self, **kwargs)

    def evaluate(self, **kwargs):
        if self is port:
            legacy["evaluate"] += 1
        return original_evaluate(self, **kwargs)

    def associate(self, *args, **kwargs):
        if self is host._registry:
            legacy["associate"] += 1
        return original_associate(self, *args, **kwargs)

    def run(self, request, trusted):
        sequence.append("run-enter")
        result = original_run(self, request, trusted)
        sequence.append("run-return")
        return result

    def read(self, *args, **kwargs):
        sequence.append("read")
        return original_read(self, *args, **kwargs)

    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate_retained_member", admit)
    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate", evaluate)
    monkeypatch.setattr(MasterPlanningSessionRegistry, "associate_invocation", associate)
    monkeypatch.setattr(LiveOpsSpecialist, "run", run)
    monkeypatch.setattr(Stage12ScopedRead, "execute", read)

    client = _aircraft_rows()
    result, provider = _execute(host, port, _two_script(), client)
    first, second = result.steps
    left, right = result.authorized_attempts

    assert sequence == [
        "admit",
        "run-enter",
        "read",
        "run-return",
        "admit",
        "run-enter",
        "read",
        "run-return",
    ]
    assert legacy == {"evaluate": 0, "associate": 0}
    with pytest.raises(ContractValidationError, match="invalid_session_state"):
        host._registry.selected_invocation(host._record)
    retained = host._registry.retained_plan_invocations(host._record)
    assert retained[0] is host.plan.steps[0].invocation
    assert retained[1] is host.plan.steps[1].invocation
    assert result.execution_order == ("live-1", "live-2")
    assert first.state is Stage12StepRuntimeState.COMPLETED
    assert second.state is Stage12StepRuntimeState.COMPLETED
    assert first.native_live_ops_invoked is True
    assert second.native_live_ops_invoked is True
    assert second.depends_on == ("live-1",)
    assert result.two_step_execution_completed is True
    assert result.plan_coverage_complete is False
    assert result.shared_contract_blocker == SHARED_CONTRACT_BLOCKER

    assert left.handoff.proof_id == "proof-stage12-live-1"
    assert right.handoff.proof_id == "proof-stage12-live-2"
    assert left.handoff.principal_ref != right.handoff.principal_ref
    assert left.handoff.master_request_id == right.handoff.master_request_id
    assert left.handoff.planning_session_id == right.handoff.planning_session_id
    assert left.handoff.correlation_id == right.handoff.correlation_id
    assert left.handoff.gateway_request_id == right.handoff.gateway_request_id
    assert left.attempt.invocation_id != right.attempt.invocation_id
    assert left.attempt.grant_nonce != right.attempt.grant_nonce
    assert left.attempt.attempt_token != right.attempt.attempt_token
    assert left.envelope.idempotency_key == f"grant-{host._record.session_id}-live-1"
    assert right.envelope.idempotency_key == f"grant-{host._record.session_id}-live-2"
    assert left.consume.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    assert right.consume.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    assert host.plan.steps[0].invocation.specialist_request_id != host.plan.steps[1].invocation.specialist_request_id

    assert client.operations == ["get_item", "get_item"]
    assert len(provider.requests) == 4
    assert len(result.reads) == 2
    assert len(result.reconciliations) == 2
    assert len(result.tool_adaptations) == 2
    assert result.reads[0].receipt.invocation_id == first.invocation_id
    assert result.reads[1].receipt.invocation_id == second.invocation_id
    assert result.reads[0].receipt is not result.reads[1].receipt
    assert result.reads[0].receipt.record_ids == ("ac1",)
    assert result.reads[1].receipt.record_ids == ("ac2",)
    assert result.tool_adaptations[0].tool_call_id != result.tool_adaptations[1].tool_call_id
    assert result.reconciliations[0].consumed_attempt is left.attempt
    assert result.reconciliations[1].consumed_attempt is right.attempt
    assert result.reconciliations[0].invocation_ids == (first.invocation_id,)
    assert result.reconciliations[1].invocation_ids == (second.invocation_id,)
    assert result.reconciliations[0].receipt is result.reads[0].receipt
    assert result.reconciliations[1].receipt is result.reads[1].receipt
    assert Stage12CorrelationDefect.INVOCATION_MISMATCH not in result.reconciliations[0].correlation_defects
    assert Stage12CorrelationDefect.INVOCATION_MISMATCH not in result.reconciliations[1].correlation_defects

    crossed = reconcile_stage12_evidence(
        Stage12EvidenceReconciliationRequest(
            authorization=host.plan.steps[1].invocation,
            consumed_attempt=right.attempt,
            receipt=result.reads[0].receipt,
            native_artifact=result.reconciliations[1].native_artifact,
            native_live_ops=result.reconciliations[1].native_live_ops,
            live_ops_sources=result.reconciliations[1].live_ops_sources,
        )
    )
    assert Stage12CorrelationDefect.INVOCATION_MISMATCH in crossed.correlation_defects
    assert crossed.claims_admitted is False

    assert result.response is not None
    _closed_response(result.response)
    assert result.claims_admitted is False
    assert result.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.response.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert result.production_grant_issued is False
    flags = production_boundaries()
    assert flags["production_grant_issuance_available"] is False
    assert flags["production_dispatch_enabled"] is False
    assert flags["production_read_executor_enabled"] is False
    assert flags["source_authentication_enabled"] is False
    assert INVOCATION_SELECTION_LIMIT == 1
    assert AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE is False
    with pytest.raises(ContractValidationError):
        issue_production_execution_grant()

    replay = host.replay_sealed(right)
    assert replay.disposition is Stage12AttemptDisposition.REPLAYED
    assert len(provider.requests) == 4


def test_failed_first_step_admits_nothing_for_the_dependent(monkeypatch: pytest.MonkeyPatch):
    host, _ledger, port = _integration(*_chain())
    admits: list[str] = []
    consumes: list[str] = []
    original_admit = Stage12IngressPrincipalPort.evaluate_retained_member
    original_consume = Stage12GrantLedgerBoundary.consume_local_grant

    def admit(self, **kwargs):
        if self is port:
            admits.append(kwargs["invocation"].invocation_id)
        return original_admit(self, **kwargs)

    def consume(self, *args, **kwargs):
        if self is host.boundary:
            consumes.append(kwargs["envelope"].invocation_id)
        return original_consume(self, *args, **kwargs)

    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate_retained_member", admit)
    monkeypatch.setattr(Stage12GrantLedgerBoundary, "consume_local_grant", consume)
    client = _aircraft_rows()
    from tests.contracts.test_stage12_integration_host import FakeProvider

    provider = FakeProvider([LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT)])
    result, _provider = _execute(host, port, [], client, provider=provider)
    assert result.steps[0].state is Stage12StepRuntimeState.FAILED
    assert result.steps[0].native_live_ops_invoked is False
    assert result.steps[1].state is Stage12StepRuntimeState.BLOCKED
    assert result.steps[1].reason == "BLOCKED_DEPENDENCY"
    assert result.steps[1].grant_idempotency_key is None
    assert admits == [host.plan.steps[0].invocation.invocation_id]
    assert consumes == [host.plan.steps[0].invocation.invocation_id]
    assert client.operations == []
    assert result.two_step_execution_completed is False


def test_session_close_between_steps_blocks_the_second_admission(monkeypatch: pytest.MonkeyPatch):
    host, _ledger, port = _integration(*_chain())
    admits: list[str] = []
    original_admit = Stage12IngressPrincipalPort.evaluate_retained_member
    original_execute = Stage12SpecialistOrchestrator.execute

    def admit(self, **kwargs):
        if self is port:
            admits.append(kwargs["invocation"].invocation_id)
        return original_admit(self, **kwargs)

    def execute(self, **kwargs):
        result = original_execute(host._orchestrator, **kwargs)
        host._registry.close(host._record)
        return result

    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate_retained_member", admit)
    monkeypatch.setattr(Stage12SpecialistOrchestrator, "execute", execute)
    client = _aircraft_rows()
    result, provider = _execute(host, port, _two_script(), client)
    assert result.steps[0].state is Stage12StepRuntimeState.COMPLETED
    assert result.steps[1].reason == "session_closed"
    assert result.steps[1].grant_idempotency_key is None
    assert result.steps[1].specialist_invoked is False
    assert len(admits) == 1
    assert client.operations == ["get_item"]
    assert len(provider.requests) == 2
    assert result.two_step_execution_completed is False


def test_replayed_second_proof_does_not_consume_or_read(monkeypatch: pytest.MonkeyPatch):
    host, _ledger, port = _integration(*_chain())
    admitted: list[object] = []
    original_admit = Stage12IngressPrincipalPort.evaluate_retained_member

    def admit(self, **kwargs):
        result = original_admit(self, **kwargs)
        if self is port:
            admitted.append(result)
        return result

    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate_retained_member", admit)
    client = _aircraft_rows()
    result = _run(host, port, __import__(
        "tests.contracts.test_stage12_integration_host",
        fromlist=["FakeProvider"],
    ).FakeProvider(_two_script()), client)
    assert result.steps[0].native_live_ops_invoked is True
    assert result.steps[1].state is Stage12StepRuntimeState.BLOCKED
    assert result.steps[1].reason == "replayed_principal"
    assert result.steps[1].grant_idempotency_key is None
    assert result.steps[1].read_client_invoked is False
    assert client.operations == ["get_item"]
    assert len(result.authorized_attempts) == 1
    assert result.two_step_execution_completed is False
    replay_material = _material(host._record)
    replay_material["registry"] = host._registry
    replay_material["planning_record"] = host._record
    replay_material["invocation"] = host.plan.steps[1].invocation
    with pytest.raises(ContractValidationError) as replayed:
        port.evaluate_retained_member(**replay_material)
    assert replayed.value.errors == ("replayed_principal",)
    with pytest.raises(ContractValidationError) as presented:
        port.present_again(admitted[0])
    assert presented.value.errors == ("replayed_principal",)


def test_stale_second_fence_does_not_read_or_use_the_first_fence():
    host, _ledger, port = _integration(*_chain())
    client = _aircraft_rows()
    result, provider = _execute(host, port, _two_script(), client, stale_step_id="live-2")
    assert result.steps[0].native_live_ops_invoked is True
    assert result.steps[1].state is Stage12StepRuntimeState.FAILED
    assert result.steps[1].reason == "stale_fence"
    assert result.steps[1].native_live_ops_invoked is False
    assert result.steps[1].read_client_invoked is False
    assert result.steps[1].grant_idempotency_key != result.steps[0].grant_idempotency_key
    assert result.steps[1].attempt_token != result.steps[0].attempt_token
    stale_reads = [item for item in result.reads if item.refusal is Stage12ReadRefusal.STALE_ATTEMPT]
    assert stale_reads
    assert all(item.adapter_invoked is False for item in stale_reads)
    assert client.operations == ["get_item"]
    assert len(provider.requests) == 2
    assert result.two_step_execution_completed is False


def test_cancellation_before_step_two_does_not_dispatch_it():
    host, _ledger, port = _integration(*_chain())
    client = _aircraft_rows()
    result, provider = _execute(host, port, _two_script(), client, cancel_step_id="live-2")
    assert result.steps[0].native_live_ops_invoked is True
    assert result.steps[1].state is Stage12StepRuntimeState.CANCELED
    assert result.steps[1].specialist_invoked is False
    assert result.steps[1].read_client_invoked is False
    assert result.steps[1].grant_idempotency_key is not None
    assert result.steps[1].grant_idempotency_key != result.steps[0].grant_idempotency_key
    assert client.operations == ["get_item"]
    assert len(provider.requests) == 2
    assert result.two_step_execution_completed is False


def test_shared_deadline_blocks_step_two_before_its_read():
    host, _ledger, port = _integration(*_chain())
    client = _aircraft_rows()
    result, provider = _execute(host, port, _two_script(), client, deadline_step_id="live-2")
    assert result.steps[0].native_live_ops_invoked is True
    assert result.steps[1].state is Stage12StepRuntimeState.FAILED
    assert result.steps[1].reason == "deadline_expired"
    assert result.steps[1].native_live_ops_invoked is False
    assert result.steps[1].read_client_invoked is False
    expired = [item for item in result.reads if item.refusal is not None]
    assert expired
    assert all(item.adapter_invoked is False for item in expired)
    assert client.operations == ["get_item"]
    assert provider.requests
    assert result.two_step_execution_completed is False


def test_substituted_invocation_is_not_admitted(monkeypatch: pytest.MonkeyPatch):
    host, _ledger, port = _integration(*_chain())
    admits: list[str] = []
    original_admit = Stage12IngressPrincipalPort.evaluate_retained_member
    original_members = MasterPlanningSessionRegistry.retained_plan_invocations
    original_execute = Stage12SpecialistOrchestrator.execute
    swapped = {"ready": False}

    def admit(self, **kwargs):
        if self is port:
            admits.append(kwargs["invocation"].invocation_id)
        return original_admit(self, **kwargs)

    def execute(self, **kwargs):
        result = original_execute(host._orchestrator, **kwargs)
        swapped["ready"] = True
        return result

    def members(self, record):
        retained = original_members(self, record)
        if self is not host._registry or not swapped["ready"]:
            return retained
        copy = MasterInvocationAuthorization.from_dict(retained[1].to_dict())
        return (retained[0], copy)

    monkeypatch.setattr(Stage12IngressPrincipalPort, "evaluate_retained_member", admit)
    monkeypatch.setattr(Stage12SpecialistOrchestrator, "execute", execute)
    monkeypatch.setattr(MasterPlanningSessionRegistry, "retained_plan_invocations", members)
    client = _aircraft_rows()
    result, _provider = _execute(host, port, _two_script(), client)
    assert result.steps[0].native_live_ops_invoked is True
    assert result.steps[1].reason == "invocation_not_retained"
    assert result.steps[1].grant_idempotency_key is None
    assert len(admits) == 1
    assert client.operations == ["get_item"]
    assert result.two_step_execution_completed is False


def test_wrong_resource_and_missing_native_evidence_do_not_complete_step_two():
    from tests.contracts.test_stage12_integration_host import FakeProvider

    host, _ledger, port = _integration(*_chain())
    hazard_script = [
        _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
        _coverage_from_turn,
        _tools(("search_current_hazards", {"region": "CA"})),
        _coverage_from_turn,
    ]
    client = _aircraft_rows()
    hazard, _provider = _execute(host, port, hazard_script, client)
    assert hazard.steps[0].native_live_ops_invoked is True
    assert hazard.steps[1].native_live_ops_invoked is False
    assert hazard.steps[1].state is not Stage12StepRuntimeState.COMPLETED
    assert client.operations == ["get_item"]
    assert hazard.two_step_execution_completed is False

    wildcard_host, _ledger2, wildcard_port = _integration(*_chain())
    wildcard_script = [
        _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
        _coverage_from_turn,
        _tools(("get_aircraft_operational_context", {"aircraft_id": "*"})),
        _coverage_from_turn,
    ]
    wildcard_client = _aircraft_rows()
    wildcard, _ignored = _execute(wildcard_host, wildcard_port, wildcard_script, wildcard_client)
    assert wildcard.steps[1].native_live_ops_invoked is False
    assert wildcard.two_step_execution_completed is False
    assert wildcard_client.operations == ["get_item"]

    empty_host, _ledger3, empty_port = _integration(*_chain())
    empty_client = _aircraft_rows()
    empty_provider = FakeProvider(
        [
            _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
            _coverage_from_turn,
            LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT),
        ]
    )
    empty, _same = _execute(empty_host, empty_port, [], empty_client, provider=empty_provider)
    assert empty.steps[0].native_live_ops_invoked is True
    assert empty.steps[1].state is Stage12StepRuntimeState.FAILED
    assert empty.steps[1].reason == "LIVE_OPS_PROVIDER_FAILED"
    assert empty.steps[1].native_live_ops_invoked is False
    assert empty.two_step_execution_completed is False
    assert empty_client.operations == ["get_item"]


def test_incomplete_dependency_is_not_two_step_completion():
    from tests.contracts.test_stage12_integration_host import FakeProvider

    host, _ledger, port = _integration(*_chain())
    client = _aircraft_rows()
    provider = FakeProvider(
        [
            _tools(("get_aircraft_operational_context", {"aircraft_id": "AC1"})),
            _coverage_from_turn,
            LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT),
        ]
    )
    result, _provider = _execute(host, port, [], client, provider=provider)
    assert result.steps[1].native_live_ops_invoked is False
    assert result.two_step_execution_completed is False
    assert result.steps[0].native_live_ops_invoked is True
