"""Stage 12 Agent D: native specialist orchestration on the existing Master seams.

Offline only. Injected provider and fake Live Ops tables. No AWS, Terraform, or model APIs.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.fixtures import live_ops_domain_fixtures as fixtures
from wilvor_ai.contracts import AgentCapability, ContractValidationError, TemporalScope
from wilvor_ai.decision_contracts import RiskPresence, StoredRiskLevel
from wilvor_ai.live_ops_claims import (
    LiveOpsCountMetric,
    LiveOpsCountMode,
    LiveOpsExecutedScope,
    ScopedCountClaim,
)
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsProviderFailureKind,
)
from wilvor_ai.live_ops_public_contracts import (
    LiveOpsPublicVerificationOutcome,
    LiveOpsRunRequest,
    LiveOpsRunResult,
    LiveOpsRunStatus,
    LiveOpsTrustedContext,
)
from wilvor_ai.live_ops_specialist import LiveOpsProviderError
from wilvor_ai.master_authorized_scheduler_adapter import (
    PRODUCTION_DISPATCH_ENABLED,
    MasterAuthorizedSchedulerAdapter,
    open_nonproduction_scheduler_seal,
)
from wilvor_ai.master_contracts import (
    MasterPurpose,
    MasterRequirement,
    MasterSpecialist,
    observe_typed_aircraft_id,
)
from wilvor_ai.master_decision_target_resolver import (
    DecisionResolutionDefect,
    DecisionResolutionStatus,
    FakeAircraftRead,
    FakeDecisionReadCatalog,
    FakeRiskRecord,
)
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import (
    GrantEvaluationClock,
    GrantLifecycle,
    LocalHarnessConsumptionLedger,
    LocalHarnessGrantIssuer,
    LogicalReadOperation,
    MasterExecutionGrantEnvelope,
    evaluate_grant_envelope,
)
from wilvor_ai.master_execution_ledger import (
    InMemoryMasterExecutionLedgerStore,
    MasterExecutionLedger,
    MasterExecutionLedgerEnvelope,
    MasterExecutionLedgerOutcome,
    MasterExecutionLedgerState,
)
from wilvor_ai.master_host_scheduler_integration import issued_grant_bindings
from wilvor_ai.master_orchestration import SyntheticOutcome, SyntheticWorkerResult
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.master_read_resource_guard import server_read_budget, server_read_resources
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
)
from wilvor_ai.master_specialist_runtime_contract import invoke_specialist
from wilvor_ai.model_contracts import ProposedToolCall
from wilvor_ai.sprint3c_specialist_orchestration import (
    Sprint3CConsumedDispatchAuthority,
    Sprint3CLiveOpsRuntimeInjection,
    Sprint3CNativeSpecialistOrchestrator,
)
from wilvor_ai.sprint4_decision_live import PRODUCTION_DECISION_LIVE_AWS_ENABLED
from wilvor_ai.sprint4_historical_query_runtime import PRODUCTION_HISTORICAL_ATHENA_ENABLED
from wilvor_ai.stage12_specialist_orchestration import (
    STAGE12_DECISION_NATIVE_REQUEST_ENABLED,
    STAGE12_HISTORICAL_FINALIZATION_ENABLED,
    STAGE12_MODEL_CLAIM_IS_DISPATCH_AUTHORITY,
    STAGE12_NATIVE_EXECUTION_IS_SOURCE_EVIDENCE,
    STAGE12_PRODUCTION_DISPATCH_ENABLED,
    STAGE12_READY_TO_EXECUTE_IS_PERMISSION,
    Stage12SpecialistOrchestrator,
    Stage12StepDisposition,
    bind_native_live_ops_result,
)
from wilvor_ai import live_ops as live_ops_module


TEXT = "Which aircraft are currently affected by hazards, and what recorded risks apply?"
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
HISTORY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
RISK = AgentCapability.EXPLAIN_EXISTING_RISK
BEFORE = "2026-01-15T00:10:00Z"
DEADLINE = "2026-01-15T00:30:00Z"
EXPIRES = "2026-01-15T00:30:00Z"
ACCEPTED = "2026-01-15T00:00:01Z"
LATE = "2026-01-15T00:31:00Z"
GRANT_NOW = datetime(2026, 1, 15, 0, 10, tzinfo=timezone.utc)
OWNER = "ledger-owner-stage12"
PRINCIPAL = "principal-stage12"
POLICY = "policy-rev-stage12"
AIRCRAFT = "AC-1"
OTHER = "AC-2"
MODULE = (
    Path(__file__).resolve().parents[2]
    / "functions"
    / "shared"
    / "wilvor_ai"
    / "stage12_specialist_orchestration.py"
)
TOOLS = {
    MasterSpecialist.LIVE_OPS: "get_aircraft_operational_context",
    MasterSpecialist.HISTORICAL_ANALYTICS: "summarize_historical_encounters",
    MasterSpecialist.DECISION: "get_current_risk_evidence",
}
TEMPORAL = {
    MasterSpecialist.LIVE_OPS: (TemporalScope.CURRENT,),
    MasterSpecialist.HISTORICAL_ANALYTICS: (TemporalScope.HISTORICAL,),
    MasterSpecialist.DECISION: (TemporalScope.CURRENT,),
}
_TOOL_NAMES = (
    "search_current_hazards",
    "search_current_impacts",
    "search_current_encounters",
    "get_observed_network_state",
    "get_aircraft_operational_context",
    "get_hazard_operational_context",
    "get_airport_operational_context",
    "find_aircraft_by_callsign",
)


class FakeProvider:
    """Deterministic injected provider. Not a vendor client."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests = []

    def complete(self, turn):
        self.requests.append(turn)
        if not self.steps:
            raise RuntimeError("script exhausted")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return step(turn)
        return step


