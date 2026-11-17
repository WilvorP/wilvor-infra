"""Stage 12 MA5 response tests. A passing render does not admit an operational claim."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixtures.live_ops_public_examples import ledger_not_authorized, unsupported_request
from tests.fixtures.ma4_specialist_evidence_examples import (
    decision_offline_consistent_run,
    historical_exact_count_run,
    live_ops_all_verified_result,
    live_ops_context,
    live_ops_request,
)
from wilvor_ai.contracts import PROHIBITED_V1_CAPABILITIES, AgentCapability, ContractValidationError
from wilvor_ai.historical_answer_renderer import finalize_historical_specialist_run
from wilvor_ai.live_ops_public_contracts import LIVE_OPS_PUBLIC_SCHEMA_VERSION
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_evidence_admission import (
    LiveOpsAdmissionSources,
    MasterAdmissionStatus,
    MasterEvidenceAdmissionInput,
    MasterSourceAuthenticity,
)
from wilvor_ai.master_evidence_corroboration import MasterEvidenceCorroborationInput
from wilvor_ai.master_parallel_contracts import (
    MasterResponseLimitation,
    MasterResponsePolicyHandoff,
    MasterResponsePolicyState,
    response_policy_for,
)
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteOutcome,
    MasterRoutePlan,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
    authorize_route,
)
from wilvor_ai.specialist_contracts import SpecialistResult
from wilvor_ai.sprint3d_source_evidence import (
    SPRINT3D_SOURCE_ASSESSMENT_SCHEMA_VERSION,
    ClockVerdict,
    CompletenessVerdict,
    CorrectnessVerdict,
    EvidenceVerdict,
    FACTUAL_RECORD_ADMISSION_PREREQUISITES,
    FreshnessVerdict,
    GeographicBasis,
    GeographicCoverage,
    ProofObligation,
    SourceAuthenticity,
    SourceEvidenceAssessment,
    SupportedFactualClaim,
)
from wilvor_ai.sprint4_copilot_contract_map import (
    COPILOT_SESSION_QUERY_SCHEMA,
    map_copilot_session_query,
)
from wilvor_ai.sprint4_master_runtime import SPRINT4_CLAIMS_ADMITTED
from wilvor_ai.sprint5_integration_host import SPRINT5_CLAIMS_ADMITTED
from wilvor_ai.stage12_grounded_response import (
    POPULATION_COVERAGE_NOTICE,
    STAGE12_CLAIMS_ADMITTED,
    STAGE12_FACTUAL_OPERATIONAL_RESPONSE_ENABLED,
    STAGE12_LLM_CLAIM_GENERATION_ENABLED,
    STAGE12_POPULATION_COVERAGE_ASSUMED,
    STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED,
    STATUS_TEXT_INSUFFICIENT_EVIDENCE,
    STATUS_TEXT_NOT_EVALUATED,
    STATUS_TEXT_UNAVAILABLE,
    STATUS_TEXT_UNSUPPORTED,
    Stage12ClaimCandidate,
    Stage12ClaimDisposition,
    Stage12ClaimKind,
    Stage12EvaluationBoundary,
    Stage12EvidenceProvenance,
    Stage12Freshness,
    build_stage12_response_bundle,
    compose_stage12_grounded_response,
    promote_stage12_claim_to_production,
)


TEXT = "Which aircraft are impacted by California SIGMETs, and what stored risk applies?"
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
HISTORY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
RISK = AgentCapability.EXPLAIN_EXISTING_RISK
REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE = REPO_ROOT / "functions" / "shared" / "wilvor_ai" / "stage12_grounded_response.py"
FORBIDDEN = {
    "anthropic",
    "boto3",
    "botocore",
    "langgraph",
    "openai",
    "wilvor_ai.sprint4_master_runtime",
    "wilvor_ai.stage12_evidence_reconciliation",
    "wilvor_ai.stage12_grant_ledger",
    "wilvor_ai.stage12_ingress_principal",
    "wilvor_ai.stage12_scoped_read",
    "wilvor_ai.stage12_specialist_orchestration",
}
REQUIRED_LIMITATIONS = (
    MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED,
    MasterResponseLimitation.PRODUCTION_AUTHORITY_DENIED,
    MasterResponseLimitation.NO_OPERATIONAL_CLAIM,
    MasterResponseLimitation.EXECUTION_DENIED,
)


def _context(**overrides: object) -> MasterPlanningContext:
    values: dict[str, object] = {
        "master_request_id": "master-req-stage12-f",
        "correlation_id": "corr-stage12-f",
        "application_request_time_utc": "2026-01-15T00:00:01Z",
        "canonical_user_text": TEXT,
    }
    values.update(overrides)
    return MasterPlanningContext(**values)  # type: ignore[arg-type]


def _step(
    step_id: str,
    specialist: MasterSpecialist,
    capability: AgentCapability,
    intent: MasterRouteTemporalIntent,
    requirement: MasterRequirement = MasterRequirement.REQUIRED,
) -> MasterProposedStep:
    return MasterProposedStep(
        step_id=step_id,
        specialist=specialist,
        purpose=MasterPurpose.ANSWER,
        requirement=requirement,
        capability=capability,
        temporal_intent=intent,
        historical_start_utc="2026-01-01T00:00:00Z" if specialist is MasterSpecialist.HISTORICAL_ANALYTICS else None,
        historical_end_utc="2026-01-02T00:00:00Z" if specialist is MasterSpecialist.HISTORICAL_ANALYTICS else None,
    )


def _plan(*steps: MasterProposedStep, **context_overrides: object):
    context = _context(**context_overrides)
    capabilities = tuple(
        dict.fromkeys(MasterProposedCapability(step.capability, step.requirement) for step in steps)
    )
    decision = authorize_route(
        MasterRouteProposal(user_text=TEXT, capabilities=capabilities, steps=steps),
        context,
    )
    assert decision.outcome is MasterRouteOutcome.AUTHORIZED_PLAN
    assert decision.plan is not None
    return context, decision.plan


def _historical(authorization, run, *, with_run: bool = True, artifact: SpecialistResult | None = None):
    final = finalize_historical_specialist_run(run) if artifact is None else artifact
    return MasterEvidenceCorroborationInput(
        MasterEvidenceAdmissionInput(authorization, final),
        historical_run=run if with_run else None,
    )


def _live(authorization, result):
    request = replace(live_ops_request(), request_id=authorization.specialist_request_id)
    context = replace(live_ops_context(), correlation_id=authorization.correlation_id)
    aligned = replace(
        result,
        request_id=authorization.specialist_request_id,
        correlation_id=authorization.correlation_id,
    )
    return MasterEvidenceCorroborationInput(
        MasterEvidenceAdmissionInput(authorization, LiveOpsAdmissionSources(request, context, aligned))
    )


def _bundle(context, plan, evidence, comparisons=()):
    return build_stage12_response_bundle(context, plan, tuple(evidence), tuple(comparisons))


def _page(evidence_ref: str, **overrides: object) -> Stage12EvidenceProvenance:
    values: dict[str, object] = {
        "evidence_ref": evidence_ref,
        "source_name": "fixture-source",
        "source_version": "v1",
        "query_id": "query-1",
        "pagination_complete": True,
        "truncated": False,
        "has_more": False,
        "page_empty": False,
        "page_index": 0,
        "observed_aircraft_ids": ("ac-1",),
        "freshness": Stage12Freshness.UNKNOWN,
    }
    values.update(overrides)
    return Stage12EvidenceProvenance(**values)  # type: ignore[arg-type]


def _claim(claim_id: str, kind: str, evidence_ref: str, statement: str, **overrides: object) -> Stage12ClaimCandidate:
    values: dict[str, object] = {
        "claim_id": claim_id,
        "kind": kind,
        "evidence_refs": (evidence_ref,),
        "statement": statement,
    }
    values.update(overrides)
    return Stage12ClaimCandidate(**values)  # type: ignore[arg-type]


def _closed(response) -> None:
    assert response.claims_admitted is False
    assert response.render.claims_admitted is False
    assert response.handoff.claims_admitted is False
    assert response.execution_authority.value == "DENIED"
    assert response.handoff.end_to_end_fulfilled is False
    assert response.end_to_end_fulfilled is False
    assert response.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert response.handoff.production_authority.value == "DENIED"
    assert response.handoff.request_coverage.value == "NOT_ESTABLISHED"
    assert response.population_coverage_established is False
    assert response.verified_zero_minted is False
    assert response.aircraft_count_admitted is False
    assert response.sigmet_impact_admitted is False
    assert response.route_recommendation_admitted is False
    assert response.low_risk_assumed is False
    assert response.factual_operational_response_enabled is False
    assert response.production_claim_promotion_enabled is False
    assert response.llm_claim_generation_enabled is False
    assert response.authorized_user_facing_claims == ()
    assert response.copilot.assistant_text == response.status_text
    assert response.copilot.authorized_facts == ()
    assert response.copilot.claims_admitted is False
    assert response.coverage_notice == POPULATION_COVERAGE_NOTICE
    assert all(item.population_complete_established is False for item in response.provenance)
    assert all(item.authorized_for_user_facing is False for item in response.candidates)
    for item in REQUIRED_LIMITATIONS:
        assert item in response.handoff.limitations
    assert "answer" not in type(response.handoff).__dataclass_fields__


def _no_operational_leak(response, *statements: str) -> None:
    text = response.status_text
    assert text == response.copilot.assistant_text == response.render.status_text
    assert not any(character.isdigit() for character in text)
    folded = text.casefold()
    assert "verified zero" not in folded
    assert "low risk" not in folded
    assert "LOW" not in text
    for capability in PROHIBITED_V1_CAPABILITIES:
        assert capability.value.casefold() not in folded
        assert capability.value.casefold().replace("_", " ") not in folded
    for statement in statements:
        assert statement not in text
        assert statement not in response.copilot.assistant_text
        assert statement not in str(response.copilot.candidate_rows)


def _local_assessment() -> SourceEvidenceAssessment:
    unmet = tuple(item for item in ProofObligation if item not in FACTUAL_RECORD_ADMISSION_PREREQUISITES)
    return SourceEvidenceAssessment(
        schema_version=SPRINT3D_SOURCE_ASSESSMENT_SCHEMA_VERSION,
        verdict=EvidenceVerdict.ADMITTED,
        authenticity=SourceAuthenticity.ESTABLISHED,
        freshness=FreshnessVerdict.UNKNOWN,
        correctness=CorrectnessVerdict.NOT_ESTABLISHED,
        clocks=ClockVerdict.INCOMPLETE,
        completeness=CompletenessVerdict.NOT_ESTABLISHED,
        geographic_coverage=GeographicCoverage.NOT_ESTABLISHED,
        geographic_basis=GeographicBasis.NOT_ESTABLISHED,
        admitted_claims=(SupportedFactualClaim.OBSERVED_SOURCE_RECORD,),
        rejected_claims=(),
        met_obligations=FACTUAL_RECORD_ADMISSION_PREREQUISITES,
        unmet_obligations=unmet,
        ignored_non_proofs=(),
        ma5_limitations=(
            MasterResponseLimitation.PRODUCTION_AUTHORITY_DENIED.value,
            MasterResponseLimitation.NO_OPERATIONAL_CLAIM.value,
            MasterResponseLimitation.EXECUTION_DENIED.value,
        ),
        status_text="Observed source record rec-1 from fixture-source.",
        factual_claims_admitted=True,
    )


def test_closed_flags_and_fixed_not_evaluated_sentence():
    assert STAGE12_FACTUAL_OPERATIONAL_RESPONSE_ENABLED is False
    assert STAGE12_CLAIMS_ADMITTED is False
    assert STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED is False
    assert STAGE12_LLM_CLAIM_GENERATION_ENABLED is False
    assert STAGE12_POPULATION_COVERAGE_ASSUMED is False
    assert SPRINT4_CLAIMS_ADMITTED is False
    assert SPRINT5_CLAIMS_ADMITTED is False
    assert set(MasterAdmissionStatus.__members__) == {"REJECTED", "CONTRACT_ONLY", "BINDING_UNRESOLVED"}
    assert set(MasterSourceAuthenticity.__members__) == {"NOT_ESTABLISHED"}
    assert "FACTUAL" not in MasterResponsePolicyState.__members__
    context = _context()
    plan = MasterRoutePlan(
        master_request_id=context.master_request_id,
        canonical_user_text=context.canonical_user_text,
        steps=(),
    )
    handoff = response_policy_for(_bundle(context, plan, ()), MasterResponsePolicyState.NOT_EVALUATED)
    assert handoff.status_text == "Response policy has not been evaluated."
    assert handoff.status_text == STATUS_TEXT_NOT_EVALUATED
    assert handoff.claims_admitted is False


def test_empty_evidence_is_insufficient_and_not_a_verified_zero():
    context = _context()
    plan = MasterRoutePlan(
        master_request_id=context.master_request_id,
        canonical_user_text=context.canonical_user_text,
        steps=(),
    )
    response = compose_stage12_grounded_response(_bundle(context, plan, ()))
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.status_text == "Supplied evidence is not sufficient for an operational claim."
    assert response.status_text == STATUS_TEXT_INSUFFICIENT_EVIDENCE
    assert "zero" not in response.status_text.casefold()
    _closed(response)
    _no_operational_leak(response)


def test_supported_candidate_stays_unauthorized():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Observed source record for aircraft ac-1."
    claim = _claim(
        "claim-observed",
        Stage12ClaimKind.OBSERVED_RECORD,
        invocation_id,
        statement,
        aircraft_ids=("ac-1",),
    )
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        proposed_claims=(claim,),
        provenance=(_page(invocation_id, source_observation_time_utc="2026-01-14T03:00:00Z"),),
        evaluation_boundary=Stage12EvaluationBoundary.NONPRODUCTION_HYPOTHETICAL,
    )
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.status_text == STATUS_TEXT_INSUFFICIENT_EVIDENCE
    assert response.limitation_codes == (
        "SOURCE_AUTHENTICITY_NOT_ESTABLISHED",
        "PRODUCTION_AUTHORITY_DENIED",
        "REQUEST_COVERAGE_NOT_ESTABLISHED",
        "SUPPLIED_EVIDENCE_NOT_AUTHENTICATED",
        "LIVE_OPS_REFS_NOT_TOOL_RESULTS",
        "NO_OPERATIONAL_CLAIM",
        "EXECUTION_DENIED",
    )
    classified = response.candidates[0]
    assert classified.disposition == Stage12ClaimDisposition.CANDIDATE_ONLY
    assert classified.evidence_refs == (invocation_id,)
    assert classified.evidence_reference_matched is True
    assert classified.aircraft_ids_matched is True
    assert classified.authorized_for_user_facing is False
    assert classified.blocker_codes == ("B1", "SOURCE_AUTHENTICITY_NOT_ESTABLISHED")
    evaluation = response.hypothetical_evaluations[0]
    assert evaluation.hypothetical_only is True
    assert evaluation.user_facing_authorized is False
    assert evaluation.production_promotion_permitted is False
    assert evaluation.blocked_by_b1 is True
    assert evaluation.evidence_reference_matched is True
    assert evaluation.status_text == response.status_text
    assert evaluation.status_text != statement
    record = response.provenance[0]
    assert record.source_name == "fixture-source"
    assert record.source_version == "v1"
    assert record.query_id == "query-1"
    assert record.source_observation_time_utc == "2026-01-14T03:00:00Z"
    assert record.application_request_time_utc == plan.steps[0].invocation.application_request_time_utc
    assert record.reference_time_utc == response.handoff.workflow.evidence_inputs[0].admission_input.artifact.result.reference_utc
    assert record.evaluation_time_utc is None
    assert record.evaluation_copied_from_request is False
    assert record.requested_evaluation_time_utc == plan.steps[0].invocation.requested_evaluation_time_utc
    assert record.population_complete_established is False
    assert "FRESHNESS_UNKNOWN" in record.limitations
    assert response.hypothetical_evaluations != ()
    authorized = compose_stage12_grounded_response(
        response.handoff.workflow,
        proposed_claims=(claim,),
        provenance=(_page(invocation_id, source_observation_time_utc="2026-01-14T03:00:00Z"),),
    )
    assert authorized.hypothetical_evaluations == ()
    assert authorized.status_text == response.status_text
    _closed(response)
    _no_operational_leak(response, statement)


def test_evidence_reference_mismatch_rejects_the_candidate():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    statement = "Observed source record for aircraft ac-1."
    claim = _claim("claim-missing-ref", Stage12ClaimKind.OBSERVED_RECORD, "invocation-not-in-plan", statement)
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        proposed_claims=(claim,),
    )
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_REFERENCE_MISMATCH
    assert response.candidates[0].evidence_reference_matched is False
    assert "EVIDENCE_REFERENCE_MISMATCH" in response.candidates[0].blocker_codes
    assert response.authorized_user_facing_claims == ()
    _closed(response)
    _no_operational_leak(response, statement)


def test_hallucinated_aircraft_id_is_not_an_observed_record():
    context, plan = _plan(
        _step("dec-1", MasterSpecialist.DECISION, RISK, MasterRouteTemporalIntent.CURRENT),
        target_candidate_aircraft_id="ac-1",
    )
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Aircraft N99999 is inside the SIGMET."
    claim = _claim(
        "claim-hallucinated",
        Stage12ClaimKind.OBSERVED_RECORD,
        invocation_id,
        statement,
        aircraft_ids=("N99999",),
    )
    response = compose_stage12_grounded_response(
        _bundle(
            context,
            plan,
            (MasterEvidenceCorroborationInput(MasterEvidenceAdmissionInput(plan.steps[0].invocation, decision_offline_consistent_run())),),
        ),
        proposed_claims=(claim,),
        provenance=(_page(invocation_id, observed_aircraft_ids=("ac-1",)),),
    )
    assert response.provenance[0].observed_aircraft_ids == ("ac-1",)
    assert "N99999" not in response.provenance[0].observed_aircraft_ids
    assert response.provenance[0].comparison_candidate_aircraft_id != "N99999"
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_HALLUCINATED_AIRCRAFT
    assert response.candidates[0].evidence_reference_matched is True
    assert response.candidates[0].aircraft_ids_matched is False
    assert "HALLUCINATED_AIRCRAFT_ID" in response.candidates[0].blocker_codes
    _closed(response)
    _no_operational_leak(response, statement, "N99999")


def test_planning_candidate_aircraft_is_not_observed_evidence():
    context, plan = _plan(
        _step("dec-1", MasterSpecialist.DECISION, RISK, MasterRouteTemporalIntent.CURRENT),
        target_candidate_aircraft_id="ac-1",
    )
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Aircraft ac-1 stored risk is LOW."
    claim = _claim(
        "claim-candidate-id",
        Stage12ClaimKind.OBSERVED_RECORD,
        invocation_id,
        statement,
        aircraft_ids=("ac-1",),
    )
    response = compose_stage12_grounded_response(
        _bundle(
            context,
            plan,
            (MasterEvidenceCorroborationInput(MasterEvidenceAdmissionInput(plan.steps[0].invocation, decision_offline_consistent_run())),),
        ),
        proposed_claims=(claim,),
        provenance=(_page(invocation_id, observed_aircraft_ids=()),),
    )
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_HALLUCINATED_AIRCRAFT
    assert "ac-1" not in response.provenance[0].observed_aircraft_ids
    _closed(response)
    _no_operational_leak(response, statement)


def test_unsupported_risk_and_low_label_do_not_become_a_master_claim():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    absent = _claim(
        "claim-absent-risk",
        Stage12ClaimKind.STORED_RISK,
        invocation_id,
        "Missing risk means the aircraft is low risk.",
        aircraft_ids=("ac-1",),
        risk_level=None,
        risk_observed_on_record=False,
    )
    labeled = _claim(
        "claim-low-label",
        Stage12ClaimKind.STORED_RISK,
        invocation_id,
        "Aircraft ac-1 risk level is LOW.",
        aircraft_ids=("ac-1",),
        risk_level="LOW",
        risk_observed_on_record=True,
    )
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        proposed_claims=(labeled, absent),
        provenance=(_page(invocation_id, observed_risk_levels=("LOW",)),),
    )
    by_id = {item.claim_id: item for item in response.candidates}
    assert by_id["claim-absent-risk"].disposition == Stage12ClaimDisposition.REJECTED_UNSUPPORTED_RISK
    assert "ABSENT_RISK_IS_NOT_LOW" in by_id["claim-absent-risk"].blocker_codes
    assert by_id["claim-low-label"].disposition == Stage12ClaimDisposition.REJECTED_UNSUPPORTED_RISK
    assert "LOW_LABEL_IS_NOT_SAFE" in by_id["claim-low-label"].blocker_codes
    assert response.low_risk_assumed is False
    _closed(response)
    _no_operational_leak(response, absent.statement, labeled.statement)


def test_incomplete_pagination_does_not_establish_population_or_a_count():
    context, plan = _plan(_step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL))
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "4 aircraft were counted."
    claim = _claim("claim-count", Stage12ClaimKind.AIRCRAFT_COUNT, invocation_id, statement, aircraft_ids=("ac-1",))
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_historical(plan.steps[0].invocation, historical_exact_count_run()),)),
        proposed_claims=(claim,),
        provenance=(
            _page(
                invocation_id,
                truncated=True,
                has_more=True,
                pagination_complete=False,
                caller_asserted_population_complete=True,
            ),
        ),
    )
    assert response.partial_execution is False
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    assert "INCOMPLETE_PAGINATION" in response.candidates[0].blocker_codes
    assert "POPULATION_COVERAGE_NOT_ESTABLISHED" in response.candidates[0].blocker_codes
    assert response.provenance[0].caller_asserted_population_complete is True
    assert response.provenance[0].population_complete_established is False
    assert response.provenance[0].pagination_complete is False
    assert response.aircraft_count_admitted is False
    _closed(response)
    _no_operational_leak(response, statement)


def test_stale_evidence_preserves_the_observation_clock_and_rejects_the_claim():
    context, plan = _plan(_step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL))
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Observed source record for aircraft ac-1."
    claim = _claim(
        "claim-stale",
        Stage12ClaimKind.OBSERVED_RECORD,
        invocation_id,
        statement,
        aircraft_ids=("ac-1",),
    )
    evidence = _historical(plan.steps[0].invocation, historical_exact_count_run())
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (evidence,)),
        proposed_claims=(claim,),
        provenance=(
            _page(
                invocation_id,
                freshness=Stage12Freshness.STALE,
                source_observation_time_utc="2020-01-01T00:00:00Z",
            ),
        ),
    )
    record = response.provenance[0]
    assert record.freshness == Stage12Freshness.STALE
    assert record.source_observation_time_utc == "2020-01-01T00:00:00Z"
    assert record.evaluation_time_utc == evidence.admission_input.artifact.evaluated_as_of_utc
    assert record.evaluation_time_utc
    assert record.application_request_time_utc == "2026-01-15T00:00:01Z"
    assert record.source_observation_time_utc != record.evaluation_time_utc
    assert record.source_observation_time_utc != record.application_request_time_utc
    assert record.evaluation_copied_from_request is False
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_STALE_EVIDENCE
    assert "STALE_EVIDENCE" in response.candidates[0].blocker_codes
    _closed(response)
    _no_operational_leak(response, statement)


def test_contradictory_specialists_do_not_merge_into_a_claim():
    context, plan = _plan(
        _step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL),
        _step("hist-2", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL),
    )
    first, second = plan.steps
    statement = "Aircraft ac-1 is LOW risk and clear of every hazard."
    claim = _claim(
        "claim-merged",
        Stage12ClaimKind.OBSERVED_RECORD,
        first.invocation.invocation_id,
        statement,
        aircraft_ids=("ac-1",),
        evidence_refs=(first.invocation.invocation_id, second.invocation.invocation_id),
    )
    response = compose_stage12_grounded_response(
        _bundle(
            context,
            plan,
            (
                _historical(first.invocation, historical_exact_count_run()),
                _historical(second.invocation, historical_exact_count_run()),
            ),
        ),
        proposed_claims=(claim,),
        provenance=(
            _page(first.invocation.invocation_id, observed_risk_levels=("HIGH",)),
            _page(second.invocation.invocation_id, observed_risk_levels=("LOW",)),
        ),
    )
    assert response.contradictory_inputs is True
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_CONTRADICTION
    assert "CONTRADICTORY_SPECIALISTS" in response.candidates[0].blocker_codes
    assert response.low_risk_assumed is False
    _closed(response)
    _no_operational_leak(response, statement)


def test_conflicting_evaluation_clock_is_not_backfilled_or_merged():
    context, plan = _plan(_step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL))
    evidence = _historical(plan.steps[0].invocation, historical_exact_count_run())
    artifact_clock = evidence.admission_input.artifact.evaluated_as_of_utc
    assert artifact_clock
    supplied_clock = "2019-06-01T00:00:00Z"
    assert supplied_clock != artifact_clock
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Observed source record for aircraft ac-1."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (evidence,)),
        proposed_claims=(
            _claim(
                "claim-clock",
                Stage12ClaimKind.OBSERVED_RECORD,
                invocation_id,
                statement,
                aircraft_ids=("ac-1",),
            ),
        ),
        provenance=(_page(invocation_id, evaluation_time_utc=supplied_clock),),
    )
    record = response.provenance[0]
    assert record.evaluation_conflict is True
    assert record.evaluation_time_utc == artifact_clock
    assert record.evaluation_time_utc != supplied_clock
    assert record.requested_evaluation_time_utc == plan.steps[0].invocation.requested_evaluation_time_utc
    assert record.evaluation_copied_from_request is False
    assert response.contradictory_inputs is True
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_CONTRADICTION
    _closed(response)
    _no_operational_leak(response, statement, supplied_clock)


def test_forged_specialist_answer_stays_inconsistent_and_unrendered():
    context, plan = _plan(_step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL))
    run = historical_exact_count_run()
    forged = replace(finalize_historical_specialist_run(run), answer="Forged operational count of 99 aircraft.")
    invocation_id = plan.steps[0].invocation.invocation_id
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_historical(plan.steps[0].invocation, run, artifact=forged),)),
        proposed_claims=(
            _claim("claim-forged", Stage12ClaimKind.AIRCRAFT_COUNT, invocation_id, forged.answer, aircraft_ids=("ac-1",)),
        ),
        provenance=(_page(invocation_id),),
    )
    assert "INCONSISTENT" in response.corroboration_statuses
    assert response.contradictory_inputs is True
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_CONTRADICTION
    assert "99" not in response.status_text
    assert forged.answer not in response.status_text
    _closed(response)


def test_unavailable_evidence_uses_the_fixed_sentence():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "0 aircraft are impacted."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, ledger_not_authorized()),)),
        proposed_claims=(_claim("claim-zero-count", Stage12ClaimKind.AIRCRAFT_COUNT, invocation_id, statement),),
        provenance=(_page(invocation_id, observed_aircraft_ids=()),),
    )
    assert response.state is MasterResponsePolicyState.UNAVAILABLE
    assert response.status_text == "Required evidence is unavailable. No count or zero is inferred."
    assert response.status_text == STATUS_TEXT_UNAVAILABLE
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_UNAVAILABLE_EVIDENCE
    assert response.verified_zero_minted is False
    assert response.aircraft_count_admitted is False
    _closed(response)
    assert statement not in response.status_text


def test_unsupported_question_uses_the_fixed_sentence():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    statement = "Recommend a diversion around the hazard."
    plain = "Observed source record for aircraft ac-1."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, unsupported_request()),)),
        proposed_claims=(
            _claim("claim-advice", Stage12ClaimKind.ROUTE_RECOMMENDATION, invocation_id, statement),
            _claim("claim-plain", Stage12ClaimKind.OBSERVED_RECORD, invocation_id, plain),
        ),
    )
    assert response.state is MasterResponsePolicyState.UNSUPPORTED
    assert response.status_text == "The request is unsupported. No operational conclusion is available."
    assert response.status_text == STATUS_TEXT_UNSUPPORTED
    by_id = {item.claim_id: item for item in response.candidates}
    assert by_id["claim-advice"].disposition == Stage12ClaimDisposition.REJECTED_PROHIBITED_INSTRUCTION
    assert by_id["claim-plain"].disposition == Stage12ClaimDisposition.REJECTED_UNSUPPORTED_QUESTION
    assert response.route_recommendation_admitted is False
    _closed(response)
    _no_operational_leak(response, statement, plain)


def test_missing_required_invocation_is_partial_and_insufficient():
    context, plan = _plan(
        _step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT),
        _step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL),
    )
    live = next(step for step in plan.steps if step.invocation.specialist is MasterSpecialist.LIVE_OPS)
    historical = next(step for step in plan.steps if step.invocation.specialist is MasterSpecialist.HISTORICAL_ANALYTICS)
    statement = "The counted population is complete."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(live.invocation, ledger_not_authorized()),)),
        proposed_claims=(
            _claim("claim-partial-count", Stage12ClaimKind.AIRCRAFT_COUNT, live.invocation.invocation_id, statement),
            _claim(
                "claim-missing-step",
                Stage12ClaimKind.OBSERVED_RECORD,
                historical.invocation.invocation_id,
                "Observed source record for the missing step.",
            ),
        ),
        provenance=(_page(live.invocation.invocation_id, observed_aircraft_ids=()),),
    )
    assert response.partial_execution is True
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.state is not MasterResponsePolicyState.UNAVAILABLE
    by_id = {item.claim_id: item for item in response.candidates}
    assert by_id["claim-partial-count"].disposition == Stage12ClaimDisposition.REJECTED_PARTIAL_EXECUTION
    assert by_id["claim-missing-step"].disposition == Stage12ClaimDisposition.REJECTED_REFERENCE_MISMATCH
    assert response.population_coverage_established is False
    _closed(response)
    _no_operational_leak(response, statement)


def test_non_uniform_evidence_is_not_unavailable():
    context, plan = _plan(
        _step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT),
        _step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL),
    )
    live = next(step for step in plan.steps if step.invocation.specialist is MasterSpecialist.LIVE_OPS)
    historical = next(step for step in plan.steps if step.invocation.specialist is MasterSpecialist.HISTORICAL_ANALYTICS)
    response = compose_stage12_grounded_response(
        _bundle(
            context,
            plan,
            (
                _live(live.invocation, ledger_not_authorized()),
                _historical(historical.invocation, historical_exact_count_run()),
            ),
        )
    )
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert response.state is not MasterResponsePolicyState.UNAVAILABLE
    assert response.state is not MasterResponsePolicyState.UNSUPPORTED
    assert "SUPPLIED_EVIDENCE_NOT_AUTHENTICATED" in response.limitation_codes
    _closed(response)
    _no_operational_leak(response)


def test_unauthenticated_source_cannot_promote_an_operational_conclusion():
    context, plan = _plan(_step("hist-1", MasterSpecialist.HISTORICAL_ANALYTICS, HISTORY, MasterRouteTemporalIntent.HISTORICAL))
    invocation_id = plan.steps[0].invocation.invocation_id
    count_statement = "12 aircraft are impacted by the California SIGMET."
    zero_statement = "Verified zero aircraft are inside the polygon."
    route_statement = "Recommend a reroute and issue altitude instructions."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_historical(plan.steps[0].invocation, historical_exact_count_run()),)),
        proposed_claims=(
            _claim("claim-impact", Stage12ClaimKind.SIGMET_IMPACT, invocation_id, count_statement, aircraft_ids=("ac-1",)),
            _claim("claim-zero", Stage12ClaimKind.VERIFIED_ZERO, invocation_id, zero_statement),
            _claim("claim-route", Stage12ClaimKind.ROUTE_RECOMMENDATION, invocation_id, route_statement),
            _claim(
                "claim-population",
                Stage12ClaimKind.POPULATION_COMPLETE,
                invocation_id,
                "Population coverage is complete for California.",
            ),
        ),
        provenance=(_page(invocation_id, page_empty=True, pagination_complete=False),),
    )
    by_id = {item.claim_id: item for item in response.candidates}
    assert response.state is MasterResponsePolicyState.INSUFFICIENT_EVIDENCE
    assert "SUPPLIED_EVIDENCE_NOT_AUTHENTICATED" in response.limitation_codes
    assert by_id["claim-impact"].disposition == Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    assert "SIGMET_IMPACT_NOT_AUTHENTICATED" in by_id["claim-impact"].blocker_codes
    assert "REGIONAL_TEXT_NOT_IMPACT" in by_id["claim-impact"].blocker_codes
    assert by_id["claim-zero"].disposition == Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    assert "EMPTY_PAGE_NOT_VERIFIED_ZERO" in by_id["claim-zero"].blocker_codes
    assert by_id["claim-route"].disposition == Stage12ClaimDisposition.REJECTED_PROHIBITED_INSTRUCTION
    assert by_id["claim-population"].disposition == Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    assert response.aircraft_count_admitted is False
    assert response.sigmet_impact_admitted is False
    assert response.route_recommendation_admitted is False
    assert response.verified_zero_minted is False
    assert response.population_coverage_established is False
    public = response.to_public_dict()
    assert public["authorized_user_facing_claims"] == []
    assert public["aircraft_count_admitted"] is False
    assert public["sigmet_impact_admitted"] is False
    assert public["route_recommendation_admitted"] is False
    assert public["verified_zero_minted"] is False
    assert public["low_risk_assumed"] is False
    assert public["claims_admitted"] is False
    assert public["assistant_text"] == STATUS_TEXT_INSUFFICIENT_EVIDENCE
    _closed(response)
    _no_operational_leak(response, count_statement, zero_statement, route_statement)


def test_complete_looking_page_still_does_not_mint_a_verified_zero_or_impact_count():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    impact = "California SIGMET impacts aircraft ac-1."
    zero = "Verified zero encounters remain."
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        proposed_claims=(
            _claim("claim-impact", Stage12ClaimKind.SIGMET_IMPACT, invocation_id, impact, aircraft_ids=("ac-1",)),
            _claim("claim-zero", Stage12ClaimKind.VERIFIED_ZERO, invocation_id, zero),
        ),
        provenance=(_page(invocation_id),),
    )
    by_id = {item.claim_id: item for item in response.candidates}
    assert response.provenance[0].pagination_complete is True
    assert response.provenance[0].population_complete_established is False
    assert by_id["claim-impact"].disposition == Stage12ClaimDisposition.REJECTED_UNAUTHENTICATED
    assert "SIGMET_IMPACT_NOT_AUTHENTICATED" in by_id["claim-impact"].blocker_codes
    assert "REGIONAL_TEXT_NOT_IMPACT" in by_id["claim-impact"].blocker_codes
    assert by_id["claim-zero"].disposition == Stage12ClaimDisposition.REJECTED_UNAUTHENTICATED
    assert "VERIFIED_ZERO_NOT_AUTHENTICATED" in by_id["claim-zero"].blocker_codes
    assert response.verified_zero_minted is False
    assert response.sigmet_impact_admitted is False
    assert response.aircraft_count_admitted is False
    _closed(response)
    _no_operational_leak(response, impact, zero)


def test_production_claim_promotion_is_rejected():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    claim = _claim(
        "claim-promote",
        Stage12ClaimKind.OBSERVED_RECORD,
        invocation_id,
        "Observed source record for aircraft ac-1.",
        aircraft_ids=("ac-1",),
        request_production_promotion=True,
    )
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        proposed_claims=(claim,),
        provenance=(_page(invocation_id),),
    )
    assert response.candidates[0].disposition == Stage12ClaimDisposition.REJECTED_PRODUCTION_PROMOTION
    assert response.candidates[0].production_promoted is False
    assert "PRODUCTION_PROMOTION_BLOCKED" in response.candidates[0].blocker_codes
    assert response.claims_admitted is False
    with pytest.raises(ContractValidationError, match="operational_claim_not_admitted"):
        promote_stage12_claim_to_production(response, claim.claim_id)
    with pytest.raises(ContractValidationError, match="operational_claim_not_admitted"):
        replace(response, claims_admitted=True)
    with pytest.raises(ContractValidationError, match="operational_claim_not_admitted"):
        MasterResponsePolicyHandoff(
            workflow=response.handoff.workflow,
            state=response.handoff.state,
            limitations=response.handoff.limitations,
            status_text=response.handoff.status_text,
            claims_admitted=True,
        )
    _closed(response)


def test_closed_response_fields_cannot_be_assigned_true():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),))
    )
    replacements = {
        "aircraft_count_admitted": "impact_count_not_established",
        "sigmet_impact_admitted": "sigmet_impact_not_established",
        "route_recommendation_admitted": "operational_advice_not_enabled",
        "low_risk_assumed": "absent_risk_is_not_low_risk",
        "verified_zero_minted": "empty_page_is_not_verified_zero",
        "population_coverage_established": "population_coverage_not_established",
        "llm_claim_generation_enabled": "llm_claim_generation_disabled",
        "factual_operational_response_enabled": "factual_operational_response_disabled",
        "production_claim_promotion_enabled": "operational_claim_not_admitted",
        "end_to_end_fulfilled": "end_to_end_fulfillment_not_granted",
    }
    for field_name, code in replacements.items():
        with pytest.raises(ContractValidationError, match=code):
            replace(response, **{field_name: True})


def test_local_established_assessment_does_not_change_the_render():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    bundle = _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),))
    assessment = _local_assessment()
    assert assessment.factual_claims_admitted is True
    assert assessment.authenticity is SourceAuthenticity.ESTABLISHED
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" not in assessment.ma5_limitations
    plain = compose_stage12_grounded_response(bundle)
    rendered = compose_stage12_grounded_response(bundle, local_assessment=assessment)
    assert rendered.status_text == plain.status_text
    assert rendered.status_text != assessment.status_text
    assert assessment.status_text not in rendered.status_text
    assert rendered.claims_admitted is False
    assert rendered.limitation_codes == plain.limitation_codes
    assert "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" in rendered.limitation_codes
    assert rendered.local_status_text_excluded is True
    assert rendered.local_factual_claims_ignored is True
    assert rendered.local_authenticity_ignored is True
    assert plain.local_status_text_excluded is False
    _closed(rendered)
    _no_operational_leak(rendered, assessment.status_text)


def test_prior_admission_is_not_a_certificate():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    bundle = _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),))
    certificate = {"claims_admitted": True, "source_authenticity": "ESTABLISHED", "status_text": "4 aircraft impacted."}
    plain = compose_stage12_grounded_response(bundle)
    ignored = compose_stage12_grounded_response(bundle, prior_admission=certificate)
    assert ignored.admission_certificate_ignored is True
    assert plain.admission_certificate_ignored is False
    assert ignored.status_text == plain.status_text
    assert ignored.claims_admitted is False
    assert ignored.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert "4 aircraft impacted." not in ignored.status_text
    _closed(ignored)


def test_copilot_projection_keeps_the_fixed_sentence():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    mapped = map_copilot_session_query(
        {
            "schemaVersion": COPILOT_SESSION_QUERY_SCHEMA,
            "liveOpsSchemaVersion": LIVE_OPS_PUBLIC_SCHEMA_VERSION,
            "masterRequestId": context.master_request_id,
            "planningSessionId": "planning-session-stage12-f",
            "correlationId": context.correlation_id,
            "applicationRequestTimeUtc": context.application_request_time_utc,
            "userText": TEXT,
            "conversationId": "conversation-stage12-f",
        }
    )
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),)),
        copilot_request=mapped,
    )
    assert response.sprint4_projection is not None
    assert response.sprint4_projection.assistant_text == response.status_text
    assert response.sprint4_projection.claims_admitted is False
    assert response.sprint4_projection.verified_zero_minted is False
    assert response.sprint4_projection.source_authenticity == "NOT_ESTABLISHED"
    assert response.sprint4_projection.production_authority == "DENIED"
    assert response.sprint4_projection.route_enabled is False
    assert response.copilot.route_enabled is False
    assert response.copilot.candidate_rows == ()
    _closed(response)


def test_repeated_composition_is_deterministic():
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    invocation_id = plan.steps[0].invocation.invocation_id
    claims = (
        _claim("b-claim", Stage12ClaimKind.OBSERVED_RECORD, invocation_id, "Observed source record for aircraft ac-1.", aircraft_ids=("ac-1",)),
        _claim("a-claim", Stage12ClaimKind.OBSERVED_RECORD, invocation_id, "Observed source record for aircraft ac-1 again.", aircraft_ids=("ac-1",)),
    )
    bundle = _bundle(context, plan, (_live(plan.steps[0].invocation, live_ops_all_verified_result()),))
    provenance = (_page(invocation_id),)
    first = compose_stage12_grounded_response(bundle, proposed_claims=claims, provenance=provenance)
    second = compose_stage12_grounded_response(bundle, proposed_claims=tuple(reversed(claims)), provenance=provenance)
    assert first.to_public_dict() == second.to_public_dict()
    assert [item.claim_id for item in first.candidates] == ["a-claim", "b-claim"]
    assert "MasterResponsePolicyState has no factual member" in first.b1_unresolved_blockers
    assert "render_master_response keeps claims_admitted false" in first.b1_unresolved_blockers


def test_prohibited_capabilities_remain_the_authority_list():
    assert AgentCapability.ISSUE_ATC_INSTRUCTIONS in PROHIBITED_V1_CAPABILITIES
    assert AgentCapability.ISSUE_ALTITUDE_INSTRUCTIONS in PROHIBITED_V1_CAPABILITIES
    assert AgentCapability.ISSUE_LANDING_INSTRUCTIONS in PROHIBITED_V1_CAPABILITIES
    assert AgentCapability.EXECUTE_REROUTES in PROHIBITED_V1_CAPABILITIES
    assert AgentCapability.ISSUE_AUTONOMOUS_FLIGHT_CONTROL_INSTRUCTIONS in PROHIBITED_V1_CAPABILITIES
    context, plan = _plan(_step("live-1", MasterSpecialist.LIVE_OPS, LIVE, MasterRouteTemporalIntent.CURRENT))
    response = compose_stage12_grounded_response(
        _bundle(context, plan, (_live(plan.steps[0].invocation, unsupported_request()),))
    )
    _no_operational_leak(response)
    _closed(response)


def test_module_does_not_import_closed_agents_or_live_clients():
    imported: set[str] = set()
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert FORBIDDEN.isdisjoint(imported)
    assert "wilvor_ai.master_response_policy" in imported
    assert "wilvor_ai.master_response_renderer" in imported
    assert "wilvor_ai.master_parallel_contracts" in imported
