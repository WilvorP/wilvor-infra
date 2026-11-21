"""Deterministic scheduler for one retained Stage 12 plan.

The retained route may contain several steps. Membership retains each
original invocation object. It does not admit a proof, consume a grant,
or dispatch a specialist. ``present_invocation`` stays on the legacy
one-selection rule. A dependent step runs only after the host has
recorded a completed native Live Ops run for every prerequisite.
``AUTHORIZED_PLAN`` is not dispatch permission.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
)
from wilvor_ai.master_routing import (
    MAX_DECISION_STEPS,
    MAX_ROUTE_STEPS,
    MasterInvocationAuthorization,
    MasterRouteExecutionAuthority,
    MasterRoutePlan,
)
from wilvor_ai.stage12_evidence_reconciliation import Stage12EvidenceReconciliation
from wilvor_ai.stage12_grounded_response import Stage12GroundedResponse
from wilvor_ai.stage12_live_ops_tool_adapter import Stage12LiveOpsToolAdaptation
from wilvor_ai.stage12_scoped_read import Stage12ScopedReadResult
from wilvor_ai.stage12_specialist_orchestration import Stage12SpecialistOrchestrationReport


STAGE12_MULTISTEP_SCHEMA_VERSION = "wilvor.ai.stage12.multistep.v1"
PLANNING_SESSION_SINGLE_INVOCATION = "multiple_invocations_rejected"
SHARED_CONTRACT_BLOCKER = (
    "MasterPlanningSessionRegistry.associate_invocation keeps one invocation "
    "object per planning session. A second retained step cannot be sealed "
    "without multiple_invocations_rejected or wrong_invocation. "
    "A later change must retain each plan step's invocation by object identity, "
    "still reject copied and reconstructed invocations, and leave the retained "
    "plan in place. Dependency output must remain data, not authority."
)


class Stage12StepRuntimeState(str, Enum):
    """Per-step scheduler state. None of these values is production authority."""

    PENDING = "pending"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"
    UNAVAILABLE = "unavailable"


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def validate_plan_bounds(step_count: int, decision_count: int) -> None:
    """Reject a plan larger than the retained Master limits."""

    if type(step_count) is not int or type(decision_count) is not int:
        _fail("invalid_steps")
    if step_count < 1 or step_count > MAX_ROUTE_STEPS:
        _fail("excessive_plan_size")
    if decision_count < 0 or decision_count > MAX_DECISION_STEPS:
        _fail("decision_fanout_not_permitted")


def execution_order(steps: tuple[tuple[str, tuple[str, ...]], ...]) -> tuple[str, ...]:
    """Stable topological order. The original sequence breaks ties."""

    if not isinstance(steps, tuple) or not steps:
        _fail("invalid_steps")
    positions: dict[str, int] = {}
    dependencies: dict[str, tuple[str, ...]] = {}
    for index, item in enumerate(steps):
        if not isinstance(item, tuple) or len(item) != 2:
            _fail("invalid_depends_on")
        step_id, depends_on = item
        if not isinstance(step_id, str) or not step_id:
            _fail("invalid_steps")
        if step_id in positions:
            _fail("duplicate_step_id")
        if not isinstance(depends_on, tuple) or any(not isinstance(name, str) for name in depends_on):
            _fail("invalid_depends_on")
        if len(depends_on) != len(set(depends_on)):
            _fail("duplicate_dependency_id")
        if step_id in depends_on:
            _fail("self_dependency")
        positions[step_id] = index
        dependencies[step_id] = depends_on
    for depends_on in dependencies.values():
        for name in depends_on:
            if name not in positions:
                _fail("missing_dependency_id")
    _reject_cycles(dependencies)
    pending = {step_id: set(depends_on) for step_id, depends_on in dependencies.items()}
    ordered: list[str] = []
    while pending:
        ready = sorted(
            (step_id for step_id, waiting in pending.items() if not waiting),
            key=lambda step_id: positions[step_id],
        )
        if not ready:
            _fail("cyclic_dependency")
        chosen = ready[0]
        ordered.append(chosen)
        del pending[chosen]
        for waiting in pending.values():
            waiting.discard(chosen)
    return tuple(ordered)


def _reject_cycles(dependencies: Mapping[str, tuple[str, ...]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(step_id: str) -> None:
        if step_id in visiting:
            _fail("cyclic_dependency")
        if step_id in visited:
            return
        visiting.add(step_id)
        for dependency in dependencies[step_id]:
            walk(dependency)
        visiting.remove(step_id)
        visited.add(step_id)

    for step_id in dependencies:
        walk(step_id)


def native_prerequisites_completed(
    depends_on: tuple[str, ...],
    states: Mapping[str, Stage12ScheduledStep],
) -> bool:
    """True only when every prerequisite completed a native Live Ops run.

    A failed, canceled, stale, expired, or readiness-stopped step does not
    satisfy a dependent. Membership of the dependent object is not a proof.
    """

    if not isinstance(depends_on, tuple):
        _fail("invalid_depends_on")
    for name in depends_on:
        scheduled = states.get(name)
        if (
            scheduled is None
            or scheduled.state is not Stage12StepRuntimeState.COMPLETED
            or scheduled.native_live_ops_invoked is not True
        ):
            return False
    return True


def reject_duplicate_invocation_ids(invocation_ids: tuple[str, ...]) -> None:
    if not isinstance(invocation_ids, tuple) or any(not isinstance(item, str) for item in invocation_ids):
        _fail("duplicate_invocation_id")
    if len(invocation_ids) != len(set(invocation_ids)):
        _fail("duplicate_invocation_id")


@dataclass(frozen=True)
class Stage12ScheduledStep:
    """One step after scheduling. A blocked step has no grant."""

    step_id: str
    invocation_id: str
    state: Stage12StepRuntimeState
    reason: str | None
    depends_on: tuple[str, ...]
    grant_idempotency_key: str | None = None
    fence_epoch: int | None = None
    attempt_token: str | None = None
    grant_nonce: str | None = None
    specialist_invoked: bool = False
    read_client_invoked: bool = False
    native_live_ops_invoked: bool = False
    dependency_output_is_authorization: bool = False

    def __post_init__(self) -> None:
        if self.state not in set(Stage12StepRuntimeState):
            _fail("invalid_stage12_disposition")
        if self.dependency_output_is_authorization:
            _fail("execution_not_granted")
        if self.state is Stage12StepRuntimeState.BLOCKED and self.reason is None:
            _fail("invalid_stage12_disposition")
        if self.state is Stage12StepRuntimeState.COMPLETED and self.grant_idempotency_key is None:
            _fail("consumed_grant_required")
        if self.native_live_ops_invoked and self.state is not Stage12StepRuntimeState.COMPLETED:
            _fail("specialist_execution_not_granted")
        if self.state in {Stage12StepRuntimeState.BLOCKED, Stage12StepRuntimeState.CANCELED} and (
            self.specialist_invoked or self.read_client_invoked or self.native_live_ops_invoked
        ):
            _fail("execution_not_granted")
        if self.state is Stage12StepRuntimeState.BLOCKED and self.grant_idempotency_key is not None:
            _fail("execution_not_granted")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12MultiStepResult:
    """One retained plan after scheduling. Two blocked steps are not two executions."""

    schema_version: str
    execution_order: tuple[str, ...]
    steps: tuple[Stage12ScheduledStep, ...]
    shared_contract_blocker: str
    response: Stage12GroundedResponse | None = None
    reconciliations: tuple[Stage12EvidenceReconciliation, ...] = ()
    reads: tuple[Stage12ScopedReadResult, ...] = ()
    orchestration: Stage12SpecialistOrchestrationReport | None = None
    tool_adaptations: tuple[Stage12LiveOpsToolAdaptation, ...] = ()
    authorized_attempts: tuple[object, ...] = ()
    two_step_execution_completed: bool = False
    plan_coverage_complete: bool = False
    claims_admitted: bool = False
    production_grant_issued: bool = False
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_MULTISTEP_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if self.shared_contract_blocker != SHARED_CONTRACT_BLOCKER:
            _fail("invalid_schema_version")
        if self.claims_admitted or self.production_grant_issued or self.plan_coverage_complete:
            _fail("execution_not_granted")
        invocation_ids = tuple(step.invocation_id for step in self.steps)
        if len(invocation_ids) != len(set(invocation_ids)):
            _fail("duplicate_invocation_id")
        for label in ("grant_idempotency_key", "attempt_token", "grant_nonce"):
            values = tuple(getattr(step, label) for step in self.steps if getattr(step, label) is not None)
            if len(values) != len(set(values)):
                _fail("duplicate_dispatch")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        if self.response is not None and self.response.claims_admitted is not False:
            _fail("operational_claim_not_admitted")
        completed = tuple(
            step for step in self.steps if step.state is Stage12StepRuntimeState.COMPLETED
        )
        if self.two_step_execution_completed:
            keys = {step.grant_idempotency_key for step in completed}
            invocations = {step.invocation_id for step in completed}
            if len(completed) < 2 or len(keys) < 2 or len(invocations) < 2 or None in keys:
                _fail("execution_not_granted")
        if any(step.dependency_output_is_authorization for step in self.steps):
            _fail("execution_not_granted")

    def __bool__(self) -> bool:
        return False


class Stage12MultiStepCoordinator:
    """Order one retained plan. The session object stays the membership proof."""

    def __init__(
        self,
        registry: MasterPlanningSessionRegistry,
        record: MasterPlanningSessionRecord,
    ) -> None:
        if type(registry) is not MasterPlanningSessionRegistry:
            _fail("invalid_session")
        if type(record) is not MasterPlanningSessionRecord:
            _fail("invalid_session")
        self._registry = registry
        self._record = record

    def retained_plan(self, plan: object) -> MasterRoutePlan:
        """Accept the retained plan object and reject a substitute."""

        retained = self._registry.require_retained_plan(self._record, plan)
        context = self._registry.context_for(self._record)
        if retained.master_request_id != context.master_request_id:
            _fail("master_request_mismatch")
        if retained.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        decision_count = sum(
            step.invocation.specialist is MasterSpecialist.DECISION for step in retained.steps
        )
        validate_plan_bounds(len(retained.steps), decision_count)
        reject_duplicate_invocation_ids(
            tuple(step.invocation.invocation_id for step in retained.steps)
        )
        for step in retained.steps:
            invocation = step.invocation
            if invocation.master_request_id != retained.master_request_id:
                _fail("master_request_mismatch")
            if invocation.correlation_id != context.correlation_id:
                _fail("correlation_mismatch")
            if invocation.application_request_time_utc != context.application_request_time_utc:
                _fail("application_time_mismatch")
        execution_order(tuple((step.step_id, step.depends_on) for step in retained.steps))
        return retained

    def order(self, plan: object) -> tuple[str, ...]:
        retained = self.retained_plan(plan)
        return execution_order(tuple((step.step_id, step.depends_on) for step in retained.steps))

    def retain_members(self, plan: object) -> tuple[MasterInvocationAuthorization, ...]:
        """Retain every original plan member. This does not select or admit one."""

        retained = self.retained_plan(plan)
        return self._registry.associate_plan_invocations(
            self._record,
            tuple(step.invocation for step in retained.steps),
        )

    def present_invocation(self, invocation: object) -> MasterInvocationAuthorization:
        """Use the session's real selection rule. A copy is not a step."""

        return self._registry.associate_invocation(self._record, invocation)


__all__ = [
    "PLANNING_SESSION_SINGLE_INVOCATION",
    "SHARED_CONTRACT_BLOCKER",
    "STAGE12_MULTISTEP_SCHEMA_VERSION",
    "Stage12MultiStepCoordinator",
    "Stage12MultiStepResult",
    "Stage12ScheduledStep",
    "Stage12StepRuntimeState",
    "execution_order",
    "native_prerequisites_completed",
    "reject_duplicate_invocation_ids",
    "validate_plan_bounds",
]