class RecordingFakeHandlers(dict):
    """Fake-table handlers. A successful call is not source authentication."""

    def __init__(self, log):
        super().__init__()
        self.log = log
        for name in _TOOL_NAMES:
            self[name] = self._wrap(getattr(live_ops_module, name), name)

    def _wrap(self, function, name):
        log = self.log

        def handler(call, **kwargs):
            log.append((name, dict(kwargs)))
            return function(call, **kwargs)

        return handler


def _ids():
    state = {"n": 0}

    def factory():
        state["n"] += 1
        return "tool-" + str(state["n"])

    return factory


def _tools(*calls):
    proposed = tuple(
        item if isinstance(item, ProposedToolCall) else ProposedToolCall(item[0], item[1])
        for item in calls
    )
    return LiveOpsModelDecision(kind=LiveOpsModelDecisionKind.TOOL_CALLS, tool_calls=proposed)


def _claims(*items):
    return LiveOpsModelDecision(kind=LiveOpsModelDecisionKind.FINAL_CLAIMS, claims=tuple(items))


def _network_claim(projection):
    return ScopedCountClaim(
        tool_call_id=projection.tool_call_id,
        tool_name=projection.tool_name,
        metric=LiveOpsCountMetric.NETWORK_AIRCRAFT_COUNT,
        mode=LiveOpsCountMode.EXACT_RETURNED_SET,
        value=projection.data["current_aircraft_count"],
        scope=LiveOpsExecutedScope(),
    )


def _network_from_turn(turn):
    return _claims(_network_claim(turn.tool_results[-1]))


def _success_script():
    return [_tools(("get_observed_network_state", {})), _network_from_turn]


def _context(**overrides: object) -> MasterPlanningContext:
    values: dict[str, object] = {
        "master_request_id": "master-req-stage12-1",
        "correlation_id": "corr-stage12-1",
        "application_request_time_utc": ACCEPTED,
        "canonical_user_text": TEXT,
    }
    values.update(overrides)
    return MasterPlanningContext(**values)  # type: ignore[arg-type]


def _work(*capabilities: AgentCapability) -> tuple[MasterProposedCapability, ...]:
    return tuple(MasterProposedCapability(item, MasterRequirement.REQUIRED) for item in capabilities)


def _step(
    step_id: str,
    specialist: MasterSpecialist,
    capability: AgentCapability,
    **overrides: object,
) -> MasterProposedStep:
    values: dict[str, object] = {
        "step_id": step_id,
        "specialist": specialist,
        "purpose": MasterPurpose.ANSWER,
        "requirement": MasterRequirement.REQUIRED,
        "capability": capability,
    }
    values.update(overrides)
    return MasterProposedStep(**values)  # type: ignore[arg-type]


def _live(step_id: str = "live-1", **overrides: object) -> MasterProposedStep:
    return _step(
        step_id,
        MasterSpecialist.LIVE_OPS,
        LIVE,
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
        **overrides,
    )


def _history(step_id: str = "hist-1", **overrides: object) -> MasterProposedStep:
    values: dict[str, object] = {
        "temporal_intent": MasterRouteTemporalIntent.HISTORICAL,
        "historical_start_utc": "2026-01-01T00:00:00Z",
        "historical_end_utc": "2026-01-02T00:00:00Z",
    }
    values.update(overrides)
    return _step(step_id, MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, **values)


