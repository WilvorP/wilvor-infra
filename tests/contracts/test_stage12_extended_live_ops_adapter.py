"""Stage 12 extended Live Ops tool adapter.

Hazard context is one hazards GET_ITEM through Agent C. Callsign lookup
stays a typed refusal. The aircraft adapter is not replaced.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from wilvor_ai.contracts import (
    ContractValidationError,
    FreshnessStatus,
    TemporalScope,
    ToolResult,
    ToolResultStatus,
)
from wilvor_ai.live_ops import LiveOpsCall
from wilvor_ai.live_ops_tool_projection import LiveOpsProjectionError, project_live_ops_tool_result
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_ledger import MasterExecutionLedgerState
from wilvor_ai.master_read_resource_guard import ReadOperation, server_read_budget
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.sprint4_live_ops_source import EMPTY_PAGE_NOT_VERIFIED_ZERO
from wilvor_ai.stage12_extended_live_ops_adapter import (
    CALLSIGN_SELECTOR_REFUSAL,
    CALLSIGN_TOOL,
    HAZARD_RESOURCE_SCOPE,
    HAZARD_TOOL,
    PRODUCTION_EXTENDED_LIVE_OPS_ADAPTER_ENABLED,
    STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION,
    Stage12CallsignSelectorRefusal,
    Stage12ExtendedLiveOpsAdaptation,
    Stage12ExtendedLiveOpsAdapter,
    describe_extended_live_ops_tool,
)
from wilvor_ai.stage12_live_ops_tool_adapter import (
    WIRED_LIVE_OPS_TOOL,
    describe_live_ops_tool_support,
)
from wilvor_ai.stage12_scoped_read import (
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
    SOURCE_AUTHENTICATION_ENABLED,
    Stage12ReadRefusal,
)
from tests.contracts.test_stage12_integration_host import (
    EVALUATION,
    NOW,
    OBSERVED,
    _integration,
    _live,
    _material,
)
from tests.fixtures import live_ops_domain_fixtures as fixtures


HAZARD_ID = "hz1"


def _consumed(tool_name: str = HAZARD_TOOL):
    host, _ledger, port = _integration(_live())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        tool_name=tool_name,
        cancel_before_execution=True,
    )
    attempt = result.sealed_attempts[0].attempt
    assert attempt is not None
    assert attempt.state is MasterExecutionLedgerState.STARTED
    assert attempt.production_grant is False
    assert attempt.execution_permitted is False
    assert result.read_adapter_invoked is False
    return attempt


def _hazard_client(**item: object):
    payload = {
        "hazard_id": HAZARD_ID,
        "source_version": "hazard-v1",
        "observed_at_utc": OBSERVED,
        "latitude": "37.6",
        "longitude": "-122.4",
        "severity": "SEVERE",
        "risk_level": "LOW",
        "geometry": "POLYGON((-122 37,-121 37,-121 38,-122 37))",
        "hazard_text": "SIGMET California",
        "region": "California",
    }
    payload.update(item)
    return bind_offline_aws_read_client(
        get_items={("hazards", HAZARD_ID): payload},
        query_pages={
            "aircraft": [
                {
                    "Items": [
                        {
                            "aircraft_id": "ac1",
                            "callsign": "UAL1",
                            "source_version": "aircraft-v1",
                        }
                    ]
                }
            ]
        },
    )


def _adapter(attempt, client, **overrides):
    values = {
        "now_utc": NOW,
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATION,
        "population_entity_ids": frozenset({HAZARD_ID}),
        "region_scope": ("CA",),
    }
    values.update(overrides)
    return Stage12ExtendedLiveOpsAdapter(attempt, client, **values)


def _call(attempt, tool_call_id="tool-hazard-1"):
    return LiveOpsCall(
        tables=object(),
        now_epoch=fixtures.NOW,
        tool_call_id=tool_call_id,
        correlation_id=attempt.correlation_id,
    )


def test_native_handler_executes_one_hazards_get_and_keeps_the_receipt():
    attempt = _consumed()
    assert attempt.resource_scope == HAZARD_RESOURCE_SCOPE
    client = _hazard_client()
    adapter = _adapter(attempt, client)
    result = adapter.handlers()[HAZARD_TOOL](_call(attempt), hazard_id=HAZARD_ID)
    adaptation = adapter.adaptations[0]
    assert client.operations == ["get_item"]
    request = client.requests[0]
    assert request["TableName"] == "hazards"
    assert request["ConsistentRead"] is True
    assert request["Key"]["hazard_id"]["S"] == HAZARD_ID
    assert "query" not in client.operations
    assert adaptation.blocked is False
    assert adaptation.read is not None
    assert adaptation.read.adapter_invoked is True
    assert adaptation.read.refusal is None
    assert adaptation.read.receipt.tool_call_id == "tool-hazard-1"
    assert adaptation.read.receipt.invocation_id == attempt.invocation_id
    assert adaptation.invocation_id == attempt.invocation_id
    assert adaptation.tool_call_id == result.tool_call_id
    assert adaptation.read.receipt.resource_id == "hazards"
    assert adaptation.read.receipt.operation is ReadOperation.GET_ITEM
    assert adaptation.read.receipt.source_name == "hazards"
    assert adaptation.read.receipt.source_version == "hazard-v1"
    assert adaptation.read.receipt.source_reported_observed_at_utc == OBSERVED
    assert adaptation.read.receipt.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result is adaptation.tool_result
    assert result.status is ToolResultStatus.PARTIAL
    assert result.data["found"] is True
    assert result.data["hazard_id"] == HAZARD_ID
    assert result.data["hazard"] == {"hazard_id": HAZARD_ID}
    assert "hazard_is_current" not in result.data
    assert "hazard_is_lifecycle_active" not in result.data
    assert "severity" not in result.data
    assert "latitude" not in result.data
    assert "longitude" not in result.data
    assert "risk_level" not in result.data
    assert "impacts" not in result.data
    rendered = str(result.to_dict())
    assert "California" not in rendered
    assert "SIGMET" not in rendered
    assert "37.6" not in rendered
    assert "POLYGON" not in rendered
    assert result.data.get("risk_level") != "LOW"
    assert "risk_level" not in result.data
    assert result.evidence[0].source == "hazards"
    assert result.evidence[0].source_records[0].record_id == HAZARD_ID
    assert result.evidence[0].source_records[0].source_version == "hazard-v1"
    assert result.evidence[0].freshness_status is FreshnessStatus.UNKNOWN
    assert "CURRENTNESS_NOT_ON_RECEIPT" in result.limitations
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in result.limitations
    assert adaptation.dynamodb_operations == ("get_item",)
    assert adaptation.verified_zero is False
    assert adaptation.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert adaptation.production_read_executed is False
    assert adaptation.projection_available is False
    assert adaptation.projection_block == "missing_hazard_is_lifecycle_active"
    with pytest.raises(LiveOpsProjectionError, match="missing_hazard_is_lifecycle_active"):
        project_live_ops_tool_result(result)
    assert bool(adaptation) is False


def test_callsign_query_is_a_typed_refusal_and_does_not_read():
    attempt = _consumed()
    client = _hazard_client()
    adapter = _adapter(attempt, client)
    classified = describe_extended_live_ops_tool(CALLSIGN_TOOL)
    assert isinstance(classified, Stage12CallsignSelectorRefusal)
    assert classified is CALLSIGN_SELECTOR_REFUSAL
    assert classified.missing_interface == "validated_current_callsign_selector"
    assert "AMBIGUOUS_CALLSIGN" in classified.detail
    assert "CANDIDATE_PROMOTION_REFUSED" in classified.detail
    assert "callsign_not_authenticated_aircraft" in classified.detail
    assert "ReadReceiptCandidate" in classified.detail
    assert "is_current" in classified.detail
    assert "aircraft:QUERY" in classified.detail
    result = adapter.handlers()[CALLSIGN_TOOL](_call(attempt, "tool-callsign"), callsign="UAL1")
    adaptation = adapter.adaptations[0]
    assert adaptation.blocked is True
    assert adaptation.selector_refusal is CALLSIGN_SELECTOR_REFUSAL
    assert adaptation.block_code == "callsign_selector_not_validated"
    assert adaptation.contract_mismatch == classified.detail
    assert adaptation.read is None
    assert adaptation.invocation_id == attempt.invocation_id
    assert result.tool_call_id == "tool-callsign"
    assert result.status is ToolResultStatus.UNAVAILABLE
    assert "match_count" not in result.data
    assert "matches" not in result.data
    assert client.operations == []
    assert client.requests == []


def test_aircraft_grant_cannot_read_hazards_and_wrong_scope_is_refused():
    aircraft = _consumed(WIRED_LIVE_OPS_TOOL)
    assert aircraft.resource_scope == "aircraft:GET_ITEM"
    client = _hazard_client()
    adapter = _adapter(aircraft, client)
    refused = adapter.invoke(HAZARD_TOOL, _call(aircraft, "tool-retarget"), {"hazard_id": HAZARD_ID})
    assert adapter.adaptations[0].block_code == "scope_mismatch"
    assert "aircraft:GET_ITEM" in adapter.adaptations[0].contract_mismatch
    assert adapter.adaptations[0].read is None
    assert refused.status is ToolResultStatus.UNAVAILABLE
    assert client.operations == []

    hazard = _consumed()
    query_attempt = replace(hazard, resource_scope="hazards:QUERY")
    query_adapter = _adapter(query_attempt, client)
    query_adapter.invoke(HAZARD_TOOL, _call(hazard, "tool-query-op"), {"hazard_id": HAZARD_ID})
    assert query_adapter.adaptations[0].block_code == "scope_mismatch"
    assert "hazards:QUERY" in query_adapter.adaptations[0].contract_mismatch
    assert query_adapter.adaptations[0].read is None

    scan_attempt = replace(hazard, resource_scope="hazards:SCAN")
    scan_adapter = _adapter(scan_attempt, client)
    scan_adapter.invoke(HAZARD_TOOL, _call(hazard, "tool-scan-op"), {"hazard_id": HAZARD_ID})
    assert scan_adapter.adaptations[0].block_code == "scope_mismatch"
    assert scan_adapter.adaptations[0].read is None
    assert client.operations == []


def test_wrong_tool_sql_scan_write_wildcard_and_arn_do_not_read():
    attempt = _consumed()
    client = _hazard_client()
    adapter = _adapter(attempt, client)
    call = _call(attempt)
    adapter.invoke("scan", call, {})
    assert adapter.adaptations[-1].block_code == "scan_not_permitted"
    adapter.invoke("put_item", _call(attempt, "tool-write"), {})
    assert adapter.adaptations[-1].block_code == "write_not_permitted"
    adapter.invoke("arn:aws:dynamodb:us-west-1:123:table/hazards", _call(attempt, "tool-arn-name"), {})
    assert adapter.adaptations[-1].block_code == "arbitrary_table_arn"
    adapter.invoke("*", _call(attempt, "tool-wild-name"), {})
    assert adapter.adaptations[-1].block_code == "wildcard_resource"
    for tool_name in (
        "search_current_hazards",
        "search_current_impacts",
        "search_current_encounters",
        "get_airport_operational_context",
    ):
        mismatch = describe_extended_live_ops_tool(tool_name)
        adapter.invoke(tool_name, _call(attempt, "tool-" + tool_name[:12]), {})
        assert isinstance(mismatch, tuple)
        assert mismatch[0] == "multi_resource_tool"
        assert adapter.adaptations[-1].block_code == "multi_resource_tool"
        assert "cannot represent" in adapter.adaptations[-1].contract_mismatch
        assert adapter.adaptations[-1].read is None
    network = describe_extended_live_ops_tool("get_observed_network_state")
    adapter.invoke("get_observed_network_state", _call(attempt, "tool-network"), {})
    assert isinstance(network, tuple)
    assert network[0] == "unbounded_population"
    assert adapter.adaptations[-1].block_code == "unbounded_population"
    owned = describe_extended_live_ops_tool(WIRED_LIVE_OPS_TOOL)
    adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-aircraft"), {"aircraft_id": "ac1"})
    assert isinstance(owned, tuple)
    assert owned[0] == "tool_not_wired"
    assert "Stage12LiveOpsToolAdapter" in owned[1]
    existing = describe_live_ops_tool_support(HAZARD_TOOL)
    assert existing is not None
    assert existing[0] == "tool_not_wired"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-sql"), {"sql": "select *"})
    assert adapter.adaptations[-1].block_code == "arbitrary_sql"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-statement"), {"statement": "select *"})
    assert adapter.adaptations[-1].block_code == "arbitrary_sql"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-scan-arg"), {"scan": "hazards"})
    assert adapter.adaptations[-1].block_code == "scan_not_permitted"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-put"), {"put_item": "hazards"})
    assert adapter.adaptations[-1].block_code == "write_not_permitted"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-wild"), {"hazard_id": "*"})
    assert adapter.adaptations[-1].block_code == "wildcard_resource"
    adapter.invoke(
        HAZARD_TOOL,
        _call(attempt, "tool-arn"),
        {"hazard_id": "arn:aws:dynamodb:us-west-1:123:table/hazards"},
    )
    assert adapter.adaptations[-1].block_code == "arbitrary_table_arn"
    adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-missing"), {})
    assert adapter.adaptations[-1].block_code == "missing_required_argument"
    with pytest.raises(ContractValidationError, match="invalid_region_scope"):
        _adapter(attempt, client, region_scope=("NV",))
    assert client.operations == []


def test_missing_hazard_is_not_a_verified_zero_or_a_low_risk():
    attempt = _consumed()
    client = bind_offline_aws_read_client(get_items={})
    adapter = _adapter(attempt, client)
    result = adapter.invoke(HAZARD_TOOL, _call(attempt), {"hazard_id": HAZARD_ID})
    assert client.operations == ["get_item"]
    assert result.status is ToolResultStatus.NOT_FOUND
    assert result.data["found"] is False
    assert result.data["hazard_id"] == HAZARD_ID
    assert "hazard" not in result.data
    assert "severity" not in result.data
    assert "risk_level" not in result.data
    assert result.data.get("risk_level") != "LOW"
    assert "risk_level" not in result.data
    assert EMPTY_PAGE_NOT_VERIFIED_ZERO in result.limitations
    assert adapter.adaptations[0].verified_zero is False
    assert adapter.adaptations[0].read.verified_zero is False
    assert adapter.adaptations[0].read.receipt.page_empty is True
    assert adapter.adaptations[0].read.receipt.record_ids == ()


def test_stale_source_record_stays_stale_without_inferred_currentness():
    attempt = _consumed()
    client = bind_offline_aws_read_client(
        get_items={
            ("hazards", HAZARD_ID): {
                "hazard_id": HAZARD_ID,
                "source_version": "hazard-v1",
                "observed_at_utc": OBSERVED,
                "latitude": "37.6",
                "severity": "SEVERE",
            }
        },
        stale_keys=frozenset({("hazards", HAZARD_ID)}),
    )
    adapter = _adapter(attempt, client)
    result = adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-stale-row"), {"hazard_id": HAZARD_ID})
    assert client.operations == ["get_item"]
    assert result.status is ToolResultStatus.STALE
    assert result.evidence[0].freshness_status is FreshnessStatus.STALE
    assert "stale_source_record" in result.limitations
    assert "hazard_is_current" not in result.data
    assert "hazard_is_lifecycle_active" not in result.data
    assert "37.6" not in str(result.to_dict())
    assert adapter.adaptations[0].read.receipt.truncated is True
    assert adapter.adaptations[0].read.receipt.has_more is False
    assert adapter.adaptations[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED


def test_duplicate_stale_canceled_expired_and_budget_do_not_read_again():
    attempt = _consumed()
    client = _hazard_client()
    adapter = _adapter(attempt, client)
    adapter.invoke(HAZARD_TOOL, _call(attempt), {"hazard_id": HAZARD_ID})
    second = adapter.invoke(HAZARD_TOOL, _call(attempt, "tool-repeat"), {"hazard_id": HAZARD_ID})
    assert client.operations == ["get_item"]
    assert adapter.adaptations[1].block_code == "repeated_non_idempotent_execution"
    assert adapter.adaptations[1].read is None
    assert second.status is ToolResultStatus.UNAVAILABLE

    stale = _adapter(attempt, client, expected_fence_epoch=attempt.fence_epoch + 1)
    stale.invoke(HAZARD_TOOL, _call(attempt, "tool-fence"), {"hazard_id": HAZARD_ID})
    assert stale.adaptations[0].block_code == "stale_attempt"
    assert stale.adaptations[0].read.refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert stale.adaptations[0].read.adapter_invoked is False

    principal = _adapter(attempt, client, principal_ref="other-principal")
    principal.invoke(HAZARD_TOOL, _call(attempt, "tool-principal"), {"hazard_id": HAZARD_ID})
    assert principal.adaptations[0].block_code == "scope_mismatch"
    assert principal.adaptations[0].read.refusal is Stage12ReadRefusal.SCOPE_MISMATCH

    foreign = _adapter(attempt, client, request_master_request_id="master-req-other")
    foreign.invoke(HAZARD_TOOL, _call(attempt, "tool-request"), {"hazard_id": HAZARD_ID})
    assert foreign.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH

    session = _adapter(attempt, client, request_planning_session_id="session-other")
    session.invoke(HAZARD_TOOL, _call(attempt, "tool-session"), {"hazard_id": HAZARD_ID})
    assert session.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH

    invocation = _adapter(attempt, client, request_invocation_id="invocation-other")
    invocation.invoke(HAZARD_TOOL, _call(attempt, "tool-invocation"), {"hazard_id": HAZARD_ID})
    assert invocation.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH
    assert invocation.adaptations[0].read.receipt.invocation_id == "invocation-other"
    assert invocation.adaptations[0].invocation_id == "invocation-other"
    assert attempt.invocation_id != "invocation-other"

    cancelled = _adapter(attempt, client, cancelled=lambda: True)
    cancelled.invoke(HAZARD_TOOL, _call(attempt, "tool-cancel"), {"hazard_id": HAZARD_ID})
    assert cancelled.adaptations[0].read.refusal is Stage12ReadRefusal.CANCELLED

    expired = _adapter(attempt, client, now_utc=attempt.deadline_utc)
    expired.invoke(HAZARD_TOOL, _call(attempt, "tool-deadline"), {"hazard_id": HAZARD_ID})
    assert expired.adaptations[0].read.refusal in {
        Stage12ReadRefusal.DEADLINE_EXPIRED,
        Stage12ReadRefusal.STALE_ATTEMPT,
    }

    unconsumed = _adapter(replace(attempt, state=MasterExecutionLedgerState.RESERVED), client)
    unconsumed.invoke(HAZARD_TOOL, _call(attempt, "tool-reserved"), {"hazard_id": HAZARD_ID})
    assert unconsumed.adaptations[0].block_code == "unconsumed_attempt"
    assert unconsumed.adaptations[0].read.adapter_invoked is False

    canceled = _adapter(replace(attempt, state=MasterExecutionLedgerState.CANCELLED), client)
    canceled.invoke(HAZARD_TOOL, _call(attempt, "tool-canceled"), {"hazard_id": HAZARD_ID})
    assert canceled.adaptations[0].block_code == "stale_attempt"
    assert canceled.adaptations[0].read.adapter_invoked is False

    _executions, _turns, calls = server_read_budget(MasterSpecialist.LIVE_OPS)
    exhausted = _adapter(attempt, client, tool_calls_used=calls)
    exhausted.invoke(HAZARD_TOOL, _call(attempt, "tool-budget"), {"hazard_id": HAZARD_ID})
    assert exhausted.adaptations[0].block_code == "budget_exhausted"
    assert exhausted.adaptations[0].read is None
    assert client.operations == ["get_item"]


def test_production_flags_remain_false():
    assert PRODUCTION_EXTENDED_LIVE_OPS_ADAPTER_ENABLED is False
    assert PRODUCTION_STAGE12_SCOPED_READ_ENABLED is False
    assert SOURCE_AUTHENTICATION_ENABLED is False
    assert PRODUCTION_LIVE_OPS_AWS_READ_ENABLED is False
    assert LIVE_AWS_OPERATION_PERMITTED is False
    attempt = _consumed()
    refused = ToolResult(
        tool_name=HAZARD_TOOL,
        tool_call_id="tool-closed",
        status=ToolResultStatus.UNAVAILABLE,
        temporal_scope=TemporalScope.CURRENT,
        data={
            "as_of_epoch": fixtures.NOW,
            "as_of_utc": "2026-08-07T17:30:00Z",
            "found": False,
            "hazard_id": HAZARD_ID,
            "hazard_is_lifecycle_active": False,
        },
        evidence=(),
        as_of_utc="2026-08-07T17:30:00Z",
        limitations=("production_read_executed",),
        correlation_id=attempt.correlation_id,
    )
    with pytest.raises(ContractValidationError, match="execution_not_granted"):
        Stage12ExtendedLiveOpsAdaptation(
            schema_version=STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION,
            tool_name=HAZARD_TOOL,
            tool_call_id="tool-closed",
            invocation_id=attempt.invocation_id,
            blocked=True,
            block_code="scope_mismatch",
            contract_mismatch=None,
            tool_result=refused,
            read=None,
            dynamodb_operations=(),
            production_read_executed=True,
        )
