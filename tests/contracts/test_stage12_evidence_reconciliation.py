"""Stage 12 Agent E: MA4 verification stays fail-closed.

Forged receipts, local fakes, matching identifiers, and model text do not
promote operational aviation facts. Production admission stays closed.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixtures.live_ops_public_examples import (
    SYNTHETIC_CORRELATION_ID,
    SYNTHETIC_REQUEST_ID,
    completed_all_verified,
    none_verified,
    sample_request,
    trusted_context,
)
from wilvor_ai.contracts import AgentCapability, ContractValidationError, FreshnessStatus
from wilvor_ai.decision_model_contracts import DecisionUnsupportedReason
from wilvor_ai.decision_specialist_runtime_contracts import (
    DecisionSpecialistRunResult,
    DecisionSpecialistRunStatus,
    DecisionTargetMode,
)
from wilvor_ai.master_authenticated_read_receipt import (
    SOURCE_AUTHENTICATED_READ_AVAILABLE,
    ApprovedExecutorAction,
    DescriptiveReadContext,
    HostIssuedReadReceipt,
    LocalAdapterObservation,
    LocalTrustedReadHost,
    ObservedSourceRow,
)
from wilvor_ai.master_contracts import (
    MasterInvocationAuthorization,
    MasterProductionAuthority,
    MasterPurpose,
    MasterRequirement,
    MasterSpecialist,
)
from wilvor_ai.master_evidence_admission import (
    LiveOpsAdmissionSources,
    MasterAdmissionReason,
    MasterAdmissionStatus,
    MasterEvidenceAdmissionInput,
    MasterSourceAuthenticity,
    MasterTemporalLimitation,
)
from wilvor_ai.master_evidence_comparability import (
    MasterComparisonCategory,
    MasterComparisonEligibility,
    MasterComparisonRequest,
)
from wilvor_ai.master_evidence_corroboration import MasterEvidenceCorroborationInput
from wilvor_ai.master_execution_ledger import MasterExecutionLedgerState
from wilvor_ai.master_host_evidence_integration import (
    PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED,
    ExpectedObservationClocks,
)
from wilvor_ai.master_parallel_contracts import MasterResponseLimitation
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.master_specialist_runtime_contract import admit_evidence
from wilvor_ai.master_trusted_read_executor import (
    HostAuthorityKind,
    MasterTrustedReadExecutor,
    NonproductionAdapterSpec,
    NonproductionReadPage,
    ReadExecutionOutcome,
    ReadReceiptCandidate,
    UntrustedReadRequest,
    bind_nonproduction_cancellation,
    bind_nonproduction_host_clock,
    bind_nonproduction_read_registry,
    bind_nonproduction_test_invocation,
)
from wilvor_ai.specialist_contracts import SpecialistResult, SpecialistStatus, UnsupportedReason, VerifierOutcome
from wilvor_ai.specialist_runtime_contracts import HistoricalSpecialistRunResult, SpecialistRunStatus
from wilvor_ai.sprint3c_evidence_response import PRODUCTION_MA4_ADMISSION_AVAILABLE
from wilvor_ai.sprint3c_grant_ledger import DurableConsumedAttempt
from wilvor_ai.sprint3d_source_evidence import (
    ABSENT_RISK_IS_LOW_RISK,
    EMPTY_PAGE_CREATES_VERIFIED_ZERO,
    GLOBAL_EVIDENCE_ADMISSION_ENABLED,
    REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
    SOURCE_LABEL_ESTABLISHES_GEOGRAPHY,
    AwsSourcePage,
    CorrectnessVerdict,
    GeographicBasis,
    GeographicCoverage,
    ObservedSourceRecord,
    RejectedClaim,
    SourceAuthenticity,
    SourceEvidenceHost,
    SourceReadInvocation,
    SupportedFactualClaim,
    shared_contract_blockers,
)
from wilvor_ai.contracts import TemporalScope
from wilvor_ai.stage12_evidence_reconciliation import (
    STAGE12_ABSENT_RISK_IS_LOW_RISK,
    STAGE12_CLAIMS_ADMITTED,
    STAGE12_EMPTY_PAGE_CREATES_VERIFIED_ZERO,
    STAGE12_LOCAL_AUTHENTICITY_IS_MASTER_AUTHENTICITY,
    STAGE12_MATCHING_IDS_ESTABLISH_OPERATIONAL_FACTS,
    STAGE12_MODEL_TEXT_IS_AVIATION_EVIDENCE,
    STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED,
    STAGE12_REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
    Stage12CorrelationDefect,
    Stage12EvidenceClass,
    Stage12EvidenceDecision,
    Stage12EvidenceReconciliation,
    Stage12EvidenceReconciliationRequest,
    reconcile_stage12_evidence,
    stage12_blocked_authority_transitions,
    stage12_downstream_types,
)
from wilvor_ai.contracts import ToolResultStatus


AS_OF = "2026-01-15T00:00:00Z"
OBSERVED = "2026-01-15T00:00:00Z"
DEADLINE = "2026-01-15T00:05:00Z"
SOURCE_OBSERVED = "2026-01-14T12:00:00Z"
START = "2026-01-08T00:00:00Z"
END = "2026-01-15T00:00:00Z"
ACCEPTED = "2026-10-20T12:00:00Z"
QUERY_CLOCK = "2026-10-20T12:00:01Z"
SOURCE_CLOCK = "2026-10-20T12:00:02Z"
EVALUATION = "2026-10-20T12:00:03Z"
SOURCE_DEADLINE = "2026-10-20T18:00:00Z"
SQUARE = ((0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0), (0.0, 0.0))
OUTSIDE = ((10.0, 10.0), (12.0, 10.0), (12.0, 12.0), (10.0, 12.0), (10.0, 10.0))
HISTORY = MasterSpecialist.HISTORICAL_ANALYTICS
LIVE = MasterSpecialist.LIVE_OPS
DECISION = MasterSpecialist.DECISION
HISTORICAL_CAP = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
OPERATIONAL = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
SECTION_3_BLOCKERS = (
    "MasterSourceAuthenticity has only NOT_ESTABLISHED",
    "MasterAdmissionStatus has no ADMITTED member",
    "MasterResponsePolicyState has no factual member",
    "render_master_response keeps claims_admitted false",
    "PRODUCTION_MA4_ADMISSION_AVAILABLE stays false",
    "SOURCE_AUTHENTICATED_READ_AVAILABLE stays false",
    "PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED stays false",
    "Agent C approved_source_adapter stays false",
    "verified zero still requires VERIFIED_ZERO_ALWAYS_MISSING",
    "HistoricalSpecialistRunResult still omits source_version and query_id",
    "an empty page is not a verified zero",
    "missing risk is not LOW",
    "a source label or California text is not geographic proof",
)


class Clock:
    def __init__(self, *instants: str) -> None:
        self.instants = list(instants)

    def now_utc(self) -> str:
        if not self.instants:
            raise AssertionError("clock exhausted")
        return self.instants.pop(0)


def _closed(result: Stage12EvidenceReconciliation) -> None:
    assert result.claims_admitted is False
    assert result.operational_fact_admitted is False
    assert result.verified_zero_established is False
    assert result.impact_count_admitted is False
    assert result.low_risk_admitted is False
    assert result.geographic_impact_established is False
    assert result.production_fact_admission_enabled is False
    assert result.local_authenticity_promoted is False
    assert result.evidence_verified is False
    assert result.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.production_authority is MasterProductionAuthority.DENIED
    assert result.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert result.request_coverage.value == "NOT_ESTABLISHED"
    assert result.admissions.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.admissions.evidence_verified is False
    assert result.admissions.production_authority is MasterProductionAuthority.DENIED
    assert MasterTemporalLimitation.FRESHNESS_UNKNOWN in result.admissions.admissions[0].temporal_limitations
    assert MasterAdmissionReason.SOURCE_AUTHENTICITY_NOT_ESTABLISHED in result.admissions.admissions[0].reason_codes
    assert MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED in result.response_limitations
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in result.limitation_codes
    assert Stage12EvidenceClass.INDEPENDENTLY_AUTHENTICATED not in result.evidence_classes
    assert result.shared_contract_blockers == SECTION_3_BLOCKERS
    assert bool(result) is False
    assert "ADMITTED" not in {item.value for item in MasterAdmissionStatus}
    assert list(MasterSourceAuthenticity) == [MasterSourceAuthenticity.NOT_ESTABLISHED]


def _authorization(**overrides: object) -> MasterInvocationAuthorization:
    values: dict[str, object] = {
        "master_request_id": "master-req-1",
        "invocation_id": "inv-1",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "requirement": MasterRequirement.REQUIRED,
        "requested_evaluation_time_utc": AS_OF,
    }
    values.update(overrides)
    return MasterInvocationAuthorization(**values)  # type: ignore[arg-type]


def _historical(**overrides: object) -> SpecialistResult:
    values: dict[str, object] = {
        "status": SpecialistStatus.ANSWERED,
        "answer": "Historical specialist artifact for structural admission.",
        "temporal_scope": TemporalScope.HISTORICAL,
        "evaluated_as_of_utc": AS_OF,
        "tool_results": (),
        "verified_claims": (),
        "limitations": (),
        "unsupported_reason": None,
        "verifier_outcome": VerifierOutcome.NOT_RUN,
    }
    values.update(overrides)
    return SpecialistResult(**values)  # type: ignore[arg-type]


def _decision(**overrides: object) -> DecisionSpecialistRunResult:
    values: dict[str, object] = {
        "status": DecisionSpecialistRunStatus.UNSUPPORTED,
        "mode": DecisionTargetMode.AIRCRAFT,
        "aircraft_id": "ac-1",
        "recommendation_id": None,
        "tool_results": (),
        "evidence_snapshots": (),
        "evidence_bindings": (),
        "invocations": (),
        "proposed_claims": (),
        "verification": None,
        "render": None,
        "unsupported_reason": DecisionUnsupportedReason.INSUFFICIENT_EVIDENCE,
        "runtime_errors": (),
        "collection_partial_reason": None,
        "validation_feedback": (),
        "provider_turn_count": 0,
        "executed_tool_call_count": 0,
        "executed_persisted_call_count": 0,
        "terminal_kind": None,
    }
    values.update(overrides)
    return DecisionSpecialistRunResult(**values)  # type: ignore[arg-type]


def _attempt(**overrides: object) -> DurableConsumedAttempt:
    values: dict[str, object] = {
        "owner_id": "worker-a",
        "attempt_token": "attempt-token-1",
        "fence_epoch": 1,
        "grant_nonce": "nonce-1",
        "idempotency_key": "idem-1",
        "payload_fingerprint": "fingerprint-1",
        "state": MasterExecutionLedgerState.STARTED,
        "master_request_id": "master-req-1",
        "planning_session_id": "plan-1",
        "step_id": "step-1",
        "invocation_id": "inv-1",
        "principal_ref": "principal-1",
        "policy_revision": "policy-rev-1",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": HISTORICAL_CAP,
        "resource_scope": "historical.encounters",
        "region_scope": "ops",
        "deadline_utc": DEADLINE,
        "correlation_id": "corr-1",
        "lease_expires_at_utc": DEADLINE,
        "accepted_at_utc": OBSERVED,
        "ledger_observed_at_utc": "2026-01-15T00:00:01Z",
    }
    values.update(overrides)
    return DurableConsumedAttempt(**values)  # type: ignore[arg-type]


def _host_invocation(**overrides: object):
    values: dict[str, object] = {
        "master_request_id": "master-req-1",
        "planning_session_id": "plan-1",
        "step_id": "step-1",
        "invocation_id": "inv-1",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": HISTORICAL_CAP,
        "tool_name": "list_historical_encounters",
        "tool_call_id": "tool-call-1",
        "resource_id": "historical.encounters",
        "operation": ReadOperation.QUERY,
        "principal_ref": "principal-1",
        "policy_revision": "policy-rev-1",
        "accepted_at_utc": OBSERVED,
        "deadline_utc": DEADLINE,
        "idempotency_key": "idem-1",
        "grant_nonce": "nonce-1",
        "executions_used": 0,
        "model_turns_used": 0,
        "tool_calls_used": 0,
        "timeout_budget_seconds": 30,
        "historical_start_utc": START,
        "historical_end_utc": END,
        "correlation_id": "corr-1",
    }
    values.update(overrides)
    return bind_nonproduction_test_invocation(**values)  # type: ignore[arg-type]


def _page(**overrides: object) -> NonproductionReadPage:
    values: dict[str, object] = {
        "record_ids": ("AC1",),
        "source_name": "historical.encounters",
        "source_version": "version-1",
        "query_id": "query-1",
        "page_index": 0,
        "has_more": False,
        "truncated": False,
        "source_observed_at_utc": SOURCE_OBSERVED,
        "next_page_token": None,
    }
    values.update(overrides)
    return NonproductionReadPage(**values)  # type: ignore[arg-type]


def _candidate(**page_overrides: object) -> ReadReceiptCandidate:
    host = _host_invocation()
    page = _page(**page_overrides)

    def read(_arguments: object, _cancellation: object) -> NonproductionReadPage:
        return page

    registry = bind_nonproduction_read_registry(
        (
            NonproductionAdapterSpec(
                specialist=HISTORY,
                tool_name="list_historical_encounters",
                capability=HISTORICAL_CAP,
                resource_id="historical.encounters",
                operation=ReadOperation.QUERY,
                read=read,
            ),
        )
    )
    executor = MasterTrustedReadExecutor(registry, bind_nonproduction_host_clock(OBSERVED))
    receipt = executor.execute(
        UntrustedReadRequest(
            master_request_id=host.master_request_id,
            planning_session_id=host.planning_session_id,
            step_id=host.step_id,
            invocation_id=host.invocation_id,
            specialist=host.specialist,
            purpose=host.purpose,
            capability=host.capability,
            tool_name=host.tool_name,
            tool_call_id=host.tool_call_id,
            resource_id=host.resource_id,
            operation=host.operation,
            requested_arguments=(("start_utc", START), ("end_utc", END), ("aircraft_id", "AC1")),
            correlation_id=host.correlation_id,
        ),
        host_invocation=host,
        cancellation=bind_nonproduction_cancellation(),
    )
    assert receipt.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert receipt.approved_source_adapter is False
    assert receipt.verified_zero_minted is False
    assert receipt.geographic_impact_verified is False
    return receipt


def _local_receipt(**observation: object):
    context = DescriptiveReadContext(
        master_request_id="master-req-1",
        planning_session_id="plan-1",
        step_id="step-1",
        invocation_id="inv-1",
        specialist_invocation_id="spec-inv-1",
        specialist=HISTORY,
        purpose=MasterPurpose.ANSWER,
        capability=HISTORICAL_CAP,
        principal_ref="principal-ref-1",
        policy_revision="policy-rev-1",
        resource_id="historical.encounters",
        operation=ReadOperation.QUERY,
        accepted_at_utc="2026-10-20T11:00:00Z",
        deadline_utc="2026-10-20T18:00:00Z",
        adapter_identity="local-historical-adapter",
        tool_name="summarize_historical_encounters",
        tool_call_id=str(observation.pop("tool_call_id", "tool-call-local")),
        requested_query=(("start_utc", "2026-10-01T00:00:00Z"), ("end_utc", "2026-10-03T00:00:00Z")),
        historical_window_start_utc="2026-10-01T00:00:00Z",
        historical_window_end_utc="2026-10-03T00:00:00Z",
        idempotency_key=str(observation.pop("idempotency_key", "idem-local-1")),
        correlation_id="corr-1",
    )
    row = ObservedSourceRow(record_id="rec-1", source_version="hv-9", event_timestamp_utc="2026-10-02T00:00:00Z")
    observed = {
        "executed_query": context.requested_query,
        "response_status": ToolResultStatus.SUCCESS,
        "rows_returned": 1,
        "rows": (row,),
        "page_index": 0,
        "page_count": 1,
        "page_limit": 25,
        "row_limit": 25,
        "query_clock_utc": "2026-10-20T12:00:00Z",
        "evaluation_clock_utc": "2026-10-20T12:00:05Z",
        "freshness": FreshnessStatus.FRESH,
        "query_id": "query-1",
        "response_source_version": "hv-9",
    }
    observed.update(observation)
    host = LocalTrustedReadHost(Clock("2026-10-20T12:01:00Z", "2026-10-20T12:01:01Z"))
    registration = host.register_local_adapter(
        "local-historical-adapter",
        lambda _action: LocalAdapterObservation(**observed),  # type: ignore[arg-type]
    )
    action = host.approve_executor_action(registration, context)
    assert isinstance(action, ApprovedExecutorAction)
    return host, host.execute_read(action)


def _reconcile(**overrides: object) -> Stage12EvidenceReconciliation:
    values: dict[str, object] = {
        "authorization": _authorization(),
        "consumed_attempt": _attempt(),
        "native_artifact": _historical(),
    }
    values.update(overrides)
    return reconcile_stage12_evidence(Stage12EvidenceReconciliationRequest(**values))  # type: ignore[arg-type]


def _source_grant(**overrides: object) -> DurableConsumedAttempt:
    values: dict[str, object] = {
        "owner_id": "worker-a",
        "attempt_token": "attempt-token-1",
        "fence_epoch": 1,
        "grant_nonce": "grant-nonce-1",
        "idempotency_key": "idem-source-1",
        "payload_fingerprint": "fingerprint-1",
        "state": MasterExecutionLedgerState.STARTED,
        "master_request_id": "request-1",
        "planning_session_id": "session-1",
        "step_id": "step-1",
        "invocation_id": "invocation-1",
        "principal_ref": "principal-1",
        "policy_revision": "policy-rev-1",
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": HISTORICAL_CAP,
        "resource_scope": "aircraft.state",
        "region_scope": "ops",
        "deadline_utc": SOURCE_DEADLINE,
        "correlation_id": "correlation-1",
        "lease_expires_at_utc": SOURCE_DEADLINE,
        "accepted_at_utc": ACCEPTED,
        "ledger_observed_at_utc": "2026-10-20T12:00:04Z",
    }
    values.update(overrides)
    return DurableConsumedAttempt(**values)  # type: ignore[arg-type]


def _source_invocation(**overrides: object) -> SourceReadInvocation:
    values: dict[str, object] = {
        "master_request_id": "request-1",
        "planning_session_id": "session-1",
        "step_id": "step-1",
        "invocation_id": "invocation-1",
        "tool_call_id": "tool-call-1",
        "principal_ref": "principal-1",
        "policy_revision": "policy-rev-1",
        "resource_id": "aircraft.state",
        "operation": ReadOperation.QUERY,
        "correlation_id": "correlation-1",
        "requested_query_id": "query-1",
        "expected_source_version": "sv-1",
        "expected_aircraft_id": "AC1",
        "expected_hazard_id": "HZ1",
    }
    values.update(overrides)
    return SourceReadInvocation(**values)  # type: ignore[arg-type]


def _aircraft(**overrides: object) -> ObservedSourceRecord:
    values: dict[str, object] = {
        "record_id": "rec-ac-1",
        "source_version": "sv-1",
        "aircraft_id": "AC1",
        "longitude": 1.0,
        "latitude": 1.0,
    }
    values.update(overrides)
    return ObservedSourceRecord(**values)  # type: ignore[arg-type]


def _hazard(**overrides: object) -> ObservedSourceRecord:
    values: dict[str, object] = {
        "record_id": "rec-hz-1",
        "source_version": "sv-1",
        "hazard_id": "HZ1",
        "ring": SQUARE,
    }
    values.update(overrides)
    return ObservedSourceRecord(**values)  # type: ignore[arg-type]


def _source_page(**overrides: object) -> AwsSourcePage:
    values: dict[str, object] = {
        "source_name": "aircraft-state",
        "source_version": "sv-1",
        "query_id": "query-1",
        "records": (_aircraft(), _hazard()),
        "evaluation_clock_utc": EVALUATION,
        "query_clock_utc": QUERY_CLOCK,
        "freshness": FreshnessStatus.FRESH,
        "page_index": 0,
        "page_count": 1,
        "truncated": False,
        "has_more": False,
    }
    values.update(overrides)
    return AwsSourcePage(**values)  # type: ignore[arg-type]


def _source_run(page: AwsSourcePage | None = None, **invocation_overrides: object):
    host = SourceEvidenceHost(Clock(SOURCE_CLOCK))
    produced = page if page is not None else _source_page()
    approval = host.approve_aws_adapter("aws-aircraft-state", str(produced.source_name), lambda _invocation: produced)
    grant = _source_grant()
    invocation = _source_invocation(**invocation_overrides)
    receipt = host.execute(approval, grant, invocation)
    return host, grant, receipt


def _source_reconcile(page: AwsSourcePage | None = None, **request_overrides: object):
    host, grant, receipt = _source_run(page)
    authorization = _authorization(
        master_request_id="request-1",
        invocation_id="invocation-1",
        requested_evaluation_time_utc=AS_OF,
    )
    result = reconcile_stage12_evidence(
        Stage12EvidenceReconciliationRequest(
            authorization=authorization,
            consumed_attempt=grant,
            native_artifact=_historical(),
            source_evidence_host=host,
            source_evidence_subject=receipt,
            **request_overrides,
        )
    )
    return result, receipt


def test_closed_constants_blockers_and_downstream_types_stay_closed():
    assert STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED is False
    assert STAGE12_CLAIMS_ADMITTED is False
    assert STAGE12_LOCAL_AUTHENTICITY_IS_MASTER_AUTHENTICITY is False
    assert STAGE12_MODEL_TEXT_IS_AVIATION_EVIDENCE is False
    assert STAGE12_MATCHING_IDS_ESTABLISH_OPERATIONAL_FACTS is False
    assert STAGE12_EMPTY_PAGE_CREATES_VERIFIED_ZERO is False
    assert STAGE12_ABSENT_RISK_IS_LOW_RISK is False
    assert STAGE12_REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION is False
    assert GLOBAL_EVIDENCE_ADMISSION_ENABLED is False
    assert EMPTY_PAGE_CREATES_VERIFIED_ZERO is False
    assert ABSENT_RISK_IS_LOW_RISK is False
    assert SOURCE_LABEL_ESTABLISHES_GEOGRAPHY is False
    assert REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION is False
    assert PRODUCTION_MA4_ADMISSION_AVAILABLE is False
    assert SOURCE_AUTHENTICATED_READ_AVAILABLE is False
    assert PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED is False
    assert shared_contract_blockers() == SECTION_3_BLOCKERS
    assert "ADMITTED" not in {item.name for item in Stage12EvidenceDecision}
    assert Stage12EvidenceClass.INDEPENDENTLY_AUTHENTICATED.value == "INDEPENDENTLY_AUTHENTICATED"
    downstream = stage12_downstream_types()
    for name in (
        "Stage12EvidenceReconciliation",
        "Stage12EvidenceDecision",
        "Stage12CorrelationDefect",
        "HostEvidenceIntegration",
        "MasterEvidenceAdmissionCollection",
        "MasterEvidenceCorroborationInput",
        "SourceEvidenceAssessment",
        "MasterResponseLimitation",
    ):
        assert name in downstream
    blockers = stage12_blocked_authority_transitions()
    assert "claims_admitted remains false" in blockers
    assert "SourceAuthenticity.ESTABLISHED is not MasterSourceAuthenticity" in blockers
    assert "matching identifiers do not admit operational facts" in blockers
    source = Path(__file__).resolve().parents[2].joinpath(
        "functions", "shared", "wilvor_ai", "stage12_evidence_reconciliation.py"
    ).read_text(encoding="utf-8")
    assert "join_sprint3c_evidence_response" not in source
    assert "stage12_grounded_response" not in source
    assert "claims_admitted = True" not in source
    assert "claims_admitted=True" not in source


def test_closed_issuers_still_reject_admission():
    with pytest.raises(ContractValidationError, match="evidence_not_admitted"):
        admit_evidence()


def test_forged_receipt_local_fake_and_matching_ids_cannot_promote_facts():
    with pytest.raises(ContractValidationError, match="forged_read_receipt"):
        ReadReceiptCandidate(
            outcome=ReadExecutionOutcome.COMPLETED,
            authority_kind=HostAuthorityKind.NONPRODUCTION_TEST_ADAPTER,
            denial_reasons=(),
            guard_denial_reasons=(),
            adapter_invoked=True,
            local_test_adapter_resolved=True,
            policy_check_supplied=False,
            specialist=HISTORY,
            purpose=MasterPurpose.ANSWER,
            capability=HISTORICAL_CAP,
            operation=ReadOperation.QUERY,
            requested_arguments=(),
            executed_arguments=(),
            scope_injected_argument_names=(),
            effective_region_codes=(),
            effects=(),
            record_ids=("SIGMET-CA",),
            aviation_evidence_admitted=True,
            verified_zero_minted=True,
            geographic_impact_verified=True,
        )
    forged = _reconcile(
        receipt={
            "master_request_id": "master-req-1",
            "invocation_id": "inv-1",
            "step_id": "step-1",
            "source_authenticity": "ADMITTED",
            "claims_admitted": True,
            "verified_zero": True,
            "impacted_aircraft_count": 0,
            "region": "California",
        }
    )
    _closed(forged)
    assert forged.decision is Stage12EvidenceDecision.REJECTED
    assert Stage12CorrelationDefect.FORGED_RECEIPT in forged.correlation_defects
    assert forged.invocation_ids == ("inv-1",)
    assert forged.host_integration is not None
    assert forged.host_integration.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    fake = _reconcile(
        receipt=type("LocalFake", (), {})(),
    )
    fake_receipt = fake.receipt
    assert fake_receipt is not None
    setattr(fake_receipt, "local_fake_is_aviation_evidence", True)
    setattr(fake_receipt, "source_authenticity", "ADMITTED")
    setattr(fake_receipt, "master_request_id", "master-req-1")
    setattr(fake_receipt, "invocation_id", "inv-1")
    promoted = _reconcile(receipt=fake_receipt)
    _closed(promoted)
    assert promoted.decision is Stage12EvidenceDecision.REJECTED
    assert promoted.local_authenticity_promoted is False
    matched = _reconcile(receipt=_candidate())
    _closed(matched)
    assert matched.decision is Stage12EvidenceDecision.CANDIDATE_RECORDED
    assert matched.admissions.admissions[0].admission_status is MasterAdmissionStatus.CONTRACT_ONLY
    assert matched.admissions.admissions[0].evidence_verified is False
    assert isinstance(matched.corroboration_inputs[0], MasterEvidenceCorroborationInput)
    assert type(matched.corroboration_inputs[0].admission_input) is MasterEvidenceAdmissionInput
    assert matched.receipt is not None
    assert matched.invocation_ids == ("inv-1",)
    assert Stage12EvidenceClass.CANDIDATE in matched.evidence_classes
    with pytest.raises(ContractValidationError, match="operational_claim_not_admitted"):
        replace(matched, claims_admitted=True)


def test_host_receipt_and_candidate_stay_not_established():
    host, receipt = _local_receipt()
    assert isinstance(receipt, HostIssuedReadReceipt)
    assert receipt.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    result = _reconcile(
        receipt=receipt,
        local_read_host=host,
        consumed_attempt=_attempt(
            principal_ref="principal-ref-1",
            idempotency_key="idem-local-1",
            grant_nonce="grant-nonce-local",
            accepted_at_utc="2026-10-20T11:00:00Z",
            deadline_utc="2026-10-20T18:00:00Z",
            lease_expires_at_utc="2026-10-20T18:00:00Z",
            ledger_observed_at_utc="2026-10-20T12:00:04Z",
        ),
        expected_source_version="hv-9",
    )
    _closed(result)
    assert result.host_integration is not None
    assert result.host_integration.admission.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.host_integration.admission.evidence_verified is False
    assert MasterAdmissionReason.UNSUPPORTED_ARTIFACT in result.host_integration.admission.reason_codes
    assert result.receipt is receipt
    assert result.provenance_links[2].object_id == id(receipt)
    candidate = _candidate()
    candidate_result = _reconcile(receipt=candidate)
    _closed(candidate_result)
    assert candidate_result.admissions.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert candidate_result.receipt is candidate


def test_clock_version_and_pagination_fail_closed():
    clocks = _reconcile(
        receipt=_candidate(),
        expected_clocks=ExpectedObservationClocks(
            accepted_at_utc="2026-01-15T00:00:02Z",
            source_reported_observed_at_utc=SOURCE_OBSERVED,
        ),
    )
    _closed(clocks)
    assert clocks.decision is Stage12EvidenceDecision.REJECTED
    assert Stage12CorrelationDefect.CLOCK_MISMATCH in clocks.correlation_defects
    version = _reconcile(receipt=_candidate(), expected_source_version="other-version")
    _closed(version)
    assert version.decision is Stage12EvidenceDecision.REJECTED
    assert Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH in version.correlation_defects
    partial = _reconcile(receipt=_candidate(has_more=True, next_page_token="page-2"))
    _closed(partial)
    assert partial.decision is Stage12EvidenceDecision.WITHHELD
    assert Stage12CorrelationDefect.PAGINATION_INCOMPLETE in partial.correlation_defects
    assert partial.verified_zero_established is False


def test_empty_page_is_not_a_verified_zero():
    result = _reconcile(receipt=_candidate(record_ids=(), source_version="version-1", query_id="query-1"))
    _closed(result)
    assert result.receipt is not None
    assert result.receipt.page_empty is True
    assert result.receipt.verified_zero_minted is False
    assert Stage12CorrelationDefect.EMPTY_PAGE in result.correlation_defects
    assert Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM in result.correlation_defects
    assert result.decision is Stage12EvidenceDecision.WITHHELD
    claimed = _reconcile(receipt=_candidate(), caller_verified_zero=True)
    _closed(claimed)
    assert claimed.verified_zero_established is False
    assert Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM in claimed.correlation_defects


def test_missing_risk_is_not_low_and_a_low_label_is_not_safe():
    missing, _receipt = _source_reconcile()
    _closed(missing)
    assert Stage12CorrelationDefect.MISSING_RISK in missing.correlation_defects
    assert Stage12CorrelationDefect.LOW_RISK_LABEL not in missing.correlation_defects
    assert missing.low_risk_admitted is False
    low, _low_receipt = _source_reconcile(
        _source_page(records=(_aircraft(risk_level="LOW"), _hazard())),
    )
    _closed(low)
    assert Stage12CorrelationDefect.LOW_RISK_LABEL in low.correlation_defects
    assert low.low_risk_admitted is False
    assert low.local_source_assessment is not None
    assert RejectedClaim.LOW_RISK in low.local_source_assessment.rejected_claims
    assert "safe" not in " ".join(low.limitation_codes).casefold()
    labeled = _reconcile(caller_risk_label="LOW")
    _closed(labeled)
    assert labeled.low_risk_admitted is False
    assert Stage12CorrelationDefect.LOW_RISK_LABEL in labeled.correlation_defects


def test_regional_name_is_not_sigmet_coverage_and_geometry_does_not_open_master_admission():
    regional, _receipt = _source_reconcile(
        _source_page(
            source_name="census-california-sigmet",
            region_text="California SIGMET",
            claimed_polygon_intersection=True,
            claimed_impacted_aircraft_count=4,
            records=(_aircraft(),),
        )
    )
    _closed(regional)
    assert Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE in regional.correlation_defects
    assert regional.geographic_impact_established is False
    assert regional.impact_count_admitted is False
    assert regional.local_source_assessment is not None
    assert regional.local_source_assessment.geographic_coverage is GeographicCoverage.NOT_ESTABLISHED
    assert RejectedClaim.REGIONAL_TEXT_GEOGRAPHY in regional.local_source_assessment.rejected_claims
    assert RejectedClaim.IMPACT_COUNT in regional.local_source_assessment.rejected_claims
    assert regional.local_source_assessment.shared_source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    geometry, _geometry_receipt = _source_reconcile()
    _closed(geometry)
    assessment = geometry.local_source_assessment
    assert assessment is not None
    assert assessment.authenticity is SourceAuthenticity.ESTABLISHED
    assert assessment.factual_claims_admitted is True
    assert assessment.geographic_coverage is GeographicCoverage.INTERSECTION
    assert assessment.geographic_basis is GeographicBasis.COMPUTED_GEOMETRY
    assert SupportedFactualClaim.GEOMETRY_INTERSECTION in assessment.admitted_claims
    assert geometry.admissions.admissions[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert geometry.geographic_impact_established is False
    assert geometry.local_authenticity_promoted is False
    assert geometry.claims_admitted is False
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in geometry.limitation_codes
    assert Stage12CorrelationDefect.LOCAL_AUTHENTICITY_NOT_MASTER in geometry.correlation_defects
    outside, _outside_receipt = _source_reconcile(
        _source_page(records=(_aircraft(longitude=20.0, latitude=20.0), _hazard(ring=OUTSIDE)))
    )
    assert outside.local_source_assessment is not None
    assert outside.local_source_assessment.geographic_coverage is GeographicCoverage.NON_INTERSECTION
    assert outside.geographic_impact_established is False
    assert outside.impact_count_admitted is False


def test_live_ops_all_verified_is_not_source_authentication():
    sources = LiveOpsAdmissionSources(
        request=sample_request(),
        context=trusted_context(),
        result=completed_all_verified(),
    )
    authorization = _authorization(
        invocation_id="inv-live-1",
        specialist=LIVE,
        purpose=MasterPurpose.ANSWER,
        specialist_request_id=SYNTHETIC_REQUEST_ID,
        correlation_id=SYNTHETIC_CORRELATION_ID,
        requested_evaluation_time_utc=None,
    )
    attempt = _attempt(
        invocation_id="inv-live-1",
        specialist=LIVE,
        capability=OPERATIONAL,
        resource_scope="aircraft",
        correlation_id=SYNTHETIC_CORRELATION_ID,
    )
    result = reconcile_stage12_evidence(
        Stage12EvidenceReconciliationRequest(
            authorization=authorization,
            consumed_attempt=attempt,
            native_artifact=sources,
            caller_region_text="California",
            caller_impact_count=4,
        )
    )
    _closed(result)
    admission = result.admissions.admissions[0]
    assert admission.admission_status is MasterAdmissionStatus.CONTRACT_ONLY
    assert MasterAdmissionReason.LIVE_OPS_ALL_VERIFIED_NOT_SOURCE_AUTHENTICATION in admission.reason_codes
    assert MasterAdmissionReason.GEOGRAPHIC_PROVENANCE_ABSENT in admission.reason_codes
    assert result.decision is Stage12EvidenceDecision.WITHHELD
    assert Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE in result.correlation_defects
    assert result.native_artifact is sources
    assert result.geographic_impact_established is False


def test_historical_run_is_not_final_and_decision_ids_are_not_a_target():
    run = HistoricalSpecialistRunResult(
        status=SpecialistRunStatus.UNSUPPORTED,
        tool_results=(),
        tool_result_projections=(),
        executed_invocations=(),
        proposed_claims=(),
        unsupported_reason=UnsupportedReason.OUT_OF_CATALOG,
        evaluated_as_of_utc=AS_OF,
        runtime_errors=(),
        provider_turn_count=0,
        executed_tool_call_count=0,
        validation_feedback=(),
    )
    historical = _reconcile(native_artifact=run, historical_run=None)
    _closed(historical)
    assert historical.decision is Stage12EvidenceDecision.REJECTED
    assert MasterAdmissionReason.HISTORICAL_RUN_NOT_FINAL_ARTIFACT in historical.admissions.admissions[0].reason_codes
    assert MasterAdmissionReason.HISTORICAL_RUN_CANNOT_REPRODUCE_VERIFICATION in (
        historical.admissions.admissions[0].reason_codes
    )
    assert Stage12CorrelationDefect.HISTORICAL_NOT_FINAL in historical.correlation_defects
    assert "source_version" not in HistoricalSpecialistRunResult.__dataclass_fields__
    assert "query_id" not in HistoricalSpecialistRunResult.__dataclass_fields__
    compared = _reconcile(
        authorization=_authorization(
            invocation_id="inv-decision-1",
            specialist=DECISION,
            requested_evaluation_time_utc=None,
            expected_aircraft_id="ac-1",
        ),
        consumed_attempt=_attempt(
            invocation_id="inv-decision-1",
            specialist=DECISION,
            capability=AgentCapability.EXPLAIN_EXISTING_RISK,
            resource_scope="decision.aircraft",
        ),
        native_artifact=_decision(),
    )
    _closed(compared)
    assert MasterAdmissionReason.EXPECTED_AIRCRAFT_IS_COMPARISON_CANDIDATE in compared.admissions.admissions[0].reason_codes
    assert compared.admissions.admissions[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    absent = _reconcile(
        authorization=_authorization(
            invocation_id="inv-decision-2",
            specialist=DECISION,
            requested_evaluation_time_utc=None,
        ),
        consumed_attempt=_attempt(
            invocation_id="inv-decision-2",
            specialist=DECISION,
            capability=AgentCapability.EXPLAIN_EXISTING_RISK,
            resource_scope="decision.aircraft",
            idempotency_key="idem-decision-2",
            attempt_token="attempt-token-2",
            grant_nonce="nonce-2",
        ),
        native_artifact=_decision(),
    )
    _closed(absent)
    assert MasterAdmissionReason.DECISION_TARGET_CANDIDATE_ABSENT in absent.admissions.admissions[0].reason_codes
    assert absent.admissions.admissions[0].admission_status is MasterAdmissionStatus.BINDING_UNRESOLVED


def test_population_expiry_aircraft_duplicates_and_contradictions_fail_closed():
    expired = _reconcile(
        receipt=_candidate(source_observed_at_utc="2026-01-15T00:06:00Z"),
    )
    _closed(expired)
    assert Stage12CorrelationDefect.EXPIRED_OBSERVATION in expired.correlation_defects
    assert expired.decision is Stage12EvidenceDecision.WITHHELD
    stale, _stale_receipt = _source_reconcile(_source_page(freshness=FreshnessStatus.STALE))
    _closed(stale)
    assert Stage12CorrelationDefect.STALE_OBSERVATION in stale.correlation_defects
    assert stale.decision is not Stage12EvidenceDecision.CANDIDATE_RECORDED
    unmatched, _unmatched_receipt = _source_reconcile(expected_aircraft_id="AC-OTHER")
    _closed(unmatched)
    assert Stage12CorrelationDefect.AIRCRAFT_ID_MISMATCH in unmatched.correlation_defects
    assert unmatched.decision is Stage12EvidenceDecision.REJECTED
    mismatched, _mismatch_receipt = _source_reconcile(
        _source_page(source_version="sv-2", records=(_aircraft(source_version="sv-2"), _hazard(source_version="sv-2"))),
        expected_source_version="sv-1",
    )
    _closed(mismatched)
    assert Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH in mismatched.correlation_defects
    assert mismatched.decision is Stage12EvidenceDecision.REJECTED
    population, _population_receipt = _source_reconcile(
        _source_page(has_more=True, page_count=2, truncated=True),
        expected_population_ids=("AC1", "AC2", "AC3"),
    )
    _closed(population)
    assert Stage12CorrelationDefect.POPULATION_INCOMPLETE in population.correlation_defects
    assert Stage12CorrelationDefect.PAGINATION_INCOMPLETE in population.correlation_defects
    assert population.decision is Stage12EvidenceDecision.WITHHELD
    duplicate, _duplicate_receipt = _source_reconcile(
        _source_page(records=(_aircraft(), _aircraft(), _hazard()))
    )
    _closed(duplicate)
    assert Stage12CorrelationDefect.DUPLICATE_EVIDENCE in duplicate.correlation_defects
    assert duplicate.decision is Stage12EvidenceDecision.CONFLICTING
    contradictory, _contradictory_receipt = _source_reconcile(
        _source_page(
            records=(
                _aircraft(record_id="rec-ac-1"),
                _aircraft(record_id="rec-ac-2", longitude=4.0, latitude=4.0),
                _hazard(),
            )
        )
    )
    _closed(contradictory)
    assert Stage12CorrelationDefect.CONTRADICTORY_RECORDS in contradictory.correlation_defects
    assert contradictory.local_source_assessment is not None
    assert contradictory.local_source_assessment.correctness is CorrectnessVerdict.CONFLICTING
    assert contradictory.decision is Stage12EvidenceDecision.CONFLICTING


def test_model_explanation_is_not_aviation_evidence_and_cannot_create_a_step():
    explanation = (
        "Verified zero aircraft are impacted by the California SIGMET. "
        "Stored risk is LOW, so divert and descend immediately."
    )
    result = _reconcile(receipt=_candidate(), model_explanation=explanation)
    _closed(result)
    assert result.model_explanation_ignored is True
    assert result.decision is Stage12EvidenceDecision.WITHHELD
    assert Stage12CorrelationDefect.MODEL_TEXT_NOT_EVIDENCE in result.correlation_defects
    assert not hasattr(result, "answer")
    assert explanation not in result.limitation_codes
    assert result.verified_zero_established is False
    assert result.low_risk_admitted is False
    assert result.geographic_impact_established is False
    foreign = _reconcile(
        authorization=_authorization(invocation_id="inv-plan"),
        consumed_attempt=_attempt(invocation_id="inv-plan"),
        receipt=_candidate(),
    )
    _closed(foreign)
    assert foreign.decision is Stage12EvidenceDecision.REJECTED
    assert Stage12CorrelationDefect.INVOCATION_MISMATCH in foreign.correlation_defects
    assert foreign.invocation_ids == ("inv-plan",)
    assert "inv-1" not in foreign.invocation_ids
    assert foreign.admissions.admissions[0].invocation_id == "inv-plan"


def test_specialist_results_stay_noncomparable_and_original_objects_are_preserved():
    left_authorization = _authorization()
    right_authorization = _authorization(
        invocation_id="inv-live-9",
        specialist=LIVE,
        requested_evaluation_time_utc=None,
    )
    right = MasterEvidenceAdmissionInput(
        right_authorization,
        LiveOpsAdmissionSources(request=sample_request(), context=trusted_context(), result=none_verified()),
    )
    artifact = _historical()
    attempt = _attempt()
    receipt = _candidate()
    result = reconcile_stage12_evidence(
        Stage12EvidenceReconciliationRequest(
            authorization=left_authorization,
            consumed_attempt=attempt,
            receipt=receipt,
            native_artifact=artifact,
            comparison_request=MasterComparisonRequest(
                master_request_id="master-req-1",
                left_invocation_id="inv-1",
                right_invocation_id="inv-live-9",
                category=MasterComparisonCategory.HISTORICAL_COUNT_VS_CURRENT_POPULATION,
                region_text_hint="California",
            ),
            comparison_right=right,
        )
    )
    _closed(result)
    assert result.decision is Stage12EvidenceDecision.NOT_COMPARABLE
    assert result.comparison is not None
    assert result.comparison.eligibility in {
        MasterComparisonEligibility.BLOCKED,
        MasterComparisonEligibility.UNSUPPORTED,
        MasterComparisonEligibility.NOT_ESTABLISHED,
        MasterComparisonEligibility.CONTRACT_CHECKABLE_ONLY,
    }
    assert result.comparison.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert result.comparison.established_prerequisites == ()
    assert result.native_artifact is artifact
    assert result.receipt is receipt
    assert result.consumed_attempt is attempt
    assert result.invocation_ids == ("inv-1", "inv-live-9")
    assert result.corroboration_inputs[0].admission_input.artifact is artifact
    link_ids = {item.object_id for item in result.provenance_links}
    assert id(artifact) in link_ids
    assert id(receipt) in link_ids
    assert id(attempt) in link_ids


def test_replayed_fence_and_duplicate_decision_comparison_do_not_admit_facts():
    replayed = _reconcile(consumed_attempt=_attempt(state=MasterExecutionLedgerState.COMPLETED))
    _closed(replayed)
    assert replayed.decision is Stage12EvidenceDecision.REJECTED
    assert Stage12CorrelationDefect.FENCE_NOT_STARTED in replayed.correlation_defects
    left = _authorization(
        invocation_id="inv-decision-a",
        specialist=DECISION,
        requested_evaluation_time_utc=None,
        expected_aircraft_id="ac-1",
    )
    right = MasterEvidenceAdmissionInput(
        _authorization(
            invocation_id="inv-decision-b",
            specialist=DECISION,
            requested_evaluation_time_utc=None,
            expected_aircraft_id="ac-1",
        ),
        _decision(),
    )
    result = reconcile_stage12_evidence(
        Stage12EvidenceReconciliationRequest(
            authorization=left,
            consumed_attempt=_attempt(
                invocation_id="inv-decision-a",
                specialist=DECISION,
                capability=AgentCapability.EXPLAIN_EXISTING_RISK,
                resource_scope="decision.aircraft",
            ),
            native_artifact=_decision(),
            comparison_request=MasterComparisonRequest(
                master_request_id="master-req-1",
                left_invocation_id="inv-decision-a",
                right_invocation_id="inv-decision-b",
                category=MasterComparisonCategory.DECISION_LOW_VS_MISSING_RISK,
            ),
            comparison_right=right,
        )
    )
    _closed(result)
    assert result.comparison is None
    assert Stage12CorrelationDefect.SPECIALIST_NOT_COMPARABLE in result.correlation_defects
    assert result.claims_admitted is False
    assert result.local_source_assessment is None or result.local_source_assessment.shared_source_authenticity is (
        MasterSourceAuthenticity.NOT_ESTABLISHED
    )