def _decision(step_id: str = "dec-1", **overrides: object) -> MasterProposedStep:
    return _step(
        step_id,
        MasterSpecialist.DECISION,
        RISK,
        temporal_intent=MasterRouteTemporalIntent.CURRENT,
        **overrides,
    )


def _scope(specialist: MasterSpecialist, tool_name: str) -> tuple[LogicalReadOperation, ...]:
    pairs = sorted(server_read_resources(specialist, tool_name), key=lambda item: (item[0], item[1].value))
    return tuple(LogicalReadOperation(resource_id, operation) for resource_id, operation in pairs)


class Harness:
    def __init__(
        self,
        capabilities: tuple[MasterProposedCapability, ...],
        steps: tuple[MasterProposedStep, ...],
        **context_overrides: object,
    ) -> None:
        self.registry = MasterPlanningSessionRegistry()
        proposal = MasterRouteProposal(user_text=TEXT, capabilities=capabilities, steps=steps)
        self.record = self.registry.open_session(proposal, _context(**context_overrides))
        decision = self.registry.decision_for(self.record)
        assert decision.outcome is MasterRouteOutcome.AUTHORIZED_PLAN
        assert decision.plan is not None
        assert decision.execution_authority is MasterRouteExecutionAuthority.DENIED
        self.plan = decision.plan
        self.clock = GrantEvaluationClock(GRANT_NOW)
        self.issuer = LocalHarnessGrantIssuer(self.clock)
        self.consumption = LocalHarnessConsumptionLedger()
        self.execution = MasterExecutionLedger(InMemoryMasterExecutionLedgerStore())
        self.principal = self.issuer.seal_principal(PRINCIPAL)
        self.seal = open_nonproduction_scheduler_seal()
        self.adapter = MasterAuthorizedSchedulerAdapter(
            self.registry,
            self.record,
            deadline_utc=DEADLINE,
            integration_seal=self.seal,
        )
        self.native = Sprint3CNativeSpecialistOrchestrator(
            self.adapter,
            issuer=self.issuer,
            execution_ledger=self.execution,
        )
        self.stage12 = Stage12SpecialistOrchestrator(
            registry=self.registry,
            record=self.record,
            adapter=self.adapter,
            native=self.native,
        )

    def step(self, step_id: str):
        return next(item for item in self.plan.steps if item.step_id == step_id)

    def grant_envelope(self, step) -> MasterExecutionGrantEnvelope:
        context = self.adapter.bounded_context(step.invocation, now_utc=BEFORE)
        specialist = step.invocation.specialist
        _executions, turns, calls = server_read_budget(specialist)
        tool_name = TOOLS[specialist]
        return MasterExecutionGrantEnvelope(
            master_request_id=context.master_request_id,
            planning_session_id=context.planning_session_id,
            step_id=context.step_id,
            invocation_id=context.invocation_id,
            specialist=context.specialist,
            purpose=context.purpose,
            capability=context.capability,
            principal_ref=PRINCIPAL,
            policy_revision=POLICY,
            tool_name=tool_name,
            resource_scope=_scope(specialist, tool_name),
            region_scope=("CA",),
            temporal_scopes=TEMPORAL[specialist],
            historical_window=context.historical_window,
            decision_target_scope=context.decision_target_scope,
            accepted_at_utc=context.accepted_at_utc,
            deadline_utc=context.deadline_utc,
            expires_at_utc=EXPIRES,
            idempotency_key=f"grant-{context.planning_session_id}-{context.step_id}",
            max_model_turns=turns,
            max_tool_calls=calls,
            correlation_id=context.correlation_id,
        )

    def ledger_envelope(self, step) -> MasterExecutionLedgerEnvelope:
        context = self.adapter.bounded_context(step.invocation, now_utc=BEFORE)
        _executions, turns, calls = server_read_budget(step.invocation.specialist)
        target = context.decision_target_scope if context.decision_target_scope is not None else "not-a-decision-target"
        values: dict[str, object] = {
            "master_request_id": context.master_request_id,
            "planning_session_id": context.planning_session_id,
            "step_id": context.step_id,
            "invocation_id": context.invocation_id,
            "specialist": context.specialist,
            "purpose": context.purpose,
            "capability": context.capability,
            "principal_ref": PRINCIPAL,
            "policy_revision": POLICY,
            "resource_scope": "keyed-read-label",
            "region_scope": "not-geographic-verification",
            "decision_target_scope": target,
            "accepted_at_utc": context.accepted_at_utc,
            "deadline_utc": context.deadline_utc,
            "idempotency_key": f"ledger-{context.planning_session_id}-{context.step_id}",
            "max_model_turns": turns,
            "max_tool_calls": calls,
            "correlation_id": context.correlation_id,
        }
        if context.historical_window is not None:
            values["historical_start_utc"] = context.historical_window[0]
            values["historical_end_utc"] = context.historical_window[1]
        return MasterExecutionLedgerEnvelope(**values)  # type: ignore[arg-type]

    def consume(self, envelope: MasterExecutionGrantEnvelope, *, consume: bool = True):
        evaluation = evaluate_grant_envelope(envelope)
        assert evaluation.bounds_accepted is True
        assert evaluation.establishes_authority is False
        grant = self.issuer.issue(self.issuer.prepare(envelope, self.principal))
        if consume:
            consumption = self.issuer.consume(
                grant,
                self.consumption,
                **issued_grant_bindings(envelope, self.principal),
            )
            assert consumption.local_harness_consumption_recorded is True
            assert consumption.dispatch_permitted is False
            assert consumption.lifecycle is GrantLifecycle.CONSUMED_LOCAL_HARNESS
        return grant

    def start(self, envelope: MasterExecutionLedgerEnvelope) -> tuple[str, int, str]:
        reserved = self.execution.reserve_once(envelope, owner_id=OWNER, now_utc=BEFORE, lease_seconds=60)
        assert reserved.outcome is MasterExecutionLedgerOutcome.CLAIMED
        assert reserved.attempt_token is not None
        assert reserved.fence_epoch is not None
        started = self.execution.mark_started(
            envelope,
            owner_id=OWNER,
            attempt_token=reserved.attempt_token,
            fence_epoch=reserved.fence_epoch,
            now_utc=BEFORE,
        )
        assert started.state is MasterExecutionLedgerState.STARTED
        assert started.specialist_executed is False
        assert isinstance(started.grant_nonce, str)
        return reserved.attempt_token, reserved.fence_epoch, started.grant_nonce

    def authority(self, step, *, consume: bool = True, start: bool = True, **fence_overrides: object):
        grant_envelope = self.grant_envelope(step)
        grant = self.consume(grant_envelope, consume=consume)
        ledger_envelope = self.ledger_envelope(step)
        if start:
            token, fence, nonce = self.start(ledger_envelope)
        else:
            reserved = self.execution.reserve_once(
                ledger_envelope,
                owner_id=OWNER,
                now_utc=BEFORE,
                lease_seconds=60,
            )
            assert reserved.attempt_token is not None and reserved.fence_epoch is not None
            token, fence, nonce = reserved.attempt_token, reserved.fence_epoch, reserved.grant_nonce or "missing-nonce"
        values: dict[str, object] = {
            "grant": grant,
            "owner_id": OWNER,
            "attempt_token": token,
            "fence_epoch": fence,
            "grant_nonce": nonce,
            "principal": self.principal,
            "grant_envelope": grant_envelope,
            "ledger_envelope": ledger_envelope,
        }
        values.update(fence_overrides)
        return Sprint3CConsumedDispatchAuthority(**values)  # type: ignore[arg-type]


