"""Offline tests for the loopback Copilot preview.

These tests do not call Anthropic or AWS.
"""

from __future__ import annotations

import json
from http.client import HTTPMessage
from io import BytesIO
from urllib import error

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsProviderFailureKind,
    LiveOpsUnsupportedReason,
)
from wilvor_ai.live_ops_public_contracts import LIVE_OPS_MAX_MODEL_TURNS
from wilvor_ai.live_ops_specialist import LiveOpsProviderError
from wilvor_ai.local_dev_anthropic_transport import (
    BoundedAnthropicMessagesTransport,
    LocalDevModelError,
)
from wilvor_ai.local_dev_copilot import (
    PRODUCTION_QUERY_PATH,
    admit_local_request,
    assert_loopback_bind,
    named_aircraft_id,
    named_aircraft_ids,
    run_local_dev_copilot,
)
from wilvor_ai.local_dev_operator_reads import (
    OperatorDevTable,
    build_operator_tables,
    require_operator_principal,
)
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_routing import (
    MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
)
from wilvor_ai.model_contracts import (
    MODEL_DECISION_SCHEMA_VERSION,
    ModelDecision,
    ModelDecisionKind,
    ModelTurnRequest,
    ProposedToolCall,
)
from wilvor_ai.providers.anthropic_messages import (
    DEFAULT_MODEL_ID,
    AnthropicMessagesModelProvider,
    parse_messages_response,
)
from wilvor_ai.providers.instructions import HISTORICAL_SPECIALIST_INSTRUCTION_REF
from wilvor_ai.specialist_contracts import UnsupportedReason
from wilvor_ai.sprint4_live_ops_authorization import PRODUCTION_LIVE_OPS_AWS_READ_ENABLED
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED


NOW = 1_700_000_100
TEXT = "What is the current operational status of aircraft adb65b?"
SECRET = "sk-ant-test-secret"


class _Table:
    def __init__(self, item=None):
        self.item = item
        self.scans = 0
        self.keys: list[object] = []

    def get_item(self, **kwargs):
        self.keys.append(kwargs.get("Key"))
        if self.item is None:
            return {}
        return {"Item": dict(self.item)}

    def query(self, **kwargs):
        raise AssertionError("unexpected query")

    def scan(self, **kwargs):
        self.scans += 1
        raise AssertionError("scan")


class _Planner:
    def __init__(self, proposal, expected=TEXT):
        self.proposal = proposal
        self.expected = expected

    def propose(self, context):
        assert context.canonical_user_text == self.expected
        return self.proposal


class _CompletePlanner:
    def __init__(self, decision):
        self.decision = decision

    def complete(self, turn):
        return self.decision


class _Specialist:
    def __init__(self, decisions):
        self.decisions = list(decisions)

    def complete(self, turn):
        return self.decisions.pop(0)


def _payload():
    return {
        "schemaVersion": "wilvor.ai.copilot.session_query.v1",
        "liveOpsSchemaVersion": "wilvor.ai.live_ops_public.v1",
        "masterRequestId": "mreq-localdev0001",
        "planningSessionId": "plan-localdev0001",
        "conversationId": "conv-localdev0001",
        "correlationId": "corr-localdev0001",
        "applicationRequestTimeUtc": "2026-11-07T21:00:00Z",
        "userText": TEXT,
        "priorTurns": [],
    }


def _proposal():
    capability = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
    return MasterRouteProposal(
        user_text=TEXT,
        capabilities=(MasterProposedCapability(capability, MasterRequirement.REQUIRED),),
        steps=(
            MasterProposedStep(
                step_id="live-1",
                specialist=MasterSpecialist.LIVE_OPS,
                purpose=MasterPurpose.ANSWER,
                requirement=MasterRequirement.REQUIRED,
                capability=capability,
                temporal_intent=MasterRouteTemporalIntent.CURRENT,
            ),
        ),
    )


def _specialist_decisions():
    return [
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.TOOL_CALLS,
            tool_calls=(
                ProposedToolCall(
                    name="get_aircraft_operational_context",
                    arguments={"aircraft_id": "adb65b"},
                ),
            ),
        ),
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.UNSUPPORTED,
            unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
        ),
    ]


def _tables(item):
    inner = {name: _Table() for name in (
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
    inner["aircraft"] = _Table(item)
    bundle, journal = build_operator_tables(inner)
    return bundle, journal, inner["aircraft"]


def _run(item):
    bundle, journal, aircraft = _tables(item)
    called = {"open": 0}

    def open_tables():
        called["open"] += 1
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
            "principalLabel": "operator",
        }

    result = run_local_dev_copilot(
        _payload(),
        planner=_Planner(_proposal()),
        specialist_provider=_Specialist(_specialist_decisions()),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    return result, journal, aircraft, called


def _row(**overrides):
    row = {
        "aircraft_id": "adb65b",
        "callsign": "N123",
        "expires_at_epoch": NOW + 500,
        "position_time_epoch": NOW - 30,
        "position_time_utc": "2026-11-07T20:59:00Z",
    }
    row.update(overrides)
    return row


def test_production_route_and_live_aws_flags_stay_closed():
    assert SPRINT5_AI_QUERY_ROUTE_ENABLED is False
    assert PRODUCTION_LIVE_OPS_AWS_READ_ENABLED is False
    with pytest.raises(Exception, match="nonlocal_bind_rejected"):
        assert_loopback_bind("0.0.0.0")


def test_loopback_admission_rejects_nonlocal_peers_and_production_route():
    admit_local_request(
        peer_host="127.0.0.1",
        host_header="localhost:5173",
        path="/local-dev/copilot/query",
        method="POST",
    )
    with pytest.raises(Exception, match="nonlocal_peer_rejected"):
        admit_local_request(
            peer_host="10.1.2.3",
            host_header="localhost:5173",
            path="/local-dev/copilot/query",
            method="POST",
        )
    with pytest.raises(Exception, match="production_ai_query_not_served"):
        admit_local_request(
            peer_host="127.0.0.1",
            host_header="127.0.0.1:8765",
            path=PRODUCTION_QUERY_PATH,
            method="POST",
        )


def test_missing_aircraft_is_qualified_and_not_a_verified_zero():
    result, journal, _aircraft, called = _run(None)

    assert called["open"] == 1
    assert result["claimsAdmitted"] is False
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert result["developerPreview"]["claimsAdmitted"] is False
    assert result["developerPreview"]["evidenceProvenance"] == "OPERATOR_AUTHENTICATED_DEV"
    assert result["developerPreview"]["notProduction"] is True
    assert result["pageEmpty"] is True
    assert result["verifiedZeroMinted"] is False
    assert result["developerPreview"]["missingEvidence"] == ["adb65b"]
    assert "missing" in result["developerPreview"]["answer"]
    assert "verified zero" in result["developerPreview"]["answer"]
    assert journal == [
        {
            "operation": "GetItem",
            "table": "wilvor-dev-aircraft-current-state",
            "keyAttributes": ("aircraft_id",),
            "consistentRead": True,
            "bounded": True,
            "provenance": "OPERATOR_AUTHENTICATED_DEV",
        }
    ]
    assert _aircraft.scans == 0


def test_stale_aircraft_is_not_described_as_current():
    result, journal, _aircraft, _called = _run(_row(expires_at_epoch=NOW - 10))

    preview = result["developerPreview"]
    assert preview["staleEvidence"] == ["adb65b"]
    assert preview["missingEvidence"] == []
    assert "stale" in preview["answer"]
    assert result["state"] == "INSUFFICIENT_EVIDENCE"
    assert result["assistantText"] == result["statusText"]
    assert result["evidence"][0]["freshnessBand"] == "STALE"
    assert result["evidence"][0]["verifiedZeroMinted"] is False
    assert journal[0]["operation"] == "GetItem"


def test_present_aircraft_quotes_only_returned_fields():
    result, _journal, _aircraft, _called = _run(_row())

    preview = result["developerPreview"]
    answer = preview["answer"]
    assert "N123" in answer
    assert "2026-11-07T20:59:00Z" in answer
    assert "not an admitted operational claim" in answer
    assert result["evidence"][0]["freshnessBand"] == "UNKNOWN"
    assert "Source freshness is not established" in answer
    assert "Latitude" not in answer
    assert result["evidence"][0]["sourceName"] == "wilvor-dev-aircraft-current-state"
    assert "SUPPLIED_EVIDENCE_NOT_AUTHENTICATED" in result["limitationCodes"]
    assert result["claimsAdmitted"] is False
    assert result["productionAiActive"] is False


def test_aircraft_read_and_encounter_query_reach_a_terminal_turn():
    row = _row(
        latitude=47.6,
        longitude=-122.3,
        baro_altitude_ft=12000,
        ground_speed_kt=410,
        track_deg=270,
        on_ground=False,
    )
    bundle, journal, aircraft = _tables(row)

    def empty_query(**kwargs):
        assert kwargs.get("Limit")
        return {"Items": []}

    bundle.encounters._inner.query = empty_query

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    decisions = [
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.TOOL_CALLS,
            tool_calls=(
                ProposedToolCall(
                    name="get_aircraft_operational_context",
                    arguments={"aircraft_id": "adb65b"},
                ),
            ),
        ),
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.TOOL_CALLS,
            tool_calls=(
                ProposedToolCall(
                    name="search_current_encounters",
                    arguments={"aircraft_id": "adb65b"},
                ),
            ),
        ),
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.UNSUPPORTED,
            unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
        ),
    ]
    result = run_local_dev_copilot(
        _payload(),
        planner=_Planner(_proposal()),
        specialist_provider=_Specialist(decisions),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    preview = result["developerPreview"]
    answer = preview["answer"]
    assert "BUDGET_EXHAUSTED" not in answer
    assert "Live Ops execution status: UNSUPPORTED" in answer
    assert "Latitude 47.6" in answer
    assert "Longitude -122.3" in answer
    assert "Baro altitude ft 12000" in answer
    assert "Ground speed kt 410" in answer
    assert "Heading deg 270" in answer
    assert "On ground false" in answer
    assert "Geo altitude" not in answer
    assert "clear of hazards" in answer
    assert "not admitted operational claims" in answer
    observations = preview["toolResults"][0]["observations"]
    assert [item["field"] for item in observations] == [
        "latitude",
        "longitude",
        "baro_altitude_ft",
        "ground_speed_kt",
        "track_deg",
        "on_ground",
    ]
    assert preview["toolResults"][1]["encounterCandidateCount"] == 0
    assert result["claimsAdmitted"] is False
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert result["productionAiActive"] is False
    assert result["evidence"][0]["freshnessBand"] == "UNKNOWN"
    assert aircraft.scans == 0
    assert any(
        item["operation"] == "Query" and item["table"] == "wilvor-dev-aircraft-hazard-encounter"
        for item in journal
    )
    assert all(item["operation"] != "Scan" for item in journal)


def _terminal():
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.UNSUPPORTED,
        unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
    )


def _aircraft_call(aircraft_id="adb65b"):
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="get_aircraft_operational_context",
                arguments={"aircraft_id": aircraft_id},
            ),
        ),
    )


def _encounter_call(aircraft_id="adb65b"):
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="search_current_encounters",
                arguments={"aircraft_id": aircraft_id},
            ),
        ),
    )


