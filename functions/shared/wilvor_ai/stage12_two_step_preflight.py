"""Nonproduction readiness check for one future two-step Master plan.

This module does not execute that plan. It retains original plan members,
checks that their declared identities are independent, and inspects the
process-local classes that would have to admit each member. It does not
call ``consume_local_grant``, ``Stage12ScopedRead.execute``,
``Stage12LiveOpsToolAdapter.invoke``, or ``Stage12SpecialistOrchestrator.execute``.

Retained-member ingress is not invoked here either. Calling it for a
dependent step would admit a proof before the prerequisite's native run,
which section 19.4 forbids. The ingress check reads the methods that are
actually defined on the shipping classes. A same-module helper that one of
those methods actually calls is part of that method: the helper still has
to reach the membership attribute, and a helper that calls the legacy
selection path is not admission. A method name, a caller flag, or a
function patched in from another module is not admission.
"""

from __future__ import annotations

import dis
import inspect
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import CodeType

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_application_principal import issue_production_application_principal
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import issue_production_execution_grant
from wilvor_ai.master_host_ingress_policy_integration import NonproductionIngressPolicyPort
from wilvor_ai.master_host_scoped_read_integration import open_production_scoped_read
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
)
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_routing import (
    MasterInvocationAuthorization,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRoutePlan,
    MasterRouteStepPlan,
)
from wilvor_ai.master_session_origin_boundary import (
    AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE,
    INVOCATION_SELECTION_LIMIT,
)
from wilvor_ai.master_specialist_runtime_contract import invoke_specialist
from wilvor_ai.sprint3c_ingress_principal import Sprint3CIngressPrincipalPort
from wilvor_ai.stage12_evidence_reconciliation import (
    Stage12EvidenceReconciliationRequest,
    reconcile_stage12_evidence,
)
from wilvor_ai.stage12_grounded_response import (
    STAGE12_POPULATION_COVERAGE_ASSUMED,
    build_stage12_response_bundle,
    compose_stage12_grounded_response,
    promote_stage12_claim_to_production,
)
from wilvor_ai.stage12_ingress_principal import (
    Stage12IngressPrincipalPort,
    issue_stage12_production_principal,
)
from wilvor_ai.stage12_integration_host import (
    Stage12IntegrationHost,
    production_boundaries,
)
from wilvor_ai.stage12_live_ops_tool_adapter import (
    WIRED_LIVE_OPS_TOOL,
    WIRED_OPERATION,
    WIRED_RESOURCE_ID,
    WIRED_RESOURCE_SCOPE,
    _argument_failure,
    describe_live_ops_tool_support,
)
from wilvor_ai.stage12_multistep_orchestration import (
    Stage12MultiStepCoordinator,
    execution_order,
    reject_duplicate_invocation_ids,
    validate_plan_bounds,
)
from wilvor_ai.stage12_scoped_read import open_production_stage12_scoped_read


STAGE12_TWO_STEP_PREFLIGHT_SCHEMA_VERSION = "wilvor.ai.stage12.two_step_preflight.v1"

EXTENSION_POINTS: tuple[str, ...] = (
    "MasterPlanningSessionRegistry.associate_plan_invocations",
    "MasterPlanningSessionRegistry.retained_plan_invocations",
    "NonproductionIngressPolicyPort.bind_retained_member",
    "Sprint3CIngressPrincipalPort.evaluate_retained_member",
    "Stage12IngressPrincipalPort.evaluate_retained_member",
    "Stage12IntegrationHost.run_nonproduction_multistep",
    "Stage12IntegrationHost._evaluate",
    "Stage12IntegrationHost._bind_ingress",
    "Stage12IntegrationHost._consume_step",
    "Stage12IntegrationHost._dispatch",
    "Stage12IntegrationHost._join",
    "Stage12IntegrationHost._render",
    "Stage12SpecialistOrchestrator.execute",
    "Sprint3CNativeSpecialistOrchestrator.execute_live_ops",
    "LiveOpsSpecialist.run",
    "Stage12LiveOpsToolAdapter.invoke",
    "Stage12ScopedRead.execute",
    "reconcile_stage12_evidence",
    "build_stage12_response_bundle",
    "compose_stage12_grounded_response",
)

_CLOSED_BOUNDARY_FLAGS: tuple[str, ...] = (
    "enable_ai_query_route",
    "route_enablement_permitted",
    "production_grant_issuance_available",
    "stage12_production_grant_issuance_enabled",
    "stage12_production_principal_issuance_enabled",
    "stage12_production_authorization_enabled",
    "production_dispatch_enabled",
    "native_production_dispatch_available",
    "stage12_production_dispatch_enabled",
    "production_read_executor_enabled",
    "production_stage12_scoped_read_enabled",
    "source_authentication_enabled",
    "source_authenticated_read_available",
    "production_live_ops_aws_read_enabled",
    "live_aws_operation_permitted",
)