def _runtime(provider, log=None, **overrides: object) -> Sprint3CLiveOpsRuntimeInjection:
    if log is None:
        log = []
    values: dict[str, object] = {
        "provider": provider,
        "tables": fixtures.california_tables(),
        "now_epoch": fixtures.NOW,
        "handlers": RecordingFakeHandlers(log),
        "tool_call_id_factory": _ids(),
    }
    values.update(overrides)
    return Sprint3CLiveOpsRuntimeInjection(**values)  # type: ignore[arg-type]


def _live_harness() -> Harness:
    return Harness(_work(LIVE), (_live(),))


def _catalog() -> FakeDecisionReadCatalog:
    return FakeDecisionReadCatalog(
        aircraft=(
            FakeAircraftRead(
                aircraft_id=AIRCRAFT,
                callsign="UAL100",
                state_fresh=True,
                population_member=True,
                in_request_scope=True,
                risk=FakeRiskRecord(RiskPresence.PRESENT, StoredRiskLevel.HIGH),
            ),
        )
    )


def _run(harness: Harness, provider, authority_overrides=None, **kwargs):
    step = harness.step("live-1")
    authority = harness.authority(step, **(authority_overrides or {}))
    return harness.stage12.execute(
        now_utc=kwargs.pop("now_utc", BEFORE),
        authorities={"live-1": authority},
        live_ops_runtime=kwargs.pop("runtime", _runtime(provider)),
        **kwargs,
    )


