"""Offline Step 31.4 adapter. The local preview calls it only after authorization."""

from __future__ import annotations

import json
from pathlib import Path

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.live_ops_public_contracts import LIVE_OPS_MAX_MODEL_TURNS, LIVE_OPS_MAX_TOOL_CALLS
from wilvor_ai.local_dev_copilot import run_local_dev_copilot
from wilvor_ai.local_dev_operator_reads import LOCAL_DEV_TABLE_NAMES, build_operator_tables
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_routing import MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION, MasterPlanningContext
from wilvor_ai.model_contracts import MODEL_DECISION_SCHEMA_VERSION
from wilvor_ai.providers.master_instructions import resolve_master_instruction, MASTER_PLANNING_INSTRUCTION_REF
from wilvor_ai.specialist_contracts import UnsupportedReason
from wilvor_ai.sprint3c_scoped_read import describe_consumed_attempt_read_binding
from wilvor_ai.sprint4_master_planning import Sprint4PlanningStatus, plan_master_request
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED
from wilvor_ai.step31_budget import STEP31_OPERATION_LIMIT, Step31Operation, Step31OperationBudget
from wilvor_ai.step31_population import AircraftHazardIntersection, AircraftLocationStatus, AircraftRetrievalState, CoordinateCoverage
from wilvor_ai.step31_population_read import Step31ReadBindings
from wilvor_ai.step31_preview import (
    PREVIEW_POLICY_REVISION,
    build_developer_preview_bindings,
    run_step31_developer_preview,
)
from wilvor_ai.step31_region_selection import RegionSelectionState
from wilvor_operational.geometry import SpatialStatus

from tests.fixtures.step31_population_fixtures import EVALUATED_AT


NOW = 1_700_000_100
SESSION = "plan-kansas0001"
KANSAS = (
    "Which aircraft have recorded encounter candidates associated with the "
    "currently active SIGMETs in the Kansas region?"
)
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
INSIDE = ((-98.2, 38.2), (-98.0, 38.2), (-98.0, 38.4), (-98.2, 38.4))
REPO = Path(__file__).resolve().parents[2]


class _Table:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.gets: dict[tuple, object] = {}
        self.queries: list[dict] = []

    def get_item(self, **kwargs: object) -> dict:
        self.calls.append(dict(kwargs))
        item = self.gets.get(tuple(sorted(kwargs["Key"].items())))
        if item is None:
            return {}
        if item == "RAISE":
            raise RuntimeError("read failed")
        return {"Item": item}

    def query(self, **kwargs: object) -> dict:
        self.calls.append(dict(kwargs))
        if "Limit" not in kwargs:
            raise AssertionError("unbounded query")
        if not self.queries:
            raise AssertionError("unexpected query")
        return self.queries.pop(0)

    def scan(self, **_kwargs: object) -> dict:
        raise AssertionError("scan")


class _Propose:
    def __init__(self, body: dict[str, object]) -> None:
        self.body = body

    def propose(self, _context: object) -> dict[str, object]:
        return self.body


def _context(user_text: str) -> MasterPlanningContext:
    return MasterPlanningContext(
        master_request_id="mreq-kansas0001",
        correlation_id="corr-kansas0001",
        application_request_time_utc="2026-11-07T21:00:00Z",
        canonical_user_text=user_text,
    )


def _proposal(route_kind: str, capabilities: list[str], *, region: str | None = "Missouri") -> dict[str, object]:
    step: dict[str, object] = {
        "step_id": "live-1",
        "route_kind": route_kind,
        "requirement": "REQUIRED",
        "temporal_intent": "CURRENT",
    }
    if region is not None:
        step["hints"] = {"region_text": region}
    return {
        "schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
        "capabilities": [{"capability": item, "requirement": "REQUIRED"} for item in capabilities],
        "steps": [step],
    }


def _tables() -> dict[str, _Table]:
    return {name: _Table() for name in LOCAL_DEV_TABLE_NAMES}


def _parent(hazard_id: str, version: str = "ver-parent") -> dict:
    return {
        "hazard_id": hazard_id,
        "source_version": version,
        "product_type": "SIGMET",
        "status": "ACTIVE",
        "materialization_status": "READY",
        "valid_to_epoch": NOW + 1000,
        "geometry_type": "POLYGON",
    }


