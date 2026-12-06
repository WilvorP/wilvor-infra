"""Local preview activation of the Step 31 population workflow.

Injected planner responses and fake tables only. No Anthropic and no AWS.
"""

from __future__ import annotations

import json

from wilvor_ai.contracts import AgentCapability
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsUnsupportedReason,
)
from wilvor_ai.local_dev_copilot import PRODUCTION_QUERY_PATH, run_local_dev_copilot
from wilvor_ai.local_dev_operator_reads import build_operator_tables
from wilvor_ai.model_contracts import MODEL_DECISION_SCHEMA_VERSION
from wilvor_ai.providers.anthropic_messages import DEFAULT_MODEL_ID, AnthropicMessagesModelProvider
from wilvor_ai.specialist_contracts import UnsupportedReason
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED

from tests.contracts.test_step31_preview import (
    LIVE,
    NOW,
    SESSION,
    _load_chain,
    _proposal,
    _tables,
)


KANSAS = (
    "Which aircraft have recorded encounter candidates associated with the "
    "currently active SIGMETs in the Kansas region? Show the aircraft, "
    "related hazard records, encounter evidence, and any unevaluated "
    "relationships."
)
NAMED = (
    "Investigate the weather hazards associated with aircraft AE145B. "
    "Identify its encounter candidates and related hazard records."
)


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
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, _turn: object) -> LiveOpsModelDecision:
        self.calls += 1
        return LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.UNSUPPORTED,
            unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
        )


def _payload(user_text: str) -> dict[str, object]:
    return {
        "schemaVersion": "wilvor.ai.copilot.session_query.v1",
        "liveOpsSchemaVersion": "wilvor.ai.live_ops_public.v1",
        "masterRequestId": "mreq-kansas0001",
        "planningSessionId": SESSION,
        "conversationId": "conv-kansas0001",
        "correlationId": "corr-kansas0001",
        "applicationRequestTimeUtc": "2026-11-07T21:00:00Z",
        "userText": user_text,
        "priorTurns": [],
    }


def _run(user_text: str, body: dict[str, object], tables: dict | None = None, specialist: _Specialist | None = None):
    opened = {"count": 0}
    provider = specialist if specialist is not None else _Specialist()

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
        planner=AnthropicMessagesModelProvider(client=_Model(body)),
        specialist_provider=provider,
        open_tables=open_tables,
        now_epoch=NOW,
    )
    return result, opened, provider


def test_kansas_discovery_returns_the_five_read_chain_and_closed_flags():
    tables = _tables()
    _load_chain(tables)
    specialist = _Specialist()
    result, opened, _provider = _run(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value], region="Missouri"),
        tables,
        specialist,
    )
    preview = result["developerPreview"]
    population = result["regionPopulation"]
    assert opened["count"] == 1
    assert specialist.calls == 0
    assert preview["routeStatus"] == "AUTHORIZED_PLAN"
    assert preview["routeKinds"] == ["LIVE_OPS_DISCOVERY"]
    assert preview["toolResults"] == []
    assert [item["operation"] for item in preview["awsOperations"]] == [
        "Query",
        "GetItem",
        "Query",
        "Query",
        "GetItem",
    ]
    assert all(item["bounded"] is True for item in preview["awsOperations"])
    assert all(item["operation"] != "Scan" for item in preview["awsOperations"])
    assert population["schemaVersion"] == "wilvor.ai.step31.region_population_evidence.v1"
    assert population["presentation"] == "REGION_POPULATION"
    assert population["regionCode"] == "KS"
    assert population["counts"]["hazardCandidatesObserved"] == 1
    assert population["counts"]["hazardsIntersecting"] == 1
    assert population["counts"]["encounterCandidates"] == 1
    assert population["counts"]["aircraftRecordsRetrieved"] == 1
    assert population["operationsAttempted"] == 5
    assert population["operationsRemaining"] == 1
    assert population["seventhReadRefused"] is False
    assert population["specialistToolCalls"] == 0
    assert population["aircraftLocationStatus"] == "NOT_ESTABLISHED"
    assert population["aircraftHazardIntersection"] == "NOT_EVALUATED"
    assert population["aircraft"][0]["locationInRegion"] == "NOT_ESTABLISHED"
    assert population["encounters"][0]["operationalEvaluation"] == "NOT_EVALUATED"
    assert "does not place a linked aircraft" in population["hazards"][0]["overlapWording"]
    assert "Five of six permitted DynamoDB operations were used." in preview["answer"]
    assert result["assistantText"] == result["statusText"]
    assert result["claimsAdmitted"] is False
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert result["productionAuthority"] == "DENIED"
    assert result["productionAiActive"] is False
    assert result["verifiedZeroMinted"] is False
    assert result["standing"]["routeEnabled"] is False
    assert result["standing"]["routeKey"] == f"POST {PRODUCTION_QUERY_PATH}"
    assert SPRINT5_AI_QUERY_ROUTE_ENABLED is False
    assert "POST /ai/query" not in preview["answer"]