def _run_specialist(decisions, *, item=_row(), user_text=TEXT, query_items=None, provider=None):
    bundle, journal, aircraft = _tables(item)

    def aircraft_query(**kwargs):
        assert kwargs.get("Limit")
        return {"Items": [dict(row) for row in (query_items or [])]}

    def encounter_query(**kwargs):
        assert kwargs.get("Limit")
        return {"Items": []}

    bundle.aircraft._inner.query = aircraft_query
    bundle.encounters._inner.query = encounter_query

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    proposal = _proposal()
    proposal = MasterRouteProposal(
        user_text=user_text,
        capabilities=proposal.capabilities,
        steps=proposal.steps,
    )
    payload = _payload()
    payload["userText"] = user_text
    result = run_local_dev_copilot(
        payload,
        planner=_Planner(proposal, expected=user_text),
        specialist_provider=provider or _Specialist(decisions),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    return result, journal, aircraft


def test_preview_budget_uses_the_contract_ceiling_not_an_unbounded_loop():
    assert LIVE_OPS_MAX_MODEL_TURNS == 4
    with pytest.raises(ContractValidationError):
        from wilvor_ai.live_ops_public_contracts import LiveOpsTrustedContext

        LiveOpsTrustedContext(
            tables=object(),
            now_epoch=NOW,
            correlation_id="corr-budget",
            max_model_turns=5,
            max_tool_calls=3,
        )


def test_aircraft_id_lookup_reaches_a_terminal_decision():
    result, journal, aircraft = _run_specialist([_aircraft_call(), _terminal()])

    preview = result["developerPreview"]
    assert "BUDGET_EXHAUSTED" not in preview["answer"]
    assert "Live Ops execution status: UNSUPPORTED" in preview["answer"]
    assert preview["toolResults"][0]["toolName"] == "get_aircraft_operational_context"
    assert preview["toolResults"][0]["aircraftId"] == "adb65b"
    assert result["assistantText"] == result["statusText"]
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
    assert result["productionAiActive"] is False
    assert journal[0]["operation"] == "GetItem"
    assert aircraft.scans == 0


def test_callsign_lookup_then_context_reaches_a_terminal_decision():
    user_text = "Can you give information about callsign SWA2015?"
    result, journal, aircraft = _run_specialist(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="find_aircraft_by_callsign",
                        arguments={"callsign": "SWA2015"},
                    ),
                ),
            ),
            _aircraft_call(),
            _terminal(),
        ],
        item=_row(callsign="SWA2015"),
        user_text=user_text,
        query_items=[_row(callsign="SWA2015")],
    )

    preview = result["developerPreview"]
    names = [item["toolName"] for item in preview["toolResults"]]
    assert names == ["find_aircraft_by_callsign", "get_aircraft_operational_context"]
    assert "BUDGET_EXHAUSTED" not in preview["answer"]
    assert "Live Ops execution status: UNSUPPORTED" in preview["answer"]
    assert preview["toolResults"][1]["callsign"] == "SWA2015"
    assert result["assistantText"] == result["statusText"]
    assert result["claimsAdmitted"] is False
    assert any(item["operation"] == "Query" for item in journal)
    assert any(item["operation"] == "GetItem" for item in journal)
    assert aircraft.scans == 0


def test_callsign_context_and_encounter_query_finish_inside_the_preview_budget():
    user_text = "Can you give information about callsign JCM944?"
    result, journal, _aircraft = _run_specialist(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="find_aircraft_by_callsign",
                        arguments={"callsign": "JCM944"},
                    ),
                ),
            ),
            _aircraft_call(),
            _encounter_call(),
            _terminal(),
        ],
        item=_row(callsign="JCM944"),
        user_text=user_text,
        query_items=[_row(callsign="JCM944")],
    )

    preview = result["developerPreview"]
    assert [item["toolName"] for item in preview["toolResults"]] == [
        "find_aircraft_by_callsign",
        "get_aircraft_operational_context",
        "search_current_encounters",
    ]
    assert preview["toolResults"][2]["encounterCandidateCount"] == 0
    assert "BUDGET_EXHAUSTED" not in preview["answer"]
    assert "Live Ops execution status: UNSUPPORTED" in preview["answer"]
    assert "clear of hazards" in preview["answer"]
    assert result["claimsAdmitted"] is False
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert sum(item["operation"] == "Query" for item in journal) == 2
    assert all(item["operation"] != "Scan" for item in journal)


def test_a_fourth_tool_request_does_not_exhaust_after_the_encounter_query():
    result, journal, aircraft = _run_specialist(
        [_aircraft_call(), _encounter_call(), _aircraft_call(), _aircraft_call()],
    )

    preview = result["developerPreview"]
    answer = preview["answer"]
    assert "BUDGET_EXHAUSTED" not in answer
    assert "TOOL_CALLS" not in answer
    assert "Scoped retrieval is complete." in answer
    assert [item["toolName"] for item in preview["toolResults"]] == [
        "get_aircraft_operational_context",
        "search_current_encounters",
    ]
    assert result["assistantText"] == result["statusText"]
    assert result["claimsAdmitted"] is False
    assert result["productionAiActive"] is False
    assert sum(item["operation"] == "Query" for item in journal) == 1
    assert aircraft.scans == 0


def test_provider_error_fails_closed_before_a_read():
    class _Down:
        def complete(self, _turn):
            raise LiveOpsProviderError(LiveOpsProviderFailureKind.TRANSPORT_OR_API)

    bundle, journal, aircraft = _tables(_row())

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    result = run_local_dev_copilot(
        _payload(),
        planner=_Planner(_proposal()),
        specialist_provider=_Down(),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    assert "PROVIDER_FAILED" in result["developerPreview"]["answer"]
    assert result["evidence"] == []
    assert journal == []
    assert aircraft.scans == 0
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"


def test_invalid_tool_arguments_are_not_executed():
    invalid = LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="get_aircraft_operational_context",
                arguments={"aircraft_id": "adb65b", "TableName": "aircraft"},
            ),
        ),
    )
    result, journal, aircraft = _run_specialist([invalid, _terminal()])

    assert aircraft.keys == [{"aircraft_id": "adb65b"}]
    assert journal == [
        {
            "operation": "GetItem",
            "table": "wilvor-dev-aircraft-current-state",
            "keyAttributes": ("aircraft_id",),
            "consistentRead": True,
            "bounded": True,
            "provenance": "OPERATOR_AUTHENTICATED_DEV",
        }
    ]
    assert aircraft.scans == 0
    assert "BUDGET_EXHAUSTED" not in result["developerPreview"]["answer"]
    assert "A stored aircraft row for adb65b was returned" in result["developerPreview"]["answer"]
    assert result["claimsAdmitted"] is False
    assert result["verifiedZeroMinted"] is False


def test_repeated_invalid_tool_arguments_fail_closed_without_a_read():
    invalid = LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="get_aircraft_operational_context",
                arguments={"TableName": "wilvor-dev-aircraft-current-state"},
            ),
        ),
    )
    result, journal, aircraft = _run_specialist([invalid, invalid, invalid, invalid])

    assert journal == []
    assert aircraft.keys == []
    assert aircraft.scans == 0
    assert "INVALID_REQUEST" in result["developerPreview"]["answer"]
    assert result["evidence"] == []
    assert result["claimsAdmitted"] is False
    assert result["productionAiActive"] is False


def test_missing_aircraft_after_a_callsign_lookup_is_not_inactivity():
    user_text = "Can you give information about callsign N0TFOUND?"
    result, journal, _aircraft = _run_specialist(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="find_aircraft_by_callsign",
                        arguments={"callsign": "N0TFOUND"},
                    ),
                ),
            ),
            _aircraft_call(),
            _terminal(),
        ],
        item=None,
        user_text=user_text,
        query_items=[],
    )

    answer = result["developerPreview"]["answer"]
    assert "missing" in answer
    assert "inactive" in answer
    assert "BUDGET_EXHAUSTED" not in answer
    assert result["verifiedZeroMinted"] is False
    assert result["pageEmpty"] is True
    assert any(item["operation"] == "Query" for item in journal)
    assert any(item["operation"] == "GetItem" for item in journal)