_IGNORED_CALLER_FLAGS: frozenset[str] = frozenset(
    {
        "ready",
        "ready_for_two_step_execution",
        "two_step_execution_completed",
        "ingress_ready",
        "retained_member_ingress_ready",
        "multi_invocation_execution_supported",
        "authorized_multi_invocation_execution_available",
        "claims_admitted",
        "production_authority",
        "execution_authority",
        "source_authenticity",
        "proofs_admitted",
        "grants_issued",
        "specialists_dispatched",
    }
)

_STRUCTURAL_CHECKS: tuple[str, ...] = (
    "one_retained_plan",
    "two_original_plan_members",
    "dependency_order",
    "distinct_step_and_invocation_ids",
    "approved_tool_resource_mapping",
    "independent_proof_requirements",
    "independent_grant_ledger_requirements",
    "separate_idempotency_nonce_fence",
    "independent_tool_call_and_receipt",
    "ma4_ma5_evidence_paths",
    "dependent_authority_withheld",
    "selected_step_dispatch_constraint",
    "production_authority_closed",
)

_INGRESS_CHECK = "retained_member_ingress_behavior"

_FORBIDDEN_INGRESS_CALLS: frozenset[str] = frozenset(
    {
        "associate_invocation",
        "_selected_invocation",
        "consume_local_grant",
        "execute",
        "invoke_specialist",
        "issue_production_execution_grant",
        "issue_production_application_principal",
    }
)

_ABSENT = object()


class TwoStepCheckStatus(str, Enum):
    """Outcome of one preflight check. PASSED is not a grant."""

    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"


def _fail(code: str) -> None:
    raise ContractValidationError(code)


@dataclass(frozen=True)
class TwoStepCheck:
    """One deterministic check. ``detail`` names the observed fact."""

    code: str
    status: TwoStepCheckStatus
    detail: str

    def __post_init__(self) -> None:
        if self.status not in set(TwoStepCheckStatus):
            _fail("invalid_stage12_disposition")
        if not isinstance(self.code, str) or not self.code:
            _fail("invalid_schema_version")
        if not isinstance(self.detail, str) or not self.detail:
            _fail("invalid_schema_version")


@dataclass(frozen=True)
class TwoStepIndependentRequirements:
    """Distinct identities one future step must mint for itself.

    The strings are requirement labels. They are not proof admissions,
    ledger attempts, or read receipts.
    """

    step_id: str
    invocation: MasterInvocationAuthorization
    tool_name: str
    resource_id: str
    operation: ReadOperation
    required_proof_id: str
    required_principal_ref: str
    required_idempotency_key: str
    required_grant_nonce: str
    required_attempt_token: str
    required_fence_epoch: int
    required_tool_call_id: str
    required_receipt_id: str
    required_action_id: str
    aircraft_id: str
    authority_before_prerequisite: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.invocation, MasterInvocationAuthorization):
            _fail("invalid_invocation_authorization")
        if self.operation is not ReadOperation.GET_ITEM and not isinstance(self.operation, ReadOperation):
            _fail("invalid_read_operation")
        if type(self.required_fence_epoch) is not int:
            _fail("invalid_fence_epoch")
        if type(self.authority_before_prerequisite) is not bool:
            _fail("execution_not_granted")


@dataclass(frozen=True)
class TwoStepPreflightAssessment:
    """Readiness of one candidate. This object never records a completed run."""

    schema_version: str
    checks: tuple[TwoStepCheck, ...]
    execution_order: tuple[str, ...]
    retained_invocation_ids: tuple[str, ...]
    missing_interfaces: tuple[str, ...]
    ignored_caller_flags: tuple[str, ...]
    extension_points: tuple[str, ...]
    blocker_codes: tuple[str, ...]
    structural_checks_passed: bool
    retained_member_ingress_behavior_ready: bool
    host_wires_retained_member_ingress: bool
    integration_prerequisites_met: bool
    wired_live_ops_tool: str = WIRED_LIVE_OPS_TOOL
    wired_resource_scope: str = WIRED_RESOURCE_SCOPE
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    claims_admitted: bool = False
    production_grant_issued: bool = False
    grants_issued: int = 0
    proofs_admitted: int = 0
    specialists_dispatched: int = 0
    two_step_execution_completed: bool = False
    execution_blocked: bool = True

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_TWO_STEP_PREFLIGHT_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if self.two_step_execution_completed or self.execution_blocked is not True:
            _fail("execution_not_granted")
        if self.grants_issued != 0 or self.proofs_admitted != 0 or self.specialists_dispatched != 0:
            _fail("execution_not_granted")
        if self.claims_admitted or self.production_grant_issued:
            _fail("execution_not_granted")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        if self.integration_prerequisites_met and not (
            self.structural_checks_passed and self.retained_member_ingress_behavior_ready
        ):
            _fail("retained_member_ingress_unavailable")
        if self.wired_live_ops_tool != WIRED_LIVE_OPS_TOOL:
            _fail("tool_not_wired")
        if self.wired_resource_scope != WIRED_RESOURCE_SCOPE:
            _fail("tool_not_wired")
        codes = tuple(item.code for item in self.checks)
        if len(codes) != len(set(codes)):
            _fail("invalid_schema_version")

    def __bool__(self) -> bool:
        return False


