"""Stage 12 Live Ops tool adapter.

The native handler is the only caller of Agent C on the integrated path.
A tool result is not a substitute receipt.
"""

from __future__ import annotations

from wilvor_ai.contracts import ToolResultStatus
from wilvor_ai.live_ops import LiveOpsCall
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_read_resource_guard import server_read_budget
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.sprint3c_specialist_orchestration import Sprint3CLiveOpsRuntimeInjection
from wilvor_ai.stage12_grant_ledger import Stage12AttemptDisposition
from wilvor_ai.stage12_grounded_response import STATUS_TEXT_INSUFFICIENT_EVIDENCE
from wilvor_ai.stage12_integration_host import (
    SCOPED_READ_EXECUTED_BY_NATIVE_TOOL,
    production_boundaries,
)
from wilvor_ai.stage12_live_ops_tool_adapter import (
    WIRED_LIVE_OPS_TOOL,
    Stage12LiveOpsToolAdapter,
    describe_live_ops_tool_support,
)
from wilvor_ai.stage12_scoped_read import Stage12ReadRefusal
from wilvor_ai.stage12_specialist_orchestration import Stage12StepDisposition
from tests.contracts.test_stage12_integration_host import (
    EVALUATION,
    HISTORY,
    NOW,
    OBSERVED,
    RISK,
    FakeProvider,
    _aircraft_client,
    _decision,
    _history,
    _ids,
    _integration,
    _live,
    _material,
    _success_script,
)
from tests.fixtures import live_ops_domain_fixtures as fixtures


def _consumed():
    host, _ledger, port = _integration(_live())
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        cancel_before_execution=True,
    )
    attempt = result.sealed_attempts[0].attempt
    assert attempt is not None
    assert attempt.state.value == "STARTED"
    assert result.read_adapter_invoked is False
    assert result.specialist_attempted is False
    return attempt


def _adapter(attempt, client, **overrides):
    values = {
        "now_utc": NOW,
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATION,
        "population_entity_ids": frozenset({"ac1"}),
        "region_scope": ("CA",),
    }
    values.update(overrides)
    return Stage12LiveOpsToolAdapter(attempt, client, **values)


def _call(attempt, tool_call_id="tool-direct-1"):
    return LiveOpsCall(
        tables=object(),
        now_epoch=fixtures.NOW,
        tool_call_id=tool_call_id,
        correlation_id=attempt.correlation_id,
    )


def test_native_handler_executes_one_aircraft_get_and_keeps_the_receipt():
    attempt = _consumed()
    client = _aircraft_client(region="California", hazard_text="SIGMET California")
    adapter = _adapter(attempt, client)
    handler = adapter.handlers()[WIRED_LIVE_OPS_TOOL]
    result = handler(_call(attempt), aircraft_id="ac1")
    adaptation = adapter.adaptations[0]
    assert client.operations == ["get_item"]
    assert adaptation.blocked is False
    assert adaptation.read is not None
    assert adaptation.read.adapter_invoked is True
    assert adaptation.read.refusal is None
    assert adaptation.read.receipt.tool_call_id == "tool-direct-1"
    assert adaptation.read.receipt.source_name == "aircraft"
    assert adaptation.read.receipt.source_version == "aircraft-v1"
    assert adaptation.read.receipt.source_reported_observed_at_utc == OBSERVED
    assert result is adaptation.tool_result
    assert result.status is ToolResultStatus.PARTIAL
    assert result.data["found"] is True
    assert result.data["aircraft"] == {"aircraft_id": "ac1"}
    assert "aircraft_is_current" not in result.data
    assert "encounters" not in result.data
    assert "California" not in str(result.to_dict())
    assert "SIGMET" not in str(result.to_dict())
    assert result.evidence[0].source == "aircraft"
    assert result.evidence[0].source_records[0].source_version == "aircraft-v1"
    assert adaptation.dynamodb_operations == ("get_item",)
    assert adaptation.verified_zero is False
    assert adaptation.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED


def test_duplicate_handler_call_does_not_read_again():
    attempt = _consumed()
    client = _aircraft_client()
    adapter = _adapter(attempt, client)
    call = _call(attempt)
    adapter.invoke(WIRED_LIVE_OPS_TOOL, call, {"aircraft_id": "ac1"})
    second = adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-direct-2"), {"aircraft_id": "ac1"})
    assert client.operations == ["get_item"]
    assert adapter.adaptations[1].blocked is True
    assert adapter.adaptations[1].block_code == "repeated_non_idempotent_execution"
    assert adapter.adaptations[1].read is None
    assert second.status is ToolResultStatus.UNAVAILABLE