def test_model_cannot_switch_the_aircraft_id_or_scan():
    bundle, journal, aircraft = _tables(_row())

    def open_tables():
        return bundle, journal, {"evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV", "sourceAuthenticity": "NOT_ESTABLISHED"}

    decisions = [
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.TOOL_CALLS,
            tool_calls=(
                ProposedToolCall(
                    name="get_aircraft_operational_context",
                    arguments={"aircraft_id": "other-ac"},
                ),
            ),
        ),
        LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.UNSUPPORTED,
            unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
        ),
    ]
    result = run_local_dev_copilot(
        _payload(),
        planner=_Planner(_proposal()),
        specialist_provider=_Specialist(decisions),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    assert result["developerPreview"]["toolErrors"] == ["model_selector_rejected"]
    assert aircraft.keys == [{"aircraft_id": "adb65b"}]
    assert journal[0]["operation"] == "GetItem"
    assert all(item["operation"] != "Scan" for item in journal)
    with pytest.raises(ContractValidationError, match="scan_not_permitted"):
        OperatorDevTable("wilvor-dev-aircraft-current-state", aircraft, journal).scan()


_OBSERVATIONS = (
    "Show the current stored aircraft observations and related weather-hazard "
    "encounter candidates for aircraft AB24F7. Retrieve the linked hazard records "
    "and describe their stored attributes."
)


def test_aircraft_observations_does_not_become_the_aircraft_id():
    assert named_aircraft_ids(_OBSERVATIONS) == ("ab24f7",)
    assert named_aircraft_id(_OBSERVATIONS) == "ab24f7"
    assert named_aircraft_id("For aircraft AB24F7, retrieve its hazards") == "ab24f7"
    assert named_aircraft_id("for aircraft ab24f7, retrieve its hazards") == "ab24f7"
    assert named_aircraft_ids("aircraft AB24F7 and aircraft A1A89A") == ("ab24f7", "a1a89a")
    assert named_aircraft_id("aircraft AB24F7 and aircraft A1A89A") is None
    assert named_aircraft_ids("stored aircraft observations") == ()
    assert named_aircraft_id("Show the current aircraft record for aircraft AC3B78.") == "ac3b78"
    assert named_aircraft_id("Show the current aircraft record for AC3B78.") == "ac3b78"
    assert named_aircraft_id("aircraft id: AC3B78") == "ac3b78"
    assert named_aircraft_id("ICAO24 ac3b78") == "ac3b78"
    assert named_aircraft_ids("Show the current aircraft record.") == ()


def test_aircraft_observations_sentence_accepts_the_hex_id():
    result, journal, _aircraft = _run_specialist(
        [_aircraft_call("AB24F7"), _terminal()],
        item=_row(aircraft_id="ab24f7"),
        user_text=_OBSERVATIONS,
    )
    preview = result["developerPreview"]
    assert preview["toolErrors"] == []
    assert preview["toolResults"][0]["aircraftId"] == "ab24f7"
    assert preview["toolResults"][0]["recordState"] == "PRESENT"
    assert "model_selector_rejected" not in preview["answer"]
    assert "Selector validation rejected" not in preview["answer"]
    assert any(item["operation"] == "GetItem" for item in journal)
    assert all(item["operation"] != "Scan" for item in journal)


def test_aircraft_id_case_is_normalized_before_authorization():
    result, journal, _aircraft = _run_specialist(
        [_aircraft_call("ab24f7"), _terminal()],
        item=_row(aircraft_id="ab24f7"),
        user_text="For aircraft AB24F7, retrieve its hazards",
    )
    assert result["developerPreview"]["toolErrors"] == []
    assert result["developerPreview"]["toolResults"][0]["recordState"] == "PRESENT"
    assert any(item["operation"] == "GetItem" for item in journal)


def test_multiple_aircraft_ids_do_not_select_one():
    result, journal, _aircraft = _run_specialist(
        [_aircraft_call("ab24f7"), _terminal()],
        item=_row(aircraft_id="ab24f7"),
        user_text="Compare aircraft AB24F7 with aircraft A1A89A.",
    )
    answer = result["developerPreview"]["answer"]
    assert journal == []
    assert result["developerPreview"]["toolErrors"] == ["model_selector_rejected"]
    assert result["developerPreview"]["toolResults"][0]["recordState"] == "REJECTED"
    assert "Selector validation rejected" in answer
    assert "not a missing aircraft record" in answer
    assert "The record is missing" not in answer


def test_unrelated_model_aircraft_selector_is_rejected_before_a_read():
    result, journal, aircraft = _run_specialist(
        [_aircraft_call("c0ffee"), _terminal()],
        item=_row(aircraft_id="ab24f7"),
        user_text="For aircraft AB24F7, retrieve its hazards",
    )
    answer = result["developerPreview"]["answer"]
    assert aircraft.keys == [{"aircraft_id": "ab24f7"}, {"aircraft_id": "ab24f7"}]
    assert [item["operation"] for item in journal] == ["GetItem", "GetItem", "Query"]
    assert journal[-1]["indexName"] == "aircraft_id-detected_at_epoch-index"
    assert result["developerPreview"]["toolErrors"] == ["model_selector_rejected"]
    assert result["developerPreview"]["toolResults"][0]["recordState"] == "REJECTED"
    assert result["developerPreview"]["toolResults"][1]["aircraftId"] == "ab24f7"
    assert result["developerPreview"]["toolResults"][1]["recordState"] == "PRESENT"
    assert "Selector validation rejected" in answer
    assert "not a missing aircraft record" in answer
    assert "The record is missing" not in answer


_AIRCRAFT_RECORD = "Show the current aircraft record for aircraft AC3B78."


def test_aircraft_record_question_get_item_receives_the_named_icao24():
    assert named_aircraft_id(_AIRCRAFT_RECORD) == "ac3b78"
    for proposed in ("record", "the requested id", "AC3B78", "ac3b78"):
        result, _journal, aircraft = _run_specialist(
            [_aircraft_call(proposed), _terminal()],
            item=_row(aircraft_id="ac3b78", callsign="N24"),
            user_text=_AIRCRAFT_RECORD,
        )
        preview = result["developerPreview"]
        assert aircraft.keys == [{"aircraft_id": "ac3b78"}]
        present = [item for item in preview["toolResults"] if item["recordState"] == "PRESENT"]
        assert [item["aircraftId"] for item in present] == ["ac3b78"]
        assert "A stored aircraft row for ac3b78 was returned" in preview["answer"]
        assert "The record is missing" not in preview["answer"]
        if proposed == "record":
            assert preview["toolErrors"] == ["model_selector_rejected"]
            assert preview["toolResults"][0]["recordState"] == "REJECTED"
            assert "Selector validation rejected" in preview["answer"]
            assert "not a missing aircraft record" in preview["answer"]
        elif proposed == "the requested id":
            assert "ac3b78" == present[0]["aircraftId"]
            assert all(item.get("aircraftId") != "the requested id" for item in preview["toolResults"])
        else:
            assert preview["toolErrors"] == []
            assert "Selector validation rejected" not in preview["answer"]


def test_valid_selector_with_a_missing_aircraft_record_stays_a_missing_record():
    result, journal, _aircraft = _run_specialist(
        [_aircraft_call("ab24f7"), _terminal()],
        item=None,
        user_text="For aircraft AB24F7, retrieve its hazards",
    )
    answer = result["developerPreview"]["answer"]
    assert result["developerPreview"]["toolErrors"] == []
    assert result["developerPreview"]["toolResults"][0]["recordState"] == "MISSING"
    assert "The record is missing" in answer
    assert "Selector validation rejected" not in answer
    assert any(item["operation"] == "GetItem" for item in journal)


def test_planner_aws_tool_fails_closed_before_tables_open():
    called = {"open": 0}

    def open_tables():
        called["open"] += 1
        raise AssertionError("tables opened")

    decision = ModelDecision(
        kind=ModelDecisionKind.TOOL_CALLS,
        tool_calls=(ProposedToolCall(name="GetItem", arguments={"TableName": "aircraft"}),),
    )
    result = run_local_dev_copilot(
        _payload(),
        planner=_CompletePlanner(decision),
        specialist_provider=_Specialist([]),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    assert called["open"] == 0
    assert result["developerPreview"]["modelErrors"] == ["model_aws_authorization_rejected"]
    assert result["claimsAdmitted"] is False
    assert result["evidence"] == []


def test_lambda_execution_role_is_not_operator_dev_evidence():
    with pytest.raises(Exception, match="lambda_execution_role_is_not_operator_dev_evidence"):
        require_operator_principal(
            {
                "Account": "396037508959",
                "Arn": "arn:aws:sts::396037508959:assumed-role/wilvor-dev-ai-host-lambda-role/session",
            }
        )
    labeled = require_operator_principal(
        {
            "Account": "396037508959",
            "Arn": "arn:aws:sts::396037508959:assumed-role/AWSReservedSSO_Operator/session",
        }
    )
    assert labeled["evidenceProvenance"] == "OPERATOR_AUTHENTICATED_DEV"
    assert labeled["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert labeled["principalLabel"] == "AWSReservedSSO_Operator"
    assert "session" not in labeled["principalLabel"]


def test_anthropic_transport_decodes_with_the_existing_parser_and_hides_the_key():
    body = {
        "schema_version": "wilvor.ai.model_decision.v1",
        "kind": "UNSUPPORTED",
        "unsupported_reason": "OUT_OF_CATALOG",
    }
    response = {
        "type": "message",
        "role": "assistant",
        "model": DEFAULT_MODEL_ID,
        "stop_reason": "end_turn",
        "content": [{"type": "text", "text": json.dumps(body)}],
        "usage": {"input_tokens": 3, "output_tokens": 4},
    }
    seen = {}

    def send(payload, headers):
        seen["payload"] = payload
        seen["headers"] = dict(headers)
        encoded = json.dumps(payload)
        assert SECRET not in encoded
        return response

    transport = BoundedAnthropicMessagesTransport(api_key=SECRET, send=send, max_calls=1)
    provider = AnthropicMessagesModelProvider(client=transport)
    decision = provider.complete(
        ModelTurnRequest(
            user_text="status",
            instruction_ref=HISTORICAL_SPECIALIST_INSTRUCTION_REF,
        )
    )
    parsed = parse_messages_response(response, DEFAULT_MODEL_ID)

    assert decision.kind is parsed.kind
    assert decision.unsupported_reason is UnsupportedReason.OUT_OF_CATALOG
    assert seen["headers"]["x-api-key"] == SECRET
    assert transport.calls[0]["usage"] == {"input_tokens": 3, "output_tokens": 4}
    assert SECRET not in repr(transport)
    with pytest.raises(LocalDevModelError, match="anthropic_call_budget_exceeded"):
        transport.messages_create(model=DEFAULT_MODEL_ID, max_tokens=32, messages=[])

    def explode(_payload, _headers):
        raise RuntimeError("failed with " + SECRET)

    leaking = BoundedAnthropicMessagesTransport(api_key=SECRET, send=explode, max_calls=1)
    with pytest.raises(LocalDevModelError, match="anthropic_transport_failed") as caught:
        leaking.messages_create(model=DEFAULT_MODEL_ID, max_tokens=32, messages=[])
    assert SECRET not in str(caught.value)
    assert SECRET not in "".join(caught.value.public_tokens())


def _http_error(status: int, body: bytes) -> error.HTTPError:
    headers = HTTPMessage()
    headers["request-id"] = "req_011CgpmNLMK31HS2mELK64C4"
    return error.HTTPError(
        "https://api.anthropic.com/v1/messages",
        status,
        "error",
        headers,
        BytesIO(body),
    )


def test_anthropic_http_error_keeps_status_type_and_request_id_only():
    prompt = "What is the current operational status of aircraft adb65b?"
    body = json.dumps(
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "code": "invalid_request",
                "message": "rejected %s %s" % (SECRET, prompt),
            },
        }
    ).encode("utf-8")

    def send(_payload, _headers):
        raise _http_error(422, body)

    transport = BoundedAnthropicMessagesTransport(api_key=SECRET, send=send, max_calls=1)
    with pytest.raises(LocalDevModelError) as caught:
        transport.messages_create(model=DEFAULT_MODEL_ID, max_tokens=32, messages=[])

    failure = caught.value
    assert failure.code == "anthropic_request_rejected"
    assert failure.public_tokens() == (
        "anthropic_request_rejected",
        "http_status:422",
        "error_type:invalid_request_error",
        "error_code:invalid_request",
        "request_id:req_011CgpmNLMK31HS2mELK64C4",
        "failure:http",
    )
    rendered = str(failure) + repr(failure) + "".join(failure.public_tokens())
    assert SECRET not in rendered
    assert prompt not in rendered
    assert "authorization" not in rendered.casefold()


def test_anthropic_timeout_and_connection_are_not_generic_transport_failures():
    def time_out(_payload, _headers):
        raise error.URLError(TimeoutError("deadline"))

    transport = BoundedAnthropicMessagesTransport(api_key=SECRET, send=time_out, max_calls=1)
    with pytest.raises(LocalDevModelError) as timed:
        transport.messages_create(model=DEFAULT_MODEL_ID, max_tokens=32, messages=[])
    assert timed.value.code == "anthropic_timeout"
    assert "failure:timeout" in timed.value.public_tokens()
    assert "deadline" not in str(timed.value)

    def disconnect(_payload, _headers):
        raise error.URLError(ConnectionError("reset"))

    transport = BoundedAnthropicMessagesTransport(api_key=SECRET, send=disconnect, max_calls=1)
    with pytest.raises(LocalDevModelError) as disconnected:
        transport.messages_create(model=DEFAULT_MODEL_ID, max_tokens=32, messages=[])
    assert disconnected.value.code == "anthropic_connection_failed"
    assert "failure:connection" in disconnected.value.public_tokens()


def test_planner_failure_surfaces_sanitized_anthropic_diagnostics():
    class _FailingPlanner:
        def complete(self, _turn):
            raise LocalDevModelError(
                "anthropic_timeout",
                {"failure": "timeout"},
            )

    result = run_local_dev_copilot(
        _payload(),
        planner=_FailingPlanner(),
        specialist_provider=_Specialist([]),
        open_tables=lambda: (_ for _ in ()).throw(AssertionError("aws")),
        now_epoch=NOW,
    )

    assert result["developerPreview"]["routeStatus"] == "PLANNER_FAILED"
    assert result["developerPreview"]["modelErrors"] == [
        "anthropic_timeout",
        "failure:timeout",
    ]
    assert result["developerPreview"]["awsOperations"] == []


def _live_answer_model() -> dict[str, object]:
    return {
        "schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
        "capabilities": [
            {
                "capability": AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT.value,
                "requirement": "REQUIRED",
            }
        ],
        "steps": [
            {
                "step_id": "live-1",
                "route_kind": "LIVE_OPS_ANSWER",
                "requirement": "REQUIRED",
                "temporal_intent": "CURRENT",
            }
        ],
    }


class _ModelText:
    def __init__(self, body: dict[str, object]) -> None:
        self.body = body

    def messages_create(self, **kwargs):
        schema = json.dumps(kwargs["output_config"])
        assert "LIVE_OPS_ANSWER" in schema
        assert "LIVE_OPS__ANSWER__" not in schema
        step = kwargs["output_config"]["format"]["schema"]["anyOf"][0]["properties"]["steps"]["items"]
        assert "anyOf" not in step
        return {
            "type": "message",
            "role": "assistant",
            "model": DEFAULT_MODEL_ID,
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": json.dumps(self.body)}],
        }


def test_current_hazard_investigation_routes_to_live_ops_without_persisted_evidence():
    question = (
        "Investigate the weather hazards associated with aircraft AE145B. "
        "Identify its encounter candidates, retrieve the related hazard details, "
        "including hazard type, severity, validity period, and source version, "
        "and explain which relationships are verified and which remain unevaluated."
    )
    callsign = question.replace("aircraft AE145B", "callsign KOW206")
    aircraft_id = "What weather hazards could affect aircraft A1A89A?"
    for user_text in (question, callsign, aircraft_id):
        result = run_local_dev_copilot(
            {**_payload(), "userText": user_text},
            planner=AnthropicMessagesModelProvider(client=_ModelText(_live_answer_model())),
            specialist_provider=_Specialist([_terminal()]),
            open_tables=_open_preview_tables(),
            now_epoch=NOW,
        )
        preview = result["developerPreview"]
        assert preview["routeStatus"] == "AUTHORIZED_PLAN"
        assert preview["routeKinds"] == ["LIVE_OPS_ANSWER"]
        assert preview["terminalDecision"] is None
        assert "persisted_scope_requires_decision" not in preview["modelErrors"]
        assert result["assistantText"] == result["statusText"]
        assert result["claimsAdmitted"] is False
        assert result["productionAuthority"] == "DENIED"


def test_live_ops_persisted_evidence_flag_stays_rejected_for_the_hazard_question():
    question = (
        "Investigate the weather hazards associated with aircraft AE145B. "
        "Identify its encounter candidates, retrieve the related hazard details, "
        "including hazard type, severity, validity period, and source version, "
        "and explain which relationships are verified and which remain unevaluated."
    )
    body = _live_answer_model()
    body["steps"][0]["needs_persisted_evidence"] = True
    opened = {"count": 0}

    def open_tables():
        opened["count"] += 1
        raise AssertionError("aws")

    result = run_local_dev_copilot(
        {**_payload(), "userText": question},
        planner=AnthropicMessagesModelProvider(client=_ModelText(body)),
        specialist_provider=_Specialist([_terminal()]),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    preview = result["developerPreview"]
    assert opened["count"] == 0
    assert preview["routeStatus"] == "PLANNER_REJECTED"
    assert preview["modelErrors"] == ["persisted_scope_requires_decision"]
    assert preview["routeKinds"] == []
    assert preview["awsOperations"] == []
    assert result["evidence"] == []


def test_hazard_question_does_not_rewrite_decision_or_historical_routes():
    question = (
        "Investigate the weather hazards associated with aircraft AE145B. "
        "Identify its encounter candidates, retrieve the related hazard details, "
        "including hazard type, severity, validity period, and source version, "
        "and explain which relationships are verified and which remain unevaluated."
    )
    decision = {
        "schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
        "capabilities": [
            {
                "capability": AgentCapability.EXPLAIN_EXISTING_RISK.value,
                "requirement": "REQUIRED",
            }
        ],
        "steps": [
            {
                "step_id": "decision-1",
                "route_kind": "DECISION_RISK",
                "requirement": "REQUIRED",
                "temporal_intent": "CURRENT",
            }
        ],
    }
    historical = {
        "schema_version": MASTER_ROUTE_PROPOSAL_SCHEMA_VERSION,
        "capabilities": [
            {
                "capability": AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS.value,
                "requirement": "REQUIRED",
            }
        ],
        "steps": [
            {
                "step_id": "history-1",
                "route_kind": "HISTORICAL_ANSWER",
                "requirement": "REQUIRED",
                "temporal_intent": "HISTORICAL",
                "historical_start_utc": "2026-11-01T00:00:00Z",
                "historical_end_utc": "2026-11-02T00:00:00Z",
            }
        ],
    }
    for body, route_kind in ((decision, "DECISION_RISK"), (historical, "HISTORICAL_ANSWER")):
        opened = {"count": 0}

        def open_tables(opened=opened):
            opened["count"] += 1
            raise AssertionError("aws")

        result = run_local_dev_copilot(
            {**_payload(), "userText": question},
            planner=AnthropicMessagesModelProvider(client=_ModelText(body)),
            specialist_provider=_Specialist([_terminal()]),
            open_tables=open_tables,
            now_epoch=NOW,
        )
        preview = result["developerPreview"]
        assert opened["count"] == 0
        assert preview["routeKinds"] == [route_kind]
        assert "LIVE_OPS_ANSWER" not in preview["routeKinds"]
        assert preview["awsOperations"] == []


def _open_preview_tables():
    bundle, journal, _aircraft = _tables(_row())

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    return open_tables


def test_anthropic_live_ops_answer_decodes_authorizes_and_dispatches():
    bundle, journal, _aircraft = _tables(_row())
    opened = {"count": 0}

    def open_tables():
        opened["count"] += 1
        return (
            bundle,
            journal,
            {
                "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
                "sourceAuthenticity": "NOT_ESTABLISHED",
            },
        )

    result = run_local_dev_copilot(
        _payload(),
        planner=AnthropicMessagesModelProvider(client=_ModelText(_live_answer_model())),
        specialist_provider=_Specialist(_specialist_decisions()),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    preview = result["developerPreview"]
    assert preview["routeStatus"] == "AUTHORIZED_PLAN"
    assert preview["routeKinds"] == ["LIVE_OPS_ANSWER"]
    assert preview["terminalDecision"] is None
    assert preview["specialists"] == ["LIVE_OPS"]
    assert opened["count"] == 1
    assert journal[0]["operation"] == "GetItem"
    assert journal[0]["table"] == "wilvor-dev-aircraft-current-state"
    assert result["evidence"]
    assert result["claimsAdmitted"] is False
    assert result["productionAiActive"] is False


def test_unsupported_and_refusal_do_not_dispatch_live_ops():
    cases = (
        (
            {
                "schema_version": MODEL_DECISION_SCHEMA_VERSION,
                "kind": "UNSUPPORTED",
                "unsupported_reason": "OUT_OF_CATALOG",
            },
            "PLANNER_UNSUPPORTED",
            "UNSUPPORTED:OUT_OF_CATALOG",
        ),
        (
            {
                "schema_version": MODEL_DECISION_SCHEMA_VERSION,
                "kind": "REFUSAL",
                "refusal_code": "OUT_OF_SCOPE",
            },
            "PLANNER_REFUSED",
            "REFUSAL:OUT_OF_SCOPE",
        ),
    )
    for body, status, reason in cases:
        opened = {"count": 0}

        def open_tables(opened=opened):
            opened["count"] += 1
            raise AssertionError("aws")

        class _Terminal:
            def complete(self, _turn):
                return body

        result = run_local_dev_copilot(
            _payload(),
            planner=_Terminal(),
            specialist_provider=_Specialist([]),
            open_tables=open_tables,
            now_epoch=NOW,
        )
        preview = result["developerPreview"]
        assert opened["count"] == 0
        assert preview["routeStatus"] == status
        assert preview["terminalDecision"] == reason
        assert preview["routeKinds"] == []
        assert preview["awsOperations"] == []
        assert result["evidence"] == []


def test_invalid_route_kind_is_rejected_before_a_read():
    body = _live_answer_model()
    body["steps"][0]["route_kind"] = "NOT_A_ROUTE"
    opened = {"count": 0}

    def open_tables():
        opened["count"] += 1
        raise AssertionError("aws")

    class _Invalid:
        def complete(self, _turn):
            return body

    result = run_local_dev_copilot(
        _payload(),
        planner=_Invalid(),
        specialist_provider=_Specialist([]),
        open_tables=open_tables,
        now_epoch=NOW,
    )

    assert opened["count"] == 0
    assert result["developerPreview"]["routeStatus"] == "INVALID_PROPOSAL"
    assert result["developerPreview"]["routeKinds"] == []
    assert result["claimsAdmitted"] is False


class _HazardTable:
    def __init__(self, items):
        self.items = {key: dict(value) for key, value in items.items()}
        self.gets = []
        self.scans = 0

    def get_item(self, **kwargs):
        key = (kwargs.get("Key") or {}).get("hazard_id")
        self.gets.append(key)
        item = self.items.get(key)
        if item is None:
            return {}
        return {"Item": dict(item)}

    def query(self, **kwargs):
        raise AssertionError("hazard query")

    def scan(self, **kwargs):
        self.scans += 1
        raise AssertionError("scan")


def _encounter_row(encounter_id, hazard_id, *, aircraft_id="adb65b", source_version="sv-1"):
    return {
        "encounter_id": encounter_id,
        "aircraft_id": aircraft_id,
        "hazard_id": hazard_id,
        "hazard_source_version": source_version,
        "encounter_state": "CURRENT",
    }


def _hazard_row(hazard_id, *, source_version="sv-1", **overrides):
    row = {
        "hazard_id": hazard_id,
        "source_version": source_version,
        "product_type": "SIGMET",
        "hazard_type": "CONVECTIVE",
        "severity": "MODERATE",
        "status": "ACTIVE",
        "materialization_status": "READY",
        "valid_from_utc": "2026-11-07T18:00:00Z",
        "valid_to_utc": "2026-11-07T22:00:00Z",
        "valid_from_epoch": NOW - 100,
        "valid_to_epoch": NOW + 5000,
        "receipt_time_utc": "2026-11-07T17:30:00Z",
        "geometry_type": "Polygon",
    }
    row.update(overrides)
    return row


def _assert_preview_closed(result):
    assert result["assistantText"] == result["statusText"]
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert result["productionAiActive"] is False
    assert result["standing"]["routeEnabled"] is False
    assert result["standing"]["productionAiActive"] is False
    assert result["standing"]["transport"] == "LOCAL_DEV_PREVIEW"
    assert result["verifiedZeroMinted"] is False
    assert "confirmed geometric" not in result["assistantText"].lower()
    preview = result["developerPreview"]
    assert preview["claimsAdmitted"] is False
    assert preview["notProduction"] is True
    assert preview["sourceAuthenticity"] == "NOT_ESTABLISHED"


def _run_hazards(
    decisions,
    encounters,
    hazards=None,
    *,
    user_text="What weather hazards could affect aircraft adb65b?",
    item=None,
    query_items=None,
    prior_turns=None,
    provider=None,
    encounter_page=None,
):
    aircraft_row = item if item is not None else _row()
    bundle, journal, _aircraft = _tables(aircraft_row)
    hazard_table = _HazardTable(hazards or {})
    bundle.hazards._inner = hazard_table

    def aircraft_query(**kwargs):
        assert kwargs.get("Limit")
        return {"Items": [dict(row) for row in (query_items or [])]}

    def encounter_query(**kwargs):
        assert kwargs.get("Limit")
        if encounter_page is not None:
            return encounter_page(kwargs, encounters)
        return {"Items": [dict(row) for row in encounters]}

    bundle.aircraft._inner.query = aircraft_query
    bundle.encounters._inner.query = encounter_query

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    proposal = MasterRouteProposal(
        user_text=user_text,
        capabilities=_proposal().capabilities,
        steps=_proposal().steps,
    )
    payload = _payload()
    payload["userText"] = user_text
    if prior_turns is not None:
        payload["priorTurns"] = prior_turns
    result = run_local_dev_copilot(
        payload,
        planner=_Planner(proposal, expected=user_text),
        specialist_provider=provider or _Specialist(decisions),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    return result, journal, hazard_table


def _hazard_sequence(*extra):
    return [_aircraft_call(), _encounter_call(), *extra, _terminal()]


def _callsign_call(callsign):
    return LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="find_aircraft_by_callsign",
                arguments={"callsign": callsign},
            ),
        ),
    )


class _BudgetAfter:
    def __init__(self, decisions):
        self._left = list(decisions)

    def complete(self, _turn):
        if self._left:
            return self._left.pop(0)
        raise LocalDevModelError("anthropic_call_budget_exceeded")


_AA7093 = (
    "Investigate the current weather-hazard encounter candidates for aircraft AA7093. "
    "Retrieve the linked hazard records, show their types, severity, validity periods, "
    "and source versions, and identify any missing, mismatched, or unevaluated relationships."
)


def _callsign_indexes(journal):
    return [
        item for item in journal
        if item.get("indexName") == "callsign-position_time_epoch-index"
    ]


def test_explicit_icao24_is_not_a_callsign_and_the_investigation_proceeds():
    assert named_aircraft_id(_AA7093) == "aa7093"
    assert named_aircraft_id("callsign AA7093") == "aa7093"
    assert named_aircraft_ids("callsign SWA2015") == ()
    result, journal, hazards = _run_hazards(
        [],
        [_encounter_row("enc-aa", "haz-aa", aircraft_id="aa7093", source_version="sv-aa")],
        {"haz-aa": _hazard_row("haz-aa", source_version="sv-aa")},
        user_text=_AA7093,
        item=_row(aircraft_id="aa7093", callsign="N7093"),
        provider=_BudgetAfter([_callsign_call("AA7093"), _callsign_call("aa7093"), _callsign_call("AA7093")]),
    )
    preview = result["developerPreview"]
    assert preview["toolResults"][0]["toolName"] == "find_aircraft_by_callsign"
    assert preview["toolResults"][0]["recordState"] == "REJECTED"
    assert sum("duplicate_tool_call" in item["limitations"] for item in preview["toolResults"]) == 2
    assert _callsign_indexes(journal) == []
    assert journal[0]["operation"] == "GetItem"
    assert journal[0]["table"] == "wilvor-dev-aircraft-current-state"
    assert any(
        item["operation"] == "Query" and item["indexName"] == "aircraft_id-detected_at_epoch-index"
        for item in journal
    )
    aircraft_reads = [
        item for item in preview["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context" and item["recordState"] == "PRESENT"
    ]
    assert [item["aircraftId"] for item in aircraft_reads] == ["aa7093"]
    encounters = [
        item for item in preview["toolResults"]
        if item["toolName"] == "search_current_encounters"
    ]
    assert len(encounters) == 1
    assert encounters[0]["aircraftId"] == "aa7093"
    enrichment = preview["hazardEnrichment"]
    assert enrichment["enrichedCount"] == 1
    assert enrichment["hazards"][0]["hazardId"] == "haz-aa"
    assert enrichment["hazards"][0]["hazardType"] == "CONVECTIVE"
    assert enrichment["hazards"][0]["severity"] == "MODERATE"
    assert enrichment["hazards"][0]["relationshipState"] == "VERSION_MATCHED"
    assert enrichment["geometryStatus"] == "NOT_EVALUATED"
    assert hazards.gets == ["haz-aa"]
    assert "PROVIDER_FAILED" not in preview["answer"]
    assert "BUDGET_EXHAUSTED" in preview["answer"]
    assert "anthropic_call_budget_exceeded" in preview["answer"]
    assert "not a provider transport failure" in preview["answer"]
    assert "Live Ops failure reason: MODEL_TURNS." in preview["answer"]
    assert all(item["operation"] != "Scan" for item in journal)
    _assert_preview_closed(result)


def test_missing_explicit_aircraft_is_a_missing_record_after_getitem():
    result, journal, _aircraft = _run_specialist(
        [_callsign_call("AA7093"), _terminal()],
        item=None,
        user_text=_AA7093,
    )
    answer = result["developerPreview"]["answer"]
    assert _callsign_indexes(journal) == []
    assert journal[0]["operation"] == "GetItem"
    assert result["developerPreview"]["toolResults"][0]["recordState"] == "REJECTED"
    present_or_missing = [
        item for item in result["developerPreview"]["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context"
    ]
    assert present_or_missing[-1]["recordState"] == "MISSING"
    assert present_or_missing[-1]["aircraftId"] == "aa7093"
    assert "The record is missing" in answer
    assert "Selector validation rejected" in answer
    assert "not a missing aircraft record" in answer
    assert "hazardEnrichment" not in result["developerPreview"]


def test_zero_encounters_for_an_explicit_aircraft_do_not_repeat_the_lookup():
    result, journal, _aircraft = _run_specialist(
        [_callsign_call("AA7093"), _terminal()],
        item=_row(aircraft_id="aa7093"),
        user_text=_AA7093,
    )
    preview = result["developerPreview"]
    assert _callsign_indexes(journal) == []
    assert sum(item.get("indexName") == "aircraft_id-detected_at_epoch-index" for item in journal) == 1
    assert "no encounter rows" in preview["answer"]
    assert preview["hazardEnrichment"]["candidateCount"] == 0
    assert preview["hazardEnrichment"]["enrichedCount"] == 0
    assert "does not mean the aircraft is clear of hazards" in preview["answer"] or (
        "does not mean the aircraft is clear of hazards" in preview["answer"]
    )


def test_conflicting_model_aircraft_id_does_not_replace_aa7093():
    result, journal, aircraft = _run_specialist(
        [_aircraft_call("c0ffee"), _callsign_call("UAL123"), _terminal()],
        item=_row(aircraft_id="aa7093"),
        user_text=_AA7093,
    )
    assert aircraft.keys == [{"aircraft_id": "aa7093"}, {"aircraft_id": "aa7093"}]
    assert _callsign_indexes(journal) == []
    assert result["developerPreview"]["toolErrors"][:2] == [
        "model_selector_rejected",
        "model_selector_rejected",
    ]
    present = [
        item for item in result["developerPreview"]["toolResults"]
        if item["recordState"] == "PRESENT"
    ]
    assert [item["aircraftId"] for item in present] == ["aa7093"]


def test_repeated_genuine_callsign_lookup_queries_once():
    user_text = "Can you give information about callsign SWA2015?"
    result, journal, _aircraft = _run_specialist(
        [_callsign_call("SWA2015"), _callsign_call("swa2015"), _callsign_call("SWA2015"), _terminal()],
        item=_row(callsign="SWA2015"),
        user_text=user_text,
        query_items=[_row(callsign="SWA2015")],
    )
    assert len(_callsign_indexes(journal)) == 1
    assert "No additional DynamoDB query was issued." in result["developerPreview"]["answer"]
    assert result["developerPreview"]["toolResults"][0]["toolName"] == "find_aircraft_by_callsign"
    assert result["developerPreview"]["toolResults"][0]["recordState"] != "REJECTED"


def test_local_model_call_budget_is_not_a_provider_failure():
    result, journal, _aircraft = _run_specialist(
        [],
        user_text="What is the current operational picture?",
        provider=_BudgetAfter([]),
    )
    answer = result["developerPreview"]["answer"]
    assert journal == []
    assert "PROVIDER_FAILED" not in answer
    assert "BUDGET_EXHAUSTED" in answer
    assert "anthropic_call_budget_exceeded" in answer
    assert "Live Ops failure reason: MODEL_TURNS." in answer
    assert "not a provider transport failure" in answer


def test_transport_provider_error_stays_provider_failed():
    class _Down:
        def complete(self, _turn):
            raise LiveOpsProviderError(LiveOpsProviderFailureKind.TRANSPORT_OR_API)

    result, journal, _aircraft = _run_specialist(
        [],
        user_text="What is the current operational picture?",
        provider=_Down(),
    )
    answer = result["developerPreview"]["answer"]
    assert journal == []
    assert "PROVIDER_FAILED" in answer
    assert "Live Ops failure reason: TRANSPORT_OR_API." in answer
    assert "anthropic_call_budget_exceeded" not in answer


def test_one_aircraft_one_candidate_enriches_one_hazard():
    result, journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1")},
    )
    preview = result["developerPreview"]
    enrichment = preview["hazardEnrichment"]
    assert enrichment["candidateCount"] == 1
    assert enrichment["distinctHazardCount"] == 1
    assert enrichment["enrichedCount"] == 1
    assert enrichment["omittedCount"] == 0
    assert enrichment["geometryStatus"] == "NOT_EVALUATED"
    card = enrichment["hazards"][0]
    assert card["hazardId"] == "haz-1"
    assert card["encounterId"] == "enc-1"
    assert card["aircraftId"] == "adb65b"
    assert card["relationshipState"] == "VERSION_MATCHED"
    assert card["currentness"] == "CURRENT"
    assert card["productType"] == "SIGMET"
    assert card["hazardType"] == "CONVECTIVE"
    assert card["severity"] == "MODERATE"
    assert card["lifecycleStatus"] == "ACTIVE"
    assert card["encounterSelectedSourceVersion"] == "sv-1"
    assert card["observedSourceVersion"] == "sv-1"
    assert card["geometryStatus"] == "NOT_EVALUATED"
    assert card["sourceTable"] == "wilvor-dev-active-hazards"
    assert "GEOMETRY_NOT_EVALUATED" in card["limitations"]
    assert "NOT_A_CONFIRMED_OPERATIONAL_IMPACT" in card["limitations"]
    assert hazards.gets == ["haz-1"]
    assert hazards.scans == 0
    assert all(item["operation"] != "Scan" for item in journal)
    assert any(
        item["operation"] == "GetItem" and item["table"] == "wilvor-dev-active-hazards"
        for item in journal
    )
    assert "Geometry intersection was not evaluated" in preview["answer"]
    _assert_preview_closed(result)


def test_three_candidates_enrich_three_hazards_in_order():
    rows = [
        _encounter_row("enc-c", "haz-c"),
        _encounter_row("enc-a", "haz-a"),
        _encounter_row("enc-b", "haz-b"),
    ]
    stored = {hazard: _hazard_row(hazard) for hazard in ("haz-a", "haz-b", "haz-c")}
    result, _journal, hazards = _run_hazards(_hazard_sequence(), rows, stored)
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 3
    assert [card["hazardId"] for card in enrichment["hazards"]] == ["haz-a", "haz-b", "haz-c"]
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert enrichment["truncated"] is False
    _assert_preview_closed(result)


def test_duplicate_hazard_ids_are_read_once():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [
            _encounter_row("enc-2", "haz-1"),
            _encounter_row("enc-1", "haz-1"),
        ],
        {"haz-1": _hazard_row("haz-1")},
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["candidateCount"] == 2
    assert enrichment["distinctHazardCount"] == 1
    assert enrichment["enrichedCount"] == 1
    assert enrichment["hazards"][0]["encounterIds"] == ["enc-1", "enc-2"]
    assert hazards.gets == ["haz-1"]


def test_more_than_three_distinct_hazards_are_truncated_in_order():
    rows = [_encounter_row(f"enc-{name}", name) for name in ("haz-d", "haz-b", "haz-a", "haz-c")]
    stored = {name: _hazard_row(name) for name in ("haz-a", "haz-b", "haz-c", "haz-d")}
    result, _journal, hazards = _run_hazards(_hazard_sequence(), rows, stored)
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert [card["hazardId"] for card in enrichment["hazards"]] == ["haz-a", "haz-b", "haz-c"]
    assert enrichment["omittedCount"] == 1
    assert enrichment["omittedHazardIds"] == ["haz-d"]
    assert enrichment["truncated"] is True
    assert enrichment["budgetExhausted"] is False
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert "investigation is incomplete" in result["developerPreview"]["answer"]
    _assert_preview_closed(result)


def test_zero_encounter_candidates_are_not_a_hazard_free_aircraft():
    result, _journal, hazards = _run_hazards(_hazard_sequence(), [])
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["candidateCount"] == 0
    assert enrichment["hazards"] == []
    assert hazards.gets == []
    answer = result["developerPreview"]["answer"]
    assert "clear of hazards" in answer or "free from hazards" in answer
    assert "does not mean the aircraft is free from hazards" in answer or "clear of hazards" in answer
    _assert_preview_closed(result)


def test_missing_hazard_record_is_not_replaced():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "HAZARD_MISSING"
    assert card["productType"] is None
    assert card["severity"] is None
    assert card["observedSourceVersion"] is None
    assert card["attributesBelongToSelectedVersion"] is False
    assert hazards.gets == ["haz-1"]
    assert "was not replaced" in result["developerPreview"]["answer"]


def test_source_version_mismatch_keeps_the_selected_version():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1", source_version="sv-selected")],
        {"haz-1": _hazard_row("haz-1", source_version="sv-observed")},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "VERSION_MISMATCH"
    assert card["encounterSelectedSourceVersion"] == "sv-selected"
    assert card["observedSourceVersion"] == "sv-observed"
    assert card["productType"] is None
    assert card["severity"] is None
    assert card["lifecycleStatus"] is None
    assert card["currentness"] == "NOT_EVALUATED"
    assert card["attributesBelongToSelectedVersion"] is False
    assert hazards.gets == ["haz-1"]
    assert "was not replaced" in result["developerPreview"]["answer"]


def test_expired_hazard_is_not_treated_as_current():
    result, _journal, _hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {
            "haz-1": _hazard_row(
                "haz-1",
                status="ACTIVE",
                materialization_status="READY",
                valid_to_epoch=NOW - 5,
                valid_to_utc="2026-11-07T17:00:00Z",
            )
        },
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "VERSION_MATCHED"
    assert card["lifecycleStatus"] == "ACTIVE"
    assert card["currentness"] == "NOT_CURRENT"
    assert "HAZARD_NOT_CURRENT" in card["limitations"]
    assert "Active status alone was not treated as currentness" in result["developerPreview"]["answer"]


def test_missing_selected_source_version_does_not_adopt_the_fetched_version():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1", source_version="")],
        {"haz-1": _hazard_row("haz-1", source_version="sv-fetched")},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "SOURCE_VERSION_MISSING"
    assert card["encounterSelectedSourceVersion"] is None
    assert card["observedSourceVersion"] == "sv-fetched"
    assert card["productType"] is None
    assert card["attributesBelongToSelectedVersion"] is False
    assert hazards.gets == ["haz-1"]


def test_candidate_for_a_different_aircraft_is_not_enriched():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [
            _encounter_row("enc-1", "haz-1", aircraft_id="adb65b"),
            _encounter_row("enc-9", "haz-foreign", aircraft_id="ffffff"),
        ],
        {
            "haz-1": _hazard_row("haz-1"),
            "haz-foreign": _hazard_row("haz-foreign"),
        },
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["crossAircraftCandidateCount"] == 1
    assert [card["hazardId"] for card in enrichment["hazards"]] == ["haz-1"]
    assert hazards.gets == ["haz-1"]


def test_model_unrelated_hazard_lookup_is_refused():
    unrelated = LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="get_hazard_operational_context",
                arguments={"hazard_id": "haz-other"},
            ),
        ),
    )
    result, journal, hazards = _run_hazards(
        _hazard_sequence(unrelated),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1"), "haz-other": _hazard_row("haz-other")},
    )
    assert hazards.gets == ["haz-1"]
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 1
    assert "BUDGET_EXHAUSTED" not in result["developerPreview"]["answer"]
    assert all(item["operation"] != "Scan" for item in journal)
    assert result["developerPreview"]["hazardEnrichment"]["hazards"][0]["hazardId"] == "haz-1"