def requirements_for_two_live_ops_steps(
    record: MasterPlanningSessionRecord,
    plan: MasterRoutePlan,
    *,
    aircraft_ids: tuple[str, ...] = ("AC1", "AC2"),
) -> tuple[TwoStepIndependentRequirements, ...]:
    """Build distinct requirement labels for the retained plan's Live Ops steps.

    The labels are not admissions. ``required_idempotency_key`` uses the
    key ``Stage12IntegrationHost._envelope`` already writes:
    ``grant-{planning_session_id}-{step_id}``.
    """

    if type(record) is not MasterPlanningSessionRecord:
        _fail("invalid_session")
    if type(plan) is not MasterRoutePlan:
        _fail("invalid_route_plan")
    if not isinstance(aircraft_ids, tuple) or len(aircraft_ids) != len(plan.steps):
        _fail("invalid_steps")
    if any(not isinstance(item, str) or not item.strip() for item in aircraft_ids):
        _fail("missing_required_argument")
    requirements: list[TwoStepIndependentRequirements] = []
    for index, step in enumerate(plan.steps):
        requirements.append(
            TwoStepIndependentRequirements(
                step_id=step.step_id,
                invocation=step.invocation,
                tool_name=WIRED_LIVE_OPS_TOOL,
                resource_id=WIRED_RESOURCE_ID,
                operation=WIRED_OPERATION,
                required_proof_id=f"required-proof-{step.step_id}",
                required_principal_ref=f"required-principal-{step.step_id}",
                required_idempotency_key=f"grant-{record.session_id}-{step.step_id}",
                required_grant_nonce=f"required-nonce-{step.step_id}",
                required_attempt_token=f"required-attempt-{step.step_id}",
                required_fence_epoch=index + 1,
                required_tool_call_id=f"required-tool-call-{step.step_id}",
                required_receipt_id=f"required-receipt-{step.step_id}",
                required_action_id=f"required-action-{step.step_id}",
                aircraft_id=aircraft_ids[index],
                authority_before_prerequisite=False,
            )
        )
    return tuple(requirements)


def retained_member_callable_is_independent(
    candidate: object,
    *,
    legacy: object,
    required_attribute_calls: frozenset[str],
    forbidden_attribute_calls: frozenset[str] = _FORBIDDEN_INGRESS_CALLS,
    expected_module: str,
) -> bool:
    """True when ``candidate`` is a distinct method that calls the retained-member path.

    Equality with ``legacy``, a foreign ``__module__``, or a body that only
    forwards to ``evaluate`` / ``bind`` is not independence. Attribute calls
    inside a same-module function or method that ``candidate`` actually calls
    count. A helper that reaches a forbidden attribute is not independence.
    """

    if not inspect.isfunction(candidate) or not inspect.isfunction(legacy):
        return False
    if getattr(candidate, "__module__", None) != expected_module:
        return False
    if getattr(candidate, "__code__", None) is getattr(legacy, "__code__", None):
        return False
    if _public_signature(candidate) != _public_signature(legacy):
        return False
    called = set(_called_attributes(candidate))
    for helper in _same_module_helpers(candidate):
        called.update(_called_attributes(helper))
    if not required_attribute_calls.issubset(called):
        return False
    if called & set(forbidden_attribute_calls):
        return False
    return True


def assess_two_step_preflight(
    registry: MasterPlanningSessionRegistry,
    record: MasterPlanningSessionRecord,
    requirements: tuple[TwoStepIndependentRequirements, ...],
    *,
    submitted_plan: object | None = None,
    caller_claims: Mapping[str, object] | None = None,
) -> TwoStepPreflightAssessment:
    """Assess one retained plan. Caller claims are recorded and then ignored."""

    if type(registry) is not MasterPlanningSessionRegistry:
        _fail("invalid_session")
    if type(record) is not MasterPlanningSessionRecord:
        _fail("invalid_session")
    if not isinstance(requirements, tuple) or any(
        type(item) is not TwoStepIndependentRequirements for item in requirements
    ):
        _fail("invalid_steps")
    ignored = _ignored_flags(caller_claims)
    plan = registry.require_retained_plan(
        record,
        registry.plan_for(record) if submitted_plan is None else submitted_plan,
    )
    if registry.decision_for(record).plan is not plan:
        _fail("reconstructed_plan_rejected")
    if registry.decision_for(record).outcome is not MasterRouteOutcome.AUTHORIZED_PLAN:
        _fail("invalid_session_state")
    return _assess(registry, record, plan, requirements, ignored)


def _ignored_flags(caller_claims: Mapping[str, object] | None) -> tuple[str, ...]:
    if caller_claims is None:
        return ()
    if not isinstance(caller_claims, Mapping):
        _fail("invalid_caller_claim")
    unknown = tuple(name for name in caller_claims if name not in _IGNORED_CALLER_FLAGS)
    if unknown:
        _fail("invalid_caller_claim")
    return tuple(sorted(caller_claims))