def test_valid_nonproduction_live_ops_invocation_preserves_correlation_ids():
    harness = _live_harness()
    log: list[object] = []
    provider = FakeProvider(_success_script())
    step = harness.step("live-1")
    assert step.ready_to_execute is True
    authority = harness.authority(step)
    report = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"live-1": authority},
        live_ops_runtime=_runtime(provider, log),
    )

    assert report.partial is False
    assert report.dispatch_permitted is False
    assert report.readiness_dispatch_permitted is False
    assert report.production_dispatch_enabled is False
    assert report.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert report.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert report.ready_to_execute_is_permission is False
    assert report.evaluation_copied_from_request is False
    assert len(report.steps) == 1
    outcome = report.steps[0]
    assert outcome.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
    assert outcome.planning_ready_to_execute is True
    assert outcome.owner_id == OWNER
    assert outcome.attempt_token == authority.attempt_token
    assert outcome.fence_epoch == authority.fence_epoch
    assert outcome.grant_nonce == authority.grant_nonce
    budget = server_read_budget(MasterSpecialist.LIVE_OPS)
    assert (outcome.max_executions, outcome.max_model_turns, outcome.max_tool_calls) == budget
    live = outcome.live_ops
    assert live is not None
    assert live.live_ops_run_invoked is True
    assert live.readiness_dispatch_permitted is False
    assert live.specialist_invoked_by_bridge is False
    assert live.native_execution_is_source_evidence is False
    assert live.dispatch_permitted is False
    assert isinstance(live.native_result, LiveOpsRunResult)
    assert live.native_result is live.execution.native_result
    assert live.mapped.native_result is live.native_result
    assert live.admission_sources.result is live.native_result
    assert isinstance(live.admission_sources.request, LiveOpsRunRequest)
    assert isinstance(live.admission_sources.context, LiveOpsTrustedContext)
    assert live.admission_sources.request is live.execution.bridge.request
    assert type(provider).__module__.split(".", 1)[0] not in {"boto3", "botocore", "anthropic", "openai"}
    assert provider.requests
    assert live.native_result.execution_status is LiveOpsRunStatus.COMPLETED
    assert live.mapped.verification_outcome is LiveOpsPublicVerificationOutcome.ALL_VERIFIED
    assert [item[0] for item in log] == ["get_observed_network_state"]
    identities = (
        outcome.master_request_id,
        outcome.planning_session_id,
        outcome.step_id,
        outcome.invocation_id,
        outcome.specialist_request_id,
        outcome.correlation_id,
    )
    assert len(set(identities)) == 6
    assert outcome.idempotency_key not in identities
    assert report.correlation_id == "corr-stage12-1"
    assert outcome.correlation_id == report.correlation_id
    assert live.native_result.correlation_id == report.correlation_id
    assert live.admission_sources.context.correlation_id == report.correlation_id
    assert live.execution.bridge.correlation_id == report.correlation_id
    assert live.execution.identity.correlation_id == report.correlation_id
    assert outcome.planning_session_id == harness.record.session_id
    assert outcome.invocation_id == step.invocation.invocation_id
    assert outcome.specialist_request_id == live.execution.bridge.specialist_request_id
    assert outcome.master_request_id == report.master_request_id
    assert live.admission_sources.context.now_epoch != int(
        datetime.strptime(ACCEPTED, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    )


def test_unconsumed_grant_does_not_call_run():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="consumed_grant_required"):
        _run(harness, provider, authority_overrides={"consume": False})
    assert provider.requests == []


def test_stale_fence_is_rejected_before_run():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="stale_fence"):
        _run(harness, provider, authority_overrides={"fence_epoch": 99})
    assert provider.requests == []


def test_duplicate_dispatch_is_rejected():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    step = harness.step("live-1")
    authority = harness.authority(step)
    runtime = _runtime(provider)
    first = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"live-1": authority},
        live_ops_runtime=runtime,
    )
    assert first.steps[0].disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
    replay = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="duplicate_dispatch"):
        harness.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": authority},
            live_ops_runtime=_runtime(replay),
        )
    assert replay.requests == []


def test_cancellation_fails_before_run():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="schedule_cancelled"):
        _run(harness, provider, runtime=_runtime(provider, cancelled=lambda: True))
    assert provider.requests == []


