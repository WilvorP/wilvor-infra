"""Stage 12 composition host for the nonproduction Master path.

This module connects the six Stage 12 implementations. It does not
reimplement their checks and it does not open production authority.

Two paths stay separate:

- Denied authority. Agent A's public policy evaluation is DENY.
  ``issue_from_policy`` records that DENY. It is not passed to
  ``issue_production_execution_grant`` and it does not consume a ledger
  attempt, read a source, or call a specialist.
- Nonproduction harness. A ``LocalHarnessGrantIssuer`` seal is consumed
  through Agent B. That seal is not a reinterpretation of the DENY
  evaluation. Agents C and D then see the same consumed attempt. Agent
  E reconciles the objects those calls actually returned. Agent F
  renders through the existing MA5 policy and renderer.

On the sealed Live Ops path, the host replaces the runtime handlers
with ``Stage12LiveOpsToolAdapter``. The native specialist calls that
handler with a ``LiveOpsCall``. The handler calls Agent C for
``get_aircraft_operational_context``. Agent E receives the receipt
that call produced. The host does not read Live Ops before the
specialist and then attach the receipt. Every other Live Ops tool is
a typed refusal. The Agent A DENY path still performs no ledger write,
no source read, and no specialist call.

``run_nonproduction_multistep`` retains every original plan member, then
admits and consumes one independent nonproduction proof and local grant
per ready step. A dependent step is not admitted until the prerequisite's
native Live Ops run has completed. ``run_nonproduction_live_ops`` still
binds one invocation. Neither path is production authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Callable

from wilvor_ai.contracts import ContractValidationError, TemporalScope
from wilvor_ai.master_authorized_scope import bind_local_test_host
from wilvor_ai.master_authorized_scheduler_adapter import (
    PRODUCTION_DISPATCH_ENABLED,
    MasterAuthorizedSchedulerAdapter,
)
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_authenticated_read_receipt import SOURCE_AUTHENTICATED_READ_AVAILABLE
from wilvor_ai.master_execution_grants import (
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    LocalHarnessExecutionGrant,
    LocalHarnessGrantIssuer,
    LocalHarnessPrincipal,
    LogicalReadOperation,
    MasterExecutionGrantEnvelope,
    parse_execution_grant,
)
from wilvor_ai.master_execution_ledger import (
    DYNAMODB_LEDGER_TABLE_NAME,
    DynamoDbMasterExecutionLedgerStore,
    MasterExecutionLedger,
    MasterExecutionLedgerEnvelope,
)
from wilvor_ai.master_gateway_runtime_boundary import current_disabled_route_manifest
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
    MasterPlanningSessionState,
)
from wilvor_ai.master_read_resource_guard import (
    ReadOperation,
    server_read_budget,
    server_read_resources,
)
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRoutePlan,
    MasterRouteStepPlan,
)
from wilvor_ai.master_runtime_policy import MasterRuntimePolicyDecision, PolicyAuthorityOrigin
from wilvor_ai.master_trusted_read_executor import (
    PRODUCTION_READ_EXECUTOR_ENABLED,
    UntrustedReadRequest,
)
from wilvor_ai.sprint3c_grant_ledger import (
    DurableConsumedAttempt,
    Sprint3CIdentityBinding,
    bind_recorded_deny_identity,
    ledger_envelope_from_grant,
)
from wilvor_ai.sprint3c_specialist_orchestration import (
    NATIVE_PRODUCTION_DISPATCH_AVAILABLE,
    Sprint3CConsumedDispatchAuthority,
    Sprint3CLiveOpsRuntimeInjection,
    Sprint3CNativeSpecialistOrchestrator,
    authority_from_durable_attempt,
)
from wilvor_ai.sprint3d_auth_grants import route_enablement_permitted
from wilvor_ai.sprint3d_source_evidence import shared_contract_blockers
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.stage12_evidence_reconciliation import (
    Stage12EvidenceReconciliation,
    Stage12EvidenceReconciliationRequest,
    reconcile_stage12_evidence,
)
from wilvor_ai.stage12_grant_ledger import (
    STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED,
    Stage12AttemptDisposition,
    Stage12ConsumedAttemptOutcome,
    Stage12GrantLedgerBoundary,
)
from wilvor_ai.stage12_grounded_response import (
    Stage12ClaimCandidate,
    Stage12EvidenceProvenance,
    Stage12Freshness,
    Stage12GroundedResponse,
    build_stage12_response_bundle,
    compose_stage12_grounded_response,
)
from wilvor_ai.stage12_ingress_principal import (
    STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
    STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
    Stage12IngressPrincipalPort,
    Stage12IngressPrincipalResult,
    Stage12PrincipalPolicyHandoff,
)
from wilvor_ai.stage12_live_ops_tool_adapter import (
    WIRED_LIVE_OPS_TOOL,
    Stage12LiveOpsToolAdaptation,
    Stage12LiveOpsToolAdapter,
)
from wilvor_ai.stage12_multistep_orchestration import (
    SHARED_CONTRACT_BLOCKER,
    STAGE12_MULTISTEP_SCHEMA_VERSION,
    Stage12MultiStepCoordinator,
    Stage12MultiStepResult,
    Stage12ScheduledStep,
    Stage12StepRuntimeState,
    native_prerequisites_completed,
)
from wilvor_ai.stage12_scoped_read import (
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
    SOURCE_AUTHENTICATION_ENABLED,
    Stage12ReadRefusal,
    Stage12ScopedRead,
    Stage12ScopedReadResult,
)
from wilvor_ai.stage12_specialist_orchestration import (
    STAGE12_PRODUCTION_DISPATCH_ENABLED,
    Stage12SpecialistOrchestrationReport,
    Stage12SpecialistOrchestrator,
    Stage12StepDisposition,
)


STAGE12_INTEGRATION_HOST_SCHEMA_VERSION = "wilvor.ai.stage12.integration_host.v1"
SCOPED_READ_TO_NATIVE_TOOL_SEAM = "scoped_read_not_a_live_ops_tool_adapter"
SCOPED_READ_EXECUTED_BY_NATIVE_TOOL = "scoped_read_executed_by_native_live_ops_tool"
INGRESS_SINGLE_INVOCATION_SEAM = "ingress_binds_one_selected_invocation"
_ADMISSION_STOPS = frozenset(
    {
        "replayed_principal",
        "session_closed",
        "session_invalidated",
        "invocation_not_retained",
        "copied_invocation_identifier",
        "wrong_invocation",
        "reconstructed_plan_rejected",
        "deserialized_plan_rejected",
        "forged_plan_rejected",
        "forged_invocation_rejected",
    }
)
SCOPED_READ_TO_NATIVE_TOOL_SEAM_DETAIL = (
    "The native Live Ops call did not execute Stage12ScopedRead. "
    "The host does not attach an independent receipt, and it does not "
    "treat a separate Agent C call as the specialist's tool result."
)
SCOPED_READ_EXECUTED_BY_NATIVE_TOOL_DETAIL = (
    "LiveOpsSpecialist.run dispatched get_aircraft_operational_context "
    "to the injected handler. The handler called Stage12ScopedRead.execute. "
    "The ToolResult was built from that receipt, and Agent E received "
    "the same Stage12ScopedReadResult."
)

_LIVE_OPS_TOOL = WIRED_LIVE_OPS_TOOL
_MAX_LEASE_SECONDS = 120


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _observed_activity(runtime: object, read_client: object) -> tuple[int, int]:
    """Provider calls and read-client operations. Ledger writes are separate."""

    provider = getattr(runtime, "provider", None)
    requests = getattr(provider, "requests", None)
    operations = getattr(read_client, "operations", None)
    return (
        len(requests) if isinstance(requests, list) else 0,
        len(operations) if isinstance(operations, list) else 0,
    )


def _fault_applies(enabled: bool, named_step_id: str | None, step_id: str) -> bool:
    """Apply a run-wide fault, or only the named step when one is given."""

    if named_step_id is not None:
        return step_id == named_step_id
    return enabled


def _blocked_step(step: MasterRouteStepPlan, reason: str) -> Stage12ScheduledStep:
    return Stage12ScheduledStep(
        step_id=step.step_id,
        invocation_id=step.invocation.invocation_id,
        state=Stage12StepRuntimeState.BLOCKED,
        reason=reason,
        depends_on=step.depends_on,
    )


def _scheduled_step(
    step: MasterRouteStepPlan,
    state: Stage12StepRuntimeState,
    reason: str | None,
    sealed: Stage12SealedLocalAttempt,
    *,
    specialist_invoked: bool = False,
    read_client_invoked: bool = False,
    native_live_ops_invoked: bool = False,
) -> Stage12ScheduledStep:
    attempt = sealed.attempt
    return Stage12ScheduledStep(
        step_id=step.step_id,
        invocation_id=step.invocation.invocation_id,
        state=state,
        reason=reason,
        depends_on=step.depends_on,
        grant_idempotency_key=sealed.envelope.idempotency_key,
        fence_epoch=None if attempt is None else attempt.fence_epoch,
        attempt_token=None if attempt is None else attempt.attempt_token,
        grant_nonce=None if attempt is None else attempt.grant_nonce,
        specialist_invoked=specialist_invoked,
        read_client_invoked=read_client_invoked,
        native_live_ops_invoked=native_live_ops_invoked,
    )


@dataclass(frozen=True)
class Stage12IntegrationSeam:
    """A join this host refused to invent."""

    code: str
    blocked: bool
    detail: str

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12SealedLocalAttempt:
    """One local-harness consume. The grant object is not production issuance."""

    step_id: str
    handoff: Stage12PrincipalPolicyHandoff
    deny_outcome: Stage12ConsumedAttemptOutcome
    consume: Stage12ConsumedAttemptOutcome
    grant: LocalHarnessExecutionGrant
    envelope: MasterExecutionGrantEnvelope
    principal: LocalHarnessPrincipal
    identity: Sprint3CIdentityBinding
    ledger_envelope: MasterExecutionLedgerEnvelope
    authority: Sprint3CConsumedDispatchAuthority | None
    attempt: DurableConsumedAttempt | None

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12DeniedAuthorityResult:
    """Agent A DENY stopped the workflow before a ledger consume."""

    schema_version: str
    ingress: tuple[Stage12IngressPrincipalResult, ...]
    deny_outcomes: tuple[Stage12ConsumedAttemptOutcome, ...]
    response: Stage12GroundedResponse
    ledger_write_attempted: bool = False
    read_attempted: bool = False
    specialist_attempted: bool = False
    production_grant_issued: bool = False
    claims_admitted: bool = False
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_INTEGRATION_HOST_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if self.ledger_write_attempted or self.read_attempted or self.specialist_attempted:
            _fail("execution_not_granted")
        if self.production_grant_issued or self.claims_admitted:
            _fail("execution_not_granted")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.response.claims_admitted is not False:
            _fail("operational_claim_not_admitted")
        if not self.deny_outcomes:
            _fail("invalid_policy_evaluation")
        for outcome in self.deny_outcomes:
            if outcome.disposition is not Stage12AttemptDisposition.BLOCKED:
                _fail("policy_evaluation_is_not_a_permit")
            if outcome.downstream.current_fence_readable or outcome.fresh_consumption:
                _fail("policy_evaluation_is_not_a_permit")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12NonproductionIntegrationResult:
    """One harness run. A completed composition is not an operational claim."""

    schema_version: str
    failure_code: str | None
    sealed_attempts: tuple[Stage12SealedLocalAttempt, ...]
    reads: tuple[Stage12ScopedReadResult, ...]
    orchestration: Stage12SpecialistOrchestrationReport | None
    reconciliations: tuple[Stage12EvidenceReconciliation, ...]
    response: Stage12GroundedResponse | None
    scoped_read_to_native_tool_seam: Stage12IntegrationSeam
    specialist_attempted: bool
    read_adapter_invoked: bool
    fresh_consumption: bool
    live_ops_native_invoked: bool
    composition_completed: bool
    tool_adaptations: tuple[Stage12LiveOpsToolAdaptation, ...] = ()
    scoped_read_fed_native_tools: bool = False
    production_grant_issued: bool = False
    claims_admitted: bool = False
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_INTEGRATION_HOST_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if any(type(item) is not Stage12LiveOpsToolAdaptation for item in self.tool_adaptations):
            _fail("invalid_live_ops_tool_adaptation")
        if self.production_grant_issued or self.claims_admitted:
            _fail("execution_not_granted")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        if self.scoped_read_fed_native_tools:
            self._require_native_read()
        elif self.scoped_read_to_native_tool_seam.blocked is not True:
            _fail("scoped_read_not_a_live_ops_tool_adapter")
        if self.response is not None and self.response.claims_admitted is not False:
            _fail("operational_claim_not_admitted")
        if self.composition_completed:
            if self.failure_code is not None or not self.fresh_consumption:
                _fail("invalid_stage12_disposition")
            if not self.live_ops_native_invoked or self.response is None or not self.reconciliations:
                _fail("invalid_stage12_disposition")

    def _require_native_read(self) -> None:
        seam = self.scoped_read_to_native_tool_seam
        if seam.blocked is not False or seam.code != SCOPED_READ_EXECUTED_BY_NATIVE_TOOL:
            _fail("scoped_read_not_a_live_ops_tool_adapter")
        if not self.live_ops_native_invoked:
            _fail("scoped_read_not_a_live_ops_tool_adapter")
        connected = False
        for item in self.tool_adaptations:
            read = item.read
            if item.blocked or read is None or read.refusal is not None or read.adapter_invoked is not True:
                continue
            if not any(read is candidate for candidate in self.reads):
                continue
            if item.tool_result.tool_call_id != read.receipt.tool_call_id:
                continue
            connected = True
        if not connected:
            _fail("scoped_read_not_a_live_ops_tool_adapter")

    def __bool__(self) -> bool:
        return False


def production_boundaries() -> dict[str, object]:
    """Closed flags this host is allowed to observe. None of them is a permit."""

    manifest = current_disabled_route_manifest(name_prefix="wilvor-dev")
    return {
        "schema_version": STAGE12_INTEGRATION_HOST_SCHEMA_VERSION,
        "enable_ai_query_route": manifest.enable_ai_query_route,
        "route_enablement_permitted": route_enablement_permitted(),
        "production_grant_issuance_available": PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
        "stage12_production_grant_issuance_enabled": STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED,
        "stage12_production_principal_issuance_enabled": STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
        "stage12_production_authorization_enabled": STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
        "production_dispatch_enabled": PRODUCTION_DISPATCH_ENABLED,
        "native_production_dispatch_available": NATIVE_PRODUCTION_DISPATCH_AVAILABLE,
        "stage12_production_dispatch_enabled": STAGE12_PRODUCTION_DISPATCH_ENABLED,
        "production_read_executor_enabled": PRODUCTION_READ_EXECUTOR_ENABLED,
        "production_stage12_scoped_read_enabled": PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
        "source_authentication_enabled": SOURCE_AUTHENTICATION_ENABLED,
        "source_authenticated_read_available": SOURCE_AUTHENTICATED_READ_AVAILABLE,
        "production_live_ops_aws_read_enabled": PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
        "live_aws_operation_permitted": LIVE_AWS_OPERATION_PERMITTED,
        "shared_contract_blockers": shared_contract_blockers(),
    }


class Stage12IntegrationHost:
    """Compose MA2's retained plan with Stage 12 agents A through F.

    The registry plan is the MA2 result ``open_session`` already stored.
    This host checks that result and does not authorize a second route.
    """

    def __init__(
        self,
        *,
        registry: MasterPlanningSessionRegistry,
        record: MasterPlanningSessionRecord,
        adapter: MasterAuthorizedSchedulerAdapter,
        issuer: LocalHarnessGrantIssuer,
        ledger_client: object,
        token_source: Callable[[], str],
        owner_id: str,
        now_utc: str,
        lease_seconds: int = 60,
        region_scope: tuple[str, ...] = ("CA",),
    ) -> None:
        if type(registry) is not MasterPlanningSessionRegistry:
            _fail("invalid_session")
        if type(record) is not MasterPlanningSessionRecord:
            _fail("invalid_session")
        if type(adapter) is not MasterAuthorizedSchedulerAdapter:
            _fail("invalid_schedule")
        if type(issuer) is not LocalHarnessGrantIssuer:
            _fail("invalid_grant_issuer")
        if not callable(token_source):
            _fail("invalid_token_source")
        if not isinstance(owner_id, str) or not owner_id:
            _fail("invalid_owner_id")
        if type(lease_seconds) is not int or lease_seconds < 1 or lease_seconds > _MAX_LEASE_SECONDS:
            _fail("invalid_lease_seconds")
        if not isinstance(region_scope, tuple) or not region_scope:
            _fail("invalid_region_scope")
        decision = registry.decision_for(record)
        plan = registry.plan_for(record)
        if decision.outcome is not MasterRouteOutcome.AUTHORIZED_PLAN or decision.plan is not plan:
            _fail("execution_authority_not_granted")
        if plan.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if plan.end_to_end_fulfilled:
            _fail("end_to_end_fulfillment_not_granted")
        if adapter.session_id != record.session_id or adapter.production_dispatch_enabled:
            _fail("session_mismatch")
        context = registry.context_for(record)
        if not isinstance(context, MasterPlanningContext):
            _fail("invalid_session")
        probe = adapter.bounded_context(plan.steps[0].invocation, now_utc=now_utc)
        if now_utc >= probe.deadline_utc:
            _fail("deadline_expired")
        if probe.accepted_at_utc != context.application_request_time_utc:
            _fail("application_time_mismatch")
        self._registry = registry
        self._record = record
        self._adapter = adapter
        self._issuer = issuer
        self._plan = plan
        self._context = context
        self._owner_id = owner_id
        self._now_utc = now_utc
        self._lease_seconds = lease_seconds
        self._region_scope = region_scope
        self._boundary = Stage12GrantLedgerBoundary(
            issuer=issuer,
            client=ledger_client,
            token_source=token_source,
        )
        self._execution_ledger = MasterExecutionLedger.for_durable(
            DynamoDbMasterExecutionLedgerStore(ledger_client, DYNAMODB_LEDGER_TABLE_NAME),
            token_source=token_source,
        )
        self._orchestrator = Stage12SpecialistOrchestrator(
            registry=registry,
            record=record,
            adapter=adapter,
            native=Sprint3CNativeSpecialistOrchestrator(
                adapter,
                issuer=issuer,
                execution_ledger=self._execution_ledger,
            ),
        )
        self._dispatched = False

    @property
    def plan(self) -> MasterRoutePlan:
        return self._plan

    @property
    def context(self) -> MasterPlanningContext:
        return self._context

    @property
    def boundary(self) -> Stage12GrantLedgerBoundary:
        return self._boundary

    def assess_denied_authority(
        self,
        port: Stage12IngressPrincipalPort,
        material: Mapping[str, object],
    ) -> Stage12DeniedAuthorityResult:
        """Exercise Agent A and stop on Agent B's DENY refusal.

        No local grant is issued on this path.
        """

        if type(port) is not Stage12IngressPrincipalPort:
            _fail("nonproduction_seal_required")
        ingress, unbound = self._bind_ingress(port, material)
        if unbound is not None:
            _fail(unbound)
        deny_outcomes = tuple(
            self._boundary.issue_from_policy(result.recorded_deny_handoff) for result in ingress
        )
        for outcome in deny_outcomes:
            if outcome.disposition is not Stage12AttemptDisposition.BLOCKED:
                _fail("policy_evaluation_is_not_a_permit")
            if outcome.downstream.attempt is not None:
                _fail("policy_evaluation_is_not_a_permit")
        response = self._render((), ())
        return Stage12DeniedAuthorityResult(
            schema_version=STAGE12_INTEGRATION_HOST_SCHEMA_VERSION,
            ingress=ingress,
            deny_outcomes=deny_outcomes,
            response=response,
        )

    def run_nonproduction_live_ops(
        self,
        port: Stage12IngressPrincipalPort,
        material: Mapping[str, object],
        *,
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str] = frozenset(),
        requested_arguments: tuple[tuple[str, str], ...] = (("aircraft_id", "AC1"),),
        tool_name: str = _LIVE_OPS_TOOL,
        proposed_claims: tuple[Stage12ClaimCandidate, ...] = (),
        provenance: tuple[Stage12EvidenceProvenance, ...] | None = None,
        caller_region_text: str | None = None,
        caller_risk_label: str | None = None,
        caller_impact_count: int | None = None,
        caller_verified_zero: bool = False,
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        foreign_master_request_id: str | None = None,
        foreign_planning_session_id: str | None = None,
        present_stale_fence: bool = False,
        cancel_before_execution: bool = False,
        execute_after_deadline: bool = False,
        decision_catalog: object | None = None,
    ) -> Stage12NonproductionIntegrationResult:
        """Consume a sealed local grant, then run the stages the contracts allow.

        A foreign identity, a stale fence, cancellation, or a passed
        deadline stops read and specialist execution. A successful Live
        Ops ``run`` still does not authenticate a source.
        """

        if type(port) is not Stage12IngressPrincipalPort:
            _fail("nonproduction_seal_required")
        if live_ops_runtime is not None and not isinstance(live_ops_runtime, Sprint3CLiveOpsRuntimeInjection):
            _fail("model_origin_dispatch_rejected")
        seam = _native_tool_seam()
        ingress, unbound = self._bind_ingress(port, material)
        if unbound is not None:
            return self._stopped((), seam, failure_code=unbound, fresh=False)
        deny_outcomes = tuple(
            self._boundary.issue_from_policy(result.recorded_deny_handoff) for result in ingress
        )
        if any(item.disposition is not Stage12AttemptDisposition.BLOCKED for item in deny_outcomes):
            _fail("policy_evaluation_is_not_a_permit")
        sealed = tuple(
            self._consume_step(
                result,
                step,
                tool_name=tool_name if step.invocation.specialist is MasterSpecialist.LIVE_OPS else None,
                foreign_master_request_id=foreign_master_request_id,
                foreign_planning_session_id=foreign_planning_session_id,
            )
            for result, step in zip(ingress, self._plan.steps)
        )
        rejected = tuple(
            item for item in sealed if item.consume.disposition is not Stage12AttemptDisposition.NEWLY_CONSUMED
        )
        if rejected:
            return self._stopped(
                sealed,
                seam,
                failure_code=rejected[0].consume.disposition.value,
                fresh=False,
            )
        if cancel_before_execution:
            for item in sealed:
                cancelled = self._boundary.cancel_attempt(
                    item.envelope,
                    owner_id=self._owner_id,
                    attempt_token=item.attempt.attempt_token if item.attempt is not None else "",
                    fence_epoch=item.attempt.fence_epoch if item.attempt is not None else 0,
                    now_utc=self._now_utc,
                )
                if cancelled.disposition is not Stage12AttemptDisposition.CANCELED:
                    _fail("invalid_stage12_disposition")
                if cancelled.downstream.current_fence_readable:
                    _fail("execution_not_granted")
            return self._stopped(sealed, seam, failure_code="CANCELED", fresh=True)

        if present_stale_fence:
            return self._present_stale(
                sealed,
                seam,
                read_client,
                observation_utc,
                evaluation_utc,
                population_entity_ids,
                requested_arguments,
                tool_name,
                live_ops_runtime,
                callsign_aircraft_ids,
            )
        if execute_after_deadline:
            return self._present_expired(
                sealed,
                seam,
                read_client,
                observation_utc,
                evaluation_utc,
                population_entity_ids,
                requested_arguments,
                tool_name,
                live_ops_runtime,
                decision_catalog,
                callsign_aircraft_ids,
            )

        other_reads = self._reads(
            sealed,
            read_client,
            observation_utc,
            evaluation_utc,
            population_entity_ids,
            requested_arguments,
            tool_name,
            expected_fence_epoch=None,
            request_master_request_id=None,
            request_planning_session_id=None,
            now_utc=self._now_utc,
            callsign_aircraft_ids=callsign_aircraft_ids,
            include_live_ops=False,
        )
        runtime, tool_adapter = self._bind_live_ops_runtime(
            sealed,
            live_ops_runtime,
            read_client,
            observation_utc,
            evaluation_utc,
            population_entity_ids,
            callsign_aircraft_ids,
        )
        report, specialist_attempted, native_invoked, failure = self._dispatch(
            sealed,
            runtime,
            decision_catalog,
            now_utc=self._now_utc,
            stale=False,
        )
        adaptations = () if tool_adapter is None else tool_adapter.adaptations
        reads = other_reads + tuple(item.read for item in adaptations if item.read is not None)
        if failure is not None:
            return self._stopped(
                sealed,
                seam,
                failure_code=failure,
                fresh=True,
                reads=reads,
                specialist_attempted=specialist_attempted,
                tool_adaptations=adaptations,
            )
        reconciliations, response = self._join(
            sealed,
            reads,
            report,
            observation_utc,
            evaluation_utc,
            proposed_claims,
            provenance,
            caller_region_text,
            caller_risk_label,
            caller_impact_count,
            caller_verified_zero,
            adaptations,
        )
        completed = (
            report is not None
            and native_invoked
            and response is not None
            and bool(reconciliations)
            and all(item.consume.fresh_consumption for item in sealed)
        )
        fed = _native_read_connected(adaptations, reads, native_invoked)
        return Stage12NonproductionIntegrationResult(
            schema_version=STAGE12_INTEGRATION_HOST_SCHEMA_VERSION,
            failure_code=None if completed or report is not None else "specialist_not_invoked",
            sealed_attempts=sealed,
            reads=reads,
            orchestration=report,
            reconciliations=reconciliations,
            response=response,
            scoped_read_to_native_tool_seam=_connected_tool_seam() if fed else seam,
            specialist_attempted=specialist_attempted,
            read_adapter_invoked=any(item.adapter_invoked for item in reads),
            fresh_consumption=True,
            live_ops_native_invoked=native_invoked,
            composition_completed=completed,
            tool_adaptations=adaptations,
            scoped_read_fed_native_tools=fed,
        )

    def run_nonproduction_multistep(
        self,
        port: Stage12IngressPrincipalPort,
        material: Mapping[str, object],
        *,
        submitted_plan: object | None = None,
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str] = frozenset(),
        requested_arguments: tuple[tuple[str, str], ...] = (("aircraft_id", "AC1"),),
        tool_name: str = _LIVE_OPS_TOOL,
        proposed_claims: tuple[Stage12ClaimCandidate, ...] = (),
        provenance: tuple[Stage12EvidenceProvenance, ...] | None = None,
        caller_region_text: str | None = None,
        caller_risk_label: str | None = None,
        caller_impact_count: int | None = None,
        caller_verified_zero: bool = False,
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        present_stale_fence: bool = False,
        cancel_before_execution: bool = False,
        execute_after_deadline: bool = False,
        decision_catalog: object | None = None,
        stale_step_id: str | None = None,
        cancel_step_id: str | None = None,
        deadline_step_id: str | None = None,
    ) -> Stage12MultiStepResult:
        """Run each ready retained member through its own nonproduction admission.

        ``AUTHORIZED_PLAN`` is not dispatch permission. A dependent step is
        not admitted, consumed, or dispatched until every prerequisite has
        completed a native Live Ops run on this plan. A predecessor's proof,
        grant, fence, and receipt are not reused.
        """

        if type(port) is not Stage12IngressPrincipalPort:
            _fail("nonproduction_seal_required")
        if live_ops_runtime is not None and not isinstance(live_ops_runtime, Sprint3CLiveOpsRuntimeInjection):
            _fail("model_origin_dispatch_rejected")
        for named in (stale_step_id, cancel_step_id, deadline_step_id):
            if named is not None and (not isinstance(named, str) or not named):
                _fail("invalid_steps")
        coordinator = Stage12MultiStepCoordinator(self._registry, self._record)
        plan = coordinator.retained_plan(self._plan if submitted_plan is None else submitted_plan)
        if plan is not self._plan:
            _fail("reconstructed_plan_rejected")
        order = coordinator.order(plan)
        coordinator.retain_members(plan)
        by_id = {step.step_id: step for step in plan.steps}
        states: dict[str, Stage12ScheduledStep] = {}
        sealed_attempts: list[Stage12SealedLocalAttempt] = []
        report: Stage12SpecialistOrchestrationReport | None = None
        collected_reads: list[Stage12ScopedReadResult] = []
        collected_adaptations: list[Stage12LiveOpsToolAdaptation] = []
        collected_reconciliations: list[Stage12EvidenceReconciliation] = []
        response: Stage12GroundedResponse | None = None

        def remember(step: MasterRouteStepPlan, scheduled: Stage12ScheduledStep) -> None:
            if scheduled.step_id != step.step_id or scheduled.invocation_id != step.invocation.invocation_id:
                _fail("wrong_invocation")
            states[step.step_id] = scheduled

        def stop(step: MasterRouteStepPlan, reason: str) -> None:
            before = _observed_activity(live_ops_runtime, read_client)
            remember(step, _blocked_step(step, reason))
            if _observed_activity(live_ops_runtime, read_client) != before:
                _fail("execution_not_granted")

        for step_id in order:
            step = by_id[step_id]
            if not native_prerequisites_completed(step.depends_on, states):
                stop(step, "BLOCKED_DEPENDENCY")
                continue
            blocked = self._retained_member_ready(plan, step.invocation)
            if blocked is not None:
                stop(step, blocked)
                continue
            try:
                ingress = self._evaluate_retained_member(port, step, material)
            except ContractValidationError as error:
                code = error.errors[0] if error.errors else "wrong_invocation"
                if code not in _ADMISSION_STOPS:
                    raise
                stop(step, code)
                continue
            after_admission = self._retained_member_ready(plan, step.invocation)
            if after_admission is not None:
                stop(step, after_admission)
                continue
            sealed = self._consume_step(
                ingress,
                step,
                tool_name=tool_name if step.invocation.specialist is MasterSpecialist.LIVE_OPS else None,
                foreign_master_request_id=None,
                foreign_planning_session_id=None,
            )
            sealed_attempts.append(sealed)
            if sealed.consume.disposition is not Stage12AttemptDisposition.NEWLY_CONSUMED:
                remember(step, _scheduled_step(step, Stage12StepRuntimeState.FAILED, sealed.consume.disposition.value, sealed))
                continue
            if _fault_applies(cancel_before_execution, cancel_step_id, step.step_id):
                cancelled = self._boundary.cancel_attempt(
                    sealed.envelope,
                    owner_id=self._owner_id,
                    attempt_token=sealed.attempt.attempt_token if sealed.attempt is not None else "",
                    fence_epoch=sealed.attempt.fence_epoch if sealed.attempt is not None else 0,
                    now_utc=self._now_utc,
                )
                if cancelled.disposition is not Stage12AttemptDisposition.CANCELED:
                    _fail("invalid_stage12_disposition")
                if cancelled.downstream.current_fence_readable:
                    _fail("execution_not_granted")
                remember(step, _scheduled_step(step, Stage12StepRuntimeState.CANCELED, "CANCELED", sealed))
                continue
            if _fault_applies(present_stale_fence, stale_step_id, step.step_id):
                stopped = self._present_stale(
                    (sealed,),
                    _native_tool_seam(),
                    read_client,
                    observation_utc,
                    evaluation_utc,
                    population_entity_ids,
                    requested_arguments,
                    tool_name,
                    live_ops_runtime,
                    callsign_aircraft_ids,
                    selected_step_id=step.step_id,
                )
                collected_reads.extend(stopped.reads)
                remember(step, _scheduled_step(step, Stage12StepRuntimeState.FAILED, "stale_fence", sealed))
                continue
            if _fault_applies(execute_after_deadline, deadline_step_id, step.step_id):
                stopped = self._present_expired(
                    (sealed,),
                    _native_tool_seam(),
                    read_client,
                    observation_utc,
                    evaluation_utc,
                    population_entity_ids,
                    requested_arguments,
                    tool_name,
                    live_ops_runtime,
                    decision_catalog,
                    callsign_aircraft_ids,
                    selected_step_id=step.step_id,
                )
                collected_reads.extend(stopped.reads)
                remember(step, _scheduled_step(step, Stage12StepRuntimeState.FAILED, "deadline_expired", sealed))
                continue
            other_reads = self._reads(
                (sealed,),
                read_client,
                observation_utc,
                evaluation_utc,
                population_entity_ids,
                requested_arguments,
                tool_name,
                expected_fence_epoch=None,
                request_master_request_id=None,
                request_planning_session_id=None,
                now_utc=self._now_utc,
                callsign_aircraft_ids=callsign_aircraft_ids,
                include_live_ops=False,
            )
            runtime, tool_adapter = self._bind_live_ops_runtime(
                (sealed,),
                live_ops_runtime,
                read_client,
                observation_utc,
                evaluation_utc,
                population_entity_ids,
                callsign_aircraft_ids,
            )
            step_report, _attempted, _native, failure = self._dispatch(
                (sealed,),
                runtime,
                decision_catalog,
                now_utc=self._now_utc,
                stale=False,
                selected_step_id=step.step_id,
            )
            if step_report is not None:
                report = step_report
            adaptations = () if tool_adapter is None else tool_adapter.adaptations
            reads = other_reads + tuple(item.read for item in adaptations if item.read is not None)
            collected_reads.extend(reads)
            collected_adaptations.extend(adaptations)
            if failure is not None or step_report is None or len(step_report.steps) != 1:
                remember(
                    step,
                    _scheduled_step(step, Stage12StepRuntimeState.FAILED, failure or "specialist_not_invoked", sealed),
                )
                continue
            outcome = step_report.steps[0]
            if outcome.step_id != step.step_id or outcome.invocation_id != step.invocation.invocation_id:
                _fail("wrong_invocation")
            step_reconciliations, step_response = self._join(
                (sealed,),
                reads,
                step_report,
                observation_utc,
                evaluation_utc,
                proposed_claims,
                provenance,
                caller_region_text,
                caller_risk_label,
                caller_impact_count,
                caller_verified_zero,
                adaptations,
            )
            collected_reconciliations.extend(step_reconciliations)
            if step_response is not None:
                response = step_response
            ran = outcome.live_ops is not None and outcome.live_ops.live_ops_run_invoked
            completed = outcome.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED and outcome.failure_code is None
            read_owned = any(
                item.read is not None
                and item.read.adapter_invoked
                and item.read.refusal is None
                and getattr(item.read.receipt, "invocation_id", None) == step.invocation.invocation_id
                for item in adaptations
            )
            reconciled = bool(step_reconciliations) and all(
                item.invocation_ids == (step.invocation.invocation_id,)
                and item.consumed_attempt is sealed.attempt
                and (
                    item.receipt is None
                    or getattr(item.receipt, "invocation_id", None) == step.invocation.invocation_id
                )
                for item in step_reconciliations
            )
            genuine = completed and ran and read_owned and reconciled
            if outcome.disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS:
                state, reason = Stage12StepRuntimeState.UNAVAILABLE, "BLOCKED_HISTORICAL_READINESS"
            elif outcome.disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET:
                state, reason = Stage12StepRuntimeState.UNAVAILABLE, "BLOCKED_DECISION_TARGET"
            elif outcome.disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED:
                state, reason = Stage12StepRuntimeState.FAILED, "LIVE_OPS_PROVIDER_FAILED"
            elif genuine:
                state, reason = Stage12StepRuntimeState.COMPLETED, None
            else:
                state, reason = Stage12StepRuntimeState.FAILED, outcome.failure_code or "specialist_not_invoked"
            remember(
                step,
                _scheduled_step(
                    step,
                    state,
                    reason,
                    sealed,
                    specialist_invoked=ran,
                    read_client_invoked=read_owned,
                    native_live_ops_invoked=genuine,
                ),
            )
        if tuple(states) != order:
            _fail("invalid_steps")
        scheduled = tuple(states[step_id] for step_id in order)
        completed_steps = tuple(
            item
            for item in scheduled
            if item.state is Stage12StepRuntimeState.COMPLETED
            and item.native_live_ops_invoked
            and item.grant_idempotency_key is not None
        )
        distinct_grants = {item.grant_idempotency_key for item in completed_steps}
        distinct_invocations = {item.invocation_id for item in completed_steps}
        if len(collected_reconciliations) >= 2:
            evidence_inputs = tuple(
                item
                for reconciliation in collected_reconciliations
                for item in reconciliation.corroboration_inputs
            )
            if provenance is not None:
                selected_provenance = provenance
            else:
                selected_provenance = tuple(
                    self._provenance(item, observation_utc, evaluation_utc)
                    for item in collected_reads
                    if item.refusal is None and item.receipt is not None
                )
            response = self._render(evidence_inputs, selected_provenance, proposed_claims)
        return Stage12MultiStepResult(
            schema_version=STAGE12_MULTISTEP_SCHEMA_VERSION,
            execution_order=order,
            steps=scheduled,
            shared_contract_blocker=SHARED_CONTRACT_BLOCKER,
            response=response,
            reconciliations=tuple(collected_reconciliations),
            reads=tuple(collected_reads),
            orchestration=report,
            tool_adaptations=tuple(collected_adaptations),
            authorized_attempts=tuple(sealed_attempts),
            two_step_execution_completed=len(completed_steps) >= 2
            and len(distinct_grants) >= 2
            and len(distinct_invocations) >= 2,
        )

    def replay_sealed(self, sealed: Stage12SealedLocalAttempt) -> Stage12ConsumedAttemptOutcome:
        """Consume the same local grant again. A replay does not dispatch."""

        outcome = self._boundary.consume_local_grant(
            sealed.grant,
            envelope=sealed.envelope,
            principal=sealed.principal,
            identity=sealed.identity,
            owner_id=self._owner_id,
            now_utc=self._now_utc,
            lease_seconds=self._lease_seconds,
        )
        if outcome.fresh_consumption or outcome.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED:
            _fail("duplicate_dispatch")
        return outcome

    def reject_second_dispatch(
        self,
        sealed_attempts: tuple[Stage12SealedLocalAttempt, ...],
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        decision_catalog: object | None = None,
    ) -> str:
        """Ask the orchestrator to run the same fence again. It must fail closed."""

        _report, _attempted, _native, failure = self._dispatch(
            sealed_attempts,
            live_ops_runtime,
            decision_catalog,
            now_utc=self._now_utc,
            stale=False,
        )
        if failure != "duplicate_dispatch":
            _fail("duplicate_dispatch")
        return "duplicate_dispatch"

    def reject_foreign_evidence(
        self,
        owned: tuple[Stage12EvidenceReconciliation, ...],
        foreign: tuple[Stage12EvidenceReconciliation, ...],
    ) -> str:
        """Refuse to place another session's evidence on this plan.

        The returned code is the frozen bundle rejection. This does not
        build a factual response from the rejected inputs.
        """

        if not owned or not foreign:
            _fail("invalid_evidence_inputs")
        inputs = tuple(
            item
            for reconciliation in owned + foreign
            for item in reconciliation.corroboration_inputs
        )
        try:
            build_stage12_response_bundle(self._context, self._plan, inputs)
        except ContractValidationError as error:
            code = error.errors[0]
            if code not in {
                "invocation_not_in_plan",
                "invocation_binding_mismatch",
                "master_request_mismatch",
                "duplicate_invocation_id",
            }:
                raise
            return code
        _fail("cross_plan_evidence_not_refused")
        raise AssertionError("unreachable")

    def _bind_ingress(
        self,
        port: Stage12IngressPrincipalPort,
        material: Mapping[str, object],
    ) -> tuple[tuple[Stage12IngressPrincipalResult, ...], str | None]:
        """Bind the one invocation Agent A can select for this session.

        ``MasterPlanningSessionRegistry.selected_invocation`` keeps the
        first object. A second step raises ``wrong_invocation``. The host
        does not consume a grant for a step that ingress cannot bind.
        """

        if len(self._plan.steps) == 1:
            return (self._evaluate(port, self._plan.steps[0], material),), None
        self._evaluate(port, self._plan.steps[0], material)
        try:
            self._evaluate(port, self._plan.steps[1], material)
        except ContractValidationError as error:
            if error.errors != ("wrong_invocation",):
                raise
            return (), INGRESS_SINGLE_INVOCATION_SEAM
        _fail("multiple_invocations_unexpectedly_bound")
        raise AssertionError("unreachable")

    def _evaluate(
        self,
        port: Stage12IngressPrincipalPort,
        step: MasterRouteStepPlan,
        material: Mapping[str, object],
    ) -> Stage12IngressPrincipalResult:
        values = dict(material)
        values["registry"] = self._registry
        values["planning_record"] = self._record
        values["invocation"] = step.invocation
        result = port.evaluate(**values)
        self._require_deny_handoff(result, step)
        return result

    def _evaluate_retained_member(
        self,
        port: Stage12IngressPrincipalPort,
        step: MasterRouteStepPlan,
        material: Mapping[str, object],
    ) -> Stage12IngressPrincipalResult:
        """Admit one retained member. Does not call legacy ``evaluate``."""

        values = self._material_for_step(material, step)
        values["registry"] = self._registry
        values["planning_record"] = self._record
        values["invocation"] = step.invocation
        manifest = values["manifest"]
        event = values["event"]
        host_identity = values["host_identity"]
        registry = values["registry"]
        planning_record = values["planning_record"]
        invocation = values["invocation"]
        server = values["server"]
        evaluation_epoch = values["evaluation_epoch"]
        operator_controls = values.get("operator_controls")
        lambda_context = values.get("lambda_context")
        trusted = values.get("trusted")
        claimed_principal = values.get("claimed_principal")
        browser_ids = values.get("browser_ids")
        client_subject = values.get("client_subject")
        policy_step = values.get("policy_step")
        policy_invocation = values.get("policy_invocation")
        envelope_overrides = values.get("envelope_overrides")
        result = port.evaluate_retained_member(
            manifest=manifest,
            event=event,
            host_identity=host_identity,
            registry=registry,
            planning_record=planning_record,
            invocation=invocation,
            server=server,
            evaluation_epoch=evaluation_epoch,
            operator_controls=operator_controls,
            lambda_context=lambda_context,
            trusted=trusted,
            claimed_principal=claimed_principal,
            browser_ids=browser_ids,
            client_subject=client_subject,
            policy_step=policy_step,
            policy_invocation=policy_invocation,
            envelope_overrides=envelope_overrides,
        )
        self._require_deny_handoff(result, step)
        return result

    def _material_for_step(
        self,
        material: Mapping[str, object],
        step: MasterRouteStepPlan,
    ) -> dict[str, object]:
        values = dict(material)
        identities = values.pop("step_host_identities", None)
        if isinstance(identities, Mapping) and step.step_id in identities:
            values["host_identity"] = identities[step.step_id]
        return values

    def _require_deny_handoff(
        self,
        result: Stage12IngressPrincipalResult,
        step: MasterRouteStepPlan,
    ) -> None:
        handoff = result.agent_b_handoff()
        if handoff.policy_decision is not MasterRuntimePolicyDecision.DENY:
            _fail("production_policy_result_must_deny")
        if handoff.authority_origin is not PolicyAuthorityOrigin.NOT_ESTABLISHED:
            _fail("principal_not_host_authenticated")
        if handoff.grant_eligible or handoff.execution_permitted or handoff.production_principal:
            _fail("policy_evaluation_is_not_a_permit")
        self._require_plan_identity(handoff, step)

    def _retained_member_ready(self, plan: MasterRoutePlan, invocation: object) -> str | None:
        """Re-read session, plan, and membership. A failure is not a grant."""

        try:
            state = self._registry.state(self._record)
        except ContractValidationError as error:
            return error.errors[0] if error.errors else "invalid_session"
        if state is not MasterPlanningSessionState.OPEN:
            if state is MasterPlanningSessionState.CLOSED:
                return "session_closed"
            return "session_invalidated"
        try:
            retained_plan = self._registry.require_retained_plan(self._record, plan)
            members = self._registry.retained_plan_invocations(self._record)
        except ContractValidationError as error:
            return error.errors[0] if error.errors else "invalid_session"
        if retained_plan is not plan:
            return "reconstructed_plan_rejected"
        if not any(invocation is member for member in members):
            return "invocation_not_retained"
        return None

    def _require_plan_identity(
        self,
        handoff: Stage12PrincipalPolicyHandoff,
        step: MasterRouteStepPlan,
    ) -> None:
        bounded = self._adapter.bounded_context(step.invocation, now_utc=self._now_utc)
        if handoff.master_request_id != self._plan.master_request_id:
            _fail("master_request_mismatch")
        if handoff.planning_session_id != self._record.session_id:
            _fail("session_mismatch")
        if handoff.step_id != step.step_id or handoff.invocation_id != step.invocation.invocation_id:
            _fail("wrong_invocation")
        if handoff.correlation_id != bounded.correlation_id:
            _fail("correlation_mismatch")
        if handoff.accepted_at_utc != bounded.accepted_at_utc or handoff.deadline_utc != bounded.deadline_utc:
            _fail("deadline_mismatch")
        if handoff.purpose is not step.invocation.purpose:
            _fail("purpose_mismatch")

    def _consume_step(
        self,
        ingress: Stage12IngressPrincipalResult,
        step: MasterRouteStepPlan,
        *,
        tool_name: str | None,
        foreign_master_request_id: str | None,
        foreign_planning_session_id: str | None,
    ) -> Stage12SealedLocalAttempt:
        handoff = ingress.agent_b_handoff()
        deny_outcome = self._boundary.issue_from_policy(ingress.recorded_deny_handoff)
        identity = bind_recorded_deny_identity(ingress.recorded_deny_handoff)
        selected_tool = tool_name
        if step.invocation.specialist is MasterSpecialist.HISTORICAL_ANALYTICS:
            selected_tool = "list_historical_encounters"
        elif step.invocation.specialist is MasterSpecialist.DECISION:
            selected_tool = "get_current_risk_evidence"
        elif selected_tool is None:
            selected_tool = _LIVE_OPS_TOOL
        envelope = self._envelope(
            handoff,
            step,
            selected_tool,
            foreign_master_request_id=foreign_master_request_id,
            foreign_planning_session_id=foreign_planning_session_id,
        )
        principal = self._issuer.seal_principal(handoff.principal_ref)
        grant = self._issuer.issue(self._issuer.prepare(envelope, principal))
        parsed = parse_execution_grant(grant.serialized_claim())
        if parsed.production_grant is not False or parsed.establishes_authority is not False:
            _fail("production_grant_issuance_closed")
        if self._issuer.production_grants_issued != 0:
            _fail("production_grant_issuance_closed")
        consume = self._boundary.consume_local_grant(
            grant,
            envelope=envelope,
            principal=principal,
            identity=identity,
            owner_id=self._owner_id,
            now_utc=self._now_utc,
            lease_seconds=self._lease_seconds,
        )
        if consume.production_grant or consume.execution_permitted or consume.dispatch_permitted:
            _fail("execution_not_granted")
        attempt = consume.downstream.attempt if consume.downstream.current_fence_readable else None
        authority = None
        ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=handoff.principal_ref)
        if (
            attempt is not None
            and consume.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
            and foreign_master_request_id is None
            and foreign_planning_session_id is None
        ):
            authority = authority_from_durable_attempt(
                grant,
                attempt,
                principal=principal,
                grant_envelope=envelope,
                ledger_envelope=ledger_envelope,
            )
            if authority.production_dispatch or authority.distributed_exactly_once:
                _fail("production_dispatch_disabled")
        return Stage12SealedLocalAttempt(
            step_id=step.step_id,
            handoff=handoff,
            deny_outcome=deny_outcome,
            consume=consume,
            grant=grant,
            envelope=envelope,
            principal=principal,
            identity=identity,
            ledger_envelope=ledger_envelope,
            authority=authority,
            attempt=attempt,
        )

    def _envelope(
        self,
        handoff: Stage12PrincipalPolicyHandoff,
        step: MasterRouteStepPlan,
        tool_name: str,
        *,
        foreign_master_request_id: str | None,
        foreign_planning_session_id: str | None,
    ) -> MasterExecutionGrantEnvelope:
        bounded = self._adapter.bounded_context(step.invocation, now_utc=self._now_utc)
        _executions, turns, calls = server_read_budget(step.invocation.specialist)
        resources = tuple(
            LogicalReadOperation(resource_id, operation)
            for resource_id, operation in sorted(
                server_read_resources(step.invocation.specialist, tool_name),
                key=lambda item: (item[0], item[1].value),
            )
        )
        if not resources:
            _fail("resource_not_allowlisted")
        temporal = step.temporal_scopes
        if not temporal:
            temporal = (TemporalScope.CURRENT,)
        return MasterExecutionGrantEnvelope(
            master_request_id=foreign_master_request_id or handoff.master_request_id,
            planning_session_id=foreign_planning_session_id or handoff.planning_session_id,
            step_id=handoff.step_id,
            invocation_id=handoff.invocation_id,
            specialist=step.invocation.specialist,
            purpose=step.invocation.purpose,
            capability=step.capability,
            principal_ref=handoff.principal_ref,
            policy_revision=handoff.policy_revision,
            tool_name=tool_name,
            resource_scope=resources,
            region_scope=self._region_scope,
            temporal_scopes=temporal,
            historical_window=bounded.historical_window,
            decision_target_scope=bounded.decision_target_scope,
            accepted_at_utc=handoff.accepted_at_utc,
            deadline_utc=handoff.deadline_utc,
            expires_at_utc=handoff.deadline_utc,
            idempotency_key=f"grant-{handoff.planning_session_id}-{step.step_id}",
            max_model_turns=turns,
            max_tool_calls=calls,
            correlation_id=handoff.correlation_id,
        )

    def _reads(
        self,
        sealed_attempts: tuple[Stage12SealedLocalAttempt, ...],
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        requested_arguments: tuple[tuple[str, str], ...],
        tool_name: str,
        *,
        expected_fence_epoch: int | None,
        request_master_request_id: str | None,
        request_planning_session_id: str | None,
        now_utc: str,
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        include_live_ops: bool = True,
    ) -> tuple[Stage12ScopedReadResult, ...]:
        if read_client is None:
            return ()
        if observation_utc == evaluation_utc or observation_utc in {
            self._context.application_request_time_utc,
            self._adapter.bounded_context(self._plan.steps[0].invocation, now_utc=self._now_utc).deadline_utc,
        }:
            _fail("evaluation_copied_from_request")
        reader = Stage12ScopedRead(read_client, now_utc=now_utc)
        results: list[Stage12ScopedReadResult] = []
        for item in sealed_attempts:
            step = self._step(item.step_id)
            specialist = step.invocation.specialist
            if specialist is MasterSpecialist.LIVE_OPS and not include_live_ops:
                continue
            if item.attempt is None or specialist not in {
                MasterSpecialist.LIVE_OPS,
                MasterSpecialist.HISTORICAL_ANALYTICS,
            }:
                continue
            resources = server_read_resources(step.invocation.specialist, tool_name)
            if len(resources) != 1:
                continue
            resource_id, operation = next(iter(resources))
            request = UntrustedReadRequest(
                master_request_id=request_master_request_id or item.attempt.master_request_id,
                planning_session_id=request_planning_session_id or item.attempt.planning_session_id,
                step_id=item.attempt.step_id,
                invocation_id=item.attempt.invocation_id,
                specialist=item.attempt.specialist,
                purpose=item.attempt.purpose,
                capability=item.attempt.capability,
                tool_name=tool_name,
                tool_call_id=f"read-{item.step_id}",
                resource_id=resource_id,
                operation=operation,
                requested_arguments=requested_arguments,
                correlation_id=item.attempt.correlation_id,
            )
            bounded = self._adapter.bounded_context(step.invocation, now_utc=self._now_utc)
            window = bounded.historical_window
            host = bind_local_test_host(
                principal_ref=item.attempt.principal_ref,
                policy_revision=item.attempt.policy_revision,
                specialist=item.attempt.specialist,
                purpose=item.attempt.purpose,
                capability=item.attempt.capability,
                population_entity_ids=population_entity_ids,
                region_state_codes=frozenset(self._region_scope),
                observation_utc=observation_utc,
                evaluation_utc=evaluation_utc,
                callsign_aircraft_ids=callsign_aircraft_ids,
                historical_interval_id=None if window is None else f"interval-{step.step_id}",
                historical_start_utc=None if window is None else window[0],
                historical_end_utc=None if window is None else window[1],
            )
            results.append(
                reader.execute(
                    item.attempt,
                    request,
                    host,
                    tool_call_id=f"read-{item.step_id}",
                    action_id=f"action-{item.step_id}",
                    expected_owner_id=item.attempt.owner_id,
                    expected_attempt_token=item.attempt.attempt_token,
                    expected_fence_epoch=expected_fence_epoch
                    if expected_fence_epoch is not None
                    else item.attempt.fence_epoch,
                    expected_grant_nonce=item.attempt.grant_nonce,
                )
            )
        return tuple(results)

    def _dispatch(
        self,
        sealed_attempts: tuple[Stage12SealedLocalAttempt, ...],
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        decision_catalog: object | None,
        *,
        now_utc: str,
        stale: bool,
        selected_step_id: str | None = None,
    ) -> tuple[Stage12SpecialistOrchestrationReport | None, bool, bool, str | None]:
        authorities: dict[str, object] = {}
        for item in sealed_attempts:
            if item.authority is None or item.attempt is None:
                return None, False, False, "consumed_grant_required"
            authority = item.authority
            if stale:
                authority = replace(item.authority, fence_epoch=item.attempt.fence_epoch + 1)
            authorities[item.step_id] = authority
        needs_live = any(self._step(item.step_id).invocation.specialist is MasterSpecialist.LIVE_OPS for item in sealed_attempts)
        if needs_live and live_ops_runtime is None:
            return None, False, False, "model_origin_dispatch_rejected"
        try:
            report = self._orchestrator.execute(
                now_utc=now_utc,
                authorities=authorities,
                live_ops_runtime=live_ops_runtime,
                decision_catalog=decision_catalog,
                selected_step_id=selected_step_id,
            )
        except ContractValidationError as exc:
            return None, True, False, exc.errors[0] if exc.errors else "specialist_execution_not_granted"
        self._dispatched = True
        native_invoked = any(
            item.disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
            or item.disposition is Stage12StepDisposition.LIVE_OPS_PROVIDER_FAILED
            or item.disposition is Stage12StepDisposition.LIVE_OPS_NOT_COMPLETED
            for item in report.steps
            if item.live_ops is not None and item.live_ops.live_ops_run_invoked
        )
        return report, True, native_invoked, None

    def _join(
        self,
        sealed_attempts: tuple[Stage12SealedLocalAttempt, ...],
        reads: tuple[Stage12ScopedReadResult, ...],
        report: Stage12SpecialistOrchestrationReport | None,
        observation_utc: str,
        evaluation_utc: str,
        proposed_claims: tuple[Stage12ClaimCandidate, ...],
        provenance_override: tuple[Stage12EvidenceProvenance, ...] | None,
        caller_region_text: str | None,
        caller_risk_label: str | None,
        caller_impact_count: int | None,
        caller_verified_zero: bool,
        adaptations: tuple[Stage12LiveOpsToolAdaptation, ...] = (),
    ) -> tuple[tuple[Stage12EvidenceReconciliation, ...], Stage12GroundedResponse | None]:
        if report is None:
            return (), None
        by_read = {item.receipt.invocation_id: item for item in reads if item.receipt.invocation_id}
        expected_tool_call = {
            id(item.read): item.tool_call_id for item in adaptations if item.read is not None
        }
        reconciliations: list[Stage12EvidenceReconciliation] = []
        provenance: list[Stage12EvidenceProvenance] = []
        for outcome in report.steps:
            if outcome.live_ops is None:
                continue
            sealed = next(item for item in sealed_attempts if item.step_id == outcome.step_id)
            read = by_read.get(outcome.invocation_id)
            reconciliations.append(
                reconcile_stage12_evidence(
                    Stage12EvidenceReconciliationRequest(
                        authorization=self._step(outcome.step_id).invocation,
                        consumed_attempt=sealed.attempt,
                        receipt=None if read is None else read.receipt,
                        native_artifact=outcome.live_ops.mapped,
                        native_live_ops=outcome.live_ops.native_result,
                        live_ops_sources=outcome.live_ops.admission_sources,
                        caller_region_text=caller_region_text,
                        caller_risk_label=caller_risk_label,
                        caller_impact_count=caller_impact_count,
                        caller_verified_zero=caller_verified_zero,
                        expected_tool_call_id=None if read is None else expected_tool_call.get(id(read)),
                    )
                )
            )
            if read is not None and read.refusal is None:
                provenance.append(self._provenance(read, observation_utc, evaluation_utc))
        evidence_inputs = tuple(
            item
            for reconciliation in reconciliations
            for item in reconciliation.corroboration_inputs
        )
        selected_provenance = tuple(provenance) if provenance_override is None else provenance_override
        response = self._render(evidence_inputs, selected_provenance, proposed_claims)
        return tuple(reconciliations), response

    def _provenance(
        self,
        read: Stage12ScopedReadResult,
        observation_utc: str,
        evaluation_utc: str,
    ) -> Stage12EvidenceProvenance:
        receipt = read.receipt
        source_clock = receipt.source_reported_observed_at_utc
        if source_clock == evaluation_utc or source_clock == self._context.application_request_time_utc:
            _fail("evaluation_copied_from_request")
        return Stage12EvidenceProvenance(
            evidence_ref=receipt.invocation_id,
            source_name=receipt.source_name,
            source_version=receipt.source_version,
            query_id=receipt.query_id,
            source_observation_time_utc=source_clock or observation_utc,
            evaluation_time_utc=evaluation_utc,
            freshness=Stage12Freshness.UNKNOWN,
            truncated=bool(receipt.truncated),
            has_more=bool(receipt.has_more),
            page_empty=bool(receipt.page_empty),
            page_index=receipt.page_index if isinstance(receipt.page_index, int) else 0,
            pagination_complete=False,
            caller_asserted_population_complete=False,
        )

    def _render(
        self,
        evidence_inputs: tuple[object, ...],
        provenance: tuple[Stage12EvidenceProvenance, ...],
        proposed_claims: tuple[Stage12ClaimCandidate, ...] = (),
    ) -> Stage12GroundedResponse:
        bundle = build_stage12_response_bundle(
            self._context,
            self._plan,
            evidence_inputs,  # type: ignore[arg-type]
            (),
        )
        response = compose_stage12_grounded_response(
            bundle,
            proposed_claims=proposed_claims,
            provenance=provenance,
        )
        if response.claims_admitted or response.aircraft_count_admitted or response.sigmet_impact_admitted:
            _fail("operational_claim_not_admitted")
        if response.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if response.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        return response

    def _present_stale(
        self,
        sealed: tuple[Stage12SealedLocalAttempt, ...],
        seam: Stage12IntegrationSeam,
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        requested_arguments: tuple[tuple[str, str], ...],
        tool_name: str,
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        selected_step_id: str | None = None,
    ) -> Stage12NonproductionIntegrationResult:
        item = sealed[0]
        attempt = item.attempt
        if attempt is None:
            _fail("consumed_grant_required")
        fence = self._boundary.check_fence(
            item.envelope,
            owner_id=attempt.owner_id,
            attempt_token=attempt.attempt_token,
            fence_epoch=attempt.fence_epoch + 1,
            grant_nonce=attempt.grant_nonce,
            attempt=attempt,
        )
        if fence.disposition is not Stage12AttemptDisposition.REJECTED:
            _fail("stale_fence")
        reads = self._reads(
            sealed,
            read_client,
            observation_utc,
            evaluation_utc,
            population_entity_ids,
            requested_arguments,
            tool_name,
            expected_fence_epoch=attempt.fence_epoch + 1,
            request_master_request_id=None,
            request_planning_session_id=None,
            now_utc=self._now_utc,
            callsign_aircraft_ids=callsign_aircraft_ids,
        )
        if any(result.adapter_invoked or result.refusal is not Stage12ReadRefusal.STALE_ATTEMPT for result in reads):
            _fail("stale_fence")
        _report, specialist_attempted, native_invoked, failure = self._dispatch(
            sealed,
            live_ops_runtime,
            None,
            now_utc=self._now_utc,
            stale=True,
            selected_step_id=selected_step_id,
        )
        if native_invoked or failure != "stale_fence":
            _fail("stale_fence")
        return self._stopped(
            sealed,
            seam,
            failure_code="stale_fence",
            fresh=True,
            reads=reads,
            specialist_attempted=specialist_attempted,
        )

    def _present_expired(
        self,
        sealed: tuple[Stage12SealedLocalAttempt, ...],
        seam: Stage12IntegrationSeam,
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        requested_arguments: tuple[tuple[str, str], ...],
        tool_name: str,
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        decision_catalog: object | None,
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        selected_step_id: str | None = None,
    ) -> Stage12NonproductionIntegrationResult:
        deadline = sealed[0].handoff.deadline_utc
        reads = self._reads(
            sealed,
            read_client,
            observation_utc,
            evaluation_utc,
            population_entity_ids,
            requested_arguments,
            tool_name,
            expected_fence_epoch=None,
            request_master_request_id=None,
            request_planning_session_id=None,
            now_utc=deadline,
            callsign_aircraft_ids=callsign_aircraft_ids,
        )
        expired_refusals = {Stage12ReadRefusal.DEADLINE_EXPIRED, Stage12ReadRefusal.STALE_ATTEMPT}
        if any(result.adapter_invoked or result.refusal not in expired_refusals for result in reads):
            _fail("deadline_expired")
        _report, specialist_attempted, native_invoked, failure = self._dispatch(
            sealed,
            live_ops_runtime,
            decision_catalog,
            now_utc=deadline,
            stale=False,
            selected_step_id=selected_step_id,
        )
        if native_invoked or failure != "deadline_expired":
            _fail("deadline_expired")
        return self._stopped(
            sealed,
            seam,
            failure_code="deadline_expired",
            fresh=True,
            reads=reads,
            specialist_attempted=specialist_attempted,
        )

    def read_with_foreign_identity(
        self,
        sealed: Stage12SealedLocalAttempt,
        read_client: object,
        *,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        foreign_master_request_id: str | None = None,
        foreign_planning_session_id: str | None = None,
    ) -> Stage12ScopedReadResult:
        """Present a different request or session to Agent C. The adapter must not run."""

        reads = self._reads(
            (sealed,),
            read_client,
            observation_utc,
            evaluation_utc,
            population_entity_ids,
            (("aircraft_id", "AC1"),),
            _LIVE_OPS_TOOL,
            expected_fence_epoch=None,
            request_master_request_id=foreign_master_request_id,
            request_planning_session_id=foreign_planning_session_id,
            now_utc=self._now_utc,
        )
        if len(reads) != 1 or reads[0].adapter_invoked or reads[0].refusal is not Stage12ReadRefusal.IDENTITY_MISMATCH:
            _fail("request_identity_mismatch")
        return reads[0]

    def _stopped(
        self,
        sealed: tuple[Stage12SealedLocalAttempt, ...],
        seam: Stage12IntegrationSeam,
        *,
        failure_code: str,
        fresh: bool,
        reads: tuple[Stage12ScopedReadResult, ...] = (),
        specialist_attempted: bool = False,
        tool_adaptations: tuple[Stage12LiveOpsToolAdaptation, ...] = (),
    ) -> Stage12NonproductionIntegrationResult:
        return Stage12NonproductionIntegrationResult(
            schema_version=STAGE12_INTEGRATION_HOST_SCHEMA_VERSION,
            failure_code=failure_code,
            sealed_attempts=sealed,
            reads=reads,
            orchestration=None,
            reconciliations=(),
            response=None,
            scoped_read_to_native_tool_seam=seam,
            specialist_attempted=specialist_attempted,
            read_adapter_invoked=any(item.adapter_invoked for item in reads),
            fresh_consumption=fresh and all(item.consume.fresh_consumption for item in sealed),
            live_ops_native_invoked=False,
            composition_completed=False,
            tool_adaptations=tool_adaptations,
        )

    def _step(self, step_id: str) -> MasterRouteStepPlan:
        matches = tuple(step for step in self._plan.steps if step.step_id == step_id)
        if len(matches) != 1:
            _fail("invocation_not_in_plan")
        return matches[0]


    def _bind_live_ops_runtime(
        self,
        sealed: tuple[Stage12SealedLocalAttempt, ...],
        live_ops_runtime: Sprint3CLiveOpsRuntimeInjection | None,
        read_client: object | None,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        callsign_aircraft_ids: frozenset[str],
    ) -> tuple[Sprint3CLiveOpsRuntimeInjection | None, Stage12LiveOpsToolAdapter | None]:
        """Install Agent C as the native handler. Do not read before dispatch."""

        if live_ops_runtime is None or read_client is None or not population_entity_ids:
            return live_ops_runtime, None
        live = tuple(
            item
            for item in sealed
            if item.attempt is not None
            and self._step(item.step_id).invocation.specialist is MasterSpecialist.LIVE_OPS
        )
        if len(live) != 1 or live[0].attempt is None:
            return live_ops_runtime, None
        adapter = Stage12LiveOpsToolAdapter(
            live[0].attempt,
            read_client,
            now_utc=self._now_utc,
            observation_utc=observation_utc,
            evaluation_utc=evaluation_utc,
            population_entity_ids=population_entity_ids,
            region_scope=self._region_scope,
            callsign_aircraft_ids=callsign_aircraft_ids,
            cancelled=live_ops_runtime.cancelled,
        )
        return replace(live_ops_runtime, handlers=adapter.handlers()), adapter


def _native_read_connected(
    adaptations: tuple[Stage12LiveOpsToolAdaptation, ...],
    reads: tuple[Stage12ScopedReadResult, ...],
    native_invoked: bool,
) -> bool:
    if not native_invoked:
        return False
    for item in adaptations:
        read = item.read
        if item.blocked or read is None or read.refusal is not None or read.adapter_invoked is not True:
            continue
        if item.tool_result.tool_call_id != read.receipt.tool_call_id:
            continue
        if any(read is candidate for candidate in reads):
            return True
    return False


def _native_tool_seam() -> Stage12IntegrationSeam:
    return Stage12IntegrationSeam(
        code=SCOPED_READ_TO_NATIVE_TOOL_SEAM,
        blocked=True,
        detail=SCOPED_READ_TO_NATIVE_TOOL_SEAM_DETAIL,
    )


def _connected_tool_seam() -> Stage12IntegrationSeam:
    return Stage12IntegrationSeam(
        code=SCOPED_READ_EXECUTED_BY_NATIVE_TOOL,
        blocked=False,
        detail=SCOPED_READ_EXECUTED_BY_NATIVE_TOOL_DETAIL,
    )


__all__ = [
    "SCOPED_READ_EXECUTED_BY_NATIVE_TOOL",
    "SCOPED_READ_TO_NATIVE_TOOL_SEAM",
    "STAGE12_INTEGRATION_HOST_SCHEMA_VERSION",
    "Stage12DeniedAuthorityResult",
    "Stage12IntegrationHost",
    "Stage12IntegrationSeam",
    "Stage12NonproductionIntegrationResult",
    "Stage12SealedLocalAttempt",
    "production_boundaries",
]