def _page(hazard_id: str, version: str = "ver-parent") -> dict:
    return {**_parent(hazard_id, version), "product_type": "SIGMET"}


def _ring(hazard_id: str, version: str = "ver-parent") -> list[dict]:
    return [
        {
            "hazard_version_key": f"{hazard_id}#{version}",
            "hazard_id": hazard_id,
            "source_version": version,
            "geometry_type": "POLYGON",
            "polygon_index": 0,
            "ring_index": 0,
            "sequence_number": index,
            "longitude": longitude,
            "latitude": latitude,
        }
        for index, (longitude, latitude) in enumerate(INSIDE)
    ]


def _load_chain(tables: dict[str, _Table], *, hazards: tuple[str, ...] = ("sigmet-a",), aircraft: tuple[str, ...] = ("adab81",)) -> None:
    tables["hazards"].queries.append(
        {"Items": [_page(item) for item in hazards], "LastEvaluatedKey": None}
    )
    for hazard_id in hazards:
        tables["hazards"].gets[(("hazard_id", hazard_id),)] = _parent(hazard_id)
        tables["hazard_coordinates"].queries.append(
            {"Items": _ring(hazard_id), "LastEvaluatedKey": None}
        )
        tables["encounters"].queries.append(
            {
                "Items": [
                    {
                        "encounter_id": f"enc-{hazard_id}",
                        "hazard_id": hazard_id,
                        "aircraft_id": aircraft[0],
                        "hazard_source_version": "ver-parent",
                        "encounter_state": "DETECTED",
                        "exact_intersection_confirmed": True,
                    }
                ],
                "LastEvaluatedKey": None,
            }
        )
    for aircraft_id in aircraft:
        tables["aircraft"].gets[(("aircraft_id", aircraft_id),)] = {
            "aircraft_id": aircraft_id,
            "callsign": "N980DT" if aircraft_id == "adab81" else "UAL9",
        }


def _preview(user_text: str, body: dict[str, object], tables: dict[str, _Table] | None = None, **overrides: object):
    handles = _tables() if tables is None else tables
    context = _context(user_text)
    planning = None
    error = None
    try:
        planning = plan_master_request(context, _Propose(body))
    except ContractValidationError as exc:
        error = exc.errors[0]
    payload = {
        "now_epoch": NOW,
        "evaluation_time_utc": EVALUATED_AT,
        "planning_session_id": SESSION,
        "planning_error": error,
    }
    payload.update(overrides)
    return run_step31_developer_preview(planning, handles, **payload), handles


def _dispatched(journal: tuple[dict[str, object], ...]) -> list[dict[str, object]]:
    return [item for item in journal if item["dispatched"] is True]


def test_authorized_plan_reaches_the_reader_and_records_five_operations():
    tables = _tables()
    _load_chain(tables)
    outcome, _handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), tables)
    assert outcome.refusal is None
    assert outcome.population is not None
    assert outcome.population.region_code == "KS"
    assert outcome.population.model_selectors_ignored is True
    assert outcome.population.operations_attempted == 5
    assert outcome.population.operations_remaining == 1
    assert outcome.population.budget_exhausted is False
    assert outcome.operation_budget is not None
    assert outcome.operation_budget.budget_refusals == 0
    assert [item["stage"] for item in outcome.step31_journal] == [
        "hazard_page",
        "hazard_parent",
        "coordinates",
        "encounters",
        "aircraft",
    ]
    assert [item["operation"] for item in outcome.operator_journal] == [
        "Query",
        "GetItem",
        "Query",
        "Query",
        "GetItem",
    ]
    assert [item["limit"] for item in outcome.operator_journal if item["operation"] == "Query"] == [25, 25, 25]
    assert outcome.population.aircraft[0].callsign == "N980DT"
    assert outcome.population.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED
    assert outcome.population.aircraft_hazard_intersection is AircraftHazardIntersection.NOT_EVALUATED
    assert outcome.population.encounters[0].operational_evaluation is AircraftHazardIntersection.NOT_EVALUATED
    assert outcome.population.unknown_population is True
    assert outcome.population.verified_zero_minted is False
    assert outcome.claims_admitted is False
    assert outcome.production_authority == "DENIED"
    assert outcome.source_authenticity == "NOT_ESTABLISHED"
    assert outcome.production_grant is False
    assert outcome.specialist_tool_calls == 0
    assert outcome.specialist_tool_ceiling == LIVE_OPS_MAX_TOOL_CALLS == 6
    assert outcome.model_turn_ceiling == LIVE_OPS_MAX_MODEL_TURNS == 4
    assert outcome.step31_operation_limit == STEP31_OPERATION_LIMIT == 6
    assert SPRINT5_AI_QUERY_ROUTE_ENABLED is False


