"""Stage 12 MA5 grounded response composition. Not an operational answer.

This module builds a ``MasterParallelContractBundle`` from an MA2 plan and
MA4 admission inputs, then calls ``evaluate_master_response_policy`` and
``render_master_response``. Those functions remain the only source of the
user-facing state and status sentence.

Candidate claims are classified and tied to evidence references. They are
not facts authorized for rendering. Blocker B1 is unresolved: Master
admission cannot establish production-authenticated facts, and this module
does not bypass the closed response policy to produce one.

No model is called. A caller-built admission is not a certificate.
"""

from __future__ import annotations

from dataclasses import dataclass

from wilvor_ai.contracts import (
    PROHIBITED_V1_CAPABILITIES,
    PROVENANCE_TOKEN_MAX_LENGTH,
    ContractValidationError,
)
from wilvor_ai.decision_specialist_runtime_contracts import DecisionSpecialistRunResult
from wilvor_ai.master_contracts import MasterProductionAuthority, MasterRequirement
from wilvor_ai.master_evidence_admission import (
    LiveOpsAdmissionSources,
    MasterAdmissionStatus,
    MasterSourceAuthenticity,
)
from wilvor_ai.master_evidence_comparability import MasterComparisonRequest
from wilvor_ai.master_evidence_corroboration import (
    MasterCorroborationStatus,
    MasterEvidenceCorroborationInput,
    corroborate_master_evidence,
)
from wilvor_ai.master_parallel_contracts import (
    MasterParallelContractBundle,
    MasterResponseLimitation,
    MasterResponsePolicyHandoff,
    MasterResponsePolicyState,
)
from wilvor_ai.master_response_policy import evaluate_master_response_policy
from wilvor_ai.master_response_renderer import MasterResponseRender, render_master_response
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterRequestCoverage,
    MasterRouteExecutionAuthority,
    MasterRoutePlan,
)
from wilvor_ai.specialist_contracts import SpecialistResult
from wilvor_ai.specialist_runtime_contracts import HistoricalSpecialistRunResult
from wilvor_ai.sprint3d_source_evidence import (
    SourceAuthenticity,
    SourceEvidenceAssessment,
    shared_contract_blockers,
)
from wilvor_ai.sprint4_copilot_contract_map import (
    Sprint4CopilotMappedRequest,
    Sprint4CopilotMappedResult,
    project_ma5_to_copilot,
)


STAGE12_GROUNDED_RESPONSE_SCHEMA = "wilvor.ai.stage12.grounded_response.v1"
STAGE12_COPILOT_FACING_SCHEMA = "wilvor.ai.stage12.copilot_facing_response.v1"
STAGE12_FACTUAL_OPERATIONAL_RESPONSE_ENABLED = False
STAGE12_CLAIMS_ADMITTED = False
STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED = False
STAGE12_LLM_CLAIM_GENERATION_ENABLED = False
STAGE12_POPULATION_COVERAGE_ASSUMED = False

STATUS_TEXT_NOT_EVALUATED = "Response policy has not been evaluated."
STATUS_TEXT_UNSUPPORTED = "The request is unsupported. No operational conclusion is available."
STATUS_TEXT_UNAVAILABLE = "Required evidence is unavailable. No count or zero is inferred."
STATUS_TEXT_INSUFFICIENT_EVIDENCE = "Supplied evidence is not sufficient for an operational claim."
POPULATION_COVERAGE_NOTICE = (
    "Population coverage is not established. No count, impact conclusion, or risk level is authorized."
)
B1_BLOCKER = "B1"

_STATUS_TEXT = {
    MasterResponsePolicyState.NOT_EVALUATED: STATUS_TEXT_NOT_EVALUATED,
    MasterResponsePolicyState.UNSUPPORTED: STATUS_TEXT_UNSUPPORTED,
    MasterResponsePolicyState.UNAVAILABLE: STATUS_TEXT_UNAVAILABLE,
    MasterResponsePolicyState.INSUFFICIENT_EVIDENCE: STATUS_TEXT_INSUFFICIENT_EVIDENCE,
}
_REQUIRED_LIMITATIONS = (
    MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED,
    MasterResponseLimitation.PRODUCTION_AUTHORITY_DENIED,
    MasterResponseLimitation.NO_OPERATIONAL_CLAIM,
    MasterResponseLimitation.EXECUTION_DENIED,
)
_PROVENANCE_LIMITATIONS = (
    "SOURCE_AUTHENTICITY_NOT_ESTABLISHED",
    "FRESHNESS_UNKNOWN",
    "POPULATION_COVERAGE_NOT_ESTABLISHED",
)
_PROHIBITED_FRAGMENTS = (
    "recommend",
    "divert",
    "diversion",
    "evacuate",
    "descend",
    "climb immediately",
    "avoid the area",
    "safety instruction",
    "reroute",
    "atc instruction",
    "landing instruction",
    "altitude instruction",
)
_REGIONAL_MARKERS = ("california", "sigmet", "census", "polygon", "impacted aircraft")
_LOW_RISK_LABELS = frozenset({"LOW", "LOW_RISK"})
_BLOCKER_ORDER = (
    "B1",
    "SOURCE_AUTHENTICITY_NOT_ESTABLISHED",
    "PRODUCTION_PROMOTION_BLOCKED",
    "PROHIBITED_CAPABILITY",
    "EVIDENCE_REFERENCE_MISMATCH",
    "HALLUCINATED_AIRCRAFT_ID",
    "STALE_EVIDENCE",
    "UNSUPPORTED_RISK",
    "ABSENT_RISK_IS_NOT_LOW",
    "LOW_LABEL_IS_NOT_SAFE",
    "STORED_RISK_NOT_MASTER_CLAIM",
    "INCOMPLETE_PAGINATION",
    "EMPTY_PAGE_NOT_VERIFIED_ZERO",
    "POPULATION_COVERAGE_NOT_ESTABLISHED",
    "CONTRADICTORY_SPECIALISTS",
    "UNAVAILABLE_EVIDENCE",
    "UNSUPPORTED_QUESTION",
    "PARTIAL_EXECUTION",
    "REGIONAL_TEXT_NOT_IMPACT",
    "SIGMET_IMPACT_NOT_AUTHENTICATED",
    "AIRCRAFT_COUNT_NOT_AUTHENTICATED",
    "VERIFIED_ZERO_NOT_AUTHENTICATED",
    "ROUTE_RECOMMENDATION_NOT_AUTHORIZED",
    "UNAUTHENTICATED_EVIDENCE",
)
_STATEMENT_MAX_LENGTH = 512


class Stage12EvaluationBoundary(str):
    """Where a grounding check is allowed to run. Neither boundary admits a claim."""

    AUTHORIZED_MASTER = "AUTHORIZED_MASTER"
    NONPRODUCTION_HYPOTHETICAL = "NONPRODUCTION_HYPOTHETICAL"