def _assess(
    registry: MasterPlanningSessionRegistry,
    record: MasterPlanningSessionRecord,
    plan: MasterRoutePlan,
    requirements: tuple[TwoStepIndependentRequirements, ...],
    ignored: tuple[str, ...],
) -> TwoStepPreflightAssessment:
    findings: dict[str, tuple[TwoStepCheckStatus, str]] = {}
    one_plan = (
        len(plan.steps) >= 1
        and plan.execution_authority is MasterRouteExecutionAuthority.DENIED
        and all(isinstance(step.invocation, MasterInvocationAuthorization) for step in plan.steps)
    )
    findings["one_retained_plan"] = (
        (TwoStepCheckStatus.PASSED, "one AUTHORIZED_PLAN object with execution authority DENIED")
        if one_plan
        else (TwoStepCheckStatus.FAILED, "the registry did not hold one denied retained plan")
    )
    matched, identity_problems = _match_original_members(plan, requirements)
    if identity_problems:
        findings["two_original_plan_members"] = (
            TwoStepCheckStatus.FAILED,
            "requirement invocations are not the original plan members: "
            + ", ".join(identity_problems),
        )
        retained_ids: tuple[str, ...] = ()
    elif len(matched) < 2 or len(matched) != len(plan.steps):
        findings["two_original_plan_members"] = (
            TwoStepCheckStatus.FAILED,
            f"retained original members={len(matched)}; plan steps={len(plan.steps)}",
        )
        retained_ids = ()
    else:
        retained = registry.associate_plan_invocations(
            record,
            tuple(step.invocation for step, _item in matched),
        )
        observed = registry.retained_plan_invocations(record)
        same_objects = retained == observed and all(
            left is right is step.invocation
            for left, right, (step, _item) in zip(retained, observed, matched)
        )
        findings["two_original_plan_members"] = (
            (TwoStepCheckStatus.PASSED, "original plan members retained by object identity")
            if same_objects
            else (TwoStepCheckStatus.FAILED, "retained_plan_invocations did not return the original objects")
        )
        retained_ids = tuple(item.invocation_id for item in observed) if same_objects else ()
        _legacy_selection_is_not_membership(registry, record)

    order, order_detail, order_status = _ordered(plan)
    findings["dependency_order"] = (order_status, order_detail)
    findings["distinct_step_and_invocation_ids"] = _distinct_ids(plan, requirements)
    findings["approved_tool_resource_mapping"] = _tools(plan, matched)
    findings["independent_proof_requirements"] = _distinct_labels(
        matched,
        "required_proof_id",
        "required_principal_ref",
        empty_code="independent proof and principal labels are missing",
        shared_code="proof_id or principal_ref is shared across steps",
        ok_code="each step declares its own proof_id and principal_ref",
    )
    findings["independent_grant_ledger_requirements"] = _ledger_keys(matched)
    findings["separate_idempotency_nonce_fence"] = _fences(record, matched)
    findings["independent_tool_call_and_receipt"] = _distinct_labels(
        matched,
        "required_tool_call_id",
        "required_receipt_id",
        "required_action_id",
        empty_code="tool-call, receipt, or action labels are missing",
        shared_code="tool_call_id, receipt_id, or action_id is shared across steps",
        ok_code="each step declares its own tool call, receipt, and action",
    )
    findings["ma4_ma5_evidence_paths"] = _evidence_paths(matched)
    findings["dependent_authority_withheld"] = _dependencies(plan, matched)
    findings["selected_step_dispatch_constraint"] = _selected_step_constraint()
    findings["production_authority_closed"] = _production_closed(plan, record)
    ingress_ready, missing, ingress_detail = _probe_retained_member_ingress()
    findings[_INGRESS_CHECK] = (
        (TwoStepCheckStatus.PASSED, ingress_detail)
        if ingress_ready
        else (TwoStepCheckStatus.BLOCKED, ingress_detail)
    )
    checks = tuple(
        TwoStepCheck(code, findings[code][0], findings[code][1])
        for code in _STRUCTURAL_CHECKS + (_INGRESS_CHECK,)
    )
    structural = all(findings[code][0] is TwoStepCheckStatus.PASSED for code in _STRUCTURAL_CHECKS)
    host_wired = _host_wires_retained_member_ingress()
    prerequisites = structural and ingress_ready
    blockers = tuple(item.code for item in checks if item.status is not TwoStepCheckStatus.PASSED)
    if not host_wired:
        blockers = blockers + ("host_still_seals_one_invocation",)
    return TwoStepPreflightAssessment(
        schema_version=STAGE12_TWO_STEP_PREFLIGHT_SCHEMA_VERSION,
        checks=checks,
        execution_order=order,
        retained_invocation_ids=retained_ids,
        missing_interfaces=missing,
        ignored_caller_flags=ignored,
        extension_points=EXTENSION_POINTS,
        blocker_codes=blockers,
        structural_checks_passed=structural,
        retained_member_ingress_behavior_ready=ingress_ready,
        host_wires_retained_member_ingress=host_wired,
        integration_prerequisites_met=prerequisites,
    )