def test_bindings_match_each_operation_and_stay_developer_preview():
    planning = plan_master_request(
        _context(KANSAS),
        _Propose(_proposal("LIVE_OPS_DISCOVERY", [LIVE.value])),
    )
    bindings = build_developer_preview_bindings(planning, planning_session_id=SESSION)
    expected = (
        ("hazard_page", "search_current_hazards", "hazards", ReadOperation.QUERY),
        ("hazard_parent", "get_hazard_operational_context", "hazards", ReadOperation.GET_ITEM),
        ("coordinates", "search_current_hazards", "hazard_coordinates", ReadOperation.QUERY),
        ("encounters", "search_current_encounters", "encounters", ReadOperation.QUERY),
        ("aircraft", "get_aircraft_operational_context", "aircraft", ReadOperation.GET_ITEM),
    )
    for name, tool_name, resource, operation in expected:
        binding = getattr(bindings, name)
        assert binding.tool_name == tool_name
        assert binding.resource_id == resource
        assert binding.operation is operation
        assert binding.policy_revision == PREVIEW_POLICY_REVISION
        assert binding.region_scope == ("DEV",)
        assert binding.production_grant is False
        assert binding.master_request_id == "mreq-kansas0001"
        assert binding.capability is LIVE


def test_sixth_use_is_not_a_refused_seventh():
    tables = _tables()
    tables["hazards"].queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    tables["hazards"].gets[(("hazard_id", "sigmet-a"),)] = _parent("sigmet-a")
    tables["hazard_coordinates"].queries.append({"Items": _ring("sigmet-a"), "LastEvaluatedKey": None})
    tables["encounters"].queries.append(
        {
            "Items": [
                {
                    "encounter_id": "enc-2",
                    "hazard_id": "sigmet-a",
                    "aircraft_id": "adab81",
                    "hazard_source_version": "ver-parent",
                    "encounter_state": "DETECTED",
                },
                {
                    "encounter_id": "enc-1",
                    "hazard_id": "sigmet-a",
                    "aircraft_id": "aa0001",
                    "hazard_source_version": "ver-parent",
                    "encounter_state": "MONITORING",
                },
            ],
            "LastEvaluatedKey": None,
        }
    )
    tables["aircraft"].gets[(("aircraft_id", "adab81"),)] = {"aircraft_id": "adab81", "callsign": "N980DT"}
    tables["aircraft"].gets[(("aircraft_id", "aa0001"),)] = {"aircraft_id": "aa0001", "callsign": "UAL9"}
    outcome, _handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), tables)
    assert outcome.population is not None
    assert outcome.population.operations_attempted == 6
    assert outcome.population.operations_remaining == 0
    assert outcome.population.budget_exhausted is False
    assert outcome.operation_budget is not None
    assert outcome.operation_budget.budget_refusals == 0
    assert [item.aircraft_id for item in outcome.population.aircraft] == ["aa0001", "adab81"]
    assert len(outcome.operator_journal) == 6


def test_seventh_operation_is_refused_after_the_first_chain():
    tables = _tables()
    _load_chain(tables, hazards=("sigmet-a", "sigmet-b"))
    budget = Step31OperationBudget()
    outcome, handles = _preview(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]),
        tables,
        budget=budget,
    )
    assert outcome.population is not None
    assert len(_dispatched(outcome.step31_journal)) == 6
    assert len(handles["hazard_coordinates"].calls) == 1
    assert outcome.population.budget_exhausted is True
    assert budget.budget_refusals == 1
    assert budget.authorize(Step31Operation.QUERY) is False
    assert budget.attempted == 6
    assert outcome.population.aircraft[0].aircraft_id == "adab81"
    assert outcome.population.omitted_hazard_ids == ("sigmet-b",)