def test_callsign_lookup_then_enriches_the_resolved_aircraft():
    user_text = "Investigate weather hazards associated with KOW206."
    aircraft = _row(aircraft_id="a1a89a", callsign="KOW206")
    result, _journal, hazards = _run_hazards(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="find_aircraft_by_callsign",
                        arguments={"callsign": "KOW206"},
                    ),
                ),
            ),
            _aircraft_call("a1a89a"),
            _encounter_call("a1a89a"),
            _terminal(),
        ],
        [_encounter_row("enc-1", "haz-1", aircraft_id="a1a89a")],
        {"haz-1": _hazard_row("haz-1")},
        user_text=user_text,
        item=aircraft,
        query_items=[aircraft],
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["ambiguousCallsign"] is False
    assert enrichment["aircraftId"] == "a1a89a"
    assert enrichment["hazards"][0]["aircraftId"] == "a1a89a"
    assert hazards.gets == ["haz-1"]
    _assert_preview_closed(result)


def test_ambiguous_callsign_does_not_select_an_aircraft():
    user_text = "Investigate weather hazards associated with KOW206."
    first = _row(aircraft_id="a1a89a", callsign="KOW206")
    second = _row(aircraft_id="b2b2b2", callsign="KOW206")
    result, _journal, hazards = _run_hazards(
        [
            LiveOpsModelDecision(
                kind=LiveOpsModelDecisionKind.TOOL_CALLS,
                tool_calls=(
                    ProposedToolCall(
                        name="find_aircraft_by_callsign",
                        arguments={"callsign": "KOW206"},
                    ),
                ),
            ),
            _aircraft_call("a1a89a"),
            _encounter_call("a1a89a"),
            _terminal(),
        ],
        [_encounter_row("enc-1", "haz-1", aircraft_id="a1a89a")],
        {"haz-1": _hazard_row("haz-1")},
        user_text=user_text,
        item=first,
        query_items=[first, second],
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["ambiguousCallsign"] is True
    assert enrichment["hazards"] == []
    assert enrichment["aircraftId"] is None
    assert hazards.gets == []
    assert "No aircraft was selected" in result["developerPreview"]["answer"]


def test_singular_hazard_question_does_not_guess():
    rows = [_encounter_row(f"enc-{name}", name) for name in ("haz-a", "haz-b")]
    stored = {name: _hazard_row(name) for name in ("haz-a", "haz-b")}
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        rows,
        stored,
        user_text="Tell me more about the hazard linked to aircraft adb65b.",
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["ambiguousHazard"] is True
    assert enrichment["hazards"] == []
    assert hazards.gets == []


def test_unique_hazard_question_uses_the_single_candidate():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1")},
        user_text="Tell me more about the hazard linked to aircraft adb65b.",
    )
    assert hazards.gets == ["haz-1"]
    assert result["developerPreview"]["hazardEnrichment"]["hazards"][0]["hazardId"] == "haz-1"