def test_stale_fence_wrong_identity_cancel_deadline_and_budget_do_not_read():
    attempt = _consumed()
    client = _aircraft_client()
    stale = _adapter(attempt, client, expected_fence_epoch=attempt.fence_epoch + 1)
    stale.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-stale"), {"aircraft_id": "ac1"})
    assert stale.adaptations[0].block_code == "stale_attempt"
    assert stale.adaptations[0].read is not None
    assert stale.adaptations[0].read.refusal is Stage12ReadRefusal.STALE_ATTEMPT

    principal = _adapter(attempt, client, principal_ref="other-principal")
    principal.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-principal"), {"aircraft_id": "ac1"})
    assert principal.adaptations[0].block_code == "scope_mismatch"
    assert principal.adaptations[0].read.refusal is Stage12ReadRefusal.SCOPE_MISMATCH

    foreign = _adapter(attempt, client, request_master_request_id="master-req-other")
    foreign.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-request"), {"aircraft_id": "ac1"})
    assert foreign.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH

    session = _adapter(attempt, client, request_planning_session_id="session-other")
    session.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-session"), {"aircraft_id": "ac1"})
    assert session.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH

    invocation = _adapter(attempt, client, request_invocation_id="invocation-other")
    invocation.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-invocation"), {"aircraft_id": "ac1"})
    assert invocation.adaptations[0].read.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH

    cancelled = _adapter(attempt, client, cancelled=lambda: True)
    cancelled.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-cancel"), {"aircraft_id": "ac1"})
    assert cancelled.adaptations[0].read.refusal is Stage12ReadRefusal.CANCELLED

    expired = _adapter(attempt, client, now_utc=attempt.deadline_utc)
    expired.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-deadline"), {"aircraft_id": "ac1"})
    assert expired.adaptations[0].read.refusal in {
        Stage12ReadRefusal.DEADLINE_EXPIRED,
        Stage12ReadRefusal.STALE_ATTEMPT,
    }

    _executions, _turns, calls = server_read_budget(MasterSpecialist.LIVE_OPS)
    exhausted = _adapter(attempt, client, tool_calls_used=calls)
    exhausted.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-budget"), {"aircraft_id": "ac1"})
    assert exhausted.adaptations[0].block_code == "budget_exhausted"
    assert exhausted.adaptations[0].read is None
    assert client.operations == []


def test_unallowlisted_and_multi_resource_tools_are_refused_without_a_read():
    attempt = _consumed()
    client = _aircraft_client()
    adapter = _adapter(attempt, client)
    call = _call(attempt)
    adapter.invoke("scan_everything", call, {})
    assert adapter.adaptations[-1].block_code == "tool_not_allowlisted"
    for tool_name in (
        "search_current_hazards",
        "search_current_impacts",
        "search_current_encounters",
        "get_airport_operational_context",
    ):
        adapter.invoke(tool_name, _call(attempt, "tool-" + tool_name[:12]), {})
        mismatch = describe_live_ops_tool_support(tool_name)
        assert mismatch is not None
        assert mismatch[0] == "multi_resource_tool"
        assert adapter.adaptations[-1].block_code == "multi_resource_tool"
        assert adapter.adaptations[-1].contract_mismatch == mismatch[1]
        assert "cannot represent" in mismatch[1]
        assert adapter.adaptations[-1].read is None
    network = describe_live_ops_tool_support("get_observed_network_state")
    adapter.invoke("get_observed_network_state", _call(attempt, "tool-network"), {})
    assert network is not None
    assert network[0] == "unbounded_population"
    assert adapter.adaptations[-1].block_code == "unbounded_population"
    assert adapter.adaptations[-1].read is None
    for tool_name in ("get_hazard_operational_context", "find_aircraft_by_callsign"):
        adapter.invoke(tool_name, _call(attempt, "tool-" + tool_name[:12]), {})
        assert adapter.adaptations[-1].block_code == "tool_not_wired"
        assert WIRED_LIVE_OPS_TOOL in adapter.adaptations[-1].contract_mismatch
        assert adapter.adaptations[-1].read is None
    adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-args"), {"sql": "select *"})
    assert adapter.adaptations[-1].block_code == "argument_not_allowlisted"
    adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-wild"), {"aircraft_id": "*"})
    assert adapter.adaptations[-1].block_code == "wildcard_resource"
    adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt, "tool-missing"), {})
    assert adapter.adaptations[-1].block_code == "missing_required_argument"
    assert client.operations == []


