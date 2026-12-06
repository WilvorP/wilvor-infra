"""Offline planner checks for the Kansas multi-aircraft question.

These tests do not call Anthropic or AWS. They inject the route proposal
the host expands, and they keep a missing capability rejected.
"""

from __future__ import annotations

import json

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsUnsupportedReason,
)
from wilvor_ai.local_dev_copilot import run_local_dev_copilot
from wilvor_ai.local_dev_operator_reads import build_operator_tables
from wilvor_ai.master_routing import (
    MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
    MasterRouteExecutionAuthority,
    MasterRouteGate,
    route_kind_for,
)
from wilvor_ai.model_contracts import MODEL_DECISION_SCHEMA_VERSION, ProposedToolCall
from wilvor_ai.providers.anthropic_messages import DEFAULT_MODEL_ID, AnthropicMessagesModelProvider
from wilvor_ai.providers.master_instructions import (
    MASTER_PLANNING_INSTRUCTION_REF,
    resolve_master_instruction,
)
from wilvor_ai.specialist_contracts import UnsupportedReason
from wilvor_ai.sprint4_master_planning import Sprint4PlanningStatus
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED
from wilvor_ai.sprint5_master_planning import expand_model_route_proposal
from wilvor_operational.regions import resolve_region


NOW = 1_700_000_100
KANSAS = (
    "Which aircraft have recorded encounter candidates associated with the "
    "currently active SIGMETs in the Kansas region? Show the aircraft, "
    "related hazard records, encounter evidence, and any unevaluated "
    "relationships."
)
NAMED = (
    "Investigate the weather hazards associated with aircraft AE145B. "
    "Identify its encounter candidates, retrieve the related hazard details, "
    "including hazard type, severity, validity period, and source version, "
    "and explain which relationships are verified and which remain unevaluated."
)
FLEET = "List every aircraft currently operating and every hazard associated with them."
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
SUMMARIZE = AgentCapability.SUMMARIZE_OPERATIONAL_STATE


class _ModelText:
    def __init__(self, body: dict[str, object]) -> None:
        self.body = body

    def messages_create(self, **_kwargs):
        return {
            "type": "message",
            "role": "assistant",
            "model": DEFAULT_MODEL_ID,
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": json.dumps(self.body)}],
        }


class _Specialist:
    def __init__(self, decisions) -> None:
        self.decisions = list(decisions)

    def complete(self, _turn):
        return self.decisions.pop(0)


class _CountingTable:
    def __init__(self) -> None:
        self.operations: list[str] = []

    def get_item(self, **_kwargs):
        self.operations.append("GetItem")
        return {}

    def query(self, **_kwargs):
        self.operations.append("Query")
        return {"Items": []}

    def scan(self, **_kwargs):
        self.operations.append("Scan")
        raise AssertionError("scan")


def _payload(user_text: str) -> dict[str, object]:
    return {
        "schemaVersion": "wilvor.ai.copilot.session_query.v1",
        "liveOpsSchemaVersion": "wilvor.ai.live_ops_public.v1",
        "masterRequestId": "mreq-kansas0001",
        "planningSessionId": "plan-kansas0001",
        "conversationId": "conv-kansas0001",
        "correlationId": "corr-kansas0001",
        "applicationRequestTimeUtc": "2026-11-07T21:00:00Z",
        "userText": user_text,
        "priorTurns": [],
    }


def _capability(name: str) -> dict[str, str]:
    return {"capability": name, "requirement": "REQUIRED"}


def _live_step(route_kind: str, *, region: str | None = None) -> dict[str, object]:
    step: dict[str, object] = {
        "step_id": "live-1",
        "route_kind": route_kind,
        "requirement": "REQUIRED",
        "temporal_intent": "CURRENT",
    }
    if region is not None:
        step["hints"] = {"region_text": region}
    return step


def _proposal(route_kind: str, capabilities: list[dict[str, str]], *, region: str | None = None) -> dict[str, object]:
    return {
        "schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
        "capabilities": capabilities,
        "steps": [_live_step(route_kind, region=region)],
    }


def _terminal():
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.UNSUPPORTED,
        unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
    )