def test_invalid_plans_and_unresolved_scope_perform_zero_reads():
    tables = _tables()
    _load_chain(tables)
    unsupported = {
        "schema_version": MODEL_DECISION_SCHEMA_VERSION,
        "kind": "UNSUPPORTED",
        "unsupported_reason": UnsupportedReason.OUT_OF_CATALOG.value,
    }
    rejected, opened, specialist = _run(KANSAS, unsupported, tables)
    assert opened["count"] == 0
    assert specialist.calls == 0
    assert "regionPopulation" not in rejected
    assert rejected["developerPreview"]["awsOperations"] == []

    missing_capability, opened, _specialist = _run(
        KANSAS,
        _proposal("LIVE_OPS_DISCOVERY", [AgentCapability.SUMMARIZE_OPERATIONAL_STATE.value]),
        tables,
    )
    assert opened["count"] == 0
    assert missing_capability["developerPreview"]["routeStatus"] == "PLANNER_REJECTED"
    assert "regionPopulation" not in missing_capability
    assert all(table.calls == [] for table in tables.values())

    city, opened, specialist = _run(
        "Which aircraft are associated with SIGMETs in Kansas City?",
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value], region="Kansas"),
        tables,
    )
    assert opened["count"] == 0
    assert specialist.calls == 0
    assert city["regionPopulation"]["presentation"] == "REGION_POPULATION_REFUSAL"
    assert "hazards" not in city["regionPopulation"]
    assert city["developerPreview"]["toolErrors"] == ["region_scope_not_resolved"]
    assert "city expression" in city["developerPreview"]["answer"]
    assert all(table.calls == [] for table in tables.values())

    ambiguous, _opened, _specialist = _run(
        "Compare SIGMETs in Kansas and Missouri.",
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value]),
        tables,
    )
    assert ambiguous["regionPopulation"]["presentation"] == "REGION_POPULATION_REFUSAL"
    assert ambiguous["developerPreview"]["awsOperations"] == []

    unknown, _opened, _specialist = _run(
        "Which aircraft have encounter candidates for SIGMETs in the Midwest?",
        _proposal("LIVE_OPS_DISCOVERY", [LIVE.value], region="Kansas"),
        tables,
    )
    assert unknown["developerPreview"]["awsOperations"] == []
    assert "No single supported U.S. state" in unknown["developerPreview"]["answer"]


def test_named_aircraft_answer_does_not_run_the_population_reader():
    tables = _tables()
    _load_chain(tables)
    specialist = _Specialist()
    result, opened, _provider = _run(
        NAMED,
        _proposal("LIVE_OPS_ANSWER", [LIVE.value], region=None),
        tables,
        specialist,
    )
    assert opened["count"] == 1
    assert specialist.calls == 1
    assert "regionPopulation" not in result
    assert result["developerPreview"]["routeKinds"] == ["LIVE_OPS_ANSWER"]
    assert tables["hazard_coordinates"].calls == []
    assert all(call.get("operation") != "Scan" for call in result["developerPreview"]["awsOperations"])
    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