def test_expired_deadline_fails_before_run():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="deadline_expired"):
        _run(harness, provider, now_utc=LATE)
    assert provider.requests == []


def test_invalid_dependency_is_rejected_before_run():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="missing_dependency_id"):
        _run(harness, provider, dependency_edges=(("live-1", "missing-step"),))
    assert provider.requests == []

    dependent = Harness(
        _work(LIVE, RISK),
        (_live(), _decision(depends_on=("live-1",))),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    dependent_provider = FakeProvider(_success_script())
    live = dependent.authority(dependent.step("live-1"))
    decision = dependent.authority(dependent.step("dec-1"))
    with pytest.raises(ContractValidationError, match="invalid_depends_on"):
        dependent.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": live, "dec-1": decision},
            live_ops_runtime=_runtime(dependent_provider),
            decision_catalog=_catalog(),
            selected_step_id="dec-1",
            typed_aircraft_observations=(observe_typed_aircraft_id(AIRCRAFT),),
        )
    assert dependent_provider.requests == []

    reversed_edges = (("live-1", "dec-1"),)
    with pytest.raises(ContractValidationError, match="invalid_depends_on"):
        dependent.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": live, "dec-1": decision},
            live_ops_runtime=_runtime(FakeProvider(_success_script())),
            decision_catalog=_catalog(),
            dependency_edges=reversed_edges,
        )


def test_malformed_native_result_is_rejected():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    authority = harness.authority(harness.step("live-1"))
    scripted = SyntheticWorkerResult(
        master_request_id="master-req-stage12-1",
        correlation_id="corr-stage12-scripted",
        invocation_id="invocation-scripted",
        specialist_request_id="specialist-scripted",
        specialist=MasterSpecialist.LIVE_OPS,
        outcome=SyntheticOutcome.SYNTHETIC_COMPLETED,
        note="scripted",
    )
    with pytest.raises(ContractValidationError, match="specialist_execution_not_granted"):
        harness.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": authority},
            live_ops_runtime=_runtime(provider),
            supplied_native_result=scripted,
        )
    assert provider.requests == []

    report = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"live-1": authority},
        live_ops_runtime=_runtime(FakeProvider(_success_script())),
    )
    live = report.steps[0].live_ops
    assert live is not None
    forged = replace(live.native_result, request_id="forged-request-id")
    with pytest.raises(ContractValidationError, match="request_id_mismatch"):
        bind_native_live_ops_result(
            live.execution.bridge,
            forged,
            source_observation_epoch=fixtures.NOW,
        )
    with pytest.raises(ContractValidationError, match="specialist_execution_not_granted"):
        bind_native_live_ops_result(
            live.execution.bridge,
            scripted,
            source_observation_epoch=fixtures.NOW,
        )
    with pytest.raises(ContractValidationError, match="invalid_live_ops_result"):
        bind_native_live_ops_result(
            live.execution.bridge,
            {"verified": True},
            source_observation_epoch=fixtures.NOW,
        )
    preserved = bind_native_live_ops_result(
        live.execution.bridge,
        live.native_result,
        source_observation_epoch=fixtures.NOW,
    )
    assert preserved.native_result is live.native_result
    assert preserved.specialist_invoked_by_bridge is False
    assert preserved.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED


def test_provider_failure_is_preserved_and_blocks_the_dependent_step():
    harness = Harness(
        _work(LIVE, RISK),
        (_live(), _decision(depends_on=("live-1",))),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    provider = FakeProvider([LiveOpsProviderError(LiveOpsProviderFailureKind.MALFORMED_OUTPUT)])
    live = harness.authority(harness.step("live-1"))
    decision = harness.authority(harness.step("dec-1"))
    report = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"live-1": live, "dec-1": decision},
        live_ops_runtime=_runtime(provider),
        decision_catalog=_catalog(),
        typed_aircraft_observations=(observe_typed_aircraft_id(AIRCRAFT),),
    )

    assert report.partial is True
    assert report.dispatch_permitted is False
    assert provider.requests
    live_outcome, decision_outcome = report.steps
    assert live_outcome.disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED
    assert live_outcome.live_ops is not None
    assert live_outcome.live_ops.native_result.execution_status is LiveOpsRunStatus.PROVIDER_FAILED
    assert live_outcome.live_ops.native_result is live_outcome.live_ops.admission_sources.result
    assert live_outcome.live_ops.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert live_outcome.live_ops.readiness_dispatch_permitted is False
    assert live_outcome.correlation_id == report.correlation_id
    assert decision_outcome.disposition is Stage12StepDisposition.BLOCKED_DEPENDENCY
    assert decision_outcome.decision is None
    assert decision_outcome.failure_code == "dependency_failed"
    assert decision_outcome.dispatch_permitted is False
    assert decision_outcome.correlation_id == report.correlation_id
    assert decision_outcome.invocation_id != live_outcome.invocation_id