def test_unsupported_rejected_and_undeclared_plans_do_not_read():
    unsupported, tables = _preview(
        KANSAS,
        {
            "schema_version": MODEL_DECISION_SCHEMA_VERSION,
            "kind": "UNSUPPORTED",
            "unsupported_reason": UnsupportedReason.OUT_OF_CATALOG.value,
        },
    )
    assert unsupported.refusal == "UNSUPPORTED"
    assert unsupported.population is None
    assert unsupported.step31_journal == ()
    assert tables["hazards"].calls == []

    rejected, tables = _preview(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [AgentCapability.SUMMARIZE_OPERATIONAL_STATE.value]),
    )
    assert rejected.refusal == "CAPABILITY_NOT_DECLARED"
    assert rejected.population is None
    assert tables["hazards"].calls == []

    planning_rejected, tables = _preview(
        KANSAS,
        {"schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION, "capabilities": [], "steps": []},
    )
    assert planning_rejected.refusal == "PLANNER_REJECTED"
    assert tables["hazards"].calls == []


def test_missing_and_wrong_resource_bindings_do_not_read():
    tables = _tables()
    _load_chain(tables)
    body = _proposal("LIVE_OPS_DISCOVERY", [LIVE.value])
    missing, handles = _preview(KANSAS, body, tables, bindings=None)
    assert missing.refusal == "BINDING_MISSING"
    assert handles["hazards"].calls == []

    planning = plan_master_request(_context(KANSAS), _Propose(body))
    built = build_developer_preview_bindings(planning, planning_session_id=SESSION)
    wrong = describe_consumed_attempt_read_binding(
        owner_id="localdev-wrong",
        attempt_token="attempt-wrong",
        fence_epoch=1,
        grant_nonce="grant-wrong",
        idempotency_key="idem-wrong",
        payload_fingerprint="finger-wrong",
        ledger_state=built.hazard_page.ledger_state,
        grant_consumption_lifecycle=built.hazard_page.grant_consumption_lifecycle,
        master_request_id=built.hazard_page.master_request_id,
        planning_session_id=SESSION,
        step_id="step-wrong",
        invocation_id="inv-wrong",
        specialist=built.hazard_page.specialist,
        purpose=built.hazard_page.purpose,
        capability=built.hazard_page.capability,
        principal_ref="principal-localdev",
        policy_revision=PREVIEW_POLICY_REVISION,
        tool_name="get_aircraft_operational_context",
        resource_id="aircraft",
        operation=ReadOperation.GET_ITEM,
        region_scope=("DEV",),
        accepted_at_utc=built.hazard_page.accepted_at_utc,
        deadline_utc=built.hazard_page.deadline_utc,
        correlation_id=built.hazard_page.correlation_id,
    )
    mismatched = Step31ReadBindings(
        hazard_page=wrong,
        hazard_parent=built.hazard_parent,
        coordinates=built.coordinates,
        encounters=built.encounters,
        aircraft=built.aircraft,
    )
    fresh = _tables()
    _load_chain(fresh)
    outcome, handles = _preview(KANSAS, body, fresh, bindings=mismatched)
    assert outcome.refusal == "BINDING_MISMATCH"
    assert handles["hazards"].calls == []
    assert outcome.population is None


def test_model_ids_region_ambiguity_and_city_expression_do_not_widen_the_read():
    tables = _tables()
    _load_chain(tables)
    tables["hazards"].gets[(("hazard_id", "sigmet-foreign"),)] = _parent("sigmet-foreign")
    tables["aircraft"].gets[(("aircraft_id", "c0ffee"),)] = {"aircraft_id": "c0ffee", "callsign": "FOREIGN"}
    outcome, handles = _preview(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value], region="Missouri"),
        tables,
        model_hazard_ids=("sigmet-foreign",),
        model_aircraft_ids=("c0ffee",),
    )
    assert outcome.population is not None
    assert outcome.population.region_code == "KS"
    assert "sigmet-foreign" not in [item.hazard_id for item in outcome.population.hazards]
    assert [item.aircraft_id for item in outcome.population.aircraft] == ["adab81"]
    assert all("sigmet-foreign" not in str(item["key"]) for item in outcome.step31_journal)
    assert len(handles["aircraft"].calls) == 1

    ambiguous, handles = _preview("Compare Kansas and Missouri SIGMETs.", _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]))
    assert ambiguous.population is not None
    assert ambiguous.population.region_state is RegionSelectionState.AMBIGUOUS
    assert ambiguous.population.operations_attempted == 0
    assert handles["hazards"].calls == []

    city, handles = _preview(
        "Which aircraft are associated with SIGMETs in Kansas City?",
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value], region="Kansas"),
    )
    assert city.population is not None
    assert city.population.region_state is RegionSelectionState.CITY_EXPRESSION
    assert city.population.region_code is None
    assert city.population.operations_attempted == 0
    assert handles["hazards"].calls == []


