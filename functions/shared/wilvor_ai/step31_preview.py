"""Developer-preview adapter for the Step 31 population reader.

The local developer preview calls this after Master authorization and a
resolved state. An unsupported or rejected plan is returned without a
read. Authorized plans stay production-denied; the bindings built here
are local-dev-preview descriptions, not production grants.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.live_ops_public_contracts import (
    LIVE_OPS_MAX_MODEL_TURNS,
    LIVE_OPS_MAX_TOOL_CALLS,
)
from wilvor_ai.local_dev_copilot import named_aircraft_ids
from wilvor_ai.local_dev_operator_reads import (
    OPERATOR_AUTHENTICATED_DEV,
    build_operator_tables,
)
from wilvor_ai.master_contracts import MasterPurpose, MasterSpecialist
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_routing import (
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    route_kind_for,
)
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    describe_consumed_attempt_read_binding,
)
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.sprint4_master_planning import (
    Sprint4MasterPlanningResult,
    Sprint4PlanningStatus,
)
from wilvor_ai.step31_budget import STEP31_OPERATION_LIMIT, Step31OperationBudget
from wilvor_ai.step31_population import Step31PopulationResult
from wilvor_ai.step31_population_read import Step31ReadBindings, read_region_population


PREVIEW_POLICY_REVISION = "local-dev-preview"
_LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
_ROUTE_KINDS = frozenset({"LIVE_OPS_DISCOVERY", "LIVE_OPS_ANSWER"})
_BUILD = object()
_STAGES = (
    ("hazard_page", "search_current_hazards", "hazards", ReadOperation.QUERY),
    ("hazard_parent", "get_hazard_operational_context", "hazards", ReadOperation.GET_ITEM),
    ("coordinates", "search_current_hazards", "hazard_coordinates", ReadOperation.QUERY),
    ("encounters", "search_current_encounters", "encounters", ReadOperation.QUERY),
    ("aircraft", "get_aircraft_operational_context", "aircraft", ReadOperation.GET_ITEM),
)


@dataclass(frozen=True)
class Step31PreviewOutcome:
    """Closed preview of one population attempt. Production flags stay denied."""

    refusal: str | None
    population: Step31PopulationResult | None
    operation_budget: Step31OperationBudget | None
    step31_journal: tuple[dict[str, object], ...]
    operator_journal: tuple[dict[str, object], ...]
    claims_admitted: bool = False
    source_authenticity: str = "NOT_ESTABLISHED"
    production_authority: str = "DENIED"
    evidence_provenance: str = OPERATOR_AUTHENTICATED_DEV
    developer_preview: bool = True
    production_grant: bool = False
    specialist_tool_calls: int = 0
    specialist_tool_ceiling: int = LIVE_OPS_MAX_TOOL_CALLS
    model_turn_ceiling: int = LIVE_OPS_MAX_MODEL_TURNS
    step31_operation_limit: int = STEP31_OPERATION_LIMIT

    def __post_init__(self) -> None:
        if self.claims_admitted is not False:
            raise ContractValidationError("claims_admitted")
        if self.source_authenticity != "NOT_ESTABLISHED":
            raise ContractValidationError("source_authenticity_not_established")
        if self.production_authority != "DENIED":
            raise ContractValidationError("execution_authority_not_granted")
        if self.production_grant is not False:
            raise ContractValidationError("consumed_attempt_is_not_a_production_grant")
        if self.developer_preview is not True:
            raise ContractValidationError("developer_preview_required")
        if self.evidence_provenance != OPERATOR_AUTHENTICATED_DEV:
            raise ContractValidationError("operator_dev_provenance_required")
        if self.specialist_tool_calls != 0:
            raise ContractValidationError("population_preview_uses_no_specialist_tool_call")
        if self.specialist_tool_ceiling != LIVE_OPS_MAX_TOOL_CALLS:
            raise ContractValidationError("specialist_tool_ceiling_changed")
        if self.model_turn_ceiling != LIVE_OPS_MAX_MODEL_TURNS:
            raise ContractValidationError("model_turn_ceiling_changed")
        if self.step31_operation_limit != STEP31_OPERATION_LIMIT:
            raise ContractValidationError("step31_operation_limit_changed")
        if PRODUCTION_LIVE_OPS_AWS_READ_ENABLED is not False or LIVE_AWS_OPERATION_PERMITTED is not False:
            raise ContractValidationError("production_live_ops_aws_read_not_enabled")


def build_developer_preview_bindings(
    planning: Sprint4MasterPlanningResult,
    *,
    planning_session_id: str,
) -> Step31ReadBindings:
    """One descriptive binding per Step 31 read, tied to this planning result."""

    purpose = _authorized_purpose(planning)
    if purpose is None:
        raise ContractValidationError("population_plan_not_authorized")
    accepted = planning.context.application_request_time_utc
    deadline = _one_hour_later(accepted)
    request_id = planning.context.master_request_id
    correlation_id = planning.context.correlation_id
    built = {}
    for name, tool_name, resource, operation in _STAGES:
        built[name] = describe_consumed_attempt_read_binding(
            owner_id=f"localdev-{name}",
            attempt_token=f"attempt-{name}",
            fence_epoch=1,
            grant_nonce=f"grant-{name}",
            idempotency_key=f"idem-{name}",
            payload_fingerprint=f"finger-{name}",
            ledger_state=LEDGER_EXECUTION_STATE_STARTED,
            grant_consumption_lifecycle=GRANT_CONSUMPTION_LIFECYCLE,
            master_request_id=request_id,
            planning_session_id=planning_session_id,
            step_id=f"step-{name}",
            invocation_id=f"inv-{name}",
            specialist=MasterSpecialist.LIVE_OPS,
            purpose=purpose,
            capability=_LIVE,
            principal_ref="principal-localdev",
            policy_revision=PREVIEW_POLICY_REVISION,
            tool_name=tool_name,
            resource_id=resource,
            operation=operation,
            region_scope=("DEV",),
            accepted_at_utc=accepted,
            deadline_utc=deadline,
            correlation_id=correlation_id,
        )
    return Step31ReadBindings(**built)


def run_step31_developer_preview(
    planning: Sprint4MasterPlanningResult | None,
    tables: Mapping[str, object] | None,
    *,
    now_epoch: int,
    evaluation_time_utc: str,
    planning_session_id: str,
    planning_error: str | None = None,
    credential_error: str | None = None,
    bindings: object = _BUILD,
    model_hazard_ids: tuple[str, ...] = (),
    model_aircraft_ids: tuple[str, ...] = (),
    budget: Step31OperationBudget | None = None,
    page_limit: int = 25,
) -> Step31PreviewOutcome:
    """Run the population reader only for an authorized Live Ops plan."""

    refusal = _planning_refusal(planning, planning_error)
    if refusal is not None:
        return _closed(refusal)
    if credential_error is not None or tables is None:
        return _closed("CREDENTIALS_UNAVAILABLE")
    assert planning is not None
    if bindings is None:
        return _closed("BINDING_MISSING")
    if bindings is _BUILD:
        bindings = build_developer_preview_bindings(
            planning,
            planning_session_id=planning_session_id,
        )
    if not isinstance(bindings, Step31ReadBindings) or not _bindings_match(bindings, planning, planning_session_id):
        return _closed("BINDING_MISMATCH")
    try:
        wrapped, operator_journal = build_operator_tables(tables)
    except Exception:
        return _closed("CREDENTIALS_UNAVAILABLE")
    step31_journal: list[dict[str, object]] = []
    ledger = budget if budget is not None else Step31OperationBudget()
    population = read_region_population(
        planning.context.canonical_user_text,
        wrapped,
        evaluation_time_utc=evaluation_time_utc,
        now_epoch=now_epoch,
        bindings=bindings,
        page_limit=page_limit,
        budget=ledger,
        model_region_hint=_model_region_hint(planning),
        model_hazard_ids=model_hazard_ids,
        model_aircraft_ids=model_aircraft_ids,
        journal=step31_journal,
    )
    return _closed(
        None,
        population=population,
        budget=ledger,
        step31_journal=tuple(step31_journal),
        operator_journal=tuple(operator_journal),
    )


def _planning_refusal(
    planning: Sprint4MasterPlanningResult | None,
    planning_error: str | None,
) -> str | None:
    if planning_error == "capability_not_proposed":
        return "CAPABILITY_NOT_DECLARED"
    if planning_error is not None:
        return "PLANNER_REJECTED"
    if not isinstance(planning, Sprint4MasterPlanningResult):
        return "PLANNER_REJECTED"
    if planning.status in {
        Sprint4PlanningStatus.UNSUPPORTED,
        Sprint4PlanningStatus.PLANNER_UNSUPPORTED,
    }:
        return "UNSUPPORTED"
    if planning.status is not Sprint4PlanningStatus.AUTHORIZED_PLAN:
        return "PLANNER_REJECTED"
    if planning.execution_authority is not MasterRouteExecutionAuthority.DENIED:
        return "PLANNER_REJECTED"
    decision = planning.decision
    proposal = planning.proposal
    if (
        decision is None
        or proposal is None
        or decision.outcome is not MasterRouteOutcome.AUTHORIZED_PLAN
        or decision.plan is None
        or len(decision.plan.steps) != 1
    ):
        return "PLANNER_REJECTED"
    step = decision.plan.steps[0]
    proposed = {item.capability for item in proposal.capabilities}
    if _LIVE not in proposed or step.capability is not _LIVE:
        return "CAPABILITY_NOT_DECLARED"
    if step.capability not in proposed:
        return "CAPABILITY_NOT_DECLARED"
    kind = route_kind_for(step.invocation.specialist, step.invocation.purpose, step.capability)
    if kind not in _ROUTE_KINDS:
        return "PLANNER_REJECTED"
    if named_aircraft_ids(planning.context.canonical_user_text):
        return "SCOPE_NOT_POPULATION"
    return None


def _authorized_purpose(planning: Sprint4MasterPlanningResult) -> MasterPurpose | None:
    if _planning_refusal(planning, None) is not None or planning.decision is None or planning.decision.plan is None:
        return None
    purpose = planning.decision.plan.steps[0].invocation.purpose
    if purpose not in {MasterPurpose.DISCOVERY, MasterPurpose.ANSWER}:
        return None
    return purpose


def _bindings_match(
    bindings: Step31ReadBindings,
    planning: Sprint4MasterPlanningResult,
    planning_session_id: str,
) -> bool:
    purpose = _authorized_purpose(planning)
    if purpose is None:
        return False
    request_id = planning.context.master_request_id
    correlation_id = planning.context.correlation_id
    for name, tool_name, resource, operation in _STAGES:
        binding = getattr(bindings, name)
        if binding.tool_name != tool_name or binding.resource_id != resource or binding.operation is not operation:
            return False
        if binding.specialist is not MasterSpecialist.LIVE_OPS or binding.capability is not _LIVE:
            return False
        if binding.purpose is not purpose:
            return False
        if binding.policy_revision != PREVIEW_POLICY_REVISION or binding.region_scope != ("DEV",):
            return False
        if binding.production_grant is not False or binding.grant_nonce_is_production_grant is not False:
            return False
        if binding.master_request_id != request_id or binding.correlation_id != correlation_id:
            return False
        if binding.planning_session_id != planning_session_id:
            return False
    return True


def _model_region_hint(planning: Sprint4MasterPlanningResult) -> str | None:
    if planning.decision is None or planning.decision.plan is None:
        return None
    return planning.decision.plan.steps[0].region_text


def _one_hour_later(accepted: str) -> str:
    moment = datetime.strptime(accepted, "%Y-%m-%dT%H:%M:%SZ")
    return (moment + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _closed(
    refusal: str | None,
    *,
    population: Step31PopulationResult | None = None,
    budget: Step31OperationBudget | None = None,
    step31_journal: tuple[dict[str, object], ...] = (),
    operator_journal: tuple[dict[str, object], ...] = (),
) -> Step31PreviewOutcome:
    return Step31PreviewOutcome(
        refusal=refusal,
        population=population,
        operation_budget=budget,
        step31_journal=step31_journal,
        operator_journal=operator_journal,
    )
