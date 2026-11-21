"""Stage 12 Decision readiness bridge. Offline. No AWS, model, or specialist run."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.decision_contracts import RiskPresence, StoredRiskLevel
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist, observe_typed_aircraft_id
from wilvor_ai.master_decision_target_resolver import (
    HOST_PROOF_ISSUER,
    REQUIRED_HOST_PROOFS,
    DecisionResolutionDefect,
    DecisionResolutionStatus,
    FakeAircraftRead,
    FakeDecisionReadCatalog,
    FakeRiskRecord,
    RiskRecordObservation,
)
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_ledger import (
    InMemoryMasterExecutionLedgerStore,
    MasterExecutionLedger,
    MasterExecutionLedgerEnvelope,
    MasterExecutionLedgerState,
)
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.master_read_resource_guard import server_read_budget
from wilvor_ai.master_routing import (
    MAX_DECISION_STEPS,
    MasterInvocationAuthorization,
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteExecutionAuthority,
    MasterRoutePlan,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
)
from wilvor_ai.master_specialist_runtime_contract import invoke_specialist
from wilvor_ai.sprint4_decision_live import (
    ABSENT_RECOMMENDATION_IS_MONITOR,
    ABSENT_RISK_IS_LOW_RISK,
    OPERATIONAL_DIRECTIVES_ENABLED,
    PRODUCTION_DECISION_LIVE_AWS_ENABLED,
)
from wilvor_ai.stage12_decision_readiness_bridge import (
    EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS,
    STAGE12_DECISION_NATIVE_RUN_ENABLED,
    STAGE12_DECISION_PRODUCTION_DISPATCH_ENABLED,
    STAGE12_DECISION_TRUSTED_TARGET_ISSUANCE_AVAILABLE,
    Stage12DecisionBlocker,
    assess_stage12_decision_readiness,
)


TEXT = "Which recorded risk applies to the selected aircraft?"
ACCEPTED = "2026-01-15T00:00:01Z"
NOW = "2026-01-15T00:10:00Z"
DEADLINE = "2026-01-15T00:30:00Z"
LATE = "2026-01-15T00:31:00Z"
AIRCRAFT = "AC-1"
OTHER = "AC-2"
OWNER = "ledger-owner-stage12-d"
CALLSIGN = "UAL100"
MODULE = (
    Path(__file__).resolve().parents[2]
    / "functions"
    / "shared"
    / "wilvor_ai"
    / "stage12_decision_readiness_bridge.py"
)
STRUCTURAL = (
    Stage12DecisionBlocker.TRUSTED_TARGET_ISSUANCE_UNAVAILABLE,
    Stage12DecisionBlocker.HOST_PROOF_ISSUER_UNAVAILABLE,
    Stage12DecisionBlocker.NATIVE_REQUEST_NOT_ISSUED,
    Stage12DecisionBlocker.PRODUCTION_DISPATCH_DENIED,
)
FORBIDDEN_ADVICE = ("divert", "diversion", "altitude", "landing", "atc", "descend", "climb", "route change")


class SentinelSpecialist:
    """Stand-in whose run method fails the test if the bridge calls it."""

    def __init__(self) -> None:
        self.calls = 0

    def run(self, request: object, runtime: object) -> object:
        self.calls += 1
        raise AssertionError("DecisionSpecialist.run must not be called")


def _context(request_id: str, **overrides: object) -> MasterPlanningContext:
    values: dict[str, object] = {
        "master_request_id": request_id,
        "correlation_id": f"corr-{request_id}",
        "application_request_time_utc": ACCEPTED,
        "canonical_user_text": TEXT,
    }
    values.update(overrides)
    return MasterPlanningContext(**values)  # type: ignore[arg-type]


def _proposal(context: MasterPlanningContext, **step_overrides: object) -> MasterRouteProposal:
    values: dict[str, object] = {
        "step_id": "dec-1",
        "specialist": MasterSpecialist.DECISION,
        "purpose": MasterPurpose.ANSWER,
        "requirement": MasterRequirement.REQUIRED,
        "capability": AgentCapability.EXPLAIN_EXISTING_RISK,
        "temporal_intent": MasterRouteTemporalIntent.CURRENT,
    }
    values.update(step_overrides)
    step = MasterProposedStep(**values)  # type: ignore[arg-type]
    capability = MasterProposedCapability(step.capability, MasterRequirement.REQUIRED)
    return MasterRouteProposal(user_text=context.canonical_user_text, capabilities=(capability,), steps=(step,))


class DecisionSession:
    def __init__(self, request_id: str = "master-req-stage12-d", *, retain: bool = True, **step_overrides: object) -> None:
        self.sentinel = SentinelSpecialist()
        self.registry = MasterPlanningSessionRegistry()
        self.context = _context(request_id)
        self.record = self.registry.open_session(_proposal(self.context, **step_overrides), self.context)
        self.plan = self.registry.plan_for(self.record)
        self.step = self.plan.steps[0]
        self.invocation = self.step.invocation
        if retain:
            retained = self.registry.associate_plan_invocations(self.record, (self.invocation,))
            assert retained == (self.invocation,)

    def catalog(self, **row: object) -> FakeDecisionReadCatalog:
        values: dict[str, object] = {
            "aircraft_id": AIRCRAFT,
            "callsign": CALLSIGN,
            "state_fresh": True,
            "population_member": True,
            "in_request_scope": True,
            "risk": FakeRiskRecord(RiskPresence.PRESENT, StoredRiskLevel.HIGH),
        }
        values.update(row)
        return FakeDecisionReadCatalog(aircraft=(FakeAircraftRead(**values),))  # type: ignore[arg-type]

    def envelope(self) -> MasterExecutionLedgerEnvelope:
        _executions, turns, calls = server_read_budget(MasterSpecialist.DECISION)
        return MasterExecutionLedgerEnvelope(
            master_request_id=self.invocation.master_request_id,
            planning_session_id=self.record.session_id,
            step_id=self.step.step_id,
            invocation_id=self.invocation.invocation_id,
            specialist=MasterSpecialist.DECISION,
            purpose=self.invocation.purpose,
            capability=self.step.capability,
            principal_ref="principal-stage12-d",
            policy_revision="policy-rev-stage12-d",
            resource_scope="keyed-read-label",
            region_scope="not-geographic-verification",
            decision_target_scope=AIRCRAFT,
            accepted_at_utc=ACCEPTED,
            deadline_utc=DEADLINE,
            idempotency_key=f"ledger-{self.record.session_id}",
            max_model_turns=turns,
            max_tool_calls=calls,
            correlation_id=self.invocation.correlation_id,
        )

    def start_ledger(self) -> tuple[MasterExecutionLedger, MasterExecutionLedgerEnvelope, str, int, str]:
        ledger = MasterExecutionLedger(InMemoryMasterExecutionLedgerStore())
        envelope = self.envelope()
        reserved = ledger.reserve_once(envelope, owner_id=OWNER, now_utc=NOW, lease_seconds=60)
        assert reserved.attempt_token is not None
        assert reserved.fence_epoch is not None
        assert isinstance(reserved.grant_nonce, str)
        started = ledger.mark_started(
            envelope,
            owner_id=OWNER,
            attempt_token=reserved.attempt_token,
            fence_epoch=reserved.fence_epoch,
            now_utc=NOW,
        )
        assert started.state is MasterExecutionLedgerState.STARTED
        assert started.attempt_token is not None
        assert started.fence_epoch is not None
        assert isinstance(started.grant_nonce, str)
        assert started.specialist_executed is False
        return ledger, envelope, started.attempt_token, started.fence_epoch, started.grant_nonce

    def assess(self, catalog: FakeDecisionReadCatalog | None = None, **overrides: object):
        values: dict[str, object] = {
            "now_utc": NOW,
            "typed_aircraft_observations": (observe_typed_aircraft_id(AIRCRAFT),),
            "specialist": self.sentinel,
            "runtime": object(),
        }
        if catalog is not None or "catalog" not in overrides:
            values["catalog"] = catalog if catalog is not None else self.catalog()
        values.update(overrides)
        catalog_value = values.pop("catalog")
        return assess_stage12_decision_readiness(
            self.registry,
            self.record,
            self.plan,
            self.invocation,
            catalog_value,  # type: ignore[arg-type]
            **values,  # type: ignore[arg-type]
        )


def _advice_text(report: object) -> str:
    resolution = getattr(report, "resolution")
    return " ".join(
        (
            getattr(report, "issuance_reason"),
            resolution.explanation,
            resolution.readiness.explanation,
        )
    ).lower()


def _assert_not_executed(session: DecisionSession, report: object) -> None:
    assert session.sentinel.calls == 0
    assert report.specialist_executed is False
    assert report.native_run_invoked is False
    assert report.decision_request is None
    assert report.resolution.decision_request is None
    assert report.native_request_built is False
    assert report.trusted_target_issued is False
    assert report.dispatch_permitted is False
    assert report.production_dispatch is False
    assert report.production_dispatch_denied is True
    assert report.trusted_target_aircraft_id is None
    assert report.trusted_recommendation_id is None
    assert report.risk_conclusion is None
    assert report.diversion_recommended is None
    assert report.altitude_recommendation is None
    assert report.landing_recommendation is None
    assert report.atc_instruction is None
    assert report.route_recommendation is None
    assert report.recommendation_issued is False
    assert report.absent_risk_is_low_risk is False
    assert report.matching_aircraft_id_is_target_authority is False
    assert report.model_selection_authorizes_target is False
    assert report.caller_selection_authorizes_target is False
    assert report.ledger_scope_authorizes_target is False
    assert report.requirements_satisfied == ()
    assert report.requirements_for_executable_target == EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS
    assert report.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert report.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert report.host_proof_issuer == HOST_PROOF_ISSUER
    assert report.resolution.host_proofs_required == REQUIRED_HOST_PROOFS
    assert report.resolution.host_proofs_satisfied == ()
    assert "trusted_target_unavailable" in report.issuance_reason
    assert "decision_request=None" in report.issuance_reason
    advice = _advice_text(report)
    for word in FORBIDDEN_ADVICE:
        assert re.search(rf"\b{re.escape(word)}\b", advice) is None


def test_matching_original_plan_and_invocation_keeps_one_decision_step() -> None:
    session = DecisionSession()
    ledger, envelope, token, fence, nonce = session.start_ledger()
    report = session.assess(
        ledger=ledger,
        ledger_envelope=envelope,
        attempt_owner_id=OWNER,
        attempt_token=token,
        fence_epoch=fence,
        grant_nonce=nonce,
    )

    assert report.master_request_id == session.plan.master_request_id == session.invocation.master_request_id
    assert report.planning_session_id == session.record.session_id
    assert report.step_id == session.step.step_id
    assert report.invocation_id == session.invocation.invocation_id
    assert report.specialist_request_id == session.invocation.specialist_request_id
    assert report.correlation_id == session.invocation.correlation_id == session.context.correlation_id
    assert report.application_request_time_utc == ACCEPTED
    assert report.evaluation_copied_from_request is False
    assert report.observed_at_utc == NOW
    assert len({
        report.master_request_id,
        report.planning_session_id,
        report.step_id,
        report.invocation_id,
        report.specialist_request_id,
        report.correlation_id,
    }) == 6
    assert report.decision_step_count == 1
    assert report.max_decision_steps == MAX_DECISION_STEPS == 1
    assert report.requested_decision_invocations == 1
    assert sum(step.invocation.specialist is MasterSpecialist.DECISION for step in session.plan.steps) == 1
    assert report.resolution.status is DecisionResolutionStatus.UNIQUE_CANDIDATE_NOT_ELIGIBLE
    assert report.resolution.observed_aircraft_id == AIRCRAFT
    assert report.candidate_aircraft_ids == (AIRCRAFT,)
    assert report.injected_read_aircraft_ids == (AIRCRAFT,)
    assert report.trusted_target_aircraft_id is None
    assert report.blockers == STRUCTURAL
    assert report.ledger.current_started_attempt is True
    assert report.ledger.fence_authorizes_target is False
    assert report.ledger.specialist_executed is False
    assert envelope.decision_target_scope == AIRCRAFT
    _assert_not_executed(session, report)

    limited = session.assess(requested_decision_invocations=2)
    assert limited.decision_step_count == 1
    assert limited.requested_decision_invocations == 2
    assert Stage12DecisionBlocker.DECISION_STEP_LIMIT in limited.blockers
    assert DecisionResolutionDefect.EXCESSIVE_FANOUT in limited.resolution.defects
    assert limited.decision_request is None
    assert sum(step.invocation.specialist is MasterSpecialist.DECISION for step in session.plan.steps) == 1
    assert session.sentinel.calls == 0


def test_missing_trusted_target_reports_the_resolver_reason() -> None:
    session = DecisionSession()
    report = session.assess()

    assert report.resolution.decision_request is None
    assert report.resolution.native_request_built is False
    assert report.resolution.trusted_target_issued is False
    assert report.resolution.current_authorized_target_available is False
    assert report.resolution.host_proof_issuer == "unavailable"
    assert Stage12DecisionBlocker.TRUSTED_TARGET_ISSUANCE_UNAVAILABLE in report.blockers
    assert Stage12DecisionBlocker.NATIVE_REQUEST_NOT_ISSUED in report.blockers
    assert "issuer=unavailable" in report.issuance_reason
    assert "trusted_target_issued=False" in report.issuance_reason
    assert "native_request_built=False" in report.issuance_reason
    _assert_not_executed(session, report)


def test_conflicting_aircraft_candidates_are_not_a_target() -> None:
    session = DecisionSession()
    report = session.assess(
        typed_aircraft_observations=(
            observe_typed_aircraft_id(AIRCRAFT),
            observe_typed_aircraft_id(OTHER),
        )
    )

    assert report.candidate_aircraft_ids == (AIRCRAFT, OTHER)
    assert report.trusted_target_aircraft_id is None
    assert Stage12DecisionBlocker.CONFLICTING_AIRCRAFT_CANDIDATES in report.blockers
    assert DecisionResolutionDefect.AIRCRAFT_ID_MISMATCH in report.resolution.defects
    assert report.resolution.status is DecisionResolutionStatus.REJECTED
    assert report.resolution.observed_aircraft_id is None
    _assert_not_executed(session, report)


def test_cross_session_substitution_is_rejected() -> None:
    session = DecisionSession()
    other = DecisionSession(request_id="master-req-stage12-other")

    with pytest.raises(ContractValidationError, match="wrong_invocation"):
        assess_stage12_decision_readiness(
            session.registry,
            session.record,
            session.plan,
            other.invocation,
            session.catalog(),
            now_utc=NOW,
            specialist=session.sentinel,
        )
    with pytest.raises(ContractValidationError, match="reconstructed_plan_rejected"):
        assess_stage12_decision_readiness(
            session.registry,
            session.record,
            other.plan,
            session.invocation,
            session.catalog(),
            now_utc=NOW,
            specialist=session.sentinel,
        )
    assert session.sentinel.calls == 0
    assert other.sentinel.calls == 0


def test_reconstructed_invocation_identity_is_rejected() -> None:
    session = DecisionSession()
    copied = MasterInvocationAuthorization.from_dict(session.invocation.to_dict())
    assert copied is not session.invocation
    assert copied.invocation_id == session.invocation.invocation_id

    with pytest.raises(ContractValidationError, match="copied_invocation_identifier"):
        assess_stage12_decision_readiness(
            session.registry,
            session.record,
            session.plan,
            copied,
            session.catalog(),
            now_utc=NOW,
            specialist=session.sentinel,
        )
    with pytest.raises(ContractValidationError, match="copied_invocation_identifier"):
        assess_stage12_decision_readiness(
            session.registry,
            session.record,
            session.plan,
            session.invocation.invocation_id,
            session.catalog(),
            now_utc=NOW,
            specialist=session.sentinel,
        )
    rebuilt = MasterRoutePlan.from_dict(session.plan.to_dict())
    with pytest.raises(ContractValidationError, match="reconstructed_plan_rejected"):
        assess_stage12_decision_readiness(
            session.registry,
            session.record,
            rebuilt,
            session.invocation,
            session.catalog(),
            now_utc=NOW,
            specialist=session.sentinel,
        )
    held = DecisionSession(request_id="master-req-stage12-unretained", retain=False)
    with pytest.raises(ContractValidationError, match="invocation_not_retained"):
        held.assess()
    assert session.sentinel.calls == 0
    assert held.sentinel.calls == 0


def test_missing_or_conflicting_recommendation_ids_do_not_authorize_fanout() -> None:
    missing = DecisionSession(request_id="master-req-stage12-rec-missing", needs_persisted_evidence=True)
    missing_report = missing.assess(missing.catalog(recommendation_ids=()))
    assert Stage12DecisionBlocker.MISSING_RECOMMENDATION_RECORD in missing_report.blockers
    assert (
        DecisionResolutionDefect.PERSISTED_RECOMMENDATION_NOT_SEPARATELY_AUTHORIZED
        in missing_report.resolution.defects
    )
    assert missing_report.trusted_recommendation_id is None
    assert missing_report.recommendation_issued is False
    _assert_not_executed(missing, missing_report)

    conflicting = DecisionSession(request_id="master-req-stage12-rec-conflict")
    conflicting_report = conflicting.assess(earlier_result_recommendation_ids=("REC-1", "REC-2"))
    assert Stage12DecisionBlocker.CONFLICTING_RECOMMENDATION_IDS in conflicting_report.blockers
    assert DecisionResolutionDefect.CONFLICTING_RECOMMENDATION_ID in conflicting_report.resolution.defects
    assert conflicting_report.trusted_recommendation_id is None
    assert conflicting_report.resolution.observed_recommendation_ids == ()
    _assert_not_executed(conflicting, conflicting_report)


def test_incomplete_aircraft_context_is_not_a_trusted_target() -> None:
    session = DecisionSession()
    report = session.assess(session.catalog(callsign=None))

    assert report.candidate_aircraft_ids == (AIRCRAFT,)
    assert Stage12DecisionBlocker.INCOMPLETE_AIRCRAFT_CONTEXT in report.blockers
    assert report.trusted_target_aircraft_id is None
    assert report.matching_aircraft_id_is_target_authority is False
    _assert_not_executed(session, report)


def test_missing_risk_evidence_does_not_become_a_conclusion() -> None:
    session = DecisionSession()
    report = session.assess(session.catalog(risk=FakeRiskRecord(RiskPresence.ABSENT)))

    assert Stage12DecisionBlocker.MISSING_RISK_EVIDENCE in report.blockers
    assert DecisionResolutionDefect.MISSING_RISK_RECORD in report.resolution.defects
    assert report.resolution.risk_observation is RiskRecordObservation.MISSING
    assert report.resolution.observed_risk_level is None
    assert report.injected_observed_risk_level is None
    assert report.risk_conclusion is None
    assert report.absent_risk_is_low_risk is False
    assert report.injected_observed_risk_level is not StoredRiskLevel.LOW
    assert "low" not in report.issuance_reason.lower()
    _assert_not_executed(session, report)


def test_expired_or_canceled_execution_does_not_run() -> None:
    expired = DecisionSession(request_id="master-req-stage12-expired")
    ledger, envelope, token, fence, nonce = expired.start_ledger()
    expired_report = expired.assess(
        now_utc=LATE,
        ledger=ledger,
        ledger_envelope=envelope,
        attempt_owner_id=OWNER,
        attempt_token=token,
        fence_epoch=fence,
        grant_nonce=nonce,
    )
    assert Stage12DecisionBlocker.EXPIRED_EXECUTION in expired_report.blockers
    assert expired_report.ledger.expired is True
    assert expired_report.ledger.current_started_attempt is False
    assert expired_report.specialist_executed is False
    _assert_not_executed(expired, expired_report)

    canceled = DecisionSession(request_id="master-req-stage12-canceled")
    cancel_ledger = MasterExecutionLedger(InMemoryMasterExecutionLedgerStore())
    cancel_envelope = canceled.envelope()
    reserved = cancel_ledger.reserve_once(cancel_envelope, owner_id=OWNER, now_utc=NOW, lease_seconds=60)
    assert reserved.attempt_token is not None
    assert reserved.fence_epoch is not None
    assert isinstance(reserved.grant_nonce, str)
    cancelled = cancel_ledger.cancel(
        cancel_envelope,
        owner_id=OWNER,
        attempt_token=reserved.attempt_token,
        fence_epoch=reserved.fence_epoch,
        now_utc=NOW,
    )
    assert cancelled.state is MasterExecutionLedgerState.CANCELLED
    canceled_report = canceled.assess(
        ledger=cancel_ledger,
        ledger_envelope=cancel_envelope,
        attempt_owner_id=OWNER,
        attempt_token=reserved.attempt_token,
        fence_epoch=reserved.fence_epoch,
        grant_nonce=reserved.grant_nonce,
    )
    assert Stage12DecisionBlocker.CANCELED_EXECUTION in canceled_report.blockers
    assert canceled_report.ledger.canceled is True
    assert canceled_report.ledger.state is MasterExecutionLedgerState.CANCELLED
    assert canceled_report.specialist_executed is False
    _assert_not_executed(canceled, canceled_report)


def test_stale_ledger_attempt_is_not_current_authority() -> None:
    session = DecisionSession()
    ledger, envelope, token, fence, nonce = session.start_ledger()
    report = session.assess(
        ledger=ledger,
        ledger_envelope=envelope,
        attempt_owner_id=OWNER,
        attempt_token=token,
        fence_epoch=fence + 1,
        grant_nonce=nonce,
    )

    assert Stage12DecisionBlocker.STALE_LEDGER_ATTEMPT in report.blockers
    assert report.ledger.stale is True
    assert report.ledger.matches_current_attempt is False
    assert report.ledger.current_started_attempt is False
    assert report.ledger.fence_authorizes_target is False
    _assert_not_executed(session, report)


def test_model_selected_aircraft_is_rejected_as_authorization() -> None:
    session = DecisionSession()
    report = session.assess(model_selected_aircraft_id=AIRCRAFT)

    assert report.model_selected_aircraft_id == AIRCRAFT
    assert report.candidate_aircraft_ids == (AIRCRAFT,)
    assert report.injected_read_aircraft_ids == (AIRCRAFT,)
    assert report.trusted_target_aircraft_id is None
    assert report.model_selection_authorizes_target is False
    assert Stage12DecisionBlocker.MODEL_SELECTED_AIRCRAFT_REJECTED in report.blockers
    assert DecisionResolutionDefect.CALLER_CONTROLLED_TARGET in report.resolution.defects
    assert report.resolution.status is DecisionResolutionStatus.REJECTED
    _assert_not_executed(session, report)

    caller = session.assess(caller_target=AIRCRAFT)
    assert Stage12DecisionBlocker.CALLER_SELECTED_TARGET_REJECTED in caller.blockers
    assert caller.caller_selection_authorizes_target is False
    assert caller.trusted_target_aircraft_id is None
    assert DecisionResolutionDefect.CALLER_CONTROLLED_TARGET in caller.resolution.defects
    assert session.sentinel.calls == 0

    with pytest.raises(ContractValidationError, match="model_text_cannot_select_target"):
        session.assess(model_text_selects_target=True)
    with pytest.raises(ContractValidationError, match="target_authorization_not_granted"):
        session.assess(trusted_target=AIRCRAFT)
    assert session.sentinel.calls == 0


def test_production_decision_dispatch_is_denied() -> None:
    session = DecisionSession()
    assert STAGE12_DECISION_TRUSTED_TARGET_ISSUANCE_AVAILABLE is False
    assert STAGE12_DECISION_NATIVE_RUN_ENABLED is False
    assert STAGE12_DECISION_PRODUCTION_DISPATCH_ENABLED is False
    assert PRODUCTION_DECISION_LIVE_AWS_ENABLED is False
    assert ABSENT_RISK_IS_LOW_RISK is False
    assert ABSENT_RECOMMENDATION_IS_MONITOR is False
    assert OPERATIONAL_DIRECTIVES_ENABLED is False
    source = MODULE.read_text(encoding="utf-8")
    assert "execute_decision_native" not in source
    assert "execute_sprint4_decision_live" not in source
    assert "DecisionSpecialistRequest(" not in source
    assert "boto3" not in source
    assert "anthropic" not in source

    with pytest.raises(ContractValidationError, match="production_dispatch_disabled"):
        session.assess(production_dispatch=True)
    with pytest.raises(ContractValidationError, match="specialist_invocation_not_granted"):
        invoke_specialist()
    report = session.assess()
    assert report.production_dispatch is False
    assert report.production_authority.value == "DENIED"
    assert session.sentinel.calls == 0


def test_bridge_does_not_invent_operational_advice_from_a_matched_aircraft() -> None:
    session = DecisionSession()
    report = session.assess()
    assert report.resolution.status is DecisionResolutionStatus.UNIQUE_CANDIDATE_NOT_ELIGIBLE
    assert report.diversion_recommended is None
    assert report.altitude_recommendation is None
    assert report.landing_recommendation is None
    assert report.atc_instruction is None
    assert report.route_recommendation is None
    assert report.recommendation_issued is False
    _assert_not_executed(session, report)