def test_truncated_geometry_stops_before_encounters():
    tables = _tables()
    tables["hazards"].queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    tables["hazards"].gets[(("hazard_id", "sigmet-a"),)] = _parent("sigmet-a")
    tables["hazard_coordinates"].queries.append(
        {"Items": _ring("sigmet-a"), "LastEvaluatedKey": {"hazard_version_key": "more"}}
    )
    tables["encounters"].queries.append({"Items": [], "LastEvaluatedKey": None})
    outcome, handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), tables)
    assert outcome.population is not None
    assert outcome.population.hazards[0].coordinate_coverage is CoordinateCoverage.TRUNCATED
    assert outcome.population.hazards[0].overlap is SpatialStatus.UNEVALUATED
    assert outcome.population.encounters == ()
    assert handles["encounters"].calls == []
    assert outcome.population.verified_zero_minted is False


def test_read_failure_empty_page_and_missing_aircraft_stay_non_authoritative():
    failed = _tables()
    failed["hazards"].queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    failed["hazards"].gets[(("hazard_id", "sigmet-a"),)] = "RAISE"
    outcome, _handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), failed)
    assert outcome.population is not None
    assert outcome.population.operations_attempted == 2
    assert outcome.step31_journal[1]["outcome"] == "error"
    assert "READ_FAILED" in outcome.population.limitations
    assert outcome.population.verified_zero_minted is False
    assert outcome.claims_admitted is False

    empty = _tables()
    empty["hazards"].queries.append({"Items": [], "LastEvaluatedKey": None})
    outcome, handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), empty)
    assert outcome.population is not None
    assert outcome.population.hazards == ()
    assert outcome.population.operations_attempted == 1
    assert outcome.population.unknown_population is True
    assert outcome.population.verified_zero_minted is False
    assert outcome.population.budget_exhausted is False
    assert len(handles["hazards"].calls) == 1

    missing = _tables()
    _load_chain(missing)
    missing["aircraft"].gets.clear()
    outcome, _handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), missing)
    assert outcome.population is not None
    assert outcome.population.aircraft[0].retrieval is AircraftRetrievalState.MISSING
    assert outcome.population.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED


def test_version_mismatch_and_truncated_pages_remain_distinct_limits():
    tables = _tables()
    tables["hazards"].queries.append(
        {"Items": [_page("sigmet-a", "ver-index")], "LastEvaluatedKey": {"hazard_id": "later"}}
    )
    tables["hazards"].gets[(("hazard_id", "sigmet-a"),)] = _parent("sigmet-a", "ver-parent")
    tables["hazard_coordinates"].queries.append({"Items": _ring("sigmet-a"), "LastEvaluatedKey": None})
    tables["encounters"].queries.append(
        {
            "Items": [
                {
                    "encounter_id": "enc-1",
                    "hazard_id": "sigmet-a",
                    "aircraft_id": "adab81",
                    "hazard_source_version": "ver-other",
                    "encounter_state": "DETECTED",
                }
            ],
            "LastEvaluatedKey": {"hazard_id": "sigmet-a"},
        }
    )
    tables["aircraft"].gets[(("aircraft_id", "adab81"),)] = {"aircraft_id": "adab81", "callsign": "N980DT"}
    outcome, handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), tables)
    assert outcome.population is not None
    hazard = outcome.population.hazards[0]
    assert hazard.observed_source_version == "ver-index"
    assert hazard.selected_source_version == "ver-parent"
    assert outcome.step31_journal[2]["key"] == {"hazard_version_key": "sigmet-a#ver-parent"}
    assert outcome.population.encounters[0].encounter_source_version == "ver-other"
    assert outcome.population.hazard_page_truncated is True
    assert outcome.population.encounter_page_truncated is True
    assert outcome.population.unknown_population is True
    assert outcome.population.verified_zero_minted is False
    assert len(handles["hazards"].calls) == 2
    assert len(handles["encounters"].calls) == 1