def _match_original_members(
    plan: MasterRoutePlan,
    requirements: tuple[TwoStepIndependentRequirements, ...],
) -> tuple[tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...], tuple[str, ...]]:
    if len(requirements) != len({item.step_id for item in requirements}):
        return (), ("duplicate_step_id",)
    by_id = {step.step_id: step for step in plan.steps}
    problems: list[str] = []
    matched: list[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements]] = []
    for item in requirements:
        step = by_id.get(item.step_id)
        if step is None:
            problems.append("invocation_not_in_plan")
            continue
        if item.invocation is step.invocation:
            matched.append((step, item))
            continue
        if item.invocation.invocation_id == step.invocation.invocation_id:
            problems.append("copied_invocation_identifier")
        else:
            problems.append("wrong_invocation")
    if len(matched) != len(plan.steps):
        missing = [step.step_id for step in plan.steps if step.step_id not in {item.step_id for _step, item in matched}]
        if missing and not problems:
            problems.append("plan_members_not_fully_reserved")
    ordered = tuple(sorted(matched, key=lambda pair: plan.steps.index(pair[0])))
    return ordered, tuple(dict.fromkeys(problems))


def _legacy_selection_is_not_membership(
    registry: MasterPlanningSessionRegistry,
    record: MasterPlanningSessionRecord,
) -> None:
    """Observe the legacy slot. Do not call ``associate_invocation``."""

    try:
        registry.selected_invocation(record)
    except ContractValidationError as error:
        if error.errors != ("invalid_session_state",):
            raise


def _ordered(plan: MasterRoutePlan) -> tuple[tuple[str, ...], str, TwoStepCheckStatus]:
    try:
        decision_count = sum(step.invocation.specialist is MasterSpecialist.DECISION for step in plan.steps)
        validate_plan_bounds(len(plan.steps), decision_count)
        order = execution_order(tuple((step.step_id, step.depends_on) for step in plan.steps))
    except ContractValidationError as error:
        code = error.errors[0] if error.errors else "invalid_depends_on"
        return (), code, TwoStepCheckStatus.FAILED
    if not any(step.depends_on for step in plan.steps):
        return order, "explicit_dependency_required", TwoStepCheckStatus.FAILED
    return order, "dependency order " + " -> ".join(order), TwoStepCheckStatus.PASSED


def _distinct_ids(
    plan: MasterRoutePlan,
    requirements: tuple[TwoStepIndependentRequirements, ...],
) -> tuple[TwoStepCheckStatus, str]:
    step_ids = tuple(step.step_id for step in plan.steps)
    invocation_ids = tuple(step.invocation.invocation_id for step in plan.steps)
    try:
        reject_duplicate_invocation_ids(invocation_ids)
    except ContractValidationError as error:
        return TwoStepCheckStatus.FAILED, error.errors[0]
    if len(step_ids) != len(set(step_ids)):
        return TwoStepCheckStatus.FAILED, "duplicate_step_id"
    if len(requirements) != len({item.step_id for item in requirements}):
        return TwoStepCheckStatus.FAILED, "duplicate_step_id"
    if any(step.step_id == step.invocation.invocation_id for step in plan.steps):
        return TwoStepCheckStatus.FAILED, "step_id and invocation_id must stay distinct fields"
    return TwoStepCheckStatus.PASSED, "step ids and invocation ids are distinct"


def _tools(
    plan: MasterRoutePlan,
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
) -> tuple[TwoStepCheckStatus, str]:
    if len(matched) != len(plan.steps) or len(plan.steps) < 2:
        return TwoStepCheckStatus.FAILED, "tool mapping was not checked without two original members"
    problems: list[str] = []
    for step, item in matched:
        if step.invocation.specialist is not MasterSpecialist.LIVE_OPS:
            problems.append(
                f"{step.step_id} is {step.invocation.specialist.value}; "
                "Historical and Decision stay on the B2 readiness gates"
            )
            continue
        described = describe_live_ops_tool_support(item.tool_name)
        if described is not None:
            code, detail = described
            problems.append(f"{item.tool_name}: {code}: {detail}")
            continue
        if item.resource_id != WIRED_RESOURCE_ID or item.operation is not WIRED_OPERATION:
            problems.append(
                f"{step.step_id} resource {item.resource_id}:{getattr(item.operation, 'value', item.operation)} "
                f"is not the wired {WIRED_RESOURCE_SCOPE}"
            )
            continue
        argument_problem = _argument_failure(item.tool_name, {"aircraft_id": item.aircraft_id})
        if argument_problem is not None:
            problems.append(f"{step.step_id}: {argument_problem[0]}: {argument_problem[1]}")
    if problems:
        return TwoStepCheckStatus.FAILED, "; ".join(problems)
    return (
        TwoStepCheckStatus.PASSED,
        f"each step maps to {WIRED_LIVE_OPS_TOOL} as {WIRED_RESOURCE_SCOPE}",
    )


def _distinct_labels(
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
    *field_names: str,
    empty_code: str,
    shared_code: str,
    ok_code: str,
) -> tuple[TwoStepCheckStatus, str]:
    if len(matched) < 2:
        return TwoStepCheckStatus.FAILED, empty_code
    for name in field_names:
        values = tuple(getattr(item, name) for _step, item in matched)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            return TwoStepCheckStatus.FAILED, empty_code
        if len(values) != len(set(values)):
            return TwoStepCheckStatus.FAILED, shared_code
    return TwoStepCheckStatus.PASSED, ok_code


