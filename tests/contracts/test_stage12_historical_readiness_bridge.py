"""Stage 12 Historical readiness bridge. Offline contracts only."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixtures.ma4_specialist_evidence_examples import (
    historical_exact_count_run,
    historical_unverified_passed_result,
)
from wilvor_ai.contracts import AgentCapability, ContractValidationError, TemporalScope
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_evidence_admission import (
    MasterAdmissionReason,
    MasterAdmissionStatus,
    MasterSourceAuthenticity,
)
from wilvor_ai.master_execution_ledger import (
    MasterExecutionLedgerEnvelope,
    MasterExecutionLedgerState,
)
from wilvor_ai.master_historical_execution_readiness import (
    FINAL_RESULT_TYPE,
    INTERMEDIATE_RUN_TYPE,
)
from wilvor_ai.master_parallel_contracts import (
    MasterParallelContractBundle,
    MasterProvenanceRequirement,
)
from wilvor_ai.master_read_resource_guard import (
    HISTORICAL_LIST_MAX,
    ReadOperation,
    server_read_budget,
)
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteExecutionAuthority,
    MasterRouteOutcome,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
    authorize_route,
)
from wilvor_ai.master_trusted_read_executor import (
    UntrustedReadRequest,
    bind_nonproduction_cancellation,
)
from wilvor_ai.specialist_contracts import HistoricalSpecialistTrustedContext
from wilvor_ai.sprint3c_grant_ledger import (
    DECISION_TARGET_NOT_APPLICABLE,
    DurableConsumedAttempt,
)
from wilvor_ai.sprint3c_scoped_read import bind_offline_aws_read_client
from wilvor_ai.sprint4_historical_query_runtime import (
    CALLER_SQL_PERMITTED,
    PRODUCTION_HISTORICAL_ATHENA_ENABLED,
)
from wilvor_ai.stage12_historical_readiness_bridge import (
    DURABLE_INTERVAL_CONTRACT_TRANSITION,
    DURABLE_INTERVAL_MISSING_FIELD,
    NEXT_INTERFACE_CHANGE,
    STAGE12_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED,
    STAGE12_HISTORICAL_PRODUCTION_EXECUTION_ENABLED,
    HistoricalReadinessBlocker,
    HistoricalRequirementId,
    HistoricalRequirementStatus,
    assess_stage12_historical_readiness,
    bind_preserved_historical_read,
    execute_stage12_historical_athena,
    finalize_stage12_historical_specialist,
    open_production_historical_readiness,
    resolve_server_owned_historical_interval,
)


HISTORY = MasterSpecialist.HISTORICAL_ANALYTICS
CAPABILITY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
MASTER = "master-req-hist-readiness"
SESSION = "session-hist-readiness"
CORRELATION = "corr-hist-readiness"
STEP = "hist-1"
IDEMPOTENCY = "idem-hist-readiness"
PRINCIPAL = "principal-hist"
POLICY = "policy-hist-1"
ACCEPTED = "2026-10-27T12:00:00Z"
OBSERVED = "2026-10-27T13:00:00Z"
EVALUATED = "2026-10-27T14:00:00Z"
NOW = "2026-10-27T15:00:00Z"
DEADLINE = "2026-10-27T18:00:00Z"
LEASE = "2026-10-27T17:00:00Z"
SOURCE_OBSERVED = "2026-10-26T12:00:00Z"
HIST_START = "2026-10-20T00:00:00Z"
HIST_END = "2026-10-27T00:00:00Z"
EIGHT_DAY_START = "2026-10-19T00:00:00Z"
TEXT = "What recorded hazard history applies to the selected aircraft?"
MODULE = (
    Path(__file__).resolve().parents[2]
    / "functions"
    / "shared"
    / "wilvor_ai"
    / "stage12_historical_readiness_bridge.py"
)
_EXECUTIONS, TURNS, TOOLS = server_read_budget(HISTORY)


def _proposal(step: MasterProposedStep) -> MasterRouteProposal:
    return MasterRouteProposal(
        user_text=TEXT,
        capabilities=(MasterProposedCapability(step.capability, MasterRequirement.REQUIRED),),
        steps=(step,),
    )


def _bundle(start: str = HIST_START, end: str = HIST_END) -> MasterParallelContractBundle:
    step = MasterProposedStep(
        step_id=STEP,
        specialist=HISTORY,
        purpose=MasterPurpose.ANSWER,
        requirement=MasterRequirement.REQUIRED,
        capability=CAPABILITY,
        temporal_intent=MasterRouteTemporalIntent.HISTORICAL,
        historical_start_utc=start,
        historical_end_utc=end,
    )
    context = MasterPlanningContext(
        master_request_id=MASTER,
        correlation_id=CORRELATION,
        application_request_time_utc=ACCEPTED,
        canonical_user_text=TEXT,
    )
    decision = authorize_route(_proposal(step), context)
    assert decision.outcome is MasterRouteOutcome.AUTHORIZED_PLAN
    assert decision.plan is not None
    assert decision.plan.execution_authority is MasterRouteExecutionAuthority.DENIED
    return MasterParallelContractBundle(context=context, plan=decision.plan, evidence_inputs=())


def _step(bundle: MasterParallelContractBundle):
    return bundle.plan.steps[0]


def _envelope(bundle: MasterParallelContractBundle, **overrides: object) -> MasterExecutionLedgerEnvelope:
    step = _step(bundle)
    payload: dict[str, object] = {
        "master_request_id": step.invocation.master_request_id,
        "planning_session_id": SESSION,
        "step_id": step.step_id,
        "invocation_id": step.invocation.invocation_id,
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": CAPABILITY,
        "principal_ref": PRINCIPAL,
        "policy_revision": POLICY,
        "resource_scope": "historical.encounters:QUERY",
        "region_scope": "CA,NV",
        "decision_target_scope": DECISION_TARGET_NOT_APPLICABLE,
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "idempotency_key": IDEMPOTENCY,
        "max_model_turns": TURNS,
        "max_tool_calls": TOOLS,
        "correlation_id": step.invocation.correlation_id,
        "historical_start_utc": step.historical_start_utc,
        "historical_end_utc": step.historical_end_utc,
    }
    payload.update(overrides)
    return MasterExecutionLedgerEnvelope(**payload)  # type: ignore[arg-type]


def _attempt(
    bundle: MasterParallelContractBundle,
    envelope: MasterExecutionLedgerEnvelope | None = None,
    **overrides: object,
) -> DurableConsumedAttempt:
    step = _step(bundle)
    bound = envelope or _envelope(bundle)
    payload: dict[str, object] = {
        "owner_id": "owner-hist",
        "attempt_token": "attempt-hist",
        "fence_epoch": 1,
        "grant_nonce": "grant-nonce-hist",
        "idempotency_key": bound.idempotency_key,
        "payload_fingerprint": bound.fingerprint,
        "state": MasterExecutionLedgerState.STARTED,
        "master_request_id": bound.master_request_id,
        "planning_session_id": bound.planning_session_id,
        "step_id": step.step_id,
        "invocation_id": step.invocation.invocation_id,
        "principal_ref": PRINCIPAL,
        "policy_revision": POLICY,
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": CAPABILITY,
        "resource_scope": bound.resource_scope,
        "region_scope": bound.region_scope,
        "deadline_utc": DEADLINE,
        "correlation_id": step.invocation.correlation_id,
        "lease_expires_at_utc": LEASE,
        "accepted_at_utc": ACCEPTED,
        "ledger_observed_at_utc": "2026-10-27T15:00:01Z",
    }
    payload.update(overrides)
    return DurableConsumedAttempt(**payload)  # type: ignore[arg-type]


def _request(bundle: MasterParallelContractBundle, **overrides: object) -> UntrustedReadRequest:
    step = _step(bundle)
    payload: dict[str, object] = {
        "master_request_id": step.invocation.master_request_id,
        "planning_session_id": SESSION,
        "step_id": step.step_id,
        "invocation_id": step.invocation.invocation_id,
        "specialist": HISTORY,
        "purpose": MasterPurpose.ANSWER,
        "capability": CAPABILITY,
        "tool_name": "list_historical_encounters",
        "tool_call_id": "caller-tool-1",
        "resource_id": "historical.encounters",
        "operation": ReadOperation.QUERY,
        "requested_arguments": (
            ("aircraft_id", "AC1"),
            ("start_utc", step.historical_start_utc),
            ("end_utc", step.historical_end_utc),
        ),
        "correlation_id": step.invocation.correlation_id,
    }
    payload.update(overrides)
    return UntrustedReadRequest(**payload)  # type: ignore[arg-type]


def _page(**item_overrides: object) -> dict[str, object]:
    item = {
        "record_id": "enc-1",
        "aircraft_id": "AC1",
        "source_version": "enc-v1",
        "observed_at_utc": SOURCE_OBSERVED,
    }
    item.update(item_overrides)
    return {
        "Items": [item],
        "query_id": "source-query-hist",
    }


def _client(page: dict[str, object] | None = None):
    return bind_offline_aws_read_client(
        query_pages={"historical.encounters": [page or _page()]}
    )


def _assess(bundle, attempt, request, envelope, client=None, **overrides):
    payload = {
        "ledger_envelope": envelope,
        "read_client": client,
        "now_utc": NOW,
        "observation_utc": OBSERVED,
        "evaluation_utc": EVALUATED,
        "population_entity_ids": frozenset({"AC1"}),
    }
    payload.update(overrides)
    return assess_stage12_historical_readiness(bundle, attempt, request, **payload)


def _closed(report) -> None:
    assert report.production_execution_enabled is False
    assert report.athena_enabled is False
    assert report.dynamodb_query_substituted is False
    assert report.caller_sql_permitted is False
    assert report.finalization_performed is False
    assert report.evidence_issued is False
    assert report.dispatch_permitted is False
    assert report.production_authenticated is False
    assert report.historical_fact_established is False
    assert report.native_run_is_final_artifact is False
    assert report.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert report.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert STAGE12_HISTORICAL_PRODUCTION_EXECUTION_ENABLED is False
    assert STAGE12_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED is False
    assert PRODUCTION_HISTORICAL_ATHENA_ENABLED is False
    assert CALLER_SQL_PERMITTED is False
    assert report.durable_interval_field == DURABLE_INTERVAL_MISSING_FIELD
    assert report.contract_transition == DURABLE_INTERVAL_CONTRACT_TRANSITION
    assert report.next_interface_change == NEXT_INTERFACE_CHANGE
    assert HistoricalReadinessBlocker.SOURCE_AUTHENTICITY_NOT_ESTABLISHED in report.blockers
    assert HistoricalReadinessBlocker.FINALIZATION_NOT_PERFORMED in report.blockers
    assert HistoricalReadinessBlocker.PRODUCTION_EXECUTION_CLOSED in report.blockers
    assert HistoricalReadinessBlocker.INCOMPLETE_PROVENANCE in report.blockers
    provenance = report.requirement(HistoricalRequirementId.SOURCE_PROVENANCE)
    assert provenance.status is HistoricalRequirementStatus.BLOCKED
    assert report.requirement(HistoricalRequirementId.DURABLE_HISTORICAL_INTERVAL).status is (
        HistoricalRequirementStatus.BLOCKED
    )
    assert report.requirement(HistoricalRequirementId.MA4_SOURCE_AUTHENTICITY).status is (
        HistoricalRequirementStatus.BLOCKED
    )
    assert report.requirement(HistoricalRequirementId.PRODUCTION_HISTORICAL_EXECUTION).status is (
        HistoricalRequirementStatus.BLOCKED
    )
    assert report.requirement(HistoricalRequirementId.FINALIZATION).status is HistoricalRequirementStatus.BLOCKED
    if report.readiness is not None:
        assert report.readiness.dispatch_permitted is False
        assert report.readiness.finalization_performed is False
        assert report.readiness.evidence_issued is False
        assert report.readiness.historical_run is None
        assert report.readiness.specialist_result is None
        assert report.readiness.missing_provenance == tuple(MasterProvenanceRequirement)
        assert report.readiness.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    if report.admission is not None:
        assert all(
            item.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
            and item.evidence_verified is False
            and item.admission_status is not MasterAdmissionStatus.REJECTED
            or item.admission_status is MasterAdmissionStatus.REJECTED
            for item in report.admission.admissions
        )
        assert all(item.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED for item in report.admission.admissions)
        assert "ADMITTED" not in {item.admission_status.value for item in report.admission.admissions}
    with pytest.raises(ContractValidationError, match="historical_readiness_is_not_execution"):
        bool(report)


def test_planned_historical_identity_is_the_route_step():
    bundle = _bundle()
    step = _step(bundle)
    envelope = _envelope(bundle)
    report = _assess(bundle, _attempt(bundle, envelope), _request(bundle), envelope)
    assert step.invocation.specialist is HISTORY
    assert step.invocation.purpose is MasterPurpose.ANSWER
    assert step.capability is CAPABILITY
    assert step.temporal_scopes == (TemporalScope.HISTORICAL,)
    assert step.historical_start_utc == HIST_START
    assert step.historical_end_utc == HIST_END
    identity = report.requirement(HistoricalRequirementId.PLANNED_HISTORICAL_IDENTITY)
    assert identity.status is HistoricalRequirementStatus.MET
    assert report.readiness is not None
    assert report.readiness.invocation_id == step.invocation.invocation_id
    assert report.readiness.specialist_request_id == step.invocation.specialist_request_id
    assert report.readiness.correlation_id == CORRELATION
    assert report.readiness.unbound_plan_window_start_utc == HIST_START
    assert report.readiness.unbound_plan_window_end_utc == HIST_END
    assert report.readiness.historical_window_bound_to_native_tool_arguments is False
    _closed(report)


def test_fingerprint_matched_envelope_preserves_the_server_interval():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    request = _request(bundle)
    resolution = resolve_server_owned_historical_interval(bundle, attempt, request, envelope)
    binding = bind_preserved_historical_read(bundle, attempt, request, envelope)
    assert resolution.window_preserved is True
    assert resolution.durable_type_omits_interval is True
    assert resolution.server_window == (HIST_START, HIST_END)
    assert binding is not None
    assert binding.historical_window == (HIST_START, HIST_END)
    assert "historical_window" not in DurableConsumedAttempt.__dataclass_fields__
    report = _assess(bundle, attempt, request, envelope)
    assert report.read_binding is not None
    assert report.read_binding.historical_window == (step_window(bundle))
    assert report.requirement(HistoricalRequirementId.SERVER_OWNED_INTERVAL).status is (
        HistoricalRequirementStatus.MET
    )
    assert report.requirement(HistoricalRequirementId.READ_BINDING_PRESERVES_INTERVAL).status is (
        HistoricalRequirementStatus.MET
    )
    assert HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL not in report.blockers
    _closed(report)


def step_window(bundle):
    step = _step(bundle)
    return (step.historical_start_utc, step.historical_end_utc)


def test_missing_durable_interval_does_not_copy_the_plan_window():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    request = _request(bundle)
    client = _client()
    resolution = resolve_server_owned_historical_interval(bundle, attempt, request, None)
    assert resolution.window_preserved is False
    assert resolution.blocker is HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL
    assert resolution.missing_field == DURABLE_INTERVAL_MISSING_FIELD
    assert resolution.contract_transition == DURABLE_INTERVAL_CONTRACT_TRANSITION
    assert bind_preserved_historical_read(bundle, attempt, request, envelope) is not None
    report = _assess(bundle, attempt, request, None, client)
    assert report.read_binding is None
    assert report.scoped_read is None
    assert report.offline_validation_accepted is False
    assert HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL in report.blockers
    assert client.operations == []
    assert report.server_window == (HIST_START, HIST_END)
    _closed(report)


def test_caller_expanded_window_is_refused_without_clipping():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    request = _request(
        bundle,
        requested_arguments=(
            ("aircraft_id", "AC1"),
            ("start_utc", EIGHT_DAY_START),
            ("end_utc", HIST_END),
        ),
    )
    client = _client()
    report = _assess(bundle, attempt, request, envelope, client)
    assert HistoricalReadinessBlocker.CALLER_EXPANDED_WINDOW in report.blockers
    assert report.read_binding is None
    assert report.scoped_read is None
    assert report.offline_validation_accepted is False
    assert report.server_window == (HIST_START, HIST_END)
    assert client.operations == []
    narrowed = _request(
        bundle,
        requested_arguments=(
            ("aircraft_id", "AC1"),
            ("start_utc", "2026-10-21T00:00:00Z"),
            ("end_utc", "2026-10-22T00:00:00Z"),
        ),
    )
    held = _assess(bundle, attempt, narrowed, envelope, client)
    assert HistoricalReadinessBlocker.CALLER_WINDOW_NOT_SERVER_INTERVAL in held.blockers
    assert held.read_binding is None
    assert client.operations == []
    _closed(report)
    _closed(held)


def test_forged_query_and_arbitrary_sql_never_reach_the_client():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    client = _client()
    sql = _assess(
        bundle,
        attempt,
        _request(
            bundle,
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", HIST_START),
                ("end_utc", HIST_END),
                ("sql", "SELECT * FROM encounters"),
            ),
        ),
        envelope,
        client,
    )
    query_string = _assess(
        bundle,
        attempt,
        _request(
            bundle,
            requested_arguments=(
                ("query_string", "SELECT aircraft_id FROM historical.encounters"),
            ),
        ),
        envelope,
        client,
    )
    forged = _assess(
        bundle,
        attempt,
        _request(bundle, tool_name="StartQueryExecution"),
        envelope,
        client,
    )
    scanned = _assess(
        bundle,
        attempt,
        _request(bundle, operation=ReadOperation.SCAN, tool_name="scan"),
        envelope,
        client,
    )
    limited = _assess(
        bundle,
        attempt,
        _request(
            bundle,
            requested_arguments=(
                ("aircraft_id", "AC1"),
                ("start_utc", HIST_START),
                ("end_utc", HIST_END),
                ("limit", HISTORICAL_LIST_MAX + 1),
            ),
        ),
        envelope,
        client,
    )
    assert HistoricalReadinessBlocker.ARBITRARY_SQL in sql.blockers
    assert HistoricalReadinessBlocker.ARBITRARY_SQL in query_string.blockers
    assert HistoricalReadinessBlocker.FORGED_QUERY in forged.blockers
    assert HistoricalReadinessBlocker.FORGED_QUERY in scanned.blockers
    assert HistoricalReadinessBlocker.RESULT_LIMIT_ESCALATION in limited.blockers
    for report in (sql, query_string, forged, scanned, limited):
        assert report.read_binding is None
        assert report.scoped_read is None
        assert report.offline_validation_accepted is False
        _closed(report)
    assert client.operations == []


def test_missing_final_artifact_and_native_run_are_not_finalized(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise AssertionError("historical run was finalized")

    monkeypatch.setattr(
        "wilvor_ai.historical_answer_renderer.finalize_historical_specialist_run",
        _boom,
    )
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    request = _request(bundle)
    empty = _assess(bundle, attempt, request, envelope)
    assert HistoricalReadinessBlocker.MISSING_FINAL_ARTIFACT in empty.blockers
    assert empty.final_artifact_type is None
    assert empty.native_run_type is None
    assert empty.admission is None
    assert empty.finalization_performed is False

    run = historical_exact_count_run()
    observed = _assess(bundle, attempt, request, envelope, native_run=run)
    assert observed.native_run_type == INTERMEDIATE_RUN_TYPE
    assert observed.final_artifact_type is None
    assert observed.native_run_is_final_artifact is False
    assert HistoricalReadinessBlocker.NATIVE_RUN_NOT_FINAL in observed.blockers
    assert HistoricalReadinessBlocker.MISSING_FINAL_ARTIFACT in observed.blockers
    assert observed.bridge is not None
    assert observed.bridge.native_run is run
    assert observed.bridge.native_final_result is None
    assert observed.bridge.run_is_final_artifact is False
    assert observed.bridge.finalization_performed is False
    assert observed.readiness is not None
    assert observed.readiness.historical_run is None
    assert observed.admission is not None
    assert MasterAdmissionReason.HISTORICAL_RUN_NOT_FINAL_ARTIFACT in observed.admission.admissions[0].reason_codes
    assert observed.admission.admissions[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    _closed(empty)
    _closed(observed)


def test_native_run_and_final_result_stay_distinct():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    run = historical_exact_count_run()
    final = historical_unverified_passed_result()
    report = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        native_run=run,
        native_final_result=final,
    )
    assert report.native_run_type == INTERMEDIATE_RUN_TYPE
    assert report.final_artifact_type == FINAL_RESULT_TYPE
    assert report.native_run_type != report.final_artifact_type
    assert report.bridge is not None
    assert report.bridge.native_run is run
    assert report.bridge.native_final_result is final
    assert report.bridge.native_run is not report.bridge.native_final_result
    assert report.readiness is not None
    assert report.readiness.observed_intermediate_run is True
    assert report.readiness.observed_final_result is True
    assert report.readiness.historical_run is None
    assert report.readiness.specialist_result is None
    assert report.admission is not None
    assert report.admission.admissions[0].source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert MasterAdmissionReason.HISTORICAL_RUN_NOT_FINAL_ARTIFACT not in report.admission.admissions[0].reason_codes
    assert report.requirement(HistoricalRequirementId.FINAL_ARTIFACT).status is HistoricalRequirementStatus.MET
    assert report.requirement(HistoricalRequirementId.NATIVE_RUN_DISTINCTION).status is (
        HistoricalRequirementStatus.MET
    )
    swapped = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        native_run=final,
        native_final_result=run,
    )
    assert swapped.native_run_type is None
    assert swapped.final_artifact_type is None
    assert HistoricalReadinessBlocker.NATIVE_RUN_NOT_FINAL in swapped.blockers
    assert HistoricalReadinessBlocker.FORGED_QUERY in swapped.blockers
    assert swapped.bridge is not None
    assert swapped.bridge.native_run is None
    assert swapped.bridge.native_final_result is None
    _closed(report)
    _closed(swapped)


def test_mismatched_request_session_and_invocation_do_not_read():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    client = _client()
    foreign_session = _assess(
        bundle,
        attempt,
        _request(bundle, planning_session_id="session-other"),
        envelope,
        client,
    )
    foreign_request = _assess(
        bundle,
        attempt,
        _request(bundle, master_request_id="master-req-other"),
        envelope,
        client,
    )
    other_envelope = _envelope(bundle, invocation_id="invocation-other", correlation_id="corr-other")
    foreign_attempt = _attempt(
        bundle,
        other_envelope,
        invocation_id="invocation-other",
        correlation_id="corr-other",
        idempotency_key="idem-other",
        payload_fingerprint=other_envelope.fingerprint,
    )
    foreign_invocation = _assess(
        bundle,
        foreign_attempt,
        _request(
            bundle,
            invocation_id="invocation-other",
            correlation_id="corr-other",
        ),
        other_envelope,
        client,
    )
    assert HistoricalReadinessBlocker.IDENTITY_MISMATCH in foreign_session.blockers
    assert HistoricalReadinessBlocker.IDENTITY_MISMATCH in foreign_request.blockers
    assert HistoricalReadinessBlocker.IDENTITY_MISMATCH in foreign_invocation.blockers
    for report in (foreign_session, foreign_request, foreign_invocation):
        assert report.read_binding is None
        assert report.offline_validation_accepted is False
        _closed(report)
    assert client.operations == []


def test_incomplete_provenance_is_not_authenticated():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    client = _client(_page(source_version=None))
    report = _assess(bundle, attempt, _request(bundle), envelope, client)
    assert report.scoped_read is not None
    assert report.receipt_source_version_present is False
    assert report.offline_validation_accepted is False
    assert HistoricalReadinessBlocker.INCOMPLETE_PROVENANCE in report.blockers
    assert report.readiness is not None
    assert report.readiness.missing_provenance == tuple(MasterProvenanceRequirement)
    assert report.readiness.source_version is None
    assert report.readiness.query_id is None
    assert report.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    _closed(report)


def test_cancelled_and_expired_execution_stop_before_the_adapter():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    client = _client()
    cancellation = bind_nonproduction_cancellation()
    cancellation.cancel()
    cancelled = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        client,
        cancellation=cancellation,
    )
    expired = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        client,
        now_utc=DEADLINE,
    )
    cancelled_state = _attempt(bundle, envelope, state=MasterExecutionLedgerState.CANCELLED)
    stopped = _assess(bundle, cancelled_state, _request(bundle), envelope, client)
    assert HistoricalReadinessBlocker.CANCELLED in cancelled.blockers
    assert HistoricalReadinessBlocker.EXPIRED in expired.blockers
    assert HistoricalReadinessBlocker.CANCELLED in stopped.blockers
    for report in (cancelled, expired, stopped):
        assert report.scoped_read is None
        assert report.offline_validation_accepted is False
        _closed(report)
    assert client.operations == []


def test_incorrect_source_timestamps_are_not_source_time():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    copied = _client(_page(observed_at_utc=DEADLINE))
    report = _assess(bundle, attempt, _request(bundle), envelope, copied)
    assert report.scoped_read is not None
    assert report.scoped_read.adapter_invoked is True
    assert report.offline_validation_accepted is False
    assert HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP in report.blockers
    assert report.readiness is not None
    assert report.readiness.authenticated_source_evaluation_time_utc is None

    run = replace(historical_exact_count_run(), evaluated_as_of_utc=ACCEPTED)
    clock = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        native_run=run,
    )
    assert HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP in clock.blockers
    assert clock.readiness is not None
    assert clock.readiness.authenticated_source_evaluation_time_utc is None
    assert clock.native_run_type == INTERMEDIATE_RUN_TYPE
    assert clock.bridge is not None
    assert clock.bridge.native_run is None
    assert clock.bridge.actual_runtime_evaluation_time_utc is None
    assert clock.bridge.evaluated_as_of_is_authenticated_source_time is False
    collapsed = HistoricalSpecialistTrustedContext(as_of_utc=ACCEPTED)
    rejected_context = _assess(
        bundle,
        attempt,
        _request(bundle),
        envelope,
        trusted_context=collapsed,
    )
    assert HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP in rejected_context.blockers
    assert rejected_context.bridge is not None
    assert rejected_context.bridge.host.trusted_context is None
    assert rejected_context.bridge.host.trusted_context_authenticates_execution is False
    _closed(rejected_context)
    _closed(report)
    _closed(clock)


def test_offline_scoped_read_validates_only_inside_the_existing_port():
    bundle = _bundle()
    envelope = _envelope(bundle)
    attempt = _attempt(bundle, envelope)
    client = _client()
    report = _assess(bundle, attempt, _request(bundle), envelope, client)
    assert report.offline_validation_accepted is True
    assert report.scoped_read is not None
    assert report.scoped_read.refusal is None
    assert report.scoped_read.adapter_invoked is True
    assert client.operations == ["query"]
    receipt = report.scoped_read.receipt
    assert receipt is not None
    executed = dict(receipt.executed_arguments)
    assert executed["start_utc"] == HIST_START
    assert executed["end_utc"] == HIST_END
    assert executed["limit"] == HISTORICAL_LIST_MAX
    assert receipt.source_version == "enc-v1"
    assert receipt.query_id == "source-query-hist"
    assert receipt.source_reported_observed_at_utc == SOURCE_OBSERVED
    assert receipt.source_reported_observed_at_utc != receipt.deadline_utc
    assert receipt.verified_zero_minted is False
    assert report.historical_fact_established is False
    assert report.requirement(HistoricalRequirementId.OFFLINE_SCOPED_READ).status is (
        HistoricalRequirementStatus.MET
    )
    assert report.requirement(HistoricalRequirementId.FINAL_ARTIFACT).status is (
        HistoricalRequirementStatus.BLOCKED
    )
    assert "historical_window" not in DurableConsumedAttempt.__dataclass_fields__
    _closed(report)


def test_ma4_source_authenticity_stays_not_established():
    bundle = _bundle()
    envelope = _envelope(bundle)
    report = _assess(
        bundle,
        _attempt(bundle, envelope),
        _request(bundle),
        envelope,
        native_final_result=historical_unverified_passed_result(),
    )
    assert report.admission is not None
    admission = report.admission.admissions[0]
    assert admission.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert admission.evidence_verified is False
    assert MasterAdmissionReason.SOURCE_AUTHENTICITY_NOT_ESTABLISHED in admission.reason_codes
    assert admission.admission_status is not getattr(MasterAdmissionStatus, "ADMITTED", None)
    assert report.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert report.production_authenticated is False
    _closed(report)


def test_production_historical_entrypoints_stay_closed():
    with pytest.raises(ContractValidationError, match="production_historical_execution_closed"):
        open_production_historical_readiness()
    with pytest.raises(ContractValidationError, match="production_historical_athena_closed"):
        execute_stage12_historical_athena()
    with pytest.raises(ContractValidationError, match="historical_finalization_not_performed"):
        finalize_stage12_historical_specialist()


def test_module_does_not_call_athena_finalization_or_the_specialist():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    called: set[str] = set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
        elif isinstance(node, ast.Import):
            imported.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".", 1)[0])
            imported.update(alias.name for alias in node.names)
    assert "finalize_historical_specialist_run" not in called
    assert "execute_historical_native" not in called
    assert "execute_sprint5_historical_athena" not in called
    assert "HistoricalAnalyticsSpecialist" not in called
    assert "boto3" not in imported
    assert "botocore" not in imported


def test_live_sdk_client_is_rejected():
    bundle = _bundle()
    envelope = _envelope(bundle)

    class _Client:
        pass

    _Client.__module__ = "boto3.client"
    with pytest.raises(ContractValidationError, match="live_aws_client_rejected"):
        _assess(
            bundle,
            _attempt(bundle, envelope),
            _request(bundle),
            envelope,
            _Client(),
        )