def test_missing_credentials_and_named_aircraft_scope_do_not_read():
    tables = _tables()
    _load_chain(tables)
    outcome, handles = _preview(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]),
        tables,
        credential_error="operator_principal_required",
    )
    assert outcome.refusal == "CREDENTIALS_UNAVAILABLE"
    assert handles["hazards"].calls == []
    assert outcome.production_authority == "DENIED"

    named = (
        "Investigate the weather hazards associated with aircraft AE145B. "
        "Identify its encounter candidates and related hazard records."
    )
    outcome, handles = _preview(named, _proposal("LIVE_OPS_ANSWER", [LIVE.value], region=None))
    assert outcome.refusal == "SCOPE_NOT_POPULATION"
    assert handles["hazards"].calls == []


def test_no_scan_or_unbounded_query_and_copilot_stays_unwired():
    source = (REPO / "functions" / "shared" / "wilvor_ai" / "step31_preview.py").read_text(encoding="utf-8")
    copilot = (REPO / "functions" / "shared" / "wilvor_ai" / "local_dev_copilot.py").read_text(encoding="utf-8")
    instructions = resolve_master_instruction(MASTER_PLANNING_INSTRUCTION_REF)
    assert "query_all" not in source
    assert "scan(" not in source
    assert "run_step31_developer_preview" in copilot
    assert "Return UNSUPPORTED rather than a Live Ops route for those." in instructions
    tables = _tables()
    _load_chain(tables)
    outcome, handles = _preview(KANSAS, _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]), tables)
    assert all(item["operation"] in {"GetItem", "Query"} for item in outcome.operator_journal)
    assert all(call.get("Limit", 1) <= 25 for table in handles.values() for call in table.calls if "Limit" in call)
    wrapped, journal = build_operator_tables(_tables())
    try:
        wrapped.hazards.scan()
        raised = False
    except ContractValidationError:
        raised = True
    assert raised is True
    assert journal == []


def test_live_preview_does_not_run_the_population_reader_for_kansas():
    from wilvor_ai.live_ops_model_contracts import (
        LiveOpsModelDecision,
        LiveOpsModelDecisionKind,
        LiveOpsUnsupportedReason,
    )
    from wilvor_ai.model_contracts import MODEL_DECISION_SCHEMA_VERSION
    from wilvor_ai.providers.anthropic_messages import DEFAULT_MODEL_ID, AnthropicMessagesModelProvider

    class _Model:
        def __init__(self, body: dict[str, object]) -> None:
            self.body = body

        def messages_create(self, **_kwargs: object) -> dict[str, object]:
            return {
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_MODEL_ID,
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": json.dumps(self.body)}],
            }

    class _Specialist:
        def complete(self, _turn: object) -> LiveOpsModelDecision:
            return LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.UNSUPPORTED,
                unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
            )

    tables = _tables()
    _load_chain(tables)
    opened = {"count": 0}

    def open_tables():
        opened["count"] += 1
        bundle, journal = build_operator_tables(tables)
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    payload = {
        "schemaVersion": "wilvor.ai.copilot.session_query.v1",
        "liveOpsSchemaVersion": "wilvor.ai.live_ops_public.v1",
        "masterRequestId": "mreq-kansas0001",
        "planningSessionId": SESSION,
        "conversationId": "conv-kansas0001",
        "correlationId": "corr-kansas0001",
        "applicationRequestTimeUtc": "2026-11-07T21:00:00Z",
        "userText": KANSAS,
        "priorTurns": [],
    }
    unsupported = {
        "schema_version": MODEL_DECISION_SCHEMA_VERSION,
        "kind": "UNSUPPORTED",
        "unsupported_reason": UnsupportedReason.OUT_OF_CATALOG.value,
    }
    result = run_local_dev_copilot(
        payload,
        planner=AnthropicMessagesModelProvider(client=_Model(unsupported)),
        specialist_provider=_Specialist(),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    assert result["developerPreview"]["routeStatus"] == Sprint4PlanningStatus.PLANNER_UNSUPPORTED.value
    assert opened["count"] == 0
    assert result["developerPreview"]["awsOperations"] == []
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
    assert all(table.calls == [] for table in tables.values())