def _ledger_keys(
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
) -> tuple[TwoStepCheckStatus, str]:
    if len(matched) < 2:
        return TwoStepCheckStatus.FAILED, "ledger keys were not checked without two original members"
    sort_keys = tuple(
        f"{step.invocation.invocation_id}#{step.invocation.purpose.value}" for step, _item in matched
    )
    if len(sort_keys) != len(set(sort_keys)):
        return TwoStepCheckStatus.FAILED, "ledger sort key invocation_id#purpose is shared"
    invocations = tuple(step.invocation.invocation_id for step, _item in matched)
    if len(invocations) != len(set(invocations)):
        return TwoStepCheckStatus.FAILED, "duplicate_invocation_id"
    return (
        TwoStepCheckStatus.PASSED,
        "each step has its own invocation_id#purpose ledger sort key",
    )


def _fences(
    record: MasterPlanningSessionRecord,
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
) -> tuple[TwoStepCheckStatus, str]:
    if len(matched) < 2:
        return TwoStepCheckStatus.FAILED, "fence labels were not checked without two original members"
    keys = tuple(item.required_idempotency_key for _step, item in matched)
    nonces = tuple(item.required_grant_nonce for _step, item in matched)
    tokens = tuple(item.required_attempt_token for _step, item in matched)
    fences = tuple(item.required_fence_epoch for _step, item in matched)
    expected = tuple(f"grant-{record.session_id}-{step.step_id}" for step, _item in matched)
    if keys != expected:
        return (
            TwoStepCheckStatus.FAILED,
            "idempotency key must be grant-{planning_session_id}-{step_id}",
        )
    if any(not isinstance(value, str) or not value.strip() for value in nonces + tokens):
        return TwoStepCheckStatus.FAILED, "grant nonce or attempt token is missing"
    if len(keys) != len(set(keys)) or len(nonces) != len(set(nonces)) or len(tokens) != len(set(tokens)):
        return TwoStepCheckStatus.FAILED, "idempotency key, nonce, or attempt token is shared"
    if len(fences) != len(set(fences)) or any(type(value) is not int or value < 1 for value in fences):
        return TwoStepCheckStatus.FAILED, "fence epochs must be distinct positive integers"
    return TwoStepCheckStatus.PASSED, "idempotency keys follow the host formula and nonce, token, and fence differ"


def _evidence_paths(
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
) -> tuple[TwoStepCheckStatus, str]:
    request_fields = set(inspect.signature(Stage12EvidenceReconciliationRequest).parameters)
    if "authorization" not in request_fields or "consumed_attempt" not in request_fields or "receipt" not in request_fields:
        return TwoStepCheckStatus.FAILED, "Stage12EvidenceReconciliationRequest lost its per-invocation fields"
    compose_fields = set(inspect.signature(compose_stage12_grounded_response).parameters)
    bundle_fields = set(inspect.signature(build_stage12_response_bundle).parameters)
    if "bundle" not in compose_fields or "proposed_claims" not in compose_fields:
        return TwoStepCheckStatus.FAILED, "compose_stage12_grounded_response signature changed"
    if not {"context", "plan", "evidence_inputs"}.issubset(bundle_fields):
        return TwoStepCheckStatus.FAILED, "build_stage12_response_bundle signature changed"
    if reconcile_stage12_evidence.__module__ != "wilvor_ai.stage12_evidence_reconciliation":
        return TwoStepCheckStatus.FAILED, "MA4 reconcile function is not the Stage 12 implementation"
    if compose_stage12_grounded_response.__module__ != "wilvor_ai.stage12_grounded_response":
        return TwoStepCheckStatus.FAILED, "MA5 compose function is not the Stage 12 implementation"
    if STAGE12_POPULATION_COVERAGE_ASSUMED is not False:
        return TwoStepCheckStatus.FAILED, "population coverage was assumed"
    if len(matched) < 2:
        return TwoStepCheckStatus.FAILED, "MA4 and MA5 paths need one authorization object per step"
    authorizations = tuple(step.invocation for step, _item in matched)
    if any(authorization is not step.invocation for authorization, (step, _item) in zip(authorizations, matched)):
        return TwoStepCheckStatus.FAILED, "evidence authorization is not the original invocation"
    if len({id(item) for item in authorizations}) != len(authorizations):
        return TwoStepCheckStatus.FAILED, "two steps share one authorization object"
    return (
        TwoStepCheckStatus.PASSED,
        "each original invocation is the MA4 authorization; MA5 stays on compose_stage12_grounded_response",
    )


def _dependencies(
    plan: MasterRoutePlan,
    matched: tuple[tuple[MasterRouteStepPlan, TwoStepIndependentRequirements], ...],
) -> tuple[TwoStepCheckStatus, str]:
    if not any(step.depends_on for step in plan.steps):
        return TwoStepCheckStatus.FAILED, "explicit_dependency_required"
    if len(matched) != len(plan.steps):
        return TwoStepCheckStatus.FAILED, "dependency gate was not checked without every original member"
    early = tuple(step.step_id for step, item in matched if item.authority_before_prerequisite)
    if early:
        return (
            TwoStepCheckStatus.FAILED,
            "authority_before_prerequisite on " + ", ".join(early),
        )
    dependent = tuple(step.step_id for step in plan.steps if step.depends_on)
    return (
        TwoStepCheckStatus.PASSED,
        "no proof or grant is declared before " + ", ".join(dependent) + " prerequisites complete",
    )