def test_empty_page_is_not_a_verified_zero():
    attempt = _consumed()
    client = bind_offline_aws_read_client(get_items={})
    adapter = _adapter(attempt, client)
    result = adapter.invoke(WIRED_LIVE_OPS_TOOL, _call(attempt), {"aircraft_id": "ac1"})
    assert client.operations == ["get_item"]
    assert result.status is ToolResultStatus.NOT_FOUND
    assert result.data["found"] is False
    assert "EMPTY_PAGE_NOT_VERIFIED_ZERO" in result.limitations
    assert adapter.adaptations[0].verified_zero is False
    assert adapter.adaptations[0].read.verified_zero is False


def test_host_native_path_reaches_agent_f_without_a_separate_receipt():
    host, _ledger, port = _integration(_live())
    order: list[str] = []

    class OrderingProvider(FakeProvider):
        def complete(self, turn):
            order.append("provider")
            return super().complete(turn)

    provider = OrderingProvider(_success_script())
    client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "ac1"): {
                "aircraft_id": "ac1",
                "source_version": "aircraft-v1",
                "observed_at_utc": OBSERVED,
            }
        },
        on_call=lambda: order.append("dynamodb"),
    )
    runtime = Sprint3CLiveOpsRuntimeInjection(
        provider=provider,
        tables=object(),
        now_epoch=fixtures.NOW,
        tool_call_id_factory=_ids(),
    )
    result = host.run_nonproduction_live_ops(
        port,
        _material(host._record),
        live_ops_runtime=runtime,
        read_client=client,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        population_entity_ids=frozenset({"ac1"}),
    )
    assert order == ["provider", "dynamodb", "provider"]
    assert client.operations == ["get_item"]
    assert result.scoped_read_fed_native_tools is True
    assert result.scoped_read_to_native_tool_seam.code == SCOPED_READ_EXECUTED_BY_NATIVE_TOOL
    adaptation = result.tool_adaptations[0]
    assert result.reconciliations[0].receipt is adaptation.read.receipt
    assert result.orchestration.steps[0].disposition is Stage12StepDisposition.LIVE_OPS_INVOKED
    assert result.response is not None
    assert result.response.claims_admitted is False
    assert result.response.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert result.response.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.response.status_text == STATUS_TEXT_INSUFFICIENT_EVIDENCE
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in result.response.limitation_codes


def test_deny_historical_decision_and_production_flags_stay_closed():
    host, ledger, port = _integration(_live())
    denied = host.assess_denied_authority(port, _material(host._record))
    assert denied.deny_outcomes[0].disposition is Stage12AttemptDisposition.BLOCKED
    assert denied.ledger_write_attempted is False
    assert denied.read_attempted is False
    assert denied.specialist_attempted is False
    assert ledger.operations == []

    historical_host, _historical_ledger, historical_port = _integration(
        _history(),
        capabilities=(HISTORY,),
    )
    historical = historical_host.run_nonproduction_live_ops(
        historical_port,
        _material(historical_host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
    )
    assert historical.orchestration.steps[0].disposition is Stage12StepDisposition.BLOCKED_HISTORICAL_READINESS
    assert historical.scoped_read_fed_native_tools is False

    decision_host, _decision_ledger, decision_port = _integration(
        _decision(),
        capabilities=(RISK,),
        target_candidate_aircraft_id="AC1",
    )
    from wilvor_ai.master_decision_target_resolver import FakeDecisionReadCatalog

    decision = decision_host.run_nonproduction_live_ops(
        decision_port,
        _material(decision_host._record),
        live_ops_runtime=None,
        read_client=None,
        observation_utc=OBSERVED,
        evaluation_utc=EVALUATION,
        decision_catalog=FakeDecisionReadCatalog(aircraft=()),
    )
    assert decision.orchestration.steps[0].disposition is Stage12StepDisposition.BLOCKED_DECISION_TARGET
    assert decision.scoped_read_fed_native_tools is False
    flags = production_boundaries()
    assert flags["production_live_ops_aws_read_enabled"] is False
    assert flags["live_aws_operation_permitted"] is False
    assert flags["production_stage12_scoped_read_enabled"] is False
    assert flags["source_authentication_enabled"] is False
    assert flags["production_grant_issuance_available"] is False