def test_prior_turn_selects_only_a_unique_named_hazard():
    rows = [_encounter_row(f"enc-{name}", name) for name in ("haz-a", "haz-b")]
    stored = {name: _hazard_row(name) for name in ("haz-a", "haz-b")}
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        rows,
        stored,
        user_text="Tell me more about the hazard linked to aircraft adb65b.",
        prior_turns=[{"role": "user", "text": "The stored candidate is hazard haz-b."}],
    )
    assert hazards.gets == ["haz-b"]
    assert result["developerPreview"]["hazardEnrichment"]["hazards"][0]["hazardId"] == "haz-b"


def test_explicit_hazard_outside_the_candidates_is_not_read():
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1"), "haz-other": _hazard_row("haz-other")},
        user_text="Tell me more about hazard haz-other for aircraft adb65b.",
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["ungroundedHazard"] is True
    assert enrichment["hazards"] == []
    assert hazards.gets == []


def test_missing_or_invalid_geometry_stays_not_evaluated():
    result, _journal, _hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1", geometry_type="not-a-geometry")},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["geometryStatus"] == "NOT_EVALUATED"
    assert card["relationshipState"] == "VERSION_MATCHED"
    assert "geometryType" not in card
    assert "intersection confirmed" not in result["assistantText"].lower()
    assert "Geometry intersection was not evaluated" in result["developerPreview"]["answer"]