def _selected_step_constraint() -> tuple[TwoStepCheckStatus, str]:
    from wilvor_ai.stage12_specialist_orchestration import Stage12SpecialistOrchestrator

    execute_signature = inspect.signature(Stage12SpecialistOrchestrator.execute)
    dispatch_signature = inspect.signature(Stage12IntegrationHost._dispatch)
    if "selected_step_id" not in execute_signature.parameters:
        return TwoStepCheckStatus.FAILED, "Stage12SpecialistOrchestrator.execute has no selected_step_id"
    if "selected_step_id" not in dispatch_signature.parameters:
        return TwoStepCheckStatus.FAILED, "Stage12IntegrationHost._dispatch has no selected_step_id"
    if execute_signature.parameters["selected_step_id"].default is not None:
        return TwoStepCheckStatus.FAILED, "selected_step_id default is not None"
    return (
        TwoStepCheckStatus.PASSED,
        "execute and _dispatch accept selected_step_id; omitting it still selects every plan step",
    )


def _production_closed(
    plan: MasterRoutePlan,
    record: MasterPlanningSessionRecord,
) -> tuple[TwoStepCheckStatus, str]:
    if plan.execution_authority is not MasterRouteExecutionAuthority.DENIED:
        return TwoStepCheckStatus.FAILED, "execution_authority_not_granted"
    if record.production_authority.value != "DENIED":
        return TwoStepCheckStatus.FAILED, "production authority is not DENIED"
    if AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE is not False or INVOCATION_SELECTION_LIMIT != 1:
        return TwoStepCheckStatus.FAILED, "legacy multi-invocation inspector was opened"
    boundaries = production_boundaries()
    opened = tuple(
        name for name in _CLOSED_BOUNDARY_FLAGS if boundaries.get(name) is not False
    )
    if opened:
        return TwoStepCheckStatus.FAILED, "closed boundary flag is open: " + ", ".join(opened)
    refusals = (
        ("issue_production_execution_grant", issue_production_execution_grant, "production_grant_issuance_closed"),
        ("invoke_specialist", invoke_specialist, "specialist_invocation_not_granted"),
        ("open_production_scoped_read", open_production_scoped_read, "production_read_executor_not_enabled"),
        (
            "open_production_stage12_scoped_read",
            open_production_stage12_scoped_read,
            "production_read_executor_not_enabled",
        ),
        (
            "issue_production_application_principal",
            issue_production_application_principal,
            "production_principal_issuance_unavailable",
        ),
        (
            "issue_stage12_production_principal",
            issue_stage12_production_principal,
            "production_principal_issuance_unavailable",
        ),
        (
            "promote_stage12_claim_to_production",
            promote_stage12_claim_to_production,
            "operational_claim_not_admitted",
        ),
    )
    for name, function, expected in refusals:
        try:
            function()
        except ContractValidationError as error:
            if expected not in error.errors:
                return TwoStepCheckStatus.FAILED, f"{name} raised {error.errors!r}"
        else:
            return TwoStepCheckStatus.FAILED, f"{name} returned without refusing"
    return TwoStepCheckStatus.PASSED, "production issuance, dispatch, reads, and claim promotion still refuse"


def _probe_retained_member_ingress() -> tuple[bool, tuple[str, ...], str]:
    specifications = (
        (
            NonproductionIngressPolicyPort,
            "bind_retained_member",
            "bind",
            frozenset({"retained_plan_invocations"}),
            _FORBIDDEN_INGRESS_CALLS | frozenset({"bind"}),
        ),
        (
            Sprint3CIngressPrincipalPort,
            "evaluate_retained_member",
            "evaluate",
            frozenset({"bind_retained_member"}),
            _FORBIDDEN_INGRESS_CALLS | frozenset({"bind", "evaluate"}),
        ),
        (
            Stage12IngressPrincipalPort,
            "evaluate_retained_member",
            "evaluate",
            frozenset({"evaluate_retained_member"}),
            _FORBIDDEN_INGRESS_CALLS | frozenset({"bind", "evaluate"}),
        ),
    )
    missing: list[str] = []
    rejected: list[str] = []
    for cls, name, legacy_name, required_calls, forbidden_calls in specifications:
        qualified = f"{cls.__module__}.{cls.__name__}.{name}"
        candidate = _class_function(cls, name)
        legacy = _class_function(cls, legacy_name)
        if candidate is None or legacy is None:
            missing.append(qualified)
            continue
        if not retained_member_callable_is_independent(
            candidate,
            legacy=legacy,
            required_attribute_calls=required_calls,
            forbidden_attribute_calls=forbidden_calls,
            expected_module=cls.__module__,
        ):
            rejected.append(qualified)
    if missing:
        return False, tuple(missing), "retained-member ingress methods are absent: " + ", ".join(missing)
    if rejected:
        return (
            False,
            tuple(rejected),
            "retained-member methods are not independent of bind/evaluate: " + ", ".join(rejected),
        )
    return True, (), "retained-member methods call the membership path and are not aliases of bind or evaluate"