def _run(user_text: str, body: dict[str, object], specialist=None, tables=None):
    opened = {"count": 0}

    def open_tables():
        opened["count"] += 1
        if tables is None:
            raise AssertionError("aws")
        bundle, journal = build_operator_tables(tables)
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    result = run_local_dev_copilot(
        _payload(user_text),
        planner=AnthropicMessagesModelProvider(client=_ModelText(body)),
        specialist_provider=specialist if specialist is not None else _Specialist([_terminal()]),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    return result, opened


def test_instruction_requires_live_ops_capability_without_inserting_it():
    text = resolve_master_instruction(MASTER_PLANNING_INSTRUCTION_REF)
    assert "LIVE_OPS_DISCOVERY and LIVE_OPS_ANSWER both decode to" in text
    assert "RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT" in text
    assert "The host does not insert a capability the proposal omitted." in text
    assert "Return UNSUPPORTED rather than a Live Ops route for those." in text
    assert "does not mean aircraft are inside" in text
    assert "Do not emit specialist, purpose, or capability on a step" in text
    assert "Omit needs_persisted_evidence" in text
    assert SPRINT5_AI_QUERY_ROUTE_ENABLED is False


def test_kansas_request_rejects_live_ops_without_the_decoded_capability():
    body = _proposal(
        "LIVE_OPS_DISCOVERY",
        [_capability(SUMMARIZE.value)],
        region="Kansas",
    )
    expanded = expand_model_route_proposal(body)
    assert expanded["steps"][0]["capability"] == LIVE.value
    assert expanded["steps"][0]["specialist"] == "LIVE_OPS"
    assert expanded["steps"][0]["purpose"] == "DISCOVERY"
    assert [item["capability"] for item in expanded["capabilities"]] == [SUMMARIZE.value]

    result, opened = _run(KANSAS, body)
    preview = result["developerPreview"]
    assert opened["count"] == 0
    assert preview["routeStatus"] == "PLANNER_REJECTED"
    assert preview["modelErrors"] == ["capability_not_proposed"]
    assert preview["specialists"] == []
    assert preview["routeKinds"] == []
    assert preview["awsOperations"] == []
    assert preview["toolResults"] == []
    assert result["evidence"] == []
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
    assert result["productionAiActive"] is False
    assert result["verifiedZeroMinted"] is False


def test_valid_live_ops_discovery_declares_retrieval_and_does_not_execute():
    body = _proposal("LIVE_OPS_DISCOVERY", [_capability(LIVE.value)], region="Kansas")
    tables = {name: _CountingTable() for name in (
        "aircraft",
        "projections",
        "projection_points",
        "hazards",
        "hazard_coordinates",
        "encounters",
        "risks",
        "airports",
        "metar",
        "taf",
        "taf_periods",
        "airport_assessments",
        "recommendations",
        "alerts",
    )}
    result, opened = _run(KANSAS, body, specialist=_Specialist([_terminal()]), tables=tables)
    preview = result["developerPreview"]
    assert opened["count"] == 1
    assert preview["routeStatus"] == Sprint4PlanningStatus.AUTHORIZED_PLAN.value
    assert preview["routeKinds"] == ["LIVE_OPS_DISCOVERY"]
    assert preview["specialists"] == ["LIVE_OPS"]
    assert preview["toolResults"] == []
    assert result["evidence"] == []
    assert result["regionPopulation"]["presentation"] == "REGION_POPULATION"
    assert result["regionPopulation"]["observedEmptyHazardPage"] is True
    assert result["regionPopulation"]["verifiedZeroMinted"] is False
    assert tables["hazards"].operations == ["Query"]
    assert tables["encounters"].operations == []
    assert tables["aircraft"].operations == []
    assert "not a finding that the state has no SIGMETs" in preview["answer"]
    assert result["claimsAdmitted"] is False
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"


def test_valid_discovery_plan_keeps_region_untrusted_and_execution_denied():
    from wilvor_ai.master_routing import MasterPlanningContext
    from wilvor_ai.sprint4_master_planning import plan_master_request

    context = MasterPlanningContext(
        master_request_id="mreq-kansas0001",
        correlation_id="corr-kansas0001",
        application_request_time_utc="2026-11-07T21:00:00Z",
        canonical_user_text=KANSAS,
    )

    class _Propose:
        def propose(self, _context):
            return _proposal("LIVE_OPS_DISCOVERY", [_capability(LIVE.value)], region="Kansas")

    planned = plan_master_request(context, _Propose())
    assert planned.status is Sprint4PlanningStatus.AUTHORIZED_PLAN
    assert planned.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert planned.proposal is not None
    assert tuple(item.capability for item in planned.proposal.capabilities) == (LIVE,)
    step = planned.decision.plan.steps[0]
    assert step.capability is LIVE
    assert step.ready_to_execute is False
    assert MasterRouteGate.REGION_VALIDATION_PENDING in step.gates
    assert step.region_text == "Kansas"
    assert step.hint_trust.value == "UNTRUSTED"
    assert step.needs_persisted_evidence is False
    assert route_kind_for(step.invocation.specialist, step.invocation.purpose, step.capability) == (
        "LIVE_OPS_DISCOVERY"
    )


def test_undeclared_live_ops_capability_stays_rejected():
    body = _proposal("LIVE_OPS_ANSWER", [_capability(AgentCapability.EXPLAIN_EXISTING_RISK.value)])
    expanded = expand_model_route_proposal(body)
    assert expanded["steps"][0]["capability"] == LIVE.value
    assert LIVE.value not in [item["capability"] for item in expanded["capabilities"]]
    result, opened = _run(
        "What is the current operational status of aircraft AE145B?",
        body,
    )
    preview = result["developerPreview"]
    assert opened["count"] == 0
    assert preview["routeStatus"] == "PLANNER_REJECTED"
    assert preview["modelErrors"] == ["capability_not_proposed"]
    assert preview["awsOperations"] == []
    assert result["evidence"] == []


def test_unsupported_fleet_request_does_not_open_a_read():
    body = {
        "schema_version": MODEL_DECISION_SCHEMA_VERSION,
        "kind": "UNSUPPORTED",
        "unsupported_reason": UnsupportedReason.OUT_OF_CATALOG.value,
    }
    result, opened = _run(FLEET, body)
    preview = result["developerPreview"]
    assert opened["count"] == 0
    assert preview["routeStatus"] == "PLANNER_UNSUPPORTED"
    assert preview["specialists"] == []
    assert preview["awsOperations"] == []
    assert result["evidence"] == []
    assert result["verifiedZeroMinted"] is False


def test_named_aircraft_hazard_question_still_routes_to_live_ops_answer():
    body = _proposal("LIVE_OPS_ANSWER", [_capability(LIVE.value)])
    tables = {name: _CountingTable() for name in (
        "aircraft",
        "projections",
        "projection_points",
        "hazards",
        "hazard_coordinates",
        "encounters",
        "risks",
        "airports",
        "metar",
        "taf",
        "taf_periods",
        "airport_assessments",
        "recommendations",
        "alerts",
    )}
    result, opened = _run(NAMED, body, specialist=_Specialist([_terminal()]), tables=tables)
    preview = result["developerPreview"]
    assert opened["count"] == 1
    assert preview["routeStatus"] == "AUTHORIZED_PLAN"
    assert preview["routeKinds"] == ["LIVE_OPS_ANSWER"]
    assert "LIVE_OPS_DISCOVERY" not in preview["routeKinds"]
    assert preview["awsOperations"] == [] or all(
        item["operation"] in {"GetItem", "Query"} for item in preview["awsOperations"]
    )
    assert all(item["operation"] != "Scan" for item in preview["awsOperations"])
    assert all("Scan" not in table.operations for table in tables.values())
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"


def test_model_hazard_selector_does_not_query_encounters_for_kansas():
    body = _proposal("LIVE_OPS_DISCOVERY", [_capability(LIVE.value)], region="Kansas")
    tables = {name: _CountingTable() for name in (
        "aircraft",
        "projections",
        "projection_points",
        "hazards",
        "hazard_coordinates",
        "encounters",
        "risks",
        "airports",
        "metar",
        "taf",
        "taf_periods",
        "airport_assessments",
        "recommendations",
        "alerts",
    )}
    specialist = _Specialist(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="search_current_encounters",
                        arguments={"hazard_ids": ["sigmet-kansas-1"]},
                    ),
                ),
            ),
            _terminal(),
        ]
    )
    result, _opened = _run(KANSAS, body, specialist=specialist, tables=tables)
    preview = result["developerPreview"]
    assert preview["routeStatus"] == "AUTHORIZED_PLAN"
    assert preview["toolResults"] == []
    assert "model_selector_rejected" not in preview["toolErrors"]
    assert result["evidence"] == []
    assert tables["hazards"].operations == ["Query"]
    assert tables["encounters"].operations == []
    assert "sigmet-kansas-1" not in preview["answer"]
    assert result["verifiedZeroMinted"] is False


