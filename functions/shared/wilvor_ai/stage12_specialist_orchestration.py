"""Stage 12 native specialist orchestration for one retained Master plan.

Live Operations runs only through ``Sprint3CNativeSpecialistOrchestrator``.
Historical correlation and Decision target resolution stop on the existing
readiness gates. This module does not issue a grant, authenticate a source,
or open production dispatch.

A structurally ready plan is not permission to execute. A model-supplied
authorization claim is not a consumed attempt.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from wilvor_ai.contracts import AgentCapability, ContractValidationError, TemporalScope
from wilvor_ai.live_ops_public_contracts import (
    LiveOpsRunRequest,
    LiveOpsRunResult,
    LiveOpsRunStatus,
    LiveOpsTrustedContext,
)
from wilvor_ai.master_authorized_scheduler_adapter import (
    PRODUCTION_DISPATCH_ENABLED,
    MasterAuthorizedSchedulerAdapter,
)
from wilvor_ai.master_contracts import (
    MasterProductionAuthority,
    MasterPurpose,
    MasterSpecialist,
)
from wilvor_ai.master_decision_execution_readiness import (
    MasterDecisionExecutionReadiness,
    assess_master_decision_execution_readiness,
)
from wilvor_ai.master_decision_target_resolver import (
    FakeDecisionReadCatalog,
    MasterDecisionTargetResolution,
    resolve_master_decision_target,
)
from wilvor_ai.master_evidence_admission import (
    LiveOpsAdmissionSources,
    MasterSourceAuthenticity,
)
from wilvor_ai.master_execution_fanout import MasterSchedulingState
from wilvor_ai.master_historical_binding import prepare_master_historical_binding
from wilvor_ai.master_historical_execution_readiness import (
    MasterHistoricalExecutionReadiness,
    assess_master_historical_execution_readiness,
    historical_native_result_correlation_gaps,
)
from wilvor_ai.master_historical_native_bridge import (
    MasterHistoricalNativeBridgeEnvelope,
    correlate_master_historical_native_result,
    prepare_master_historical_native_invocation,
)
from wilvor_ai.master_live_ops_binding import prepare_master_live_ops_binding
from wilvor_ai.master_live_ops_native_bridge import (
    MasterLiveOpsNativeResult,
    accept_native_live_ops_result,
    prepare_master_live_ops_native_bridge,
    reject_unauthorized_selectors,
)
from wilvor_ai.master_parallel_contracts import MasterParallelContractBundle
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
)
from wilvor_ai.master_read_resource_guard import server_read_budget
from wilvor_ai.master_routing import (
    MAX_DECISION_STEPS,
    MAX_HISTORICAL_WINDOW,
    MAX_ROUTE_STEPS,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRoutePlan,
    MasterRouteStepPlan,
)
from wilvor_ai.master_specialist_adapters import describe_planned_adapters
from wilvor_ai.sprint3c_specialist_orchestration import (
    Sprint3CBoundInvocationIdentity,
    Sprint3CConsumedDispatchAuthority,
    Sprint3CLiveOpsNativeExecution,
    Sprint3CLiveOpsRuntimeInjection,
    Sprint3CNativeSpecialistOrchestrator,
    assert_production_dispatch_closed,
)

STAGE12_SPECIALIST_ORCHESTRATION_SCHEMA_VERSION = (
    "wilvor.ai.stage12.specialist_orchestration.v1"
)
STAGE12_PRODUCTION_DISPATCH_ENABLED = False
STAGE12_NATIVE_EXECUTION_IS_SOURCE_EVIDENCE = False
STAGE12_READY_TO_EXECUTE_IS_PERMISSION = False
STAGE12_MODEL_CLAIM_IS_DISPATCH_AUTHORITY = False
STAGE12_HISTORICAL_FINALIZATION_ENABLED = False
STAGE12_DECISION_NATIVE_REQUEST_ENABLED = False

_SCHEDULING_CLAIMER = "stage12-scheduler"
_REFUSED_RESULT_TYPES = frozenset(
    {
        "SyntheticWorkerResult",
        "ScriptedWorkerObservation",
        "ScriptedTestWorker",
        "SchedulerInvocationOutcome",
        "NativeSpecialistExecutionResult",
    }
)
_VENDOR_MODULES = frozenset({"boto3", "botocore", "anthropic", "openai"})
_LIVE_CAPABILITY = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
_HISTORICAL_CAPABILITY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
_DECISION_CAPABILITIES = frozenset(
    {
        AgentCapability.EXPLAIN_EXISTING_RISK,
        AgentCapability.EXPLAIN_EXISTING_RECOMMENDATIONS,
    }
)
_DECISION_SCOPES = frozenset(
    {
        (TemporalScope.CURRENT,),
        (TemporalScope.PERSISTED,),
        (TemporalScope.CURRENT, TemporalScope.PERSISTED),
    }
)


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _closed(value: object, denied: object, code: str) -> None:
    if value is not denied:
        _fail(code)


def _whole_second(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


class Stage12StepDisposition(str, Enum):
    """What this module did with one planned step. None of these grant execution."""

    LIVE_OPS_INVOKED = "LIVE_OPS_INVOKED"
    LIVE_OPS_PROVIDER_FAILED = "LIVE_OPS_PROVIDER_FAILED"
    LIVE_OPS_NOT_COMPLETED = "LIVE_OPS_NOT_COMPLETED"
    BLOCKED_HISTORICAL_READINESS = "BLOCKED_HISTORICAL_READINESS"
    BLOCKED_DECISION_TARGET = "BLOCKED_DECISION_TARGET"
    BLOCKED_DEPENDENCY = "BLOCKED_DEPENDENCY"


@dataclass(frozen=True)
class Stage12LiveOpsCorrelation:
    """Native Live Ops result beside the host fence. The bridge did not call ``run``."""

    execution: Sprint3CLiveOpsNativeExecution
    mapped: MasterLiveOpsNativeResult
    native_result: LiveOpsRunResult
    admission_sources: LiveOpsAdmissionSources
    live_ops_run_invoked: bool = True
    specialist_invoked_by_bridge: bool = False
    dispatch_permitted: bool = False
    readiness_dispatch_permitted: bool = False
    native_execution_is_source_evidence: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    production_authority: MasterProductionAuthority = MasterProductionAuthority.DENIED
    production_dispatch: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.execution, Sprint3CLiveOpsNativeExecution):
            _fail("invalid_live_ops_result")
        if not isinstance(self.mapped, MasterLiveOpsNativeResult):
            _fail("invalid_live_ops_result")
        if not isinstance(self.native_result, LiveOpsRunResult):
            _fail("invalid_live_ops_result")
        if self.mapped.native_result is not self.native_result:
            _fail("verified_claims_not_native")
        if self.execution.native_result is not self.native_result:
            _fail("verified_claims_not_native")
        if not isinstance(self.admission_sources, LiveOpsAdmissionSources):
            _fail("invalid_live_ops_result")
        if self.admission_sources.result is not self.native_result:
            _fail("verified_claims_not_native")
        if not isinstance(self.admission_sources.request, LiveOpsRunRequest):
            _fail("invalid_live_ops_request")
        if not isinstance(self.admission_sources.context, LiveOpsTrustedContext):
            _fail("invalid_live_ops_context")
        if self.admission_sources.context.correlation_id != self.native_result.correlation_id:
            _fail("correlation_mismatch")
        _closed(self.live_ops_run_invoked, True, "specialist_execution_not_granted")
        _closed(self.specialist_invoked_by_bridge, False, "execution_not_granted")
        _closed(self.mapped.specialist_invoked_by_bridge, False, "execution_not_granted")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.readiness_dispatch_permitted, False, "execution_not_granted")
        _closed(self.native_execution_is_source_evidence, False, "source_authenticity_not_established")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )
        _closed(
            self.production_authority,
            MasterProductionAuthority.DENIED,
            "production_authority_not_issued",
        )
        _closed(self.production_dispatch, False, "production_dispatch_disabled")


@dataclass(frozen=True)
class Stage12HistoricalCorrelation:
    """Historical host envelope stopped before finalization and before native ``run``."""

    envelope: MasterHistoricalNativeBridgeEnvelope
    readiness: MasterHistoricalExecutionReadiness
    dispatch_permitted: bool = False
    finalization_performed: bool = False
    evidence_issued: bool = False
    native_run_invoked: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED

    def __post_init__(self) -> None:
        if not isinstance(self.envelope, MasterHistoricalNativeBridgeEnvelope):
            _fail("invalid_historical_binding")
        if not isinstance(self.readiness, MasterHistoricalExecutionReadiness):
            _fail("invalid_historical_planning_facts")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.readiness.dispatch_permitted, False, "execution_not_granted")
        _closed(self.envelope.dispatch_permitted, False, "execution_not_granted")
        _closed(self.finalization_performed, False, "historical_finalization_not_performed")
        _closed(self.readiness.finalization_performed, False, "historical_finalization_not_performed")
        _closed(self.envelope.finalization_performed, False, "historical_finalization_not_performed")
        _closed(self.evidence_issued, False, "verified_evidence_not_issued")
        _closed(self.readiness.evidence_issued, False, "verified_evidence_not_issued")
        _closed(self.envelope.evidence_issued, False, "verified_evidence_not_issued")
        _closed(self.native_run_invoked, False, "execution_not_granted")
        _closed(self.readiness.stops_before_execution_authorization, True, "execution_not_granted")
        if self.envelope.native_run is not None or self.readiness.historical_run is not None:
            _fail("execution_not_granted")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )


@dataclass(frozen=True)
class Stage12DecisionCorrelation:
    """Decision resolution stopped before a native request exists."""

    resolution: MasterDecisionTargetResolution
    readiness: MasterDecisionExecutionReadiness
    dispatch_permitted: bool = False
    native_run_invoked: bool = False
    native_request_built: bool = False
    trusted_target_issued: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED

    def __post_init__(self) -> None:
        if not isinstance(self.resolution, MasterDecisionTargetResolution):
            _fail("invalid_decision_target_resolution")
        if not isinstance(self.readiness, MasterDecisionExecutionReadiness):
            _fail("invalid_decision_readiness")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.readiness.dispatch_permitted, False, "execution_not_granted")
        _closed(self.resolution.dispatch_permitted, False, "execution_not_granted")
        _closed(self.native_run_invoked, False, "execution_not_granted")
        _closed(self.native_request_built, False, "execution_not_granted")
        _closed(self.resolution.native_request_built, False, "execution_not_granted")
        _closed(self.trusted_target_issued, False, "execution_not_granted")
        _closed(self.resolution.trusted_target_issued, False, "execution_not_granted")
        _closed(self.resolution.decision_request, None, "execution_not_granted")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )


@dataclass(frozen=True)
class Stage12StepOutcome:
    """One planned step correlated for Agent E. A blocked step did not run."""

    step_id: str
    invocation_id: str
    specialist_request_id: str
    correlation_id: str
    master_request_id: str
    planning_session_id: str
    specialist: MasterSpecialist
    purpose: MasterPurpose
    capability: AgentCapability
    disposition: Stage12StepDisposition
    max_executions: int
    max_model_turns: int
    max_tool_calls: int
    planning_ready_to_execute: bool
    owner_id: str | None = None
    attempt_token: str | None = None
    fence_epoch: int | None = None
    grant_nonce: str | None = None
    idempotency_key: str | None = None
    failure_code: str | None = None
    blocks_dependents: bool = False
    live_ops: Stage12LiveOpsCorrelation | None = None
    historical: Stage12HistoricalCorrelation | None = None
    decision: Stage12DecisionCorrelation | None = None
    dispatch_permitted: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    production_dispatch: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.disposition, Stage12StepDisposition):
            _fail("invalid_schedule")
        if not isinstance(self.specialist, MasterSpecialist):
            _fail("invalid_specialist")
        identities = (
            self.master_request_id,
            self.planning_session_id,
            self.step_id,
            self.invocation_id,
            self.specialist_request_id,
            self.correlation_id,
        )
        if len(set(identities)) != 6:
            _fail("request_identity_not_distinct")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.production_dispatch, False, "production_dispatch_disabled")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )
        if self.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED:
            if self.live_ops is None or self.blocks_dependents is not False:
                _fail("invalid_live_ops_result")
        elif self.disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED:
            if self.live_ops is None or self.blocks_dependents is not True:
                _fail("invalid_live_ops_result")
        elif self.disposition is Stage12StepDisposition.LIVE_OPS_NOT_COMPLETED:
            if self.live_ops is None or self.blocks_dependents is not True:
                _fail("invalid_live_ops_result")
        elif self.disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS:
            if self.historical is None or self.live_ops is not None or self.decision is not None:
                _fail("invalid_historical_binding")
        elif self.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET:
            if self.decision is None or self.live_ops is not None or self.historical is not None:
                _fail("invalid_decision_target_resolution")
        elif self.disposition is Stage12StepDisposition.BLOCKED_DEPENDENCY:
            if self.live_ops is not None or self.historical is not None or self.decision is not None:
                _fail("invalid_depends_on")
            if not self.blocks_dependents:
                _fail("invalid_depends_on")


@dataclass(frozen=True)
class Stage12SpecialistOrchestrationReport:
    """Correlated native outcomes for one planning session. Authority stays denied."""

    planning_session_id: str
    master_request_id: str
    correlation_id: str
    steps: tuple[Stage12StepOutcome, ...]
    dependency_edges: tuple[tuple[str, str], ...]
    partial: bool
    schema_version: str = STAGE12_SPECIALIST_ORCHESTRATION_SCHEMA_VERSION
    dispatch_permitted: bool = False
    readiness_dispatch_permitted: bool = False
    production_dispatch_enabled: bool = False
    native_execution_is_source_evidence: bool = False
    ready_to_execute_is_permission: bool = False
    model_claim_is_dispatch_authority: bool = False
    evaluation_copied_from_request: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    production_authority: MasterProductionAuthority = MasterProductionAuthority.DENIED

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_SPECIALIST_ORCHESTRATION_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if not isinstance(self.steps, tuple) or not self.steps:
            _fail("invocation_not_in_plan")
        if any(not isinstance(item, Stage12StepOutcome) for item in self.steps):
            _fail("invalid_steps")
        for item in self.steps:
            if item.master_request_id != self.master_request_id:
                _fail("master_request_mismatch")
            if item.planning_session_id != self.planning_session_id:
                _fail("session_mismatch")
            if item.correlation_id != self.correlation_id:
                _fail("correlation_mismatch")
        if len({item.step_id for item in self.steps}) != len(self.steps):
            _fail("duplicate_step_id")
        if len({item.invocation_id for item in self.steps}) != len(self.steps):
            _fail("duplicate_invocation_id")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.readiness_dispatch_permitted, False, "execution_not_granted")
        _closed(self.production_dispatch_enabled, False, "production_dispatch_disabled")
        _closed(self.native_execution_is_source_evidence, False, "source_authenticity_not_established")
        _closed(self.ready_to_execute_is_permission, False, "execution_authority_not_granted")
        _closed(self.model_claim_is_dispatch_authority, False, "model_origin_dispatch_rejected")
        _closed(self.evaluation_copied_from_request, False, "evaluated_as_of_not_evidence")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )
        _closed(
            self.production_authority,
            MasterProductionAuthority.DENIED,
            "production_authority_not_issued",
        )
        if type(self.partial) is not bool:
            _fail("invalid_schedule")


def bind_native_live_ops_result(
    bridge: object,
    result: object,
    *,
    source_observation_epoch: int,
) -> MasterLiveOpsNativeResult:
    """Accept one native Live Ops result. A scripted worker note is refused.

    Identity failures raise. Accepting the result does not authenticate a
    source and does not record that the bridge invoked the specialist.
    """

    if type(result).__name__ in _REFUSED_RESULT_TYPES:
        _fail("specialist_execution_not_granted")
    if isinstance(result, Mapping) or not isinstance(result, LiveOpsRunResult):
        _fail("invalid_live_ops_result")
    mapped = accept_native_live_ops_result(
        bridge,  # type: ignore[arg-type]
        result,
        source_observation_epoch=source_observation_epoch,
    )
    if mapped.native_result is not result:
        _fail("verified_claims_not_native")
    _closed(mapped.specialist_invoked_by_bridge, False, "execution_not_granted")
    _closed(mapped.native_execution_is_source_evidence, False, "source_authenticity_not_established")
    _closed(
        mapped.source_authenticity,
        MasterSourceAuthenticity.NOT_ESTABLISHED,
        "source_authenticity_not_established",
    )
    return mapped


class Stage12SpecialistOrchestrator:
    """Schedule one retained plan through the existing nonproduction seams.

    Live Ops uses the Sprint 3C orchestrator. Historical and Decision stop
    on the readiness report and the target resolver. Dependencies are
    planning edges. Completing one edge does not authorize the next specialist.
    """

    def __init__(
        self,
        *,
        registry: MasterPlanningSessionRegistry,
        record: MasterPlanningSessionRecord,
        adapter: MasterAuthorizedSchedulerAdapter,
        native: Sprint3CNativeSpecialistOrchestrator,
    ) -> None:
        _assert_stage12_closed()
        if type(registry) is not MasterPlanningSessionRegistry:
            _fail("invalid_schedule")
        if type(record) is not MasterPlanningSessionRecord:
            _fail("session_mismatch")
        if type(adapter) is not MasterAuthorizedSchedulerAdapter:
            _fail("invalid_schedule")
        if type(native) is not Sprint3CNativeSpecialistOrchestrator:
            _fail("invalid_schedule")
        if adapter.production_dispatch_enabled is not False:
            _fail("production_dispatch_disabled")
        if adapter.nonproduction_seal is None:
            _fail("host_grant_authority_missing")
        if adapter.session_id != record.session_id:
            _fail("session_mismatch")
        retained = registry.plan_for(record)
        if retained is not adapter.fanout.plan:
            _fail("reconstructed_plan_rejected")
        if native.production_dispatch_enabled is not False:
            _fail("production_dispatch_disabled")
        self._registry = registry
        self._record = record
        self._adapter = adapter
        self._native = native

    @property
    def production_dispatch_enabled(self) -> bool:
        return False

    def execute(
        self,
        *,
        now_utc: str,
        authorities: Mapping[str, object],
        live_ops_runtime: object | None = None,
        decision_catalog: object | None = None,
        host_cancelled: Callable[[], bool] | None = None,
        model_authorization: object = None,
        dependency_edges: tuple[tuple[str, str], ...] | None = None,
        supplied_native_result: object = None,
        permit_from_plan_readiness: bool = False,
        selected_step_id: str | None = None,
        typed_aircraft_observations: tuple[object, ...] = (),
        callsign_observations: tuple[object, ...] = (),
        discoveries: tuple[object, ...] = (),
        entity_hints: tuple[object, ...] = (),
        population_observations: tuple[object, ...] = (),
    ) -> Stage12SpecialistOrchestrationReport:
        """Validate the retained route, then dispatch only consumed Live Ops steps.

        Historical and Decision steps are correlated and stopped. An unconsumed
        grant, a stale fence, a duplicate invocation, a missed deadline, and a
        host cancellation fail before a specialist runs.
        """

        _assert_stage12_closed()
        if model_authorization is not None:
            _fail("model_origin_dispatch_rejected")
        if supplied_native_result is not None:
            _fail("specialist_execution_not_granted")
        if permit_from_plan_readiness is not False:
            _fail("execution_authority_not_granted")
        if not isinstance(authorities, Mapping):
            _fail("consumed_grant_required")
        plan = self._validated_plan(now_utc)
        edges = self._require_dependency_edges(plan, dependency_edges)
        steps = self._selected_steps(plan, selected_step_id)
        context = self._adapter.bounded_context(steps[0].invocation, now_utc=now_utc)
        if now_utc >= context.deadline_utc:
            _fail("deadline_expired")
        _reject_cancelled(host_cancelled)
        outcomes: list[Stage12StepOutcome] = []
        block_rest = False
        for step in steps:
            if block_rest:
                outcomes.append(self._blocked_dependency(step, now_utc, "dependency_failed"))
                continue
            assessment = self._assessment(step, now_utc)
            if assessment in {
                MasterSchedulingState.COMPLETED,
                MasterSchedulingState.IN_PROGRESS,
                MasterSchedulingState.FAILED,
            }:
                _fail("duplicate_dispatch")
            if assessment is MasterSchedulingState.CANCELLED:
                _fail("schedule_cancelled")
            if assessment is not MasterSchedulingState.ELIGIBLE:
                if selected_step_id is not None and step.depends_on:
                    _fail("invalid_depends_on")
                if step.depends_on or assessment in {
                    MasterSchedulingState.PENDING,
                    MasterSchedulingState.SKIPPED,
                }:
                    outcomes.append(self._blocked_dependency(step, now_utc, "step_not_eligible"))
                    continue
                _fail("step_not_eligible")
            outcome = self._dispatch_eligible(
                plan,
                step,
                authorities.get(step.step_id),
                now_utc=now_utc,
                live_ops_runtime=live_ops_runtime,
                decision_catalog=decision_catalog,
                typed_aircraft_observations=typed_aircraft_observations,
                callsign_observations=callsign_observations,
                discoveries=discoveries,
                entity_hints=entity_hints,
                population_observations=population_observations,
            )
            outcomes.append(outcome)
            if outcome.blocks_dependents:
                block_rest = True
        return Stage12SpecialistOrchestrationReport(
            planning_session_id=self._record.session_id,
            master_request_id=plan.master_request_id,
            correlation_id=self._registry.context_for(self._record).correlation_id,
            steps=tuple(outcomes),
            dependency_edges=edges,
            partial=_partial(tuple(outcomes)),
        )

    def _validated_plan(self, now_utc: str) -> MasterRoutePlan:
        decision = self._registry.decision_for(self._record)
        plan = self._registry.plan_for(self._record)
        if decision.outcome is not MasterRouteOutcome.AUTHORIZED_PLAN or decision.plan is not plan:
            _fail("execution_authority_not_granted")
        if plan.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if plan.end_to_end_fulfilled:
            _fail("end_to_end_fulfillment_not_granted")
        if len(plan.steps) > MAX_ROUTE_STEPS:
            _fail("excessive_plan_size")
        decision_steps = sum(
            item.invocation.specialist is MasterSpecialist.DECISION for item in plan.steps
        )
        if decision_steps > MAX_DECISION_STEPS:
            _fail("decision_fanout_not_permitted")
        if not plan.steps:
            _fail("invocation_not_in_plan")
        for step in plan.steps:
            self._validate_step(plan, step, now_utc)
        return plan

    def _validate_step(self, plan: MasterRoutePlan, step: MasterRouteStepPlan, now_utc: str) -> None:
        if not isinstance(step, MasterRouteStepPlan):
            _fail("invalid_steps")
        specialist = step.invocation.specialist
        purpose = step.invocation.purpose
        if specialist is MasterSpecialist.LIVE_OPS:
            if purpose not in (MasterPurpose.ANSWER, MasterPurpose.DISCOVERY):
                _fail("invalid_purpose")
            if step.capability is not _LIVE_CAPABILITY:
                _fail("invalid_capability")
            if step.temporal_scopes != (TemporalScope.CURRENT,):
                _fail("invalid_temporal_scopes")
        elif specialist is MasterSpecialist.HISTORICAL_ANALYTICS:
            if purpose is not MasterPurpose.ANSWER:
                _fail("invalid_purpose")
            if step.capability is not _HISTORICAL_CAPABILITY:
                _fail("invalid_capability")
            if step.temporal_scopes != (TemporalScope.HISTORICAL,):
                _fail("invalid_temporal_scopes")
            self._require_historical_window(step)
        elif specialist is MasterSpecialist.DECISION:
            if purpose is not MasterPurpose.ANSWER:
                _fail("invalid_purpose")
            if step.capability not in _DECISION_CAPABILITIES:
                _fail("invalid_capability")
            if step.temporal_scopes not in _DECISION_SCOPES:
                _fail("invalid_temporal_scopes")
        else:
            _fail("invalid_specialist")
        if step.ready_to_execute is True and STAGE12_READY_TO_EXECUTE_IS_PERMISSION is not False:
            _fail("execution_authority_not_granted")
        context = self._adapter.bounded_context(step.invocation, now_utc=now_utc)
        specialist_request_id = step.invocation.specialist_request_id
        if not isinstance(specialist_request_id, str):
            _fail("specialist_request_id_required")
        identities = (
            context.master_request_id,
            context.planning_session_id,
            context.step_id,
            context.invocation_id,
            specialist_request_id,
            context.correlation_id,
        )
        if len(set(identities)) != 6:
            _fail("request_identity_not_distinct")
        if context.idempotency_key in identities:
            _fail("request_identity_not_distinct")
        if context.master_request_id != plan.master_request_id:
            _fail("master_request_mismatch")
        if context.planning_session_id != self._record.session_id:
            _fail("session_mismatch")
        if context.correlation_id != plan.steps[0].invocation.correlation_id:
            _fail("correlation_mismatch")
        budget = server_read_budget(specialist)
        if (context.max_executions, context.max_model_turns, context.max_tool_calls) != budget:
            _fail("server_budget_exceeded")
        known = {item.step_id for item in plan.steps}
        for dependency in step.depends_on:
            if dependency not in known:
                _fail("missing_dependency_id")
            if dependency == step.step_id:
                _fail("self_dependency")

    def _require_historical_window(self, step: MasterRouteStepPlan) -> None:
        if step.historical_start_utc is None or step.historical_end_utc is None:
            _fail("missing_historical_interval")
        start = _whole_second(step.historical_start_utc)
        end = _whole_second(step.historical_end_utc)
        if end <= start or end - start > MAX_HISTORICAL_WINDOW:
            _fail("historical_interval_escalation")

    def _require_dependency_edges(
        self,
        plan: MasterRoutePlan,
        supplied: tuple[tuple[str, str], ...] | None,
    ) -> tuple[tuple[str, str], ...]:
        retained = self._adapter.dependency_edges()
        known = {step.step_id for step in plan.steps}
        for source, target in retained:
            if source not in known or target not in known:
                _fail("missing_dependency_id")
            if source == target:
                _fail("self_dependency")
        if supplied is None:
            return retained
        if not isinstance(supplied, tuple):
            _fail("invalid_depends_on")
        for edge in supplied:
            if not isinstance(edge, tuple) or len(edge) != 2:
                _fail("invalid_depends_on")
            source, target = edge
            if not isinstance(source, str) or not isinstance(target, str):
                _fail("invalid_depends_on")
            if source not in known or target not in known:
                _fail("missing_dependency_id")
            if source == target:
                _fail("self_dependency")
        self._reject_dependency_cycle(supplied)
        if supplied != retained:
            _fail("invalid_depends_on")
        return retained

    def _reject_dependency_cycle(self, edges: tuple[tuple[str, str], ...]) -> None:
        graph: dict[str, list[str]] = {}
        for source, target in edges:
            graph.setdefault(source, []).append(target)
        visiting: set[str] = set()
        visited: set[str] = set()

        def walk(step_id: str) -> None:
            if step_id in visiting:
                _fail("cyclic_dependency")
            if step_id in visited:
                return
            visiting.add(step_id)
            for dependency in graph.get(step_id, ()):
                walk(dependency)
            visiting.remove(step_id)
            visited.add(step_id)

        for step_id in graph:
            walk(step_id)

    def _selected_steps(
        self,
        plan: MasterRoutePlan,
        selected_step_id: str | None,
    ) -> tuple[MasterRouteStepPlan, ...]:
        if selected_step_id is None:
            return plan.steps
        matches = tuple(step for step in plan.steps if step.step_id == selected_step_id)
        if len(matches) != 1:
            _fail("invocation_not_in_plan")
        return matches

    def _assessment(self, step: MasterRouteStepPlan, now_utc: str) -> MasterSchedulingState:
        described = {
            item.step_id: item.scheduling_state
            for item in self._adapter.describe(now_utc)
        }
        if step.step_id not in described:
            _fail("invocation_not_in_plan")
        return described[step.step_id]

    def _dispatch_eligible(
        self,
        plan: MasterRoutePlan,
        step: MasterRouteStepPlan,
        authority: object,
        *,
        now_utc: str,
        live_ops_runtime: object | None,
        decision_catalog: object | None,
        typed_aircraft_observations: tuple[object, ...],
        callsign_observations: tuple[object, ...],
        discoveries: tuple[object, ...],
        entity_hints: tuple[object, ...],
        population_observations: tuple[object, ...],
    ) -> Stage12StepOutcome:
        self._require_authority_object(authority)
        specialist = step.invocation.specialist
        if specialist is MasterSpecialist.LIVE_OPS:
            return self._execute_live_ops(plan, step, authority, live_ops_runtime, now_utc)
        if specialist is MasterSpecialist.HISTORICAL_ANALYTICS:
            return self._stop_historical(plan, step, authority, now_utc)
        if specialist is MasterSpecialist.DECISION:
            return self._stop_decision(
                plan,
                step,
                authority,
                decision_catalog,
                now_utc,
                typed_aircraft_observations,
                callsign_observations,
                discoveries,
                entity_hints,
                population_observations,
            )
        _fail("invalid_specialist")
        raise AssertionError("unreachable")

    def _execute_live_ops(
        self,
        plan: MasterRoutePlan,
        step: MasterRouteStepPlan,
        authority: object,
        runtime: object,
        now_utc: str,
    ) -> Stage12StepOutcome:
        if not isinstance(runtime, Sprint3CLiveOpsRuntimeInjection):
            _fail("model_origin_dispatch_rejected")
        provider_module = type(runtime.provider).__module__.split(".", 1)[0]
        if provider_module in _VENDOR_MODULES:
            _fail("model_origin_dispatch_rejected")
        _reject_cancelled(runtime.cancelled)
        bundle = self._bundle(plan)
        descriptor = self._descriptor(bundle, step.step_id)
        binding = prepare_master_live_ops_binding(bundle, descriptor)
        bridge = prepare_master_live_ops_native_bridge(binding)
        reject_unauthorized_selectors(bridge)
        executed = self._native.execute_live_ops(
            step.invocation,
            binding,
            authority,  # type: ignore[arg-type]
            runtime,
            now_utc=now_utc,
        )
        if executed.bridge.correlation_id != bridge.correlation_id:
            _fail("correlation_mismatch")
        if executed.identity.planning_session_id != self._record.session_id:
            _fail("session_mismatch")
        mapped = bind_native_live_ops_result(
            executed.bridge,
            executed.native_result,
            source_observation_epoch=runtime.now_epoch,
        )
        context = LiveOpsTrustedContext(
            tables=runtime.tables,
            now_epoch=runtime.now_epoch,
            correlation_id=executed.identity.correlation_id,
            max_model_turns=executed.identity.max_model_turns,
            max_tool_calls=executed.identity.max_tool_calls,
            clock=runtime.clock,
            deadline_epoch=runtime.deadline_epoch,
            cancelled=runtime.cancelled,
        )
        admission = LiveOpsAdmissionSources(
            request=executed.bridge.request,
            context=context,
            result=executed.native_result,
        )
        status = executed.native_result.execution_status
        if status is LiveOpsRunStatus.COMPLETED:
            disposition = Stage12StepDisposition.LIVE_OPS_INVOKED
            blocks = False
        elif status is LiveOpsRunStatus.PROVIDER_FAILED:
            disposition = Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED
            blocks = True
        else:
            disposition = Stage12StepDisposition.LIVE_OPS_NOT_COMPLETED
            blocks = True
        self._settle_live_ops(step, now_utc, blocks, status)
        live = Stage12LiveOpsCorrelation(
            execution=executed,
            mapped=mapped,
            native_result=executed.native_result,
            admission_sources=admission,
        )
        return self._outcome_from_identity(
            executed.identity,
            authority,
            disposition=disposition,
            planning_ready_to_execute=step.ready_to_execute,
            blocks_dependents=blocks,
            live_ops=live,
            failure_code=None if not blocks else status.value,
        )

    def _settle_live_ops(
        self,
        step: MasterRouteStepPlan,
        now_utc: str,
        blocks_dependents: bool,
        status: LiveOpsRunStatus,
    ) -> None:
        """Record scheduling completion. This does not authorize a dependent specialist."""

        self._adapter.fanout.claim(step.invocation, _SCHEDULING_CLAIMER, now_utc=now_utc)
        if not blocks_dependents and status is LiveOpsRunStatus.COMPLETED:
            self._adapter.fanout.complete(step.invocation, _SCHEDULING_CLAIMER, now_utc=now_utc)
            return
        reason = "provider_failed" if status is LiveOpsRunStatus.PROVIDER_FAILED else "live_ops_not_completed"
        self._adapter.fanout.fail(
            step.invocation,
            _SCHEDULING_CLAIMER,
            now_utc=now_utc,
            reason=reason,
        )

    def _stop_historical(
        self,
        plan: MasterRoutePlan,
        step: MasterRouteStepPlan,
        authority: object,
        now_utc: str,
    ) -> Stage12StepOutcome:
        identity, _context = self._native.reserve_native_dispatch(
            step.invocation,
            authority,  # type: ignore[arg-type]
            expected=MasterSpecialist.HISTORICAL_ANALYTICS,
            now_utc=now_utc,
        )
        bundle = self._bundle(plan)
        binding = prepare_master_historical_binding(bundle, self._descriptor(bundle, step.step_id))
        gaps = historical_native_result_correlation_gaps()
        if not gaps:
            _fail("invalid_native_result_gap")
        prepare_master_historical_native_invocation(binding)
        readiness = assess_master_historical_execution_readiness(binding)
        envelope = correlate_master_historical_native_result(binding)
        _closed(readiness.dispatch_permitted, False, "execution_not_granted")
        _closed(envelope.finalization_performed, False, "historical_finalization_not_performed")
        _closed(envelope.evidence_issued, False, "verified_evidence_not_issued")
        if identity.invocation_id != envelope.invocation_id:
            _fail("invocation_binding_mismatch")
        if identity.correlation_id != envelope.correlation_id:
            _fail("correlation_mismatch")
        historical = Stage12HistoricalCorrelation(envelope=envelope, readiness=readiness)
        return self._outcome_from_identity(
            identity,
            authority,
            disposition=Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS,
            planning_ready_to_execute=step.ready_to_execute,
            blocks_dependents=False,
            historical=historical,
            failure_code="dispatch_not_permitted",
        )

    def _stop_decision(
        self,
        plan: MasterRoutePlan,
        step: MasterRouteStepPlan,
        authority: object,
        catalog: object,
        now_utc: str,
        typed_aircraft_observations: tuple[object, ...],
        callsign_observations: tuple[object, ...],
        discoveries: tuple[object, ...],
        entity_hints: tuple[object, ...],
        population_observations: tuple[object, ...],
    ) -> Stage12StepOutcome:
        if not isinstance(catalog, FakeDecisionReadCatalog):
            _fail("invalid_decision_read")
        identity, _context = self._native.reserve_native_dispatch(
            step.invocation,
            authority,  # type: ignore[arg-type]
            expected=MasterSpecialist.DECISION,
            now_utc=now_utc,
        )
        bundle = self._bundle(plan)
        readiness = assess_master_decision_execution_readiness(
            bundle,
            self._descriptor(bundle, step.step_id),
            typed_aircraft_observations,  # type: ignore[arg-type]
            callsign_observations,  # type: ignore[arg-type]
            discoveries,  # type: ignore[arg-type]
            entity_hints,  # type: ignore[arg-type]
            population_observations,  # type: ignore[arg-type]
        )
        resolution = resolve_master_decision_target(readiness, catalog)
        _closed(readiness.dispatch_permitted, False, "execution_not_granted")
        _closed(resolution.decision_request, None, "execution_not_granted")
        _closed(resolution.native_request_built, False, "execution_not_granted")
        _closed(resolution.trusted_target_issued, False, "execution_not_granted")
        if identity.invocation_id != readiness.binding.invocation_id:
            _fail("invocation_binding_mismatch")
        if identity.correlation_id != readiness.binding.correlation_id:
            _fail("correlation_mismatch")
        decision = Stage12DecisionCorrelation(resolution=resolution, readiness=readiness)
        return self._outcome_from_identity(
            identity,
            authority,
            disposition=Stage12StepDisposition.BLOCKED_DECISION_TARGET,
            planning_ready_to_execute=step.ready_to_execute,
            blocks_dependents=False,
            decision=decision,
            failure_code="trusted_target_unavailable",
        )

    def _blocked_dependency(
        self,
        step: MasterRouteStepPlan,
        now_utc: str,
        failure_code: str,
    ) -> Stage12StepOutcome:
        context = self._adapter.bounded_context(step.invocation, now_utc=now_utc)
        specialist_request_id = step.invocation.specialist_request_id
        if not isinstance(specialist_request_id, str):
            _fail("specialist_request_id_required")
        return Stage12StepOutcome(
            step_id=context.step_id,
            invocation_id=context.invocation_id,
            specialist_request_id=specialist_request_id,
            correlation_id=context.correlation_id,
            master_request_id=context.master_request_id,
            planning_session_id=context.planning_session_id,
            specialist=context.specialist,
            purpose=context.purpose,
            capability=context.capability,
            disposition=Stage12StepDisposition.BLOCKED_DEPENDENCY,
            max_executions=context.max_executions,
            max_model_turns=context.max_model_turns,
            max_tool_calls=context.max_tool_calls,
            planning_ready_to_execute=step.ready_to_execute,
            idempotency_key=context.idempotency_key,
            failure_code=failure_code,
            blocks_dependents=True,
        )

    def _outcome_from_identity(
        self,
        identity: Sprint3CBoundInvocationIdentity,
        authority: object,
        *,
        disposition: Stage12StepDisposition,
        planning_ready_to_execute: bool,
        blocks_dependents: bool,
        failure_code: str | None,
        live_ops: Stage12LiveOpsCorrelation | None = None,
        historical: Stage12HistoricalCorrelation | None = None,
        decision: Stage12DecisionCorrelation | None = None,
    ) -> Stage12StepOutcome:
        if not isinstance(authority, Sprint3CConsumedDispatchAuthority):
            _fail("consumed_grant_required")
        budget = server_read_budget(identity.specialist)
        if (identity.max_model_turns, identity.max_tool_calls) != (budget[1], budget[2]):
            _fail("server_budget_exceeded")
        return Stage12StepOutcome(
            step_id=identity.step_id,
            invocation_id=identity.invocation_id,
            specialist_request_id=identity.specialist_request_id,
            correlation_id=identity.correlation_id,
            master_request_id=identity.master_request_id,
            planning_session_id=identity.planning_session_id,
            specialist=identity.specialist,
            purpose=identity.purpose,
            capability=identity.capability,
            disposition=disposition,
            max_executions=budget[0],
            max_model_turns=identity.max_model_turns,
            max_tool_calls=identity.max_tool_calls,
            planning_ready_to_execute=planning_ready_to_execute,
            owner_id=authority.owner_id,
            attempt_token=authority.attempt_token,
            fence_epoch=authority.fence_epoch,
            grant_nonce=authority.grant_nonce,
            idempotency_key=identity.idempotency_key,
            failure_code=failure_code,
            blocks_dependents=blocks_dependents,
            live_ops=live_ops,
            historical=historical,
            decision=decision,
        )

    def _bundle(self, plan: MasterRoutePlan) -> MasterParallelContractBundle:
        return MasterParallelContractBundle(
            context=self._registry.context_for(self._record),
            plan=plan,
            evidence_inputs=(),
        )

    def _descriptor(self, bundle: MasterParallelContractBundle, step_id: str):
        described = describe_planned_adapters(bundle)
        matches = tuple(item for item in described.descriptors if item.step_id == step_id)
        if len(matches) != 1:
            _fail("invocation_not_in_plan")
        return matches[0]

    def _require_authority_object(self, authority: object) -> None:
        if isinstance(authority, Mapping) or (callable(authority) and not isinstance(authority, type)):
            _fail("model_origin_dispatch_rejected")
        if not isinstance(authority, Sprint3CConsumedDispatchAuthority):
            _fail("consumed_grant_required")


def _partial(steps: tuple[Stage12StepOutcome, ...]) -> bool:
    invoked = any(
        item.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED for item in steps
    )
    incomplete = any(
        item.disposition
        in {
            Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED,
            Stage12StepDisposition.LIVE_OPS_NOT_COMPLETED,
            Stage12StepDisposition.BLOCKED_DEPENDENCY,
        }
        for item in steps
    )
    if incomplete:
        return True
    return invoked and any(
        item.disposition is not Stage12StepDisposition.LIVE_OPS_INVOKED for item in steps
    )


def _reject_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is None:
        return
    if not callable(cancelled):
        _fail("invalid_cancelled")
    try:
        cancelled_now = cancelled()
    except Exception as exc:
        raise ContractValidationError("schedule_cancelled") from exc
    if cancelled_now is True:
        _fail("schedule_cancelled")


def _assert_stage12_closed() -> None:
    _closed(STAGE12_PRODUCTION_DISPATCH_ENABLED, False, "production_dispatch_disabled")
    _closed(STAGE12_NATIVE_EXECUTION_IS_SOURCE_EVIDENCE, False, "source_authenticity_not_established")
    _closed(STAGE12_READY_TO_EXECUTE_IS_PERMISSION, False, "execution_authority_not_granted")
    _closed(STAGE12_MODEL_CLAIM_IS_DISPATCH_AUTHORITY, False, "model_origin_dispatch_rejected")
    _closed(STAGE12_HISTORICAL_FINALIZATION_ENABLED, False, "historical_finalization_not_performed")
    _closed(STAGE12_DECISION_NATIVE_REQUEST_ENABLED, False, "execution_not_granted")
    _closed(PRODUCTION_DISPATCH_ENABLED, False, "production_dispatch_disabled")
    assert_production_dispatch_closed()


__all__ = [
    "STAGE12_DECISION_NATIVE_REQUEST_ENABLED",
    "STAGE12_HISTORICAL_FINALIZATION_ENABLED",
    "STAGE12_MODEL_CLAIM_IS_DISPATCH_AUTHORITY",
    "STAGE12_NATIVE_EXECUTION_IS_SOURCE_EVIDENCE",
    "STAGE12_PRODUCTION_DISPATCH_ENABLED",
    "STAGE12_READY_TO_EXECUTE_IS_PERMISSION",
    "STAGE12_SPECIALIST_ORCHESTRATION_SCHEMA_VERSION",
    "Stage12DecisionCorrelation",
    "Stage12HistoricalCorrelation",
    "Stage12LiveOpsCorrelation",
    "Stage12SpecialistOrchestrationReport",
    "Stage12SpecialistOrchestrator",
    "Stage12StepDisposition",
    "Stage12StepOutcome",
    "bind_native_live_ops_result",
]