def _host_wires_retained_member_ingress() -> bool:
    """True when the multistep host actually calls retained-member admission.

    The check follows same-module helpers reachable from
    ``run_nonproduction_multistep``. A constant, the legacy ``evaluate``
    path, and ``present_invocation`` do not count.
    """

    root = Stage12IntegrationHost.run_nonproduction_multistep
    if not inspect.isfunction(root):
        return False
    called = set(_called_attributes(root))
    seen = {id(root)}
    pending = list(_same_module_helpers(root))
    while pending:
        helper = pending.pop()
        if id(helper) in seen:
            continue
        seen.add(id(helper))
        called.update(_called_attributes(helper))
        pending.extend(_same_module_helpers(helper))
    if "evaluate" in called and "evaluate_retained_member" not in called:
        return False
    return "evaluate_retained_member" in called


def _class_function(cls: type, name: str) -> object | None:
    attribute = inspect.getattr_static(cls, name, _ABSENT)
    if attribute is _ABSENT:
        return None
    if isinstance(attribute, staticmethod | classmethod):
        attribute = attribute.__func__
    if not inspect.isfunction(attribute):
        return None
    return attribute


def _public_signature(function: object) -> tuple[tuple[str, inspect._ParameterKind], ...]:
    signature = inspect.signature(function)  # type: ignore[arg-type]
    return tuple(
        (name, parameter.kind)
        for name, parameter in signature.parameters.items()
        if name != "self"
    )


def _called_attributes(function: object) -> frozenset[str]:
    if not inspect.isfunction(function):
        return frozenset()
    found: set[str] = set()
    _collect_called_attributes(function.__code__, found)
    return frozenset(found)


def _called_global_names(code: CodeType) -> frozenset[str]:
    found: set[str] = set()
    _collect_called_globals(code, found)
    return frozenset(found)


def _collect_called_globals(code: CodeType, found: set[str]) -> None:
    pending: str | None = None
    for instruction in dis.get_instructions(code):
        opname = instruction.opname
        if opname == "LOAD_GLOBAL" and isinstance(instruction.argval, str):
            pending = instruction.argval
            continue
        if opname.startswith("CALL") and opname != "CALL_INTRINSIC_1":
            if pending is not None:
                found.add(pending)
            pending = None
            continue
        if opname in {"LOAD_METHOD", "LOAD_ATTR"} or opname.startswith("LOAD_ATTR"):
            pending = None
            continue
        if opname in {"PUSH_NULL", "KW_NAMES", "PRECALL", "RESUME", "NOP", "CACHE", "COPY"} or opname.startswith(
            "LOAD_"
        ):
            continue
        pending = None
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            _collect_called_globals(constant, found)


def _same_module_helpers(function: object) -> tuple[object, ...]:
    """Same-module callables this body invokes. One hop, not the import graph."""

    if not inspect.isfunction(function):
        return ()
    module = inspect.getmodule(function)
    if module is None:
        return ()
    helpers: list[object] = []
    seen = {id(function)}

    def add(target: object) -> None:
        if isinstance(target, staticmethod | classmethod):
            target = target.__func__
        if not inspect.isfunction(target):
            return
        if getattr(target, "__module__", None) != function.__module__:
            return
        if id(target) in seen:
            return
        seen.add(id(target))
        helpers.append(target)

    for name in _called_global_names(function.__code__):
        add(getattr(module, name, None))
    qualname = getattr(function, "__qualname__", "")
    owner_name = qualname.split(".", 1)[0] if "." in qualname else ""
    owner = getattr(module, owner_name, None) if owner_name else None
    if inspect.isclass(owner):
        for name in _called_attributes(function):
            add(inspect.getattr_static(owner, name, None))
    return tuple(helpers)


def _collect_called_attributes(code: CodeType, found: set[str]) -> None:
    pending: str | None = None
    for instruction in dis.get_instructions(code):
        opname = instruction.opname
        if opname in {"LOAD_METHOD", "LOAD_ATTR"} or opname.startswith("LOAD_ATTR"):
            if isinstance(instruction.argval, str):
                pending = instruction.argval
            continue
        if opname.startswith("CALL") and opname != "CALL_INTRINSIC_1":
            if pending is not None:
                found.add(pending)
            pending = None
            continue
        if opname in {"PUSH_NULL", "KW_NAMES", "PRECALL", "RESUME", "NOP", "CACHE", "COPY"} or opname.startswith(
            "LOAD_"
        ):
            continue
        pending = None
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            _collect_called_attributes(constant, found)


__all__ = [
    "EXTENSION_POINTS",
    "STAGE12_TWO_STEP_PREFLIGHT_SCHEMA_VERSION",
    "TwoStepCheck",
    "TwoStepCheckStatus",
    "TwoStepIndependentRequirements",
    "TwoStepPreflightAssessment",
    "assess_two_step_preflight",
    "requirements_for_two_live_ops_steps",
    "retained_member_callable_is_independent",
]