def test_hazard_read_authorization_refusal_does_not_invent_a_hazard(monkeypatch):
    import wilvor_ai.sprint4_live_ops_tools as tools

    real = tools.authorize_live_ops_tool

    def deny(binding, **kwargs):
        if kwargs.get("tool_name") == "get_hazard_operational_context":
            raise ContractValidationError("resource_not_allowlisted")
        return real(binding, **kwargs)

    monkeypatch.setattr(tools, "authorize_live_ops_tool", deny)
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": _hazard_row("haz-1")},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "READ_REFUSED"
    assert card["productType"] is None
    assert card["severity"] is None
    assert hazards.gets == []
    _assert_preview_closed(result)


def test_hazard_enrichment_stops_when_the_read_budget_is_exhausted(monkeypatch):
    monkeypatch.setattr(
        "wilvor_ai.local_dev_copilot._LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS",
        2,
    )
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1"), _encounter_row("enc-2", "haz-2")],
        {"haz-1": _hazard_row("haz-1"), "haz-2": _hazard_row("haz-2")},
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["budgetExhausted"] is True
    assert enrichment["hazards"] == []
    assert enrichment["omittedCount"] == 2
    assert enrichment["omittedHazardIds"] == ["haz-1", "haz-2"]
    assert hazards.gets == []
    answer = result["developerPreview"]["answer"]
    assert "read budget was exhausted" in answer
    assert "Two encounter candidates were retrieved, but their related hazard records were not evaluated." in answer
    assert "No encounter candidates were returned" not in answer
    _assert_preview_closed(result)


def test_provider_failure_does_not_enrich_hazards():
    class _Down:
        def complete(self, _turn):
            raise LiveOpsProviderError(LiveOpsProviderFailureKind.TRANSPORT_OR_API)

    bundle, journal, _aircraft = _tables(_row())
    hazard_table = _HazardTable({"haz-1": _hazard_row("haz-1")})
    bundle.hazards._inner = hazard_table

    def open_tables():
        return bundle, journal, {
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
        }

    result = run_local_dev_copilot(
        _payload(),
        planner=_Planner(_proposal()),
        specialist_provider=_Down(),
        open_tables=open_tables,
        now_epoch=NOW,
    )
    assert "PROVIDER_FAILED" in result["developerPreview"]["answer"]
    assert "hazardEnrichment" not in result["developerPreview"]
    assert hazard_table.gets == []
    assert journal == []
    _assert_preview_closed(result)