def test_kansas_label_resolves_as_state_geometry_not_aircraft_location():
    kansas = resolve_region("Kansas")
    assert kansas.resolved is True
    assert kansas.region is not None
    assert kansas.region.code == "KS"
    assert kansas.region.spatial_supported is True
    assert resolve_region("Kansas region").resolved is False
    assert resolve_region("KS").region.code == "KS"


def test_host_still_raises_when_the_decoded_capability_is_absent():
    from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
    from wilvor_ai.master_routing import (
        MasterPlanningContext,
        MasterProposedCapability,
        MasterProposedStep,
        MasterRouteProposal,
        MasterRouteTemporalIntent,
        authorize_route,
    )

    context = MasterPlanningContext(
        master_request_id="mreq-kansas0001",
        correlation_id="corr-kansas0001",
        application_request_time_utc="2026-11-07T21:00:00Z",
        canonical_user_text=KANSAS,
    )
    proposal = MasterRouteProposal(
        user_text=KANSAS,
        capabilities=(MasterProposedCapability(SUMMARIZE, MasterRequirement.REQUIRED),),
        steps=(
            MasterProposedStep(
                step_id="live-1",
                specialist=MasterSpecialist.LIVE_OPS,
                purpose=MasterPurpose.DISCOVERY,
                requirement=MasterRequirement.REQUIRED,
                capability=LIVE,
                temporal_intent=MasterRouteTemporalIntent.CURRENT,
            ),
        ),
    )
    with pytest.raises(ContractValidationError, match="capability_not_proposed"):
        authorize_route(proposal, context)
    assert tuple(item.capability for item in proposal.capabilities) == (SUMMARIZE,)
