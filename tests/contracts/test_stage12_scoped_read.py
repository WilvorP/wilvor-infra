"""Stage 12 Agent C: consumed attempts read only through the sealed offline adapter."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.decision_contracts import RiskPresence, StoredRiskLevel
from wilvor_ai.master_authorized_scope import bind_local_test_host
from wilvor_ai.master_contracts import MasterPurpose, MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_ledger import MasterExecutionLedgerState
from wilvor_ai.master_read_resource_guard import (
    ReadOperation,
    server_read_budget,
    server_read_resources,
    server_read_tools,
)
from wilvor_ai.master_trusted_read_executor import (
    HostAuthorityKind,
    ReadBoundaryDenial,
    ReadExecutionOutcome,
    UntrustedReadRequest,
    bind_nonproduction_cancellation,
    issue_production_read_invocation,
    open_production_executor,
)
from wilvor_ai.sprint3c_grant_ledger import DurableConsumedAttempt
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_SCOPED_AWS_READ_ENABLED,
    bind_offline_aws_read_client,
    describe_consumed_attempt_read_binding,
    plan_server_owned_aws_read,
)
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED as LIVE_OPS_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
    authorize_live_ops_tool,
)
from wilvor_ai.stage12_scoped_read import (
    ABSENT_RISK_IS_LOW_RISK,
    APPROVED_SOURCE_ADAPTER,
    CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION,
    EMPTY_PAGE_IS_VERIFIED_ZERO,
    IMPACT_COUNT_ADMITTED,
    POPULATION_COMPLETENESS_INFERRED,
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
    SOURCE_AUTHENTICATION_ENABLED,
    STAGE12_SCOPED_READ_SCHEMA_VERSION,
    PagePopulation,
    Stage12ReadRefusal,
    Stage12ScopedRead,
    guard_authorized_decision_tables,
    guard_authorized_live_ops_tables,
    interpret_stage12_read_page,
    issue_production_stage12_read_invocation,
    open_production_stage12_scoped_read,
)
from wilvor_operational.readers import OperationalTables


LIVE = MasterSpecialist.LIVE_OPS
HISTORY = MasterSpecialist.HISTORICAL_ANALYTICS
DECISION = MasterSpecialist.DECISION
RETRIEVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
HISTORICAL = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
RISK = AgentCapability.EXPLAIN_EXISTING_RISK
ACCEPTED = "2026-10-27T16:00:00Z"
OBSERVED = "2026-10-27T17:30:00Z"
EVALUATED = "2026-10-27T18:00:00Z"
DEADLINE = "2026-10-27T20:00:00Z"
NOW = "2026-10-27T18:30:00Z"
SOURCE_OBSERVED = "2026-10-27T12:00:00Z"
LEASE = "2026-10-27T19:30:00Z"
HIST_START = "2026-10-20T18:00:00Z"
HIST_END = "2026-10-27T18:00:00Z"
EIGHT_DAY_START = "2026-10-19T18:00:00Z"
MODULE = Path(__file__).resolve().parents[2] / "functions" / "shared" / "wilvor_ai" / "stage12_scoped_read.py"


def _live_binding(**overrides: object):
    payload: dict[str, object] = {
        "owner_id": "owner-1",
        "attempt_token": "attempt-1",
        "fence_epoch": 1,
        "grant_nonce": "grant-nonce-1",
        "idempotency_key": "idem-live",
        "payload_fingerprint": "fingerprint-1",
        "ledger_state": LEDGER_EXECUTION_STATE_STARTED,
        "grant_consumption_lifecycle": GRANT_CONSUMPTION_LIFECYCLE,
        "master_request_id": "req-live",
        "planning_session_id": "plan-live",
        "step_id": "step-live",
        "invocation_id": "inv-live",
        "specialist": LIVE,
        "purpose": MasterPurpose.ANSWER,
        "capability": RETRIEVE,
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "tool_name": "get_aircraft_operational_context",
        "resource_id": "aircraft",
        "operation": ReadOperation.GET_ITEM,
        "region_scope": ("CA", "NV"),
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "correlation_id": "corr-live",
    }
    payload.update(overrides)
    return describe_consumed_attempt_read_binding(**payload)


def _historical_binding(**overrides: object):
    payload: dict[str, object] = {
        "owner_id": "owner-hist",
        "attempt_token": "attempt-hist",
        "fence_epoch": 2,
        "grant_nonce": "grant-nonce-hist",
        "idempotency_key": "idem-hist",
        "payload_fingerprint": "fingerprint-hist",
        "ledger_state": LEDGER_EXECUTION_STATE_STARTED,
        "grant_consumption_lifecycle": GRANT_CONSUMPTION_LIFECYCLE,
        "master_request_id": "req-hist",
        "planning_session_id": "plan-hist",
        "step_id": "step-hist",
        "invocation_id": "inv-hist",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": HISTORICAL,
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "tool_name": "list_historical_encounters",
        "resource_id": "historical.encounters",
        "operation": ReadOperation.QUERY,
        "region_scope": ("CA", "NV"),
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "correlation_id": "corr-hist",
        "historical_window": (HIST_START, HIST_END),
    }
    payload.update(overrides)
    return describe_consumed_attempt_read_binding(**payload)


def _decision_binding(**overrides: object):
    payload: dict[str, object] = {
        "owner_id": "owner-dec",
        "attempt_token": "attempt-dec",
        "fence_epoch": 3,
        "grant_nonce": "grant-nonce-dec",
        "idempotency_key": "idem-dec",
        "payload_fingerprint": "fingerprint-dec",
        "ledger_state": LEDGER_EXECUTION_STATE_STARTED,
        "grant_consumption_lifecycle": GRANT_CONSUMPTION_LIFECYCLE,
        "master_request_id": "req-dec",
        "planning_session_id": "plan-dec",
        "step_id": "step-dec",
        "invocation_id": "inv-dec",
        "specialist": DECISION,
        "purpose": MasterPurpose.ANSWER,
        "capability": RISK,
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "tool_name": "get_current_risk_evidence",
        "resource_id": "aircraft",
        "operation": ReadOperation.GET_ITEM,
        "region_scope": ("CA",),
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "correlation_id": "corr-dec",
        "decision_aircraft_id": "AC1",
    }
    payload.update(overrides)
    return describe_consumed_attempt_read_binding(**payload)


def _durable(**overrides: object) -> DurableConsumedAttempt:
    payload: dict[str, object] = {
        "owner_id": "owner-1",
        "attempt_token": "attempt-1",
        "fence_epoch": 1,
        "grant_nonce": "grant-nonce-1",
        "idempotency_key": "idem-durable",
        "payload_fingerprint": "fingerprint-1",
        "state": MasterExecutionLedgerState.STARTED,
        "master_request_id": "req-durable",
        "planning_session_id": "plan-durable",
        "step_id": "step-durable",
        "invocation_id": "inv-durable",
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "specialist": LIVE,
        "purpose": MasterPurpose.ANSWER,
        "capability": RETRIEVE,
        "resource_scope": "aircraft:GET_ITEM",
        "region_scope": "CA,NV",
        "deadline_utc": DEADLINE,
        "correlation_id": "corr-durable",
        "lease_expires_at_utc": LEASE,
        "accepted_at_utc": ACCEPTED,
        "ledger_observed_at_utc": EVALUATED,
    }
    payload.update(overrides)
    return DurableConsumedAttempt(**payload)


def _live_host(**overrides: object):
    payload: dict[str, object] = {
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "specialist": LIVE,
        "purpose": MasterPurpose.ANSWER,
        "capability": RETRIEVE,
        "population_entity_ids": frozenset({"AC1"}),
        "region_state_codes": frozenset({"CA", "NV"}),
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATED,
    }
    payload.update(overrides)
    return bind_local_test_host(**payload)  # type: ignore[arg-type]


def _historical_host(**overrides: object):
    payload: dict[str, object] = {
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": HISTORICAL,
        "population_entity_ids": frozenset({"AC1"}),
        "region_state_codes": frozenset({"CA", "NV"}),
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATED,
        "historical_interval_id": "hist-interval-1",
        "historical_start_utc": HIST_START,
        "historical_end_utc": HIST_END,
    }
    payload.update(overrides)
    return bind_local_test_host(**payload)  # type: ignore[arg-type]


def _decision_host(**overrides: object):
    payload: dict[str, object] = {
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "specialist": DECISION,
        "purpose": MasterPurpose.ANSWER,
        "capability": RISK,
        "population_entity_ids": frozenset({"AC1"}),
        "region_state_codes": frozenset({"CA"}),
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATED,
        "validated_aircraft_ids": frozenset({"AC1"}),
        "row_entity_id": "AC1",
        "row_present": False,
        "risk_presence": RiskPresence.ABSENT,
    }
    payload.update(overrides)
    return bind_local_test_host(**payload)  # type: ignore[arg-type]


def _request(binding: object, **overrides: object) -> UntrustedReadRequest:
    payload: dict[str, object] = {
        "master_request_id": binding.master_request_id,
        "planning_session_id": binding.planning_session_id,
        "step_id": binding.step_id,
        "invocation_id": binding.invocation_id,
        "specialist": binding.specialist,
        "purpose": binding.purpose,
        "capability": binding.capability,
        "tool_name": binding.tool_name,
        "tool_call_id": "tool-1",
        "resource_id": binding.resource_id,
        "operation": binding.operation,
        "requested_arguments": (("aircraft_id", "AC1"),),
        "correlation_id": binding.correlation_id,
    }
    payload.update(overrides)
    return UntrustedReadRequest(**payload)  # type: ignore[arg-type]


def _durable_request(attempt: DurableConsumedAttempt, **overrides: object) -> UntrustedReadRequest:
    payload: dict[str, object] = {
        "master_request_id": attempt.master_request_id,
        "planning_session_id": attempt.planning_session_id,
        "step_id": attempt.step_id,
        "invocation_id": attempt.invocation_id,
        "specialist": attempt.specialist,
        "purpose": attempt.purpose,
        "capability": attempt.capability,
        "tool_name": "get_aircraft_operational_context",
        "tool_call_id": "tool-1",
        "resource_id": "aircraft",
        "operation": ReadOperation.GET_ITEM,
        "requested_arguments": (("aircraft_id", "AC1"),),
        "correlation_id": attempt.correlation_id,
    }
    payload.update(overrides)
    return UntrustedReadRequest(**payload)  # type: ignore[arg-type]


def _read(client: object, attempt: object, request: UntrustedReadRequest, host: object, **kwargs: object):
    reader = Stage12ScopedRead(client, now_utc=kwargs.pop("now_utc", NOW))  # type: ignore[arg-type]
    return reader.execute(
        attempt,
        request,
        host,
        tool_call_id="tool-1",
        action_id="read-1",
        **kwargs,  # type: ignore[arg-type]
    )


def _not_evidence(result: object) -> None:
    assert result.schema_version == STAGE12_SCOPED_READ_SCHEMA_VERSION
    assert result.approved_source_adapter is False
    assert result.production_read_executed is False
    assert result.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.verified_zero is False
    assert result.geographic_impact_verified is False
    assert result.population_complete is False
    assert result.california_label_establishes_intersection is False
    assert result.absent_risk_is_low is False
    assert result.impact_count_admitted is False
    assert result.affected_aircraft_count is None
    assert result.inferred_risk_level is None
    assert result.distributed_exactly_once is False
    assert result.receipt.approved_source_adapter is False
    assert result.receipt.verified_zero_minted is False
    assert result.receipt.geographic_impact_verified is False
    assert result.receipt.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.receipt.geographic_coverage == "NOT_ESTABLISHED"
    with pytest.raises(ContractValidationError, match="stage12_read_is_not_source_authentication"):
        bool(result)
    with pytest.raises(ContractValidationError, match="read_receipt_is_not_a_grant"):
        bool(result.receipt)


def test_closed_flags_and_production_entrypoints_stay_closed():
    assert PRODUCTION_STAGE12_SCOPED_READ_ENABLED is False
    assert SOURCE_AUTHENTICATION_ENABLED is False
    assert APPROVED_SOURCE_ADAPTER is False
    assert EMPTY_PAGE_IS_VERIFIED_ZERO is False
    assert ABSENT_RISK_IS_LOW_RISK is False
    assert CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION is False
    assert POPULATION_COMPLETENESS_INFERRED is False
    assert IMPACT_COUNT_ADMITTED is False
    assert PRODUCTION_SCOPED_AWS_READ_ENABLED is False
    assert LIVE_AWS_OPERATION_PERMITTED is False
    assert PRODUCTION_LIVE_OPS_AWS_READ_ENABLED is False
    assert LIVE_OPS_AWS_OPERATION_PERMITTED is False
    with pytest.raises(ContractValidationError, match="production_read_executor_not_enabled"):
        open_production_stage12_scoped_read()
    with pytest.raises(ContractValidationError, match="production_grant_issuer_not_integrated"):
        issue_production_stage12_read_invocation()
    with pytest.raises(ContractValidationError, match="production_read_executor_not_enabled"):
        open_production_executor()
    with pytest.raises(ContractValidationError, match="production_grant_issuer_not_integrated"):
        issue_production_read_invocation()


def test_permitted_get_item_and_query_bind_the_receipt_to_the_fence():
    client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {
                "aircraft_id": "AC1",
                "source_version": "aircraft-v1",
                "observed_at_utc": SOURCE_OBSERVED,
                "latitude": "37.6",
                "longitude": "-122.4",
                "region": "California",
                "hazard_text": "SIGMET California",
            }
        },
        query_pages={
            "historical.encounters": [
                {
                    "Items": [
                        {
                            "record_id": "enc-1",
                            "aircraft_id": "AC1",
                            "source_version": "enc-v1",
                            "observed_at_utc": SOURCE_OBSERVED,
                        }
                    ],
                    "query_id": "source-query-9",
                }
            ]
        },
    )
    attempt = _durable()
    reader = Stage12ScopedRead(client, now_utc=NOW)
    got = reader.execute(
        attempt,
        _durable_request(attempt),
        _live_host(),
        tool_call_id="tool-1",
        action_id="read-get",
        location_hint="California",
        census_region_name="California",
        sigmet_region_string="Oakland FIR SIGMET",
    )
    assert got.refusal is None
    assert got.population is PagePopulation.OBSERVED_PAGE
    assert got.adapter_invoked is True
    assert got.regional_text_presented is True
    assert got.california_label_establishes_intersection is False
    receipt = got.receipt
    assert receipt.outcome is ReadExecutionOutcome.COMPLETED
    assert receipt.authority_kind is HostAuthorityKind.NONPRODUCTION_TEST_ADAPTER
    assert receipt.operation is ReadOperation.GET_ITEM
    assert receipt.resource_id == "aircraft"
    assert receipt.tool_call_id == "tool-1"
    assert got.binding is not None
    assert got.binding.tool_name == "get_aircraft_operational_context"
    assert receipt.master_request_id == attempt.master_request_id
    assert receipt.planning_session_id == attempt.planning_session_id
    assert receipt.step_id == attempt.step_id
    assert receipt.invocation_id == attempt.invocation_id
    assert receipt.principal_ref == attempt.principal_ref
    assert receipt.policy_revision == attempt.policy_revision
    assert receipt.grant_nonce == attempt.grant_nonce
    assert receipt.idempotency_key == attempt.idempotency_key
    assert receipt.correlation_id == attempt.correlation_id
    assert receipt.record_ids == ("AC1",)
    assert receipt.rows_returned == 1
    assert receipt.source_name == "aircraft"
    assert receipt.source_version == "aircraft-v1"
    assert receipt.query_id is None
    assert receipt.page_index == 0
    assert receipt.has_more is False
    assert receipt.truncated is False
    assert receipt.page_empty is False
    assert receipt.accepted_at_utc == ACCEPTED
    assert receipt.deadline_utc == DEADLINE
    assert receipt.source_reported_observed_at_utc == SOURCE_OBSERVED
    assert receipt.source_reported_observed_at_utc != receipt.deadline_utc
    assert receipt.source_reported_observed_at_utc != receipt.accepted_at_utc
    assert ("aircraft_id", "AC1") in receipt.executed_arguments
    assert got.server_plan is not None
    assert got.server_plan.method == "get_item"
    assert got.server_plan.table_name == "aircraft"
    assert client.requests[0]["TableName"] == "aircraft"
    assert client.requests[0]["ConsistentRead"] is True
    assert "ExclusiveStartKey" not in client.requests[0]
    assert got.fence_epoch == attempt.fence_epoch
    assert got.owner_id == attempt.owner_id
    assert got.attempt_token == attempt.attempt_token

    queried = _read(
        client,
        _historical_binding(),
        _request(
            _historical_binding(),
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", HIST_START),
                ("end_utc", HIST_END),
            ),
        ),
        _historical_host(),
    )
    assert queried.refusal is None
    assert queried.population is PagePopulation.OBSERVED_PAGE
    assert queried.population_complete is False
    assert queried.receipt.operation is ReadOperation.QUERY
    assert queried.receipt.query_id == "source-query-9"
    assert queried.receipt.source_version == "enc-v1"
    assert queried.receipt.source_name == "historical.encounters"
    assert queried.receipt.record_ids == ("enc-1",)
    assert queried.receipt.has_more is False
    assert queried.server_plan is not None
    assert queried.server_plan.method == "query"
    assert queried.server_plan.table_name == "historical.encounters"
    assert "ExclusiveStartKey" not in client.requests[-1]
    _not_evidence(got)
    _not_evidence(queried)


def test_unauthorized_operations_and_wrapped_tables_do_not_scan_or_write():
    client = bind_offline_aws_read_client(
        get_items={("aircraft", "AC1"): {"aircraft_id": "AC1", "source_version": "aircraft-v1"}}
    )
    binding = _live_binding()
    host = _live_host()
    scanned = _read(client, binding, _request(binding, operation=ReadOperation.SCAN), host)
    sql = _read(
        client,
        binding,
        _request(binding, requested_arguments=(("aircraft_id", "AC1"), ("sql", "SELECT * FROM aircraft"))),
        host,
    )
    write = _read(client, binding, _request(binding, tool_name="put_item"), host)
    wildcard = _read(client, binding, _request(binding, resource_id="all_tables"), host)
    arn = _read(
        client,
        binding,
        _request(binding, resource_id="arn:aws:dynamodb:us-west-1:123:table/aircraft"),
        host,
    )
    assert scanned.refusal is Stage12ReadRefusal.SCAN_NOT_PERMITTED
    assert ReadBoundaryDenial.SCAN_NOT_PERMITTED in scanned.receipt.denial_reasons
    assert sql.refusal is Stage12ReadRefusal.ARBITRARY_SQL
    assert ReadBoundaryDenial.ARBITRARY_SQL in sql.receipt.denial_reasons
    assert write.refusal is Stage12ReadRefusal.WRITE_NOT_PERMITTED
    assert wildcard.refusal is Stage12ReadRefusal.WILDCARD_RESOURCE
    assert arn.refusal is Stage12ReadRefusal.ARBITRARY_TABLE_ARN
    assert client.operations == []
    for result in (scanned, sql, write, wildcard, arn):
        assert result.adapter_invoked is False
        _not_evidence(result)

    class _Handle:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def get_item(self, **_kwargs: object) -> dict[str, object]:
            self.calls.append("get_item")
            return {}

        def query(self, **_kwargs: object) -> dict[str, object]:
            self.calls.append("query")
            return {"Items": []}

        def scan(self, **_kwargs: object) -> dict[str, object]:
            self.calls.append("scan")
            return {"Items": [{"aircraft_id": "AC1"}]}

    handle = _Handle()
    tables = OperationalTables(
        aircraft=handle,
        projections=handle,
        projection_points=handle,
        hazards=handle,
        hazard_coordinates=handle,
        encounters=handle,
        risks=handle,
        airports=handle,
        metar=handle,
        taf=handle,
        taf_periods=handle,
        airport_assessments=handle,
        recommendations=handle,
        alerts=handle,
    )
    authorization = authorize_live_ops_tool(
        binding,
        tool_name=binding.tool_name,
        arguments={"aircraft_id": "AC1"},
        requested_resource_id=binding.resource_id,
        requested_operation=binding.operation,
    )
    wrapped = guard_authorized_live_ops_tables(tables, authorization)
    with pytest.raises(ContractValidationError, match="scan_not_permitted"):
        wrapped.aircraft.scan()
    decision_tables = guard_authorized_decision_tables(tables)
    with pytest.raises(ContractValidationError, match="scan_not_permitted"):
        decision_tables.aircraft.scan()
    assert "scan" not in handle.calls
    assert "SCAN" not in str(server_read_resources(LIVE, "get_aircraft_operational_context"))
    assert "get_aircraft_operational_context" in server_read_tools(LIVE)


def test_table_escalation_and_scope_mismatch_stop_before_the_adapter():
    client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {"aircraft_id": "AC1"},
            ("hazards", "HZ1"): {"hazard_id": "HZ1"},
        }
    )
    binding = _live_binding()
    escalated = _read(
        client,
        binding,
        _request(
            binding,
            tool_name="get_hazard_operational_context",
            resource_id="hazards",
            requested_arguments=(("hazard_id", "HZ1"),),
        ),
        _live_host(),
    )
    assert escalated.refusal is Stage12ReadRefusal.TABLE_ESCALATION
    assert ReadBoundaryDenial.RESOURCE_MISMATCH in escalated.receipt.denial_reasons
    assert escalated.adapter_invoked is False

    principal = _read(
        client,
        binding,
        _request(binding),
        _live_host(principal_ref="other-principal"),
    )
    assert principal.refusal is Stage12ReadRefusal.SCOPE_MISMATCH
    assert principal.adapter_invoked is False

    caller_scope = _read(
        client,
        binding,
        _request(binding, caller_scope={"region": "US"}),
        _live_host(),
    )
    assert caller_scope.refusal is Stage12ReadRefusal.SCOPE_MISMATCH
    assert caller_scope.adapter_invoked is False

    session = _read(
        client,
        binding,
        _request(binding, planning_session_id="other-session"),
        _live_host(),
    )
    assert session.refusal is Stage12ReadRefusal.IDENTITY_MISMATCH
    assert session.adapter_invoked is False
    assert client.operations == []
    _not_evidence(escalated)
    _not_evidence(principal)
    _not_evidence(caller_scope)


def test_stale_and_unconsumed_attempts_are_rejected():
    client = bind_offline_aws_read_client(
        get_items={("aircraft", "AC1"): {"aircraft_id": "AC1", "source_version": "aircraft-v1"}}
    )
    binding = _live_binding()
    stale_fence = _read(
        client,
        binding,
        _request(binding),
        _live_host(),
        expected_fence_epoch=binding.fence_epoch + 1,
    )
    assert stale_fence.refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert stale_fence.adapter_invoked is False

    reserved = _durable(state=MasterExecutionLedgerState.RESERVED, idempotency_key="idem-reserved", invocation_id="inv-reserved")
    unconsumed = _read(client, reserved, _durable_request(reserved), _live_host())
    assert unconsumed.refusal is Stage12ReadRefusal.UNCONSUMED_ATTEMPT
    assert unconsumed.adapter_invoked is False

    expired = _durable(
        lease_expires_at_utc="2026-10-27T18:00:00Z",
        idempotency_key="idem-expired",
        invocation_id="inv-expired",
        correlation_id="corr-expired",
    )
    leased = _read(client, expired, _durable_request(expired), _live_host())
    assert leased.refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert leased.adapter_invoked is False

    cancelled = _durable(
        state=MasterExecutionLedgerState.CANCELLED,
        idempotency_key="idem-cancelled-attempt",
        invocation_id="inv-cancelled-attempt",
        correlation_id="corr-cancelled-attempt",
    )
    finished = _read(client, cancelled, _durable_request(cancelled), _live_host())
    assert finished.refusal is Stage12ReadRefusal.STALE_ATTEMPT
    assert client.operations == []
    _not_evidence(stale_fence)
    _not_evidence(unconsumed)


def test_cancellation_deadline_and_read_budget_stop_before_the_adapter():
    client = bind_offline_aws_read_client(
        get_items={("aircraft", "AC1"): {"aircraft_id": "AC1", "observed_at_utc": SOURCE_OBSERVED}}
    )
    binding = _live_binding()
    cancellation = bind_nonproduction_cancellation()
    cancellation.cancel()
    cancelled = _read(
        client,
        binding,
        _request(binding),
        _live_host(),
        cancellation=cancellation,
        location_hint="California",
    )
    assert cancelled.refusal is Stage12ReadRefusal.CANCELLED
    assert cancelled.adapter_invoked is False

    expired = _read(
        client,
        binding,
        _request(binding),
        _live_host(),
        now_utc=DEADLINE,
    )
    assert expired.refusal is Stage12ReadRefusal.DEADLINE_EXPIRED
    assert expired.adapter_invoked is False

    _executions, _turns, tool_ceiling = server_read_budget(LIVE)
    exhausted_binding = _live_binding(tool_calls_used=tool_ceiling)
    exhausted = _read(client, exhausted_binding, _request(exhausted_binding), _live_host())
    assert exhausted.refusal is Stage12ReadRefusal.BUDGET_EXHAUSTED
    assert ReadBoundaryDenial.BUDGET_EXHAUSTED in exhausted.receipt.denial_reasons
    assert exhausted.adapter_invoked is False
    assert client.operations == []
    _not_evidence(cancelled)
    _not_evidence(expired)
    _not_evidence(exhausted)


def test_seven_day_window_is_rejected_rather_than_clipped():
    client = bind_offline_aws_read_client(
        query_pages={"historical.encounters": [{"Items": [{"record_id": "enc-1", "aircraft_id": "AC1"}]}]}
    )
    binding = _historical_binding()
    result = _read(
        client,
        binding,
        _request(
            binding,
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", EIGHT_DAY_START),
                ("end_utc", HIST_END),
            ),
        ),
        _historical_host(),
    )
    assert result.refusal is Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION
    assert result.adapter_invoked is False
    assert result.binding is not None
    assert result.binding.historical_window == (HIST_START, HIST_END)
    assert client.operations == []
    _not_evidence(result)


def test_repeated_idempotency_key_hits_the_adapter_once():
    client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {
                "aircraft_id": "AC1",
                "source_version": "aircraft-v1",
                "observed_at_utc": SOURCE_OBSERVED,
            }
        }
    )
    binding = _live_binding()
    reader = Stage12ScopedRead(client, now_utc=NOW)
    request = _request(binding)
    host = _live_host()
    first = reader.execute(
        binding,
        request,
        host,
        tool_call_id="tool-1",
        action_id="read-1",
        location_hint="California",
    )
    second = reader.execute(
        binding,
        request,
        host,
        tool_call_id="tool-1",
        action_id="read-2",
        location_hint="California",
    )
    assert first.refusal is None
    assert second is first
    assert client.operations == ["get_item"]
    _not_evidence(first)


def test_partial_pagination_is_not_a_complete_population():
    client = bind_offline_aws_read_client(
        query_pages={
            "historical.encounters": [
                {
                    "Items": [
                        {
                            "record_id": "enc-1",
                            "aircraft_id": "AC1",
                            "source_version": "enc-v1",
                            "observed_at_utc": SOURCE_OBSERVED,
                        }
                    ],
                    "LastEvaluatedKey": {"record_id": {"S": "secret-page-token"}},
                    "query_id": "source-query-partial",
                }
            ]
        }
    )
    binding = _historical_binding()
    result = _read(
        client,
        binding,
        _request(
            binding,
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", HIST_START),
                ("end_utc", HIST_END),
            ),
        ),
        _historical_host(),
    )
    assert result.refusal is None
    assert result.population is PagePopulation.INCOMPLETE_PAGE
    assert result.population_complete is False
    assert result.verified_zero is False
    assert result.receipt.has_more is True
    assert result.receipt.truncated is True
    assert result.receipt.partial_pagination is True
    assert result.receipt.page_empty is False
    assert result.receipt.record_ids == ("enc-1",)
    assert result.receipt.query_id == "source-query-partial"
    assert "ExclusiveStartKey" not in client.requests[0]
    assert client.operations == ["query"]
    plan = plan_server_owned_aws_read(
        "historical.encounters",
        ReadOperation.QUERY,
        {"aircraft_id": "AC1", "start_utc": HIST_START, "end_utc": HIST_END, "limit": 25},
    )
    page = interpret_stage12_read_page(
        {
            "Items": [{"record_id": {"S": "enc-1"}, "aircraft_id": {"S": "AC1"}}],
            "LastEvaluatedKey": {"record_id": {"S": "secret-page-token"}},
            "query_id": "source-query-partial",
        },
        plan,
        now_utc=NOW,
        row_limit=25,
    )
    assert page.has_more is True
    assert page.record_ids == ("enc-1",)
    empty = interpret_stage12_read_page({"Items": []}, plan, now_utc=NOW, row_limit=25)
    assert empty.record_ids == ()
    assert empty.has_more is False
    _not_evidence(result)


def test_empty_page_and_missing_record_are_not_a_verified_zero():
    empty_client = bind_offline_aws_read_client(
        query_pages={"historical.encounters": [{"Items": [], "query_id": "source-query-empty"}]}
    )
    binding = _historical_binding()
    empty = _read(
        empty_client,
        binding,
        _request(
            binding,
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", HIST_START),
                ("end_utc", HIST_END),
            ),
        ),
        _historical_host(),
        location_hint="California",
        sigmet_region_string="California SIGMET",
    )
    assert empty.refusal is None
    assert empty.population is PagePopulation.EMPTY_PAGE
    assert empty.population is not PagePopulation.MISSING_RECORD
    assert empty.receipt.page_empty is True
    assert empty.receipt.record_ids == ()
    assert empty.receipt.rows_returned == 0
    assert empty.verified_zero is False
    assert empty.receipt.verified_zero_minted is False
    assert empty.affected_aircraft_count is None
    assert empty.population_complete is False
    assert empty.california_label_establishes_intersection is False

    missing_client = bind_offline_aws_read_client()
    live = _live_binding()
    missing = _read(missing_client, live, _request(live), _live_host(), location_hint="California")
    assert missing.refusal is None
    assert missing.population is PagePopulation.MISSING_RECORD
    assert missing.population is not PagePopulation.EMPTY_PAGE
    assert missing.receipt.page_empty is True
    assert missing.receipt.operation is ReadOperation.GET_ITEM
    assert missing.verified_zero is False
    assert missing.affected_aircraft_count is None
    _not_evidence(empty)
    _not_evidence(missing)


def test_malformed_source_metadata_and_missing_source_version_stay_absent():
    malformed_client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {
                "aircraft_id": "AC1",
                "source_version": "aircraft-v1",
                "observed_at_utc": "yesterday",
            }
        }
    )
    binding = _live_binding()
    malformed = _read(malformed_client, binding, _request(binding), _live_host())
    assert malformed.refusal is Stage12ReadRefusal.MALFORMED_SOURCE_METADATA
    assert malformed.source_metadata_malformed is True
    assert malformed.population is PagePopulation.NOT_OBSERVED
    assert malformed.receipt.outcome is ReadExecutionOutcome.EXCEPTION
    assert malformed.receipt.source_version is None
    assert malformed.receipt.record_ids == ()
    assert malformed.verified_zero is False
    assert malformed_client.operations == ["get_item"]

    missing_version_client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {
                "aircraft_id": "AC1",
                "observed_at_utc": SOURCE_OBSERVED,
                "region": "California",
            }
        }
    )
    absent = _read(missing_version_client, binding, _request(binding), _live_host(), location_hint="California")
    assert absent.refusal is None
    assert absent.population is PagePopulation.OBSERVED_PAGE
    assert absent.source_version_absent is True
    assert absent.source_metadata_malformed is False
    assert absent.receipt.source_version is None
    assert absent.receipt.record_ids == ("AC1",)
    assert absent.receipt.source_reported_observed_at_utc == SOURCE_OBSERVED
    assert absent.california_label_establishes_intersection is False
    _not_evidence(malformed)
    _not_evidence(absent)


def test_missing_risk_is_not_low_and_a_live_client_is_not_called():
    client = bind_offline_aws_read_client()
    binding = _decision_binding()
    missing = _read(
        client,
        binding,
        _request(binding),
        _decision_host(),
        missing_risk_means_low=True,
    )
    assert missing.adapter_invoked is False
    assert missing.absent_risk_is_low is False
    assert missing.inferred_risk_level is None
    assert missing.verified_zero is False
    assert client.operations == []

    class PretendBoto:
        def get_item(self, **_kwargs: object) -> dict[str, object]:
            raise AssertionError("live get_item")

        def query(self, **_kwargs: object) -> dict[str, object]:
            raise AssertionError("live query")

        def scan(self, **_kwargs: object) -> dict[str, object]:
            raise AssertionError("live scan")

    live = _read(PretendBoto(), _live_binding(), _request(_live_binding()), _live_host())
    assert live.refusal is Stage12ReadRefusal.LIVE_AWS_NOT_INITIATED
    assert live.adapter_invoked is False
    assert live.production_read_executed is False
    _not_evidence(missing)
    _not_evidence(live)


def test_decision_aircraft_id_stays_on_the_server_scope_and_low_is_not_inferred():
    client = bind_offline_aws_read_client(
        get_items={
            ("aircraft", "AC1"): {
                "aircraft_id": "AC1",
                "source_version": "risk-v1",
                "observed_at_utc": SOURCE_OBSERVED,
                "risk_level": "LOW",
            }
        }
    )
    binding = _decision_binding(idempotency_key="idem-dec-server", invocation_id="inv-dec-server", correlation_id="corr-dec-server")
    host = _decision_host(
        row_present=True,
        risk_presence=RiskPresence.PRESENT,
        stored_risk_level=StoredRiskLevel.MEDIUM,
    )
    matched = _read(client, binding, _request(binding), host)
    assert matched.refusal is None
    assert matched.adapter_invoked is True
    assert matched.receipt.effective_decision_aircraft_id == "AC1"
    assert matched.receipt.effective_decision_recommendation_id is None
    assert matched.inferred_risk_level is None
    assert matched.absent_risk_is_low is False
    assert matched.receipt.source_version == "risk-v1"

    substituted = _decision_binding(
        idempotency_key="idem-dec-caller",
        invocation_id="inv-dec-caller",
        correlation_id="corr-dec-caller",
    )
    caller = _read(
        client,
        substituted,
        _request(substituted, requested_arguments=(("aircraft_id", "AC9"),)),
        host,
    )
    assert caller.refusal is Stage12ReadRefusal.SCOPE_MISMATCH
    assert caller.adapter_invoked is False
    assert caller.receipt.effective_decision_aircraft_id != "AC9"
    assert ReadBoundaryDenial.DECISION_TARGET_MISMATCH in caller.receipt.denial_reasons
    assert client.operations == ["get_item"]
    _not_evidence(matched)
    _not_evidence(caller)


def test_module_source_does_not_construct_a_client_or_follow_a_scan():
    source = MODULE.read_text(encoding="utf-8")
    forbidden = ("boto3", "botocore", "datetime.now", "os.environ", "getenv(", ".scan(", "execute_statement(")
    for token in forbidden:
        assert token not in source
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "boto3" not in imported
    assert "botocore" not in imported
    assert "wilvor_ai.stage12_evidence_reconciliation" not in imported
    assert "wilvor_ai.stage12_specialist_orchestration" not in imported
    assert "wilvor_ai.stage12_grounded_response" not in imported