def test_historical_and_decision_stay_blocked_without_native_execution():
    historical = Harness(_work(HISTORY), (_history(),))
    history_step = historical.step("hist-1")
    history_authority = historical.authority(history_step)
    history_report = historical.stage12.execute(
        now_utc=BEFORE,
        authorities={"hist-1": history_authority},
    )
    history_outcome = history_report.steps[0]
    assert history_outcome.disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS
    assert history_outcome.historical is not None
    assert history_outcome.historical.dispatch_permitted is False
    assert history_outcome.historical.finalization_performed is False
    assert history_outcome.historical.evidence_issued is False
    assert history_outcome.historical.native_run_invoked is False
    assert history_outcome.historical.envelope.native_run is None
    assert history_outcome.historical.readiness.correlation_gaps
    assert history_outcome.historical.readiness.stops_before_execution_authorization is True
    assert history_outcome.correlation_id == history_report.correlation_id
    assert history_outcome.fence_epoch == history_authority.fence_epoch
    assert history_outcome.owner_id == OWNER
    assert history_report.partial is False
    assert history_report.dispatch_permitted is False

    unconsumed = Harness(_work(HISTORY), (_history(),))
    with pytest.raises(ContractValidationError, match="consumed_grant_required"):
        unconsumed.stage12.execute(
            now_utc=BEFORE,
            authorities={"hist-1": unconsumed.authority(unconsumed.step("hist-1"), consume=False)},
        )

    decision_harness = Harness(
        _work(RISK),
        (_decision(),),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    decision_report = decision_harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"dec-1": decision_harness.authority(decision_harness.step("dec-1"))},
        decision_catalog=_catalog(),
        typed_aircraft_observations=(observe_typed_aircraft_id(AIRCRAFT),),
    )
    decision_outcome = decision_report.steps[0]
    assert decision_outcome.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET
    assert decision_outcome.decision is not None
    assert decision_outcome.decision.dispatch_permitted is False
    assert decision_outcome.decision.native_run_invoked is False
    assert decision_outcome.decision.native_request_built is False
    assert decision_outcome.decision.trusted_target_issued is False
    assert decision_outcome.decision.resolution.decision_request is None
    assert decision_outcome.decision.readiness.dispatch_permitted is False
    assert decision_outcome.decision.resolution.status is DecisionResolutionStatus.UNIQUE_CANDIDATE_NOT_ELIGIBLE
    assert decision_outcome.correlation_id == decision_report.correlation_id
    assert decision_report.execution_authority is MasterRouteExecutionAuthority.DENIED

    denied = Harness(
        _work(RISK),
        (_decision(),),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    with pytest.raises(ContractValidationError, match="consumed_grant_required"):
        denied.stage12.execute(
            now_utc=BEFORE,
            authorities={"dec-1": denied.authority(denied.step("dec-1"), consume=False)},
            decision_catalog=_catalog(),
        )


def test_conflicting_decision_targets_are_not_a_native_request():
    harness = Harness(
        _work(RISK),
        (_decision(),),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    catalog = FakeDecisionReadCatalog(
        aircraft=(
            FakeAircraftRead(
                aircraft_id=AIRCRAFT,
                callsign=None,
                state_fresh=True,
                population_member=True,
                in_request_scope=True,
                risk=FakeRiskRecord(RiskPresence.PRESENT, StoredRiskLevel.HIGH),
            ),
            FakeAircraftRead(
                aircraft_id=OTHER,
                callsign=None,
                state_fresh=True,
                population_member=True,
                in_request_scope=True,
                risk=FakeRiskRecord(RiskPresence.PRESENT, StoredRiskLevel.HIGH),
            ),
        )
    )
    report = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={"dec-1": harness.authority(harness.step("dec-1"))},
        decision_catalog=catalog,
        typed_aircraft_observations=(
            observe_typed_aircraft_id(AIRCRAFT),
            observe_typed_aircraft_id(OTHER),
        ),
    )
    resolution = report.steps[0].decision.resolution
    assert resolution.status is DecisionResolutionStatus.REJECTED
    assert DecisionResolutionDefect.AIRCRAFT_ID_MISMATCH in resolution.defects
    assert resolution.decision_request is None
    assert resolution.native_request_built is False
    assert resolution.dispatch_permitted is False


def test_completed_live_ops_does_not_authorize_the_decision_dependency():
    harness = Harness(
        _work(LIVE, RISK),
        (_live(), _decision(depends_on=("live-1",))),
        target_candidate_aircraft_id=AIRCRAFT,
    )
    provider = FakeProvider(_success_script())
    report = harness.stage12.execute(
        now_utc=BEFORE,
        authorities={
            "live-1": harness.authority(harness.step("live-1")),
            "dec-1": harness.authority(harness.step("dec-1")),
        },
        live_ops_runtime=_runtime(provider),
        decision_catalog=_catalog(),
        typed_aircraft_observations=(observe_typed_aircraft_id(AIRCRAFT),),
    )
    assert report.partial is True
    live_outcome, decision_outcome = report.steps
    assert live_outcome.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
    assert live_outcome.live_ops is not None
    assert live_outcome.live_ops.readiness_dispatch_permitted is False
    assert decision_outcome.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET
    assert decision_outcome.decision is not None
    assert decision_outcome.decision.resolution.decision_request is None
    assert decision_outcome.decision.dispatch_permitted is False
    assert decision_outcome.planning_ready_to_execute is False
    assert live_outcome.correlation_id == decision_outcome.correlation_id == report.correlation_id
    assert live_outcome.planning_session_id == decision_outcome.planning_session_id
    assert live_outcome.invocation_id != decision_outcome.invocation_id


def test_model_authorization_and_plan_readiness_do_not_dispatch():
    harness = _live_harness()
    provider = FakeProvider(_success_script())
    authority = harness.authority(harness.step("live-1"))
    with pytest.raises(ContractValidationError, match="model_origin_dispatch_rejected"):
        harness.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": authority},
            live_ops_runtime=_runtime(provider),
            model_authorization={"authorized": True, "dispatch": True},
        )
    assert provider.requests == []

    readiness = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="execution_authority_not_granted"):
        harness.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": authority},
            live_ops_runtime=_runtime(readiness),
            permit_from_plan_readiness=True,
        )
    assert readiness.requests == []

    claimed = FakeProvider(_success_script())
    with pytest.raises(ContractValidationError, match="model_origin_dispatch_rejected"):
        harness.stage12.execute(
            now_utc=BEFORE,
            authorities={"live-1": {"dispatch_permitted": True}},
            live_ops_runtime=_runtime(claimed),
        )
    assert claimed.requests == []