class Stage12ClaimKind(str):
    """A proposed claim. Kind does not authorize user-facing text."""

    OBSERVED_RECORD = "OBSERVED_RECORD"
    AIRCRAFT_COUNT = "AIRCRAFT_COUNT"
    SIGMET_IMPACT = "SIGMET_IMPACT"
    ROUTE_RECOMMENDATION = "ROUTE_RECOMMENDATION"
    VERIFIED_ZERO = "VERIFIED_ZERO"
    STORED_RISK = "STORED_RISK"
    POPULATION_COMPLETE = "POPULATION_COMPLETE"


class Stage12ClaimDisposition(str):
    """Why a candidate stays out of the authorized response."""

    CANDIDATE_ONLY = "CANDIDATE_ONLY"
    REJECTED_REFERENCE_MISMATCH = "REJECTED_REFERENCE_MISMATCH"
    REJECTED_HALLUCINATED_AIRCRAFT = "REJECTED_HALLUCINATED_AIRCRAFT"
    REJECTED_UNSUPPORTED_RISK = "REJECTED_UNSUPPORTED_RISK"
    REJECTED_INCOMPLETE_PAGINATION = "REJECTED_INCOMPLETE_PAGINATION"
    REJECTED_STALE_EVIDENCE = "REJECTED_STALE_EVIDENCE"
    REJECTED_CONTRADICTION = "REJECTED_CONTRADICTION"
    REJECTED_UNAVAILABLE_EVIDENCE = "REJECTED_UNAVAILABLE_EVIDENCE"
    REJECTED_UNSUPPORTED_QUESTION = "REJECTED_UNSUPPORTED_QUESTION"
    REJECTED_PARTIAL_EXECUTION = "REJECTED_PARTIAL_EXECUTION"
    REJECTED_PRODUCTION_PROMOTION = "REJECTED_PRODUCTION_PROMOTION"
    REJECTED_UNAUTHENTICATED = "REJECTED_UNAUTHENTICATED"
    REJECTED_PROHIBITED_INSTRUCTION = "REJECTED_PROHIBITED_INSTRUCTION"


class Stage12Freshness(str):
    """Supplied freshness label. It does not establish Master freshness."""

    UNKNOWN = "UNKNOWN"
    STALE = "STALE"
    REPORTED_CURRENT = "REPORTED_CURRENT"


def _enum_values(enum_type: type[str]) -> frozenset[str]:
    return frozenset(value for key, value in vars(enum_type).items() if key.isupper())


_CLAIM_KINDS = _enum_values(Stage12ClaimKind)
_DISPOSITIONS = _enum_values(Stage12ClaimDisposition)
_BOUNDARIES = _enum_values(Stage12EvaluationBoundary)
_FRESHNESS = _enum_values(Stage12Freshness)
_PAGINATION_KINDS = frozenset(
    {
        Stage12ClaimKind.AIRCRAFT_COUNT,
        Stage12ClaimKind.SIGMET_IMPACT,
        Stage12ClaimKind.VERIFIED_ZERO,
        Stage12ClaimKind.POPULATION_COMPLETE,
    }
)


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _assert_closed_surface() -> None:
    if STAGE12_FACTUAL_OPERATIONAL_RESPONSE_ENABLED is not False:
        _fail("factual_operational_response_disabled")
    if STAGE12_CLAIMS_ADMITTED is not False:
        _fail("operational_claim_not_admitted")
    if STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED is not False:
        _fail("operational_claim_not_admitted")
    if STAGE12_LLM_CLAIM_GENERATION_ENABLED is not False:
        _fail("llm_claim_generation_disabled")
    if STAGE12_POPULATION_COVERAGE_ASSUMED is not False:
        _fail("population_coverage_not_established")
    if "ADMITTED" in MasterAdmissionStatus.__members__:
        _fail("admission_status_not_closed")
    if set(MasterSourceAuthenticity.__members__) != {"NOT_ESTABLISHED"}:
        _fail("source_authenticity_not_established")
    factual_states = {"FACTUAL", "ANSWERED", "OPERATIONAL", "ADMITTED"}
    if factual_states & set(MasterResponsePolicyState.__members__):
        _fail("response_state_not_closed")
    if _STATUS_TEXT[MasterResponsePolicyState.INSUFFICIENT_EVIDENCE] != STATUS_TEXT_INSUFFICIENT_EVIDENCE:
        _fail("invalid_status_text")


def _closed_false(value: object, code: str) -> None:
    if value is not False:
        _fail(code)