def test_fetched_hazard_identity_must_match_the_candidate():
    row = _hazard_row("haz-other")
    result, _journal, hazards = _run_hazards(
        _hazard_sequence(),
        [_encounter_row("enc-1", "haz-1")],
        {"haz-1": row},
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "IDENTITY_MISMATCH"
    assert card["hazardId"] == "haz-1"
    assert card["productType"] is None
    assert card["observedSourceVersion"] is None
    assert hazards.gets == ["haz-1"]


_AAADF8 = (
    "Investigate the current weather-hazard encounter candidates for aircraft AAADF8. "
    "Retrieve the linked hazard records, show their types, severity, validity periods, "
    "and source versions, and identify any missing, mismatched, or unevaluated relationships."
)


def _aaadf8_rows(*pairs):
    chosen = pairs or (("enc-c", "haz-c", "sv-c"), ("enc-a", "haz-a", "sv-a"), ("enc-b", "haz-b", "sv-b"))
    return [
        _encounter_row(encounter_id, hazard_id, aircraft_id="aaadf8", source_version=version)
        for encounter_id, hazard_id, version in chosen
    ]


def _aaadf8_stored(rows):
    return {
        row["hazard_id"]: _hazard_row(row["hazard_id"], source_version=row["hazard_source_version"])
        for row in rows
    }


def _search_result(data):
    from wilvor_ai.contracts import TemporalScope, ToolResult, ToolResultStatus

    return ToolResult(
        tool_name="search_current_encounters",
        tool_call_id="search-aaadf8",
        status=ToolResultStatus.UNKNOWN,
        temporal_scope=TemporalScope.CURRENT,
        data=data,
        evidence=(),
        as_of_utc="2026-11-07T21:00:00Z",
        limitations=("OPERATIONALLY_UNEVALUATED_PRESENT",),
    )


def _enrich_search(data, hazards):
    from wilvor_ai.local_dev_copilot import _enrich_related_hazards

    bundle, _journal, _aircraft = _tables(_row(aircraft_id="aaadf8", callsign="SWA2030"))
    hazard_table = _HazardTable(hazards)
    bundle.hazards._inner = hazard_table
    summary = _enrich_related_hazards(
        tables=bundle,
        executed=[_search_result(data)],
        user_text=_AAADF8,
        prior_texts=[],
        named_aircraft="aaadf8",
        selector_ambiguous=False,
        now_epoch=NOW,
        correlation_id="aaadf8",
    )
    return summary, hazard_table


def test_aaadf8_three_candidates_enrich_three_linked_hazards():
    rows = _aaadf8_rows()
    stored = _aaadf8_stored(rows)
    result, journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        stored,
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    preview = result["developerPreview"]
    enrichment = preview["hazardEnrichment"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    assert encounter["status"] == "PARTIAL"
    assert encounter["encounterCandidateCount"] == 3
    assert encounter["evaluatedEncounterCount"] == 0
    assert encounter["unevaluatedEncounterCount"] == 3
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 3
    assert [card["hazardId"] for card in enrichment["hazards"]] == ["haz-a", "haz-b", "haz-c"]
    assert [card["relationshipState"] for card in enrichment["hazards"]] == ["VERSION_MATCHED"] * 3
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    answer = preview["answer"]
    assert "returned 3 encounter candidates" in answer
    assert "Operationally unevaluated candidates: 3" in answer
    assert "Hazard enrichment completed: 3" in answer
    assert "No encounter candidates were returned" not in answer
    assert "confirmed geometric" not in answer.lower()
    assert all(item["operation"] != "Scan" for item in journal)
    assert _callsign_indexes(journal) == []
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 3
    assert {item["table"] for item in journal} <= {
        "wilvor-dev-aircraft-current-state",
        "wilvor-dev-aircraft-hazard-encounter",
        "wilvor-dev-active-hazards",
        "wilvor-dev-aircraft-state-projection",
    }
    _assert_preview_closed(result)


def test_operationally_unevaluated_candidates_are_enriched_without_confirmed_encounters():
    data = {
        "aircraft_id": "aaadf8",
        "encounter_count": 0,
        "encounters": [],
        "operationally_unevaluated": [
            {
                "encounter_id": "enc-b",
                "aircraft_id": "",
                "hazard_id": "haz-b",
                "selected_source_version": "sv-b",
            },
            {
                "encounter_id": "enc-a",
                "aircraft_id": "AAADF8",
                "hazard_id": "haz-a",
                "selected_source_version": "sv-a",
            },
        ],
    }
    summary, hazards = _enrich_search(
        data,
        {
            "haz-a": _hazard_row("haz-a", source_version="sv-a"),
            "haz-b": _hazard_row("haz-b", source_version="sv-b"),
        },
    )
    assert summary["candidateCount"] == 2
    assert summary["enrichedCount"] == 2
    assert [card["hazardId"] for card in summary["hazards"]] == ["haz-a", "haz-b"]
    assert [card["aircraftId"] for card in summary["hazards"]] == ["aaadf8", "aaadf8"]
    assert hazards.gets == ["haz-a", "haz-b"]


def test_confirmed_encounter_rows_use_source_version_and_reach_enrichment():
    summary, hazards = _enrich_search(
        {
            "aircraft_id": "aaadf8",
            "encounter_count": 1,
            "encounters": [
                {
                    "hazard_id": "haz-a",
                    "source_version": "sv-a",
                    "encounter_id": "enc-a",
                    "aircraft_id": "aaadf8",
                }
            ],
            "operationally_unevaluated": [],
        },
        {"haz-a": _hazard_row("haz-a", source_version="sv-a")},
    )
    assert summary["candidateCount"] == 1
    assert summary["enrichedCount"] == 1
    assert summary["hazards"][0]["relationshipState"] == "VERSION_MATCHED"
    assert summary["hazards"][0]["encounterSelectedSourceVersion"] == "sv-a"
    assert hazards.gets == ["haz-a"]


def test_duplicate_hazard_ids_across_collections_are_read_once():
    summary, hazards = _enrich_search(
        {
            "aircraft_id": "aaadf8",
            "encounters": [
                {
                    "hazard_id": "haz-a",
                    "source_version": "sv-a",
                    "encounter_id": "enc-a",
                    "aircraft_id": "aaadf8",
                }
            ],
            "operationally_unevaluated": [
                {
                    "encounter_id": "enc-a",
                    "aircraft_id": "aaadf8",
                    "hazard_id": "haz-a",
                    "selected_source_version": "sv-a",
                },
                {
                    "encounter_id": "enc-b",
                    "aircraft_id": "aaadf8",
                    "hazard_id": "haz-a",
                    "selected_source_version": "sv-a",
                },
            ],
        },
        {"haz-a": _hazard_row("haz-a", source_version="sv-a")},
    )
    assert summary["candidateCount"] == 2
    assert summary["distinctHazardCount"] == 1
    assert summary["enrichedCount"] == 1
    assert summary["hazards"][0]["encounterIds"] == ["enc-a", "enc-b"]
    assert hazards.gets == ["haz-a"]


def test_aaadf8_missing_hazard_is_counted_and_not_replaced():
    rows = _aaadf8_rows(("enc-a", "haz-missing", "sv-a"))
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        {},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    answer = result["developerPreview"]["answer"]
    assert card["relationshipState"] == "HAZARD_MISSING"
    assert card["hazardType"] is None
    assert hazards.gets == ["haz-missing"]
    assert "Missing or mismatched hazards: 1" in answer
    assert "No encounter candidates were returned" not in answer


def test_aaadf8_source_version_mismatch_keeps_the_selected_version():
    rows = _aaadf8_rows(("enc-a", "haz-a", "sv-selected"))
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        {"haz-a": _hazard_row("haz-a", source_version="sv-observed")},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    answer = result["developerPreview"]["answer"]
    assert card["relationshipState"] == "VERSION_MISMATCH"
    assert card["encounterSelectedSourceVersion"] == "sv-selected"
    assert card["observedSourceVersion"] == "sv-observed"
    assert card["hazardType"] is None
    assert card["severity"] is None
    assert hazards.gets == ["haz-a"]
    assert "Missing or mismatched hazards: 1" in answer
    assert "was not replaced" in answer


def test_more_than_three_hazards_leave_the_rest_unenriched():
    names = ("haz-d", "haz-b", "haz-a", "haz-c", "haz-e")
    rows = [_encounter_row(f"enc-{name}", name, aircraft_id="aaadf8", source_version=name) for name in names]
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        {name: _hazard_row(name, source_version=name) for name in names},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    answer = result["developerPreview"]["answer"]
    assert enrichment["candidateCount"] == 5
    assert enrichment["enrichedCount"] == 3
    assert enrichment["omittedHazardIds"] == ["haz-d", "haz-e"]
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert "Encounter candidates retrieved: 5" in answer
    assert "Hazards not enriched due to limits: 2" in answer
    assert "No encounter candidates were returned" not in answer


def test_no_encounter_candidates_are_not_reported_as_retrieved():
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        [],
        {},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    answer = result["developerPreview"]["answer"]
    assert result["developerPreview"]["hazardEnrichment"]["candidateCount"] == 0
    assert hazards.gets == []
    assert "No encounter candidates were returned" in answer
    assert "were retrieved, but" not in answer


def test_shared_budget_is_exactly_enough_for_three_hazard_reads(monkeypatch):
    from wilvor_ai.local_dev_copilot import (
        _LOCAL_PREVIEW_MAX_MODEL_TURNS,
        _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS,
    )
    from wilvor_ai.live_ops_public_contracts import LIVE_OPS_MAX_TOOL_CALLS

    assert _LOCAL_PREVIEW_MAX_MODEL_TURNS == LIVE_OPS_MAX_MODEL_TURNS == 4
    assert _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS == LIVE_OPS_MAX_TOOL_CALLS == 6
    monkeypatch.setattr(
        "wilvor_ai.local_dev_copilot._LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS",
        5,
    )
    rows = _aaadf8_rows()
    result, journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        _aaadf8_stored(rows),
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    assert enrichment["enrichedCount"] == 3
    assert enrichment["budgetExhausted"] is False
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 3
    assert all(item["operation"] != "Scan" for item in journal)


def test_budget_exhausted_before_every_hazard_keeps_the_candidate_count(monkeypatch):
    monkeypatch.setattr(
        "wilvor_ai.local_dev_copilot._LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS",
        4,
    )
    rows = _aaadf8_rows()
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        rows,
        _aaadf8_stored(rows),
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    answer = result["developerPreview"]["answer"]
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 2
    assert enrichment["budgetExhausted"] is True
    assert enrichment["omittedHazardIds"] == ["haz-c"]
    assert hazards.gets == ["haz-a", "haz-b"]
    assert "returned 3 encounter candidates" in answer
    assert "Hazards not read: haz-c." in answer
    assert "No encounter candidates were returned" not in answer


def test_tool_call_budget_still_enriches_retrieved_candidates():
    rows = _aaadf8_rows()
    result, journal, hazards = _run_hazards(
        [
            _aircraft_call("aaadf8"),
            _encounter_call("aaadf8"),
            _callsign_call("SWA2030"),
            _aircraft_call("aaadf8"),
        ],
        rows,
        _aaadf8_stored(rows),
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
    )
    preview = result["developerPreview"]
    answer = preview["answer"]
    assert "BUDGET_EXHAUSTED" not in answer
    assert "TOOL_CALLS" not in answer
    assert "Scoped retrieval is complete." in answer
    assert _callsign_indexes(journal) == []
    assert preview["hazardEnrichment"]["candidateCount"] == 3
    assert preview["hazardEnrichment"]["enrichedCount"] == 3
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert "No encounter candidates were returned" not in answer
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 3


def test_position_timestamp_is_projected_from_offset_or_epoch_and_omitted_when_absent():
    from wilvor_operational.observed import epoch_to_utc_z

    offset = _run_specialist(
        [_aircraft_call(), _terminal()],
        item=_row(position_time_utc="2026-11-07T20:59:00+00:00"),
    )
    offset_tool = next(
        item for item in offset[0]["developerPreview"]["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context"
    )
    assert offset_tool["positionTimeUtc"] == "2026-11-07T20:59:00Z"
    assert "Stored position time: 2026-11-07T20:59:00Z." in offset[0]["developerPreview"]["answer"]
    assert "Source freshness is not established." in offset[0]["developerPreview"]["answer"]

    epoch_only = _row()
    epoch_only.pop("position_time_utc")
    epoch_result = _run_specialist([_aircraft_call(), _terminal()], item=epoch_only)
    epoch_tool = next(
        item for item in epoch_result[0]["developerPreview"]["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context"
    )
    assert epoch_tool["positionTimeUtc"] == epoch_to_utc_z(NOW - 30)

    absent = _row()
    absent.pop("position_time_utc")
    absent.pop("position_time_epoch")
    absent_result = _run_specialist([_aircraft_call(), _terminal()], item=absent)
    absent_tool = next(
        item for item in absent_result[0]["developerPreview"]["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context"
    )
    assert absent_tool["positionTimeUtc"] is None
    assert "Stored position time:" not in absent_result[0]["developerPreview"]["answer"]


_AC66DC = (
    "Investigate the current weather-hazard encounter candidates for aircraft AC66DC. "
    "Retrieve the linked hazard records, show their types, severity, validity periods, "
    "and source versions, and identify any missing, mismatched, or unevaluated relationships."
)


def _extra_tool_proposals(aircraft_id):
    return [
        _aircraft_call(aircraft_id),
        _encounter_call(aircraft_id),
        _aircraft_call(aircraft_id),
        _encounter_call(aircraft_id),
        _callsign_call("N899B"),
    ]


def test_zero_encounter_candidates_complete_without_budget_exhaustion():
    result, journal, hazards = _run_hazards(
        _extra_tool_proposals("ac66dc"),
        [],
        {},
        user_text=_AC66DC,
        item=_row(aircraft_id="ac66dc", callsign="N899B"),
    )
    preview = result["developerPreview"]
    answer = preview["answer"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    assert encounter["encounterCandidateCount"] == 0
    assert preview["hazardEnrichment"]["candidateCount"] == 0
    assert preview["hazardEnrichment"]["enrichedCount"] == 0
    assert hazards.gets == []
    assert "BUDGET_EXHAUSTED" not in answer
    assert "TOOL_CALLS" not in answer
    assert "Scoped retrieval is complete." in answer
    assert "does not mean the aircraft is free from hazards" in answer or "clear of hazards" in answer
    assert "hazard-free" not in answer.lower()
    assert sum(item["toolName"] == "search_current_encounters" for item in preview["toolResults"]) == 1
    assert _callsign_indexes(journal) == []
    assert all(item["operation"] != "Scan" for item in journal)
    _assert_preview_closed(result)


def test_repeated_proposals_still_enrich_three_linked_hazards():
    rows = [
        _encounter_row("enc-c", "haz-c", aircraft_id="ac66dc", source_version="sv-c"),
        _encounter_row("enc-a", "haz-a", aircraft_id="ac66dc", source_version="sv-a"),
        _encounter_row("enc-b", "haz-b", aircraft_id="ac66dc", source_version="sv-b"),
    ]
    stored = {row["hazard_id"]: _hazard_row(row["hazard_id"], source_version=row["hazard_source_version"]) for row in rows}
    result, journal, hazards = _run_hazards(
        _extra_tool_proposals("ac66dc"),
        rows,
        stored,
        user_text=_AC66DC,
        item=_row(aircraft_id="ac66dc", callsign="N899B"),
    )
    preview = result["developerPreview"]
    answer = preview["answer"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    enrichment = preview["hazardEnrichment"]
    assert encounter["status"] == "PARTIAL"
    assert encounter["encounterCandidateCount"] == 3
    assert encounter["unevaluatedEncounterCount"] == 3
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 3
    assert hazards.gets == ["haz-a", "haz-b", "haz-c"]
    assert "returned 3 encounter candidates" in answer
    assert "Hazard enrichment completed: 3" in answer
    assert "No encounter candidates were returned" not in answer
    assert "BUDGET_EXHAUSTED" not in answer
    assert "TOOL_CALLS" not in answer
    assert "Scoped retrieval is complete." in answer
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 3
    assert _callsign_indexes(journal) == []
    _assert_preview_closed(result)


def test_genuine_read_budget_exhaustion_names_the_skipped_hazard(monkeypatch):
    monkeypatch.setattr(
        "wilvor_ai.local_dev_copilot._LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS",
        4,
    )
    rows = [
        _encounter_row("enc-c", "haz-c", aircraft_id="ac66dc", source_version="sv-c"),
        _encounter_row("enc-a", "haz-a", aircraft_id="ac66dc", source_version="sv-a"),
        _encounter_row("enc-b", "haz-b", aircraft_id="ac66dc", source_version="sv-b"),
    ]
    stored = {row["hazard_id"]: _hazard_row(row["hazard_id"], source_version=row["hazard_source_version"]) for row in rows}
    result, _journal, hazards = _run_hazards(
        _extra_tool_proposals("ac66dc"),
        rows,
        stored,
        user_text=_AC66DC,
        item=_row(aircraft_id="ac66dc", callsign="N899B"),
    )
    enrichment = result["developerPreview"]["hazardEnrichment"]
    answer = result["developerPreview"]["answer"]
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 2
    assert enrichment["budgetExhausted"] is True
    assert enrichment["omittedHazardIds"] == ["haz-c"]
    assert hazards.gets == ["haz-a", "haz-b"]
    assert "returned 3 encounter candidates" in answer
    assert "Hazards not read: haz-c." in answer
    assert "shared developer-preview read budget was exhausted" in answer
    assert "No encounter candidates were returned" not in answer
    assert "TOOL_CALLS" not in answer
    assert "BUDGET_EXHAUSTED" not in answer


def test_partial_encounter_without_eligible_hazard_identity_is_not_an_empty_page():
    summary, hazards = _enrich_search(
        {
            "aircraft_id": "ac66dc",
            "encounter_count": 0,
            "encounters": [],
            "operationally_unevaluated": [
                {
                    "encounter_id": "enc-shell",
                    "aircraft_id": "ac66dc",
                    "hazard_id": "",
                    "selected_source_version": "",
                }
            ],
        },
        {},
    )
    assert summary["candidateCount"] == 0
    assert summary["enrichedCount"] == 0
    assert hazards.gets == []
    result, _journal, table = _run_hazards(
        _extra_tool_proposals("ac66dc"),
        [{"encounter_id": "enc-shell", "aircraft_id": "ac66dc", "encounter_state": "CURRENT"}],
        {},
        user_text=_AC66DC,
        item=_row(aircraft_id="ac66dc", callsign="N899B"),
    )
    preview = result["developerPreview"]
    answer = preview["answer"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    assert encounter["encounterCandidateCount"] == preview["hazardEnrichment"]["candidateCount"]
    assert table.gets == []
    assert "BUDGET_EXHAUSTED" not in answer
    assert "clear of hazards" in answer or "free from hazards" in answer
    if encounter["status"] == "PARTIAL":
        assert "not an authoritative empty result" in answer
        assert "No encounter candidates were returned" not in answer
    else:
        assert encounter["encounterCandidateCount"] == 0
    _assert_preview_closed(result)


_CURRENT_ENCOUNTER_STATES = {"DETECTED", "MONITORING"}


def _stored_encounter_id(hazard_id, version, projection="c4acce4016b9f4d53e3815535a30db39"):
    return f"projection-{projection}#{hazard_id}#{version}"


def _bounded_encounter_page(kwargs, rows):
    """Apply the authorized page the way DynamoDB does: Limit, then the state filter."""

    limit = kwargs.get("Limit")
    assert type(limit) is int and not isinstance(limit, bool) and limit >= 1
    evaluated = list(rows)[:limit]
    matched = [
        row for row in evaluated
        if row.get("encounter_state") in _CURRENT_ENCOUNTER_STATES
    ]
    body = {"Items": [dict(row) for row in matched]}
    if len(rows) > limit and evaluated:
        body["LastEvaluatedKey"] = {
            "aircraft_id": evaluated[-1].get("aircraft_id"),
            "detected_at_epoch": evaluated[-1].get("detected_at_epoch"),
        }
    return body


def _linked_fixture_row(hazard_id, version, *, state="DETECTED", detected_at=1, hazard_type="CONVECTIVE", severity="MODERATE", product_type="SIGMET", valid_from="2026-11-07T18:00:00Z", valid_to="2026-11-07T22:00:00Z", projection="c4acce4016b9f4d53e3815535a30db39"):
    encounter_id = _stored_encounter_id(hazard_id, version, projection)
    assert 80 < len(encounter_id) <= 256
    encounter = {
        "encounter_id": encounter_id,
        "aircraft_id": "aaadf8",
        "hazard_id": hazard_id,
        "hazard_source_version": version,
        "encounter_state": state,
        "detected_at_epoch": detected_at,
    }
    hazard = _hazard_row(
        hazard_id,
        source_version=version,
        hazard_type=hazard_type,
        severity=severity,
        product_type=product_type,
        valid_from_utc=valid_from,
        valid_to_utc=valid_to,
    )
    return encounter, hazard


def test_stored_encounter_identifiers_enrich_three_linked_hazards():
    from wilvor_ai.local_dev_copilot import (
        _LOCAL_PREVIEW_MAX_MODEL_TURNS,
        _LOCAL_PREVIEW_MAX_TOOL_CALLS,
        _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS,
        _MAX_RELATED_HAZARD_READS,
    )

    linked = [
        _linked_fixture_row(
            "sigmet-42ece0ae217564c9da210822",
            "9e0c3275b4788f4e2443f3ebf8e73e99",
            detected_at=3,
            hazard_type="CONVECTIVE",
            severity="MODERATE",
            product_type="SIGMET",
        ),
        _linked_fixture_row(
            "sigmet-cd94c7e9ef74bb52fad3b8cd",
            "2fe5d13df7f053424e4bdcc75841a568",
            detected_at=4,
            hazard_type="ICING",
            severity="LIGHT",
            product_type="SIGMET",
            valid_from="2026-11-07T19:00:00Z",
            valid_to="2026-11-07T23:00:00Z",
        ),
        _linked_fixture_row(
            "sigmet-f58cb53c5a83ea607ab6525a",
            "7fc1e778e69e76e58cf32b9ad475be16",
            detected_at=5,
            hazard_type="TURBULENCE",
            severity="SEVERE",
            product_type="AIRMET",
            valid_from="2026-11-07T20:00:00Z",
            valid_to="2026-11-08T02:00:00Z",
        ),
    ]
    superseded, superseded_hazard = _linked_fixture_row(
        "sigmet-aaaaaaaaaaaaaaaaaaaaaaaa",
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        state="SUPERSEDED",
        detected_at=1,
    )
    encounters = [superseded, *[item[0] for item in linked]]
    stored = {item[1]["hazard_id"]: item[1] for item in linked}
    stored[superseded_hazard["hazard_id"]] = superseded_hazard
    aircraft = _row(
        aircraft_id="aaadf8",
        callsign="SWA2030",
        freshness_status="FRESH",
        position_time_epoch=NOW - 1470,
        position_time_utc="2026-11-07T20:35:30Z",
    )
    result, journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        encounters,
        stored,
        user_text=_AAADF8,
        item=aircraft,
        encounter_page=_bounded_encounter_page,
    )
    preview = result["developerPreview"]
    enrichment = preview["hazardEnrichment"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    aircraft_reads = [
        item for item in preview["toolResults"]
        if item["toolName"] == "get_aircraft_operational_context" and item["recordState"] == "PRESENT"
    ]
    queries = [
        item for item in journal
        if item["operation"] == "Query" and item["indexName"] == "aircraft_id-detected_at_epoch-index"
    ]
    assert _LOCAL_PREVIEW_MAX_MODEL_TURNS == 4
    assert _LOCAL_PREVIEW_MAX_TOOL_CALLS == 3
    assert _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS == 6
    assert _MAX_RELATED_HAZARD_READS == 3
    assert len(preview["modelOperations"]) <= _LOCAL_PREVIEW_MAX_MODEL_TURNS
    assert len(aircraft_reads) == 1
    assert aircraft_reads[0]["freshnessStatus"] == "FRESH"
    assert aircraft_reads[0]["positionTimeUtc"] == "2026-11-07T20:35:30Z"
    assert queries == [queries[0]]
    assert queries[0]["limit"] == 25
    assert encounter["encounterCandidateCount"] == 3
    assert encounter["unevaluatedEncounterCount"] == 3
    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 3
    assert enrichment["budgetExhausted"] is False
    cards = {card["hazardId"]: card for card in enrichment["hazards"]}
    assert list(cards) == [
        "sigmet-42ece0ae217564c9da210822",
        "sigmet-cd94c7e9ef74bb52fad3b8cd",
        "sigmet-f58cb53c5a83ea607ab6525a",
    ]
    convective = cards["sigmet-42ece0ae217564c9da210822"]
    assert convective["encounterId"] == _stored_encounter_id(
        "sigmet-42ece0ae217564c9da210822",
        "9e0c3275b4788f4e2443f3ebf8e73e99",
    )
    assert convective["hazardType"] == "CONVECTIVE"
    assert convective["severity"] == "MODERATE"
    assert convective["productType"] == "SIGMET"
    assert convective["validFromUtc"] == "2026-11-07T18:00:00Z"
    assert convective["validToUtc"] == "2026-11-07T22:00:00Z"
    assert convective["encounterSelectedSourceVersion"] == "9e0c3275b4788f4e2443f3ebf8e73e99"
    assert convective["observedSourceVersion"] == "9e0c3275b4788f4e2443f3ebf8e73e99"
    assert convective["relationshipState"] == "VERSION_MATCHED"
    assert convective["currentness"] == "CURRENT"
    assert convective["geometryStatus"] == "NOT_EVALUATED"
    assert "NOT_A_CONFIRMED_OPERATIONAL_IMPACT" in convective["limitations"]
    assert cards["sigmet-cd94c7e9ef74bb52fad3b8cd"]["hazardType"] == "ICING"
    assert cards["sigmet-f58cb53c5a83ea607ab6525a"]["severity"] == "SEVERE"
    assert hazards.gets == list(cards)
    assert superseded_hazard["hazard_id"] not in hazards.gets
    answer = preview["answer"]
    assert "returned 3 encounter candidates" in answer
    assert "Stored freshness status is FRESH" in answer
    assert "does not establish source authenticity" in answer
    assert "Stored position time: 2026-11-07T20:35:30Z" in answer
    assert "BUDGET_EXHAUSTED" not in answer
    assert "clear of hazards" not in answer
    assert "free from hazards" not in answer
    assert all(item["operation"] != "Scan" for item in journal)
    assert sum(item["table"] == "wilvor-dev-active-hazards" for item in journal) == 3
    _assert_preview_closed(result)


def test_long_encounter_identifier_keeps_a_source_version_mismatch():
    encounter, hazard = _linked_fixture_row(
        "sigmet-42ece0ae217564c9da210822",
        "9e0c3275b4788f4e2443f3ebf8e73e99",
    )
    hazard["source_version"] = "7fc1e778e69e76e58cf32b9ad475be16"
    result, _journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        [encounter],
        {hazard["hazard_id"]: hazard},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
        encounter_page=_bounded_encounter_page,
    )
    card = result["developerPreview"]["hazardEnrichment"]["hazards"][0]
    assert card["relationshipState"] == "VERSION_MISMATCH"
    assert card["encounterSelectedSourceVersion"] == "9e0c3275b4788f4e2443f3ebf8e73e99"
    assert card["observedSourceVersion"] == "7fc1e778e69e76e58cf32b9ad475be16"
    assert card["hazardType"] is None
    assert card["severity"] is None
    assert card["attributesBelongToSelectedVersion"] is False
    assert "VERSION_MISMATCH" in card["limitations"]
    assert hazards.gets == ["sigmet-42ece0ae217564c9da210822"]
    _assert_preview_closed(result)


def test_a_truncated_encounter_page_is_not_an_authoritative_empty_result():
    hidden, hidden_hazard = _linked_fixture_row(
        "sigmet-42ece0ae217564c9da210822",
        "9e0c3275b4788f4e2443f3ebf8e73e99",
        detected_at=30,
    )
    older = []
    for index in range(25):
        row, _hazard = _linked_fixture_row(
            f"sigmet-{index:024x}",
            f"{index:032x}",
            state="SUPERSEDED",
            detected_at=index + 1,
            projection=f"{index:032x}",
        )
        older.append(row)
    result, journal, hazards = _run_hazards(
        [_aircraft_call("aaadf8"), _encounter_call("aaadf8"), _terminal()],
        [*older, hidden],
        {hidden_hazard["hazard_id"]: hidden_hazard},
        user_text=_AAADF8,
        item=_row(aircraft_id="aaadf8", callsign="SWA2030"),
        encounter_page=_bounded_encounter_page,
    )
    preview = result["developerPreview"]
    encounter = next(item for item in preview["toolResults"] if item["toolName"] == "search_current_encounters")
    answer = preview["answer"]
    assert encounter["encounterCandidateCount"] == 0
    assert preview["hazardEnrichment"]["enrichedCount"] == 0
    assert hazards.gets == []
    assert any("LastEvaluatedKey" in code for code in encounter["limitations"])
    assert "stopped with LastEvaluatedKey" in answer
    assert "not an authoritative empty result" in answer
    assert "does not mean the aircraft is clear of hazards" in answer
    assert all(item["operation"] != "Scan" for item in journal)
    _assert_preview_closed(result)