def test_closed_flags_and_forbidden_executors_stay_closed():
    assert STAGE12_PRODUCTION_DISPATCH_ENABLED is False
    assert STAGE12_NATIVE_EXECUTION_IS_SOURCE_EVIDENCE is False
    assert STAGE12_READY_TO_EXECUTE_IS_PERMISSION is False
    assert STAGE12_MODEL_CLAIM_IS_DISPATCH_AUTHORITY is False
    assert STAGE12_HISTORICAL_FINALIZATION_ENABLED is False
    assert STAGE12_DECISION_NATIVE_REQUEST_ENABLED is False
    assert PRODUCTION_DISPATCH_ENABLED is False
    assert PRODUCTION_HISTORICAL_ATHENA_ENABLED is False
    assert PRODUCTION_DECISION_LIVE_AWS_ENABLED is False
    with pytest.raises(ContractValidationError, match="specialist_invocation_not_granted"):
        invoke_specialist()

    source = MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_imports = {
        "anthropic",
        "boto3",
        "botocore",
        "openai",
        "wilvor_ai.sprint3d_native_specialists",
        "wilvor_ai.stage12_scoped_read",
        "wilvor_ai.stage12_evidence_reconciliation",
        "wilvor_ai.stage12_grounded_response",
        "wilvor_ai.live_ops_specialist",
        "wilvor_ai.historical_specialist",
        "wilvor_ai.decision_specialist",
    }
    assert forbidden_imports.isdisjoint(imported)
    for forbidden in (
        "LiveOpsSpecialist(",
        "HistoricalAnalyticsSpecialist(",
        "DecisionSpecialist(",
        "finalize_historical_specialist_run(",
        "execute_historical_native(",
        "execute_decision_native(",
        "execute_sprint5_historical_athena(",
        "execute_sprint4_decision_live(",
    ):
        assert forbidden not in source
    assert "STAGE12_PRODUCTION_DISPATCH_ENABLED = True" not in source