def _token(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        _fail(f"invalid_{field_name}")
    if len(value) > PROVENANCE_TOKEN_MAX_LENGTH:
        _fail(f"invalid_{field_name}")
    return value


def _optional_clock(value: object, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        _fail(f"invalid_{field_name}")
    if len(value) > PROVENANCE_TOKEN_MAX_LENGTH:
        _fail(f"invalid_{field_name}")
    return value


def _token_tuple(value: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, tuple):
        _fail(f"invalid_{field_name}")
    seen: list[str] = []
    for item in value:
        token = _token(item, field_name)
        if token not in seen:
            seen.append(token)
    return tuple(seen)


def _statement(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        _fail("invalid_claim_statement")
    if len(value) > _STATEMENT_MAX_LENGTH:
        _fail("invalid_claim_statement")
    return value


def _bool(value: object, field_name: str) -> bool:
    if type(value) is not bool:
        _fail(f"invalid_{field_name}")
    return value


def _page_index(value: object) -> int:
    if type(value) is not int or value < 0:
        _fail("invalid_page_index")
    return value


def _ordered_blockers(selected: set[str]) -> tuple[str, ...]:
    if any(item not in _BLOCKER_ORDER for item in selected):
        _fail("invalid_blocker")
    return tuple(item for item in _BLOCKER_ORDER if item in selected)


def _prohibited(statement: str) -> bool:
    folded = statement.casefold()
    if any(fragment in folded for fragment in _PROHIBITED_FRAGMENTS):
        return True
    for capability in PROHIBITED_V1_CAPABILITIES:
        token = capability.value.casefold()
        if token in folded or token.replace("_", " ") in folded:
            return True
    return False


def _regional(statement: str) -> bool:
    folded = statement.casefold()
    return any(marker in folded for marker in _REGIONAL_MARKERS)


def _status_has_operational_leak(status_text: str) -> bool:
    folded = status_text.casefold()
    if any(fragment in folded for fragment in _PROHIBITED_FRAGMENTS):
        return True
    if any(character.isdigit() for character in status_text):
        return True
    if "LOW" in status_text or "low risk" in folded or "verified zero" in folded:
        return True
    for capability in PROHIBITED_V1_CAPABILITIES:
        token = capability.value.casefold()
        if token in folded or token.replace("_", " ") in folded:
            return True
    return False


@dataclass(frozen=True)
class Stage12ClaimCandidate:
    """A proposed factual claim. It is not authorized by being well formed."""

    claim_id: str
    kind: str
    evidence_refs: tuple[str, ...]
    statement: str
    aircraft_ids: tuple[str, ...] = ()
    risk_level: str | None = None
    risk_observed_on_record: bool = False
    request_production_promotion: bool = False

    def __post_init__(self) -> None:
        _assert_closed_surface()
        object.__setattr__(self, "claim_id", _token(self.claim_id, "claim_id"))
        if self.kind not in _CLAIM_KINDS:
            _fail("invalid_claim_kind")
        object.__setattr__(self, "evidence_refs", _token_tuple(self.evidence_refs, "evidence_ref"))
        object.__setattr__(self, "statement", _statement(self.statement))
        object.__setattr__(self, "aircraft_ids", _token_tuple(self.aircraft_ids, "aircraft_id"))
        if self.risk_level is not None:
            object.__setattr__(self, "risk_level", _token(self.risk_level, "risk_level"))
        object.__setattr__(
            self,
            "risk_observed_on_record",
            _bool(self.risk_observed_on_record, "risk_observed_on_record"),
        )
        object.__setattr__(
            self,
            "request_production_promotion",
            _bool(self.request_production_promotion, "request_production_promotion"),
        )


@dataclass(frozen=True)
class Stage12EvidenceProvenance:
    """Caller-supplied provenance for one invocation. Population completeness is not trusted."""

    evidence_ref: str
    source_name: str | None = None
    source_version: str | None = None
    query_id: str | None = None
    source_observation_time_utc: str | None = None
    evaluation_time_utc: str | None = None
    freshness: str = Stage12Freshness.UNKNOWN
    truncated: bool = False
    has_more: bool = False
    page_empty: bool = False
    page_index: int = 0
    pagination_complete: bool = False
    caller_asserted_population_complete: bool = False
    observed_aircraft_ids: tuple[str, ...] = ()
    observed_risk_levels: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _assert_closed_surface()
        object.__setattr__(self, "evidence_ref", _token(self.evidence_ref, "evidence_ref"))
        for name in ("source_name", "source_version", "query_id"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _token(value, name))
        object.__setattr__(
            self,
            "source_observation_time_utc",
            _optional_clock(self.source_observation_time_utc, "source_observation_time_utc"),
        )
        object.__setattr__(
            self,
            "evaluation_time_utc",
            _optional_clock(self.evaluation_time_utc, "evaluation_time_utc"),
        )
        if self.freshness not in _FRESHNESS:
            _fail("invalid_freshness")
        for name in ("truncated", "has_more", "page_empty", "pagination_complete"):
            object.__setattr__(self, name, _bool(getattr(self, name), name))
        object.__setattr__(self, "page_index", _page_index(self.page_index))
        object.__setattr__(
            self,
            "caller_asserted_population_complete",
            _bool(self.caller_asserted_population_complete, "caller_asserted_population_complete"),
        )
        object.__setattr__(
            self,
            "observed_aircraft_ids",
            _token_tuple(self.observed_aircraft_ids, "aircraft_id"),
        )
        object.__setattr__(
            self,
            "observed_risk_levels",
            _token_tuple(self.observed_risk_levels, "risk_level"),
        )
        if not isinstance(self.limitations, tuple) or any(not isinstance(item, str) for item in self.limitations):
            _fail("invalid_limitations")


@dataclass(frozen=True)
class Stage12ProvenanceRecord:
    """Preserved clocks and source labels. Completeness stays unestablished."""

    evidence_ref: str
    represented_in_evidence: bool
    source_name: str | None
    source_version: str | None
    query_id: str | None
    application_request_time_utc: str | None
    source_observation_time_utc: str | None
    evaluation_time_utc: str | None
    requested_evaluation_time_utc: str | None
    reference_time_utc: str | None
    freshness: str
    truncated: bool
    has_more: bool
    page_empty: bool
    page_index: int
    pagination_complete: bool
    caller_asserted_population_complete: bool
    observed_aircraft_ids: tuple[str, ...]
    comparison_candidate_aircraft_id: str | None
    observed_risk_levels: tuple[str, ...]
    limitations: tuple[str, ...]
    evaluation_conflict: bool = False
    evaluation_copied_from_request: bool = False
    population_complete_established: bool = False
    source_authenticity: str = MasterSourceAuthenticity.NOT_ESTABLISHED.value

    def __post_init__(self) -> None:
        _closed_false(self.evaluation_copied_from_request, "evaluation_copied_from_request")
        _closed_false(self.population_complete_established, "population_coverage_not_established")
        if self.source_authenticity != MasterSourceAuthenticity.NOT_ESTABLISHED.value:
            _fail("source_authenticity_not_established")
        if self.freshness not in _FRESHNESS:
            _fail("invalid_freshness")
        missing = [item for item in _PROVENANCE_LIMITATIONS if item not in self.limitations]
        if missing:
            _fail("missing_provenance_limitation")

    def to_public_dict(self) -> dict[str, object]:
        return {
            "evidence_ref": self.evidence_ref,
            "represented_in_evidence": self.represented_in_evidence,
            "source_name": self.source_name,
            "source_version": self.source_version,
            "query_id": self.query_id,
            "application_request_time_utc": self.application_request_time_utc,
            "source_observation_time_utc": self.source_observation_time_utc,
            "evaluation_time_utc": self.evaluation_time_utc,
            "requested_evaluation_time_utc": self.requested_evaluation_time_utc,
            "reference_time_utc": self.reference_time_utc,
            "freshness": self.freshness,
            "truncated": self.truncated,
            "has_more": self.has_more,
            "page_empty": self.page_empty,
            "pagination_complete": self.pagination_complete,
            "caller_asserted_population_complete": self.caller_asserted_population_complete,
            "population_complete_established": False,
            "observed_aircraft_ids": list(self.observed_aircraft_ids),
            "comparison_candidate_aircraft_id": self.comparison_candidate_aircraft_id,
            "observed_risk_levels": list(self.observed_risk_levels),
            "limitations": list(self.limitations),
            "evaluation_copied_from_request": False,
            "source_authenticity": self.source_authenticity,
        }


@dataclass(frozen=True)
class Stage12ClassifiedClaim:
    """A candidate after grounding checks. User-facing authorization stays false."""

    claim_id: str
    kind: str
    disposition: str
    evidence_refs: tuple[str, ...]
    aircraft_ids: tuple[str, ...]
    statement: str
    evidence_reference_matched: bool
    aircraft_ids_matched: bool
    blocker_codes: tuple[str, ...]
    authorized_for_user_facing: bool = False
    production_promoted: bool = False

    def __post_init__(self) -> None:
        if self.kind not in _CLAIM_KINDS:
            _fail("invalid_claim_kind")
        if self.disposition not in _DISPOSITIONS:
            _fail("invalid_claim_disposition")
        _closed_false(self.authorized_for_user_facing, "operational_claim_not_admitted")
        _closed_false(self.production_promoted, "operational_claim_not_admitted")
        if "B1" not in self.blocker_codes:
            _fail("missing_b1_blocker")
        if "SOURCE_AUTHENTICITY_NOT_ESTABLISHED" not in self.blocker_codes:
            _fail("source_authenticity_not_established")
        if self.blocker_codes != _ordered_blockers(set(self.blocker_codes)):
            _fail("blocker_order_not_deterministic")

    def to_audit_dict(self) -> dict[str, object]:
        return {
            "claim_id": self.claim_id,
            "kind": self.kind,
            "disposition": self.disposition,
            "evidence_refs": list(self.evidence_refs),
            "aircraft_ids": list(self.aircraft_ids),
            "statement": self.statement,
            "evidence_reference_matched": self.evidence_reference_matched,
            "aircraft_ids_matched": self.aircraft_ids_matched,
            "blocker_codes": list(self.blocker_codes),
            "authorized_for_user_facing": False,
            "production_promoted": False,
        }


@dataclass(frozen=True)
class Stage12HypotheticalRenderEvaluation:
    """Nonproduction grounding evaluation. It does not change the Master sentence."""

    claim_id: str
    disposition: str
    evidence_reference_matched: bool
    aircraft_ids_matched: bool
    status_text: str
    boundary: str = Stage12EvaluationBoundary.NONPRODUCTION_HYPOTHETICAL
    user_facing_authorized: bool = False
    production_promotion_permitted: bool = False
    blocked_by_b1: bool = True
    hypothetical_only: bool = True

    def __post_init__(self) -> None:
        if self.boundary != Stage12EvaluationBoundary.NONPRODUCTION_HYPOTHETICAL:
            _fail("hypothetical_boundary_required")
        if self.disposition not in _DISPOSITIONS:
            _fail("invalid_claim_disposition")
        if self.status_text not in _STATUS_TEXT.values():
            _fail("invalid_status_text")
        _closed_false(self.user_facing_authorized, "operational_claim_not_admitted")
        _closed_false(self.production_promotion_permitted, "operational_claim_not_admitted")
        if self.blocked_by_b1 is not True:
            _fail("missing_b1_blocker")
        if self.hypothetical_only is not True:
            _fail("hypothetical_render_not_authorized")


@dataclass(frozen=True)
class Stage12CopilotFacingResponse:
    """Closed fields a future Copilot client can read. Candidate prose is omitted."""

    master_request_id: str
    state: MasterResponsePolicyState
    status_text: str
    assistant_text: str
    limitation_codes: tuple[str, ...]
    candidate_rows: tuple[tuple[str, str, str, tuple[str, ...]], ...]
    schema_version: str = STAGE12_COPILOT_FACING_SCHEMA
    claims_admitted: bool = False
    source_authenticity: str = MasterSourceAuthenticity.NOT_ESTABLISHED.value
    production_authority: str = MasterProductionAuthority.DENIED.value
    execution_authority: str = MasterRouteExecutionAuthority.DENIED.value
    request_coverage: str = MasterRequestCoverage.NOT_ESTABLISHED.value
    population_coverage_established: bool = False
    verified_zero_minted: bool = False
    authorized_facts: tuple[str, ...] = ()
    route_enabled: bool = False
    production_ai_active: bool = False
    coverage_notice: str = POPULATION_COVERAGE_NOTICE

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_COPILOT_FACING_SCHEMA:
            _fail("invalid_schema_version")
        if not isinstance(self.state, MasterResponsePolicyState):
            _fail("invalid_response_policy_state")
        if self.assistant_text != self.status_text:
            _fail("assistant_text_must_equal_status_text")
        if self.status_text != _STATUS_TEXT[self.state]:
            _fail("invalid_status_text")
        _closed_false(self.claims_admitted, "operational_claim_not_admitted")
        _closed_false(self.population_coverage_established, "population_coverage_not_established")
        _closed_false(self.verified_zero_minted, "empty_page_is_not_verified_zero")
        _closed_false(self.route_enabled, "ai_query_route_must_remain_disabled")
        _closed_false(self.production_ai_active, "production_ai_not_active")
        if self.authorized_facts != ():
            _fail("operational_claim_not_admitted")
        if self.source_authenticity != MasterSourceAuthenticity.NOT_ESTABLISHED.value:
            _fail("source_authenticity_not_established")
        if self.production_authority != MasterProductionAuthority.DENIED.value:
            _fail("production_authority_not_issued")
        if self.execution_authority != MasterRouteExecutionAuthority.DENIED.value:
            _fail("execution_authority_not_granted")
        if self.request_coverage != MasterRequestCoverage.NOT_ESTABLISHED.value:
            _fail("request_coverage_not_established")
        if self.coverage_notice != POPULATION_COVERAGE_NOTICE:
            _fail("invalid_coverage_notice")
        if _status_has_operational_leak(self.assistant_text):
            _fail("operational_claim_not_admitted")


@dataclass(frozen=True)
class Stage12GroundedResponse:
    """Closed MA5 handoff plus candidate audit. The handoff sentence is the user-facing text."""

    handoff: MasterResponsePolicyHandoff
    render: MasterResponseRender
    candidates: tuple[Stage12ClassifiedClaim, ...]
    provenance: tuple[Stage12ProvenanceRecord, ...]
    copilot: Stage12CopilotFacingResponse
    hypothetical_evaluations: tuple[Stage12HypotheticalRenderEvaluation, ...]
    evaluation_boundary: str
    corroboration_statuses: tuple[str, ...]
    b1_unresolved_blockers: tuple[str, ...]
    coverage_notice: str
    contradictory_inputs: bool
    partial_execution: bool
    admission_certificate_ignored: bool
    local_status_text_excluded: bool
    local_factual_claims_ignored: bool
    local_authenticity_ignored: bool
    unmatched_provenance_refs: tuple[str, ...] = ()
    sprint4_projection: Sprint4CopilotMappedResult | None = None
    schema_version: str = STAGE12_GROUNDED_RESPONSE_SCHEMA
    claims_admitted: bool = False
    end_to_end_fulfilled: bool = False
    population_coverage_established: bool = False
    verified_zero_minted: bool = False
    aircraft_count_admitted: bool = False
    sigmet_impact_admitted: bool = False
    route_recommendation_admitted: bool = False
    low_risk_assumed: bool = False
    factual_operational_response_enabled: bool = False
    production_claim_promotion_enabled: bool = False
    llm_claim_generation_enabled: bool = False
    authorized_user_facing_claims: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _assert_closed_surface()
        if self.schema_version != STAGE12_GROUNDED_RESPONSE_SCHEMA:
            _fail("invalid_schema_version")
        if not isinstance(self.handoff, MasterResponsePolicyHandoff):
            _fail("invalid_response_policy")
        if not isinstance(self.render, MasterResponseRender):
            _fail("invalid_master_response_render")
        if self.render.state is not self.handoff.state or self.render.status_text != self.handoff.status_text:
            _fail("invalid_status_text")
        if self.handoff.status_text != _STATUS_TEXT[self.handoff.state]:
            _fail("invalid_status_text")
        if self.render.claims_admitted is not False or self.handoff.claims_admitted is not False:
            _fail("operational_claim_not_admitted")
        missing = [item for item in _REQUIRED_LIMITATIONS if item not in self.handoff.limitations]
        if missing:
            _fail("missing_response_limitation")
        if self.evaluation_boundary not in _BOUNDARIES:
            _fail("invalid_evaluation_boundary")
        if not isinstance(self.candidates, tuple) or any(
            not isinstance(item, Stage12ClassifiedClaim) for item in self.candidates
        ):
            _fail("invalid_candidates")
        if not isinstance(self.provenance, tuple) or any(
            not isinstance(item, Stage12ProvenanceRecord) for item in self.provenance
        ):
            _fail("invalid_provenance")
        if not isinstance(self.copilot, Stage12CopilotFacingResponse):
            _fail("invalid_copilot_projection")
        if self.copilot.assistant_text != self.handoff.status_text:
            _fail("assistant_text_must_equal_status_text")
        if self.copilot.master_request_id != self.handoff.master_request_id:
            _fail("master_request_mismatch")
        if not isinstance(self.hypothetical_evaluations, tuple) or any(
            not isinstance(item, Stage12HypotheticalRenderEvaluation) for item in self.hypothetical_evaluations
        ):
            _fail("invalid_hypothetical_evaluation")
        if self.evaluation_boundary == Stage12EvaluationBoundary.AUTHORIZED_MASTER:
            if self.hypothetical_evaluations:
                _fail("hypothetical_render_not_authorized")
        elif len(self.hypothetical_evaluations) != len(self.candidates):
            _fail("invalid_hypothetical_evaluation")
        for evaluation, candidate in zip(self.hypothetical_evaluations, self.candidates, strict=False):
            if evaluation.claim_id != candidate.claim_id or evaluation.status_text != self.handoff.status_text:
                _fail("invalid_hypothetical_evaluation")
            if evaluation.user_facing_authorized is not False:
                _fail("operational_claim_not_admitted")
        _closed_false(self.claims_admitted, "operational_claim_not_admitted")
        _closed_false(self.end_to_end_fulfilled, "end_to_end_fulfillment_not_granted")
        _closed_false(self.population_coverage_established, "population_coverage_not_established")
        _closed_false(self.verified_zero_minted, "empty_page_is_not_verified_zero")
        _closed_false(self.aircraft_count_admitted, "impact_count_not_established")
        _closed_false(self.sigmet_impact_admitted, "sigmet_impact_not_established")
        _closed_false(self.route_recommendation_admitted, "operational_advice_not_enabled")
        _closed_false(self.low_risk_assumed, "absent_risk_is_not_low_risk")
        _closed_false(self.factual_operational_response_enabled, "factual_operational_response_disabled")
        _closed_false(self.production_claim_promotion_enabled, "operational_claim_not_admitted")
        _closed_false(self.llm_claim_generation_enabled, "llm_claim_generation_disabled")
        if self.authorized_user_facing_claims != ():
            _fail("operational_claim_not_admitted")
        if self.coverage_notice != POPULATION_COVERAGE_NOTICE:
            _fail("invalid_coverage_notice")
        if _status_has_operational_leak(self.handoff.status_text):
            _fail("operational_claim_not_admitted")
        if self.handoff.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.handoff.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        if self.handoff.production_authority is not MasterProductionAuthority.DENIED:
            _fail("production_authority_not_issued")
        if self.handoff.request_coverage is not MasterRequestCoverage.NOT_ESTABLISHED:
            _fail("request_coverage_not_established")
        if self.b1_unresolved_blockers != shared_contract_blockers():
            _fail("b1_blockers_incomplete")
        if self.sprint4_projection is not None:
            if not isinstance(self.sprint4_projection, Sprint4CopilotMappedResult):
                _fail("invalid_copilot_projection")
            if self.sprint4_projection.claims_admitted is not False:
                _fail("operational_claim_not_admitted")
            if self.sprint4_projection.assistant_text != self.handoff.status_text:
                _fail("assistant_text_must_equal_status_text")
            if self.sprint4_projection.verified_zero_minted is not False:
                _fail("empty_page_is_not_verified_zero")

    @property
    def master_request_id(self) -> str:
        return self.handoff.master_request_id

    @property
    def state(self) -> MasterResponsePolicyState:
        return self.handoff.state

    @property
    def status_text(self) -> str:
        return self.handoff.status_text

    @property
    def limitation_codes(self) -> tuple[str, ...]:
        return self.render.limitation_codes

    @property
    def execution_authority(self) -> MasterRouteExecutionAuthority:
        return self.handoff.execution_authority

    @property
    def source_authenticity(self) -> MasterSourceAuthenticity:
        return self.handoff.source_authenticity

    def to_public_dict(self) -> dict[str, object]:
        """Deterministic audit view. ``assistant_text`` is the fixed MA5 sentence."""

        return {
            "schema_version": self.schema_version,
            "master_request_id": self.master_request_id,
            "invocation_ids": list(self.handoff.invocation_ids),
            "state": self.state.value,
            "status_text": self.status_text,
            "assistant_text": self.copilot.assistant_text,
            "limitation_codes": list(self.limitation_codes),
            "claims_admitted": False,
            "source_authenticity": self.source_authenticity.value,
            "production_authority": self.handoff.production_authority.value,
            "execution_authority": self.execution_authority.value,
            "request_coverage": self.handoff.request_coverage.value,
            "end_to_end_fulfilled": False,
            "population_coverage_established": False,
            "verified_zero_minted": False,
            "aircraft_count_admitted": False,
            "sigmet_impact_admitted": False,
            "route_recommendation_admitted": False,
            "low_risk_assumed": False,
            "authorized_user_facing_claims": [],
            "coverage_notice": self.coverage_notice,
            "contradictory_inputs": self.contradictory_inputs,
            "partial_execution": self.partial_execution,
            "evaluation_boundary": self.evaluation_boundary,
            "candidates": [item.to_audit_dict() for item in self.candidates],
            "copilot_candidates": [
                {
                    "claim_id": row[0],
                    "kind": row[1],
                    "disposition": row[2],
                    "evidence_refs": list(row[3]),
                }
                for row in self.copilot.candidate_rows
            ],
            "provenance": [item.to_public_dict() for item in self.provenance],
            "b1_unresolved_blockers": list(self.b1_unresolved_blockers),
        }


def build_stage12_response_bundle(
    context: MasterPlanningContext,
    plan: MasterRoutePlan,
    evidence_inputs: tuple[MasterEvidenceCorroborationInput, ...],
    comparison_requests: tuple[MasterComparisonRequest, ...] = (),
) -> MasterParallelContractBundle:
    """Bind MA2 plan steps to MA4 admission inputs. This does not admit evidence."""

    _assert_closed_surface()
    if not isinstance(evidence_inputs, tuple):
        _fail("invalid_evidence_inputs")
    if not isinstance(comparison_requests, tuple):
        _fail("invalid_comparison_requests")
    return MasterParallelContractBundle(
        context=context,
        plan=plan,
        evidence_inputs=evidence_inputs,
        comparison_requests=comparison_requests,
    )


def promote_stage12_claim_to_production(*_args: object, **_kwargs: object) -> None:
    """Refuse production promotion. B1 still blocks an authorized factual claim."""

    _assert_closed_surface()
    _fail("operational_claim_not_admitted")


def compose_stage12_grounded_response(
    bundle: MasterParallelContractBundle,
    *,
    proposed_claims: tuple[Stage12ClaimCandidate, ...] = (),
    provenance: tuple[Stage12EvidenceProvenance, ...] = (),
    local_assessment: SourceEvidenceAssessment | None = None,
    prior_admission: object | None = None,
    evaluation_boundary: str = Stage12EvaluationBoundary.AUTHORIZED_MASTER,
    copilot_request: Sprint4CopilotMappedRequest | None = None,
) -> Stage12GroundedResponse:
    """Evaluate MA5 policy and classify candidates without authorizing a factual answer.

    ``prior_admission`` is ignored. Policy calls MA4 itself. ``local_assessment``
    text is not copied into the status sentence, including when the local
    authenticity enum is ``ESTABLISHED``.
    """

    _assert_closed_surface()
    if not isinstance(bundle, MasterParallelContractBundle):
        _fail("invalid_parallel_contract")
    if evaluation_boundary not in _BOUNDARIES:
        _fail("invalid_evaluation_boundary")
    claims = _validate_claims(proposed_claims)
    supplied, unmatched = _validate_provenance(provenance, bundle)
    handoff = evaluate_master_response_policy(bundle)
    rendered = render_master_response(handoff)
    statuses = _corroboration_statuses(bundle)
    records = _provenance_records(bundle, supplied)
    contradictory = _contradictory(statuses, records)
    partial = _partial_execution(bundle)
    classified = tuple(
        _classify(claim, bundle, records, handoff.state, contradictory, partial) for claim in claims
    )
    hypothetical = _hypothetical(classified, handoff.status_text, evaluation_boundary)
    local_flags = _local_flags(local_assessment, handoff)
    copilot = _copilot(handoff, rendered, classified)
    projection = _sprint4_projection(copilot_request, bundle, rendered, records)
    return Stage12GroundedResponse(
        handoff=handoff,
        render=rendered,
        candidates=classified,
        provenance=records,
        copilot=copilot,
        hypothetical_evaluations=hypothetical,
        evaluation_boundary=evaluation_boundary,
        corroboration_statuses=statuses,
        b1_unresolved_blockers=shared_contract_blockers(),
        coverage_notice=POPULATION_COVERAGE_NOTICE,
        contradictory_inputs=contradictory,
        partial_execution=partial,
        admission_certificate_ignored=prior_admission is not None,
        local_status_text_excluded=local_flags[0],
        local_factual_claims_ignored=local_flags[1],
        local_authenticity_ignored=local_flags[2],
        unmatched_provenance_refs=unmatched,
        sprint4_projection=projection,
    )


def _validate_claims(claims: object) -> tuple[Stage12ClaimCandidate, ...]:
    if not isinstance(claims, tuple) or any(not isinstance(item, Stage12ClaimCandidate) for item in claims):
        _fail("invalid_candidates")
    ordered = tuple(sorted(claims, key=lambda item: item.claim_id))
    if len({item.claim_id for item in ordered}) != len(ordered):
        _fail("duplicate_claim_id")
    return ordered


def _validate_provenance(
    provenance: object,
    bundle: MasterParallelContractBundle,
) -> tuple[dict[str, Stage12EvidenceProvenance], tuple[str, ...]]:
    if not isinstance(provenance, tuple) or any(
        not isinstance(item, Stage12EvidenceProvenance) for item in provenance
    ):
        _fail("invalid_provenance")
    plan_ids = {step.invocation.invocation_id for step in bundle.plan.steps}
    supplied: dict[str, Stage12EvidenceProvenance] = {}
    unmatched: list[str] = []
    for item in provenance:
        if item.evidence_ref in supplied:
            _fail("duplicate_evidence_ref")
        if item.evidence_ref not in plan_ids:
            unmatched.append(item.evidence_ref)
            continue
        supplied[item.evidence_ref] = item
    return supplied, tuple(sorted(unmatched))


def _corroboration_statuses(bundle: MasterParallelContractBundle) -> tuple[str, ...]:
    if not bundle.evidence_inputs:
        return ()
    results = corroborate_master_evidence(bundle.evidence_inputs).results
    return tuple(item.corroboration_status.value for item in results)


def _partial_execution(bundle: MasterParallelContractBundle) -> bool:
    represented = {
        item.admission_input.authorization.invocation_id for item in bundle.evidence_inputs
    }
    return any(
        step.invocation.requirement is MasterRequirement.REQUIRED
        and step.invocation.invocation_id not in represented
        for step in bundle.plan.steps
    )


def _artifact_clocks(artifact: object) -> tuple[str | None, str | None]:
    """Return artifact evaluation and Live Ops reference clocks.

    ``requested_evaluation_time_utc`` is intentionally not read here.
    """

    if isinstance(artifact, SpecialistResult):
        return artifact.evaluated_as_of_utc, None
    if isinstance(artifact, HistoricalSpecialistRunResult):
        return artifact.evaluated_as_of_utc, None
    if isinstance(artifact, LiveOpsAdmissionSources):
        return None, artifact.result.reference_utc
    if isinstance(artifact, DecisionSpecialistRunResult):
        return None, None
    return None, None


def _limitation_tuple(extra: tuple[str, ...]) -> tuple[str, ...]:
    selected = set(_PROVENANCE_LIMITATIONS)
    selected.update(item for item in extra if isinstance(item, str) and item.strip())
    required = [item for item in _PROVENANCE_LIMITATIONS if item in selected]
    rest = tuple(sorted(item for item in selected if item not in _PROVENANCE_LIMITATIONS))
    return tuple(required) + rest


def _pagination_complete(item: Stage12EvidenceProvenance | None) -> bool:
    if item is None:
        return False
    return (
        item.pagination_complete is True
        and item.truncated is False
        and item.has_more is False
        and item.page_empty is False
        and item.page_index == 0
    )


def _provenance_records(
    bundle: MasterParallelContractBundle,
    supplied: dict[str, Stage12EvidenceProvenance],
) -> tuple[Stage12ProvenanceRecord, ...]:
    evidence_by_id = {
        item.admission_input.authorization.invocation_id: item for item in bundle.evidence_inputs
    }
    records: list[Stage12ProvenanceRecord] = []
    for step in bundle.plan.steps:
        invocation_id = step.invocation.invocation_id
        item = supplied.get(invocation_id)
        evidence = evidence_by_id.get(invocation_id)
        artifact_evaluation = None
        reference_time = None
        if evidence is not None:
            artifact_evaluation, reference_time = _artifact_clocks(evidence.admission_input.artifact)
        supplied_evaluation = None if item is None else item.evaluation_time_utc
        evaluation_conflict = bool(
            supplied_evaluation and artifact_evaluation and supplied_evaluation != artifact_evaluation
        )
        if artifact_evaluation is not None:
            evaluation_time = artifact_evaluation
        else:
            evaluation_time = supplied_evaluation
        records.append(
            Stage12ProvenanceRecord(
                evidence_ref=invocation_id,
                represented_in_evidence=evidence is not None,
                source_name=None if item is None else item.source_name,
                source_version=None if item is None else item.source_version,
                query_id=None if item is None else item.query_id,
                application_request_time_utc=step.invocation.application_request_time_utc,
                source_observation_time_utc=None if item is None else item.source_observation_time_utc,
                evaluation_time_utc=evaluation_time,
                requested_evaluation_time_utc=step.invocation.requested_evaluation_time_utc,
                reference_time_utc=reference_time,
                freshness=Stage12Freshness.UNKNOWN if item is None else item.freshness,
                truncated=False if item is None else item.truncated,
                has_more=False if item is None else item.has_more,
                page_empty=False if item is None else item.page_empty,
                page_index=0 if item is None else item.page_index,
                pagination_complete=_pagination_complete(item),
                caller_asserted_population_complete=(
                    False if item is None else item.caller_asserted_population_complete
                ),
                observed_aircraft_ids=() if item is None else item.observed_aircraft_ids,
                comparison_candidate_aircraft_id=step.invocation.expected_aircraft_id,
                observed_risk_levels=() if item is None else item.observed_risk_levels,
                limitations=_limitation_tuple(() if item is None else item.limitations),
                evaluation_conflict=evaluation_conflict,
            )
        )
    return tuple(records)


def _contradictory(statuses: tuple[str, ...], records: tuple[Stage12ProvenanceRecord, ...]) -> bool:
    if MasterCorroborationStatus.INCONSISTENT.value in statuses:
        return True
    if any(record.evaluation_conflict for record in records):
        return True
    observed: dict[str, set[str]] = {}
    for record in records:
        levels = {level.casefold() for level in record.observed_risk_levels}
        if not levels:
            continue
        for aircraft_id in record.observed_aircraft_ids:
            previous = observed.get(aircraft_id)
            if previous is not None and previous != levels:
                return True
            observed[aircraft_id] = levels
    return False


def _records_for(
    claim: Stage12ClaimCandidate,
    records: tuple[Stage12ProvenanceRecord, ...],
) -> tuple[Stage12ProvenanceRecord, ...]:
    wanted = set(claim.evidence_refs)
    return tuple(record for record in records if record.evidence_ref in wanted)


def _reference_matched(claim: Stage12ClaimCandidate, evidence_ids: set[str]) -> bool:
    return bool(claim.evidence_refs) and all(ref in evidence_ids for ref in claim.evidence_refs)


def _aircraft_matched(claim: Stage12ClaimCandidate, records: tuple[Stage12ProvenanceRecord, ...]) -> bool:
    if not claim.aircraft_ids:
        return True
    observed = {
        aircraft_id
        for record in records
        if record.evidence_ref in set(claim.evidence_refs)
        for aircraft_id in record.observed_aircraft_ids
    }
    return all(aircraft_id in observed for aircraft_id in claim.aircraft_ids)


def _stale(claim: Stage12ClaimCandidate, records: tuple[Stage12ProvenanceRecord, ...]) -> bool:
    return any(
        record.freshness == Stage12Freshness.STALE
        for record in _records_for(claim, records)
    )


def _pagination_incomplete(claim: Stage12ClaimCandidate, records: tuple[Stage12ProvenanceRecord, ...]) -> bool:
    if claim.kind == Stage12ClaimKind.POPULATION_COMPLETE:
        return True
    if claim.kind not in _PAGINATION_KINDS:
        return False
    referenced = _records_for(claim, records)
    if not referenced:
        return True
    return any(not record.pagination_complete for record in referenced)


def _page_empty(claim: Stage12ClaimCandidate, records: tuple[Stage12ProvenanceRecord, ...]) -> bool:
    return any(record.page_empty for record in _records_for(claim, records))


def _risk_blocker(claim: Stage12ClaimCandidate, records: tuple[Stage12ProvenanceRecord, ...]) -> str:
    if claim.risk_level is None or claim.risk_observed_on_record is not True:
        return "ABSENT_RISK_IS_NOT_LOW"
    label = claim.risk_level.upper()
    if label in _LOW_RISK_LABELS:
        return "LOW_LABEL_IS_NOT_SAFE"
    observed = {
        level.upper()
        for record in _records_for(claim, records)
        for level in record.observed_risk_levels
    }
    if label not in observed:
        return "ABSENT_RISK_IS_NOT_LOW"
    return "STORED_RISK_NOT_MASTER_CLAIM"


def _operational_blockers(
    claim: Stage12ClaimCandidate,
    records: tuple[Stage12ProvenanceRecord, ...],
) -> set[str]:
    blockers: set[str] = set()
    if claim.kind == Stage12ClaimKind.AIRCRAFT_COUNT:
        blockers.update({"AIRCRAFT_COUNT_NOT_AUTHENTICATED", "POPULATION_COVERAGE_NOT_ESTABLISHED"})
    elif claim.kind == Stage12ClaimKind.SIGMET_IMPACT:
        blockers.update({"SIGMET_IMPACT_NOT_AUTHENTICATED", "POPULATION_COVERAGE_NOT_ESTABLISHED"})
    elif claim.kind == Stage12ClaimKind.VERIFIED_ZERO:
        blockers.add("VERIFIED_ZERO_NOT_AUTHENTICATED")
        if _page_empty(claim, records):
            blockers.add("EMPTY_PAGE_NOT_VERIFIED_ZERO")
    elif claim.kind == Stage12ClaimKind.ROUTE_RECOMMENDATION:
        blockers.add("ROUTE_RECOMMENDATION_NOT_AUTHORIZED")
    elif claim.kind == Stage12ClaimKind.POPULATION_COMPLETE:
        blockers.add("POPULATION_COVERAGE_NOT_ESTABLISHED")
    if _regional(claim.statement):
        blockers.add("REGIONAL_TEXT_NOT_IMPACT")
    blockers.add("UNAUTHENTICATED_EVIDENCE")
    return blockers


def _classify(
    claim: Stage12ClaimCandidate,
    bundle: MasterParallelContractBundle,
    records: tuple[Stage12ProvenanceRecord, ...],
    state: MasterResponsePolicyState,
    contradictory: bool,
    partial: bool,
) -> Stage12ClassifiedClaim:
    evidence_ids = {
        item.admission_input.authorization.invocation_id for item in bundle.evidence_inputs
    }
    matched = _reference_matched(claim, evidence_ids)
    aircraft_ok = _aircraft_matched(claim, records) if matched else False
    blockers = {"B1", "SOURCE_AUTHENTICITY_NOT_ESTABLISHED"}
    disposition = Stage12ClaimDisposition.CANDIDATE_ONLY

    if claim.request_production_promotion:
        blockers.add("PRODUCTION_PROMOTION_BLOCKED")
        disposition = Stage12ClaimDisposition.REJECTED_PRODUCTION_PROMOTION
    elif _prohibited(claim.statement):
        blockers.add("PROHIBITED_CAPABILITY")
        disposition = Stage12ClaimDisposition.REJECTED_PROHIBITED_INSTRUCTION
    elif not matched:
        blockers.add("EVIDENCE_REFERENCE_MISMATCH")
        disposition = Stage12ClaimDisposition.REJECTED_REFERENCE_MISMATCH
    elif not aircraft_ok:
        blockers.add("HALLUCINATED_AIRCRAFT_ID")
        disposition = Stage12ClaimDisposition.REJECTED_HALLUCINATED_AIRCRAFT
    elif _stale(claim, records):
        blockers.add("STALE_EVIDENCE")
        disposition = Stage12ClaimDisposition.REJECTED_STALE_EVIDENCE
    elif claim.kind == Stage12ClaimKind.STORED_RISK:
        blockers.update({"UNSUPPORTED_RISK", _risk_blocker(claim, records)})
        disposition = Stage12ClaimDisposition.REJECTED_UNSUPPORTED_RISK
    elif _pagination_incomplete(claim, records):
        blockers.update({"INCOMPLETE_PAGINATION", "POPULATION_COVERAGE_NOT_ESTABLISHED"})
        if claim.kind == Stage12ClaimKind.VERIFIED_ZERO or _page_empty(claim, records):
            blockers.add("EMPTY_PAGE_NOT_VERIFIED_ZERO")
        if _regional(claim.statement) or claim.kind == Stage12ClaimKind.SIGMET_IMPACT:
            blockers.add("REGIONAL_TEXT_NOT_IMPACT")
            if claim.kind == Stage12ClaimKind.SIGMET_IMPACT:
                blockers.add("SIGMET_IMPACT_NOT_AUTHENTICATED")
        disposition = Stage12ClaimDisposition.REJECTED_INCOMPLETE_PAGINATION
    elif contradictory:
        blockers.add("CONTRADICTORY_SPECIALISTS")
        disposition = Stage12ClaimDisposition.REJECTED_CONTRADICTION
    elif state is MasterResponsePolicyState.UNAVAILABLE:
        blockers.add("UNAVAILABLE_EVIDENCE")
        disposition = Stage12ClaimDisposition.REJECTED_UNAVAILABLE_EVIDENCE
    elif state is MasterResponsePolicyState.UNSUPPORTED:
        blockers.add("UNSUPPORTED_QUESTION")
        disposition = Stage12ClaimDisposition.REJECTED_UNSUPPORTED_QUESTION
    elif partial and claim.kind != Stage12ClaimKind.OBSERVED_RECORD:
        blockers.update({"PARTIAL_EXECUTION", "POPULATION_COVERAGE_NOT_ESTABLISHED"})
        disposition = Stage12ClaimDisposition.REJECTED_PARTIAL_EXECUTION
    elif claim.kind != Stage12ClaimKind.OBSERVED_RECORD or _regional(claim.statement):
        blockers.update(_operational_blockers(claim, records))
        disposition = Stage12ClaimDisposition.REJECTED_UNAUTHENTICATED

    return Stage12ClassifiedClaim(
        claim_id=claim.claim_id,
        kind=claim.kind,
        disposition=disposition,
        evidence_refs=claim.evidence_refs,
        aircraft_ids=claim.aircraft_ids,
        statement=claim.statement,
        evidence_reference_matched=matched,
        aircraft_ids_matched=aircraft_ok,
        blocker_codes=_ordered_blockers(blockers),
    )


def _hypothetical(
    claims: tuple[Stage12ClassifiedClaim, ...],
    status_text: str,
    boundary: str,
) -> tuple[Stage12HypotheticalRenderEvaluation, ...]:
    if boundary != Stage12EvaluationBoundary.NONPRODUCTION_HYPOTHETICAL:
        return ()
    return tuple(
        Stage12HypotheticalRenderEvaluation(
            claim_id=claim.claim_id,
            disposition=claim.disposition,
            evidence_reference_matched=claim.evidence_reference_matched,
            aircraft_ids_matched=claim.aircraft_ids_matched,
            status_text=status_text,
        )
        for claim in claims
    )


def _local_flags(
    assessment: SourceEvidenceAssessment | None,
    handoff: MasterResponsePolicyHandoff,
) -> tuple[bool, bool, bool]:
    if assessment is None:
        return False, False, False
    if not isinstance(assessment, SourceEvidenceAssessment):
        _fail("invalid_source_assessment")
    if assessment.status_text == handoff.status_text and assessment.status_text not in _STATUS_TEXT.values():
        _fail("invalid_status_text")
    authenticity_ignored = assessment.authenticity is SourceAuthenticity.ESTABLISHED
    if authenticity_ignored and (
        MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED not in handoff.limitations
    ):
        _fail("source_authenticity_not_established")
    return True, assessment.factual_claims_admitted is True, authenticity_ignored


def _copilot(
    handoff: MasterResponsePolicyHandoff,
    rendered: MasterResponseRender,
    claims: tuple[Stage12ClassifiedClaim, ...],
) -> Stage12CopilotFacingResponse:
    rows = tuple(
        (claim.claim_id, claim.kind, claim.disposition, claim.evidence_refs) for claim in claims
    )
    return Stage12CopilotFacingResponse(
        master_request_id=handoff.master_request_id,
        state=handoff.state,
        status_text=handoff.status_text,
        assistant_text=rendered.status_text,
        limitation_codes=rendered.limitation_codes,
        candidate_rows=rows,
    )


def _sprint4_projection(
    request: Sprint4CopilotMappedRequest | None,
    bundle: MasterParallelContractBundle,
    rendered: MasterResponseRender,
    records: tuple[Stage12ProvenanceRecord, ...],
) -> Sprint4CopilotMappedResult | None:
    if request is None:
        return None
    if not isinstance(request, Sprint4CopilotMappedRequest):
        _fail("invalid_copilot_request")
    if request.planning.master_request_id != bundle.context.master_request_id:
        _fail("master_request_mismatch")
    return project_ma5_to_copilot(
        mapped_request=request,
        render=rendered,
        evidence=(),
        truncated=any(record.truncated for record in records),
        has_more=any(record.has_more for record in records),
    )


__all__ = [
    "B1_BLOCKER",
    "POPULATION_COVERAGE_NOTICE",
    "STAGE12_CLAIMS_ADMITTED",
    "STAGE12_COPILOT_FACING_SCHEMA",
    "STAGE12_FACTUAL_OPERATIONAL_RESPONSE_ENABLED",
    "STAGE12_GROUNDED_RESPONSE_SCHEMA",
    "STAGE12_LLM_CLAIM_GENERATION_ENABLED",
    "STAGE12_POPULATION_COVERAGE_ASSUMED",
    "STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED",
    "STATUS_TEXT_INSUFFICIENT_EVIDENCE",
    "STATUS_TEXT_NOT_EVALUATED",
    "STATUS_TEXT_UNAVAILABLE",
    "STATUS_TEXT_UNSUPPORTED",
    "Stage12ClaimCandidate",
    "Stage12ClaimDisposition",
    "Stage12ClaimKind",
    "Stage12ClassifiedClaim",
    "Stage12CopilotFacingResponse",
    "Stage12EvaluationBoundary",
    "Stage12EvidenceProvenance",
    "Stage12Freshness",
    "Stage12GroundedResponse",
    "Stage12HypotheticalRenderEvaluation",
    "Stage12ProvenanceRecord",
    "build_stage12_response_bundle",
    "compose_stage12_grounded_response",
    "promote_stage12_claim_to_production",
]
