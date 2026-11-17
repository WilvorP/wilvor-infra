"""Stage 12 MA4 evidence verification and reconciliation.

This module joins a consumed attempt, a read-receipt candidate, and a native
specialist artifact, then calls the existing MA4 functions. It does not open
production fact admission.

Blocker B1 stays in force. ``MasterSourceAuthenticity`` remains
``NOT_ESTABLISHED``. ``MasterAdmissionStatus`` has no ``ADMITTED`` member.
``claims_admitted`` stays false. A Sprint 3D ``SourceAuthenticity.ESTABLISHED``
assessment is stored beside the Master admission and is not written into it.

A model-generated explanation is not aviation evidence. Matching identifiers,
a forged receipt, and a local fake do not promote an operational fact.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Mapping

from wilvor_ai.contracts import ContractValidationError, Evidence, ToolResult
from wilvor_ai.master_authenticated_read_receipt import (
    TOOL_RESULT_IS_READ_RECEIPT,
    CALLER_SUPPLIED_TRACE_ADMITTED,
    SOURCE_AUTHENTICATED_READ_AVAILABLE,
    GeographicLimitation,
    HostIssuedReadReceipt,
    LocalTrustedReadHost,
    PopulationCondition,
    ReadReceiptGap,
    ReadReceiptVerification,
    assess_untrusted_read_subject,
    verify_read_receipt,
)
from wilvor_ai.master_contracts import (
    MasterInvocationAuthorization,
    MasterProductionAuthority,
    MasterSpecialist,
)
from wilvor_ai.master_evidence_admission import (
    LiveOpsAdmissionSources,
    MasterAdmissionReason,
    MasterAdmissionStatus,
    MasterEvidenceAdmissionCollection,
    MasterEvidenceAdmissionInput,
    MasterSourceAuthenticity,
    MasterTemporalLimitation,
    admit_master_evidence,
)
from wilvor_ai.master_evidence_comparability import (
    MasterComparisonAssessment,
    MasterComparisonEligibility,
    MasterComparisonRequest,
    assess_master_evidence_comparability,
)
from wilvor_ai.master_evidence_corroboration import (
    MasterCorroborationStatus,
    MasterEvidenceCorroborationCollection,
    MasterEvidenceCorroborationInput,
    corroborate_master_evidence,
)
from wilvor_ai.master_execution_ledger import MasterExecutionLedgerState
from wilvor_ai.master_host_evidence_integration import (
    PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED,
    ExpectedObservationClocks,
    HostEvidenceIntegration,
    HostEvidenceLimitation,
    integrate_host_read_evidence,
)
from wilvor_ai.master_parallel_contracts import MasterResponseLimitation
from wilvor_ai.master_provenance_trace import (
    MasterProvenanceClassification,
    ProposedDispatcherExecutionEvent,
    classify_master_provenance,
)
from wilvor_ai.master_routing import MasterRequestCoverage, MasterRouteExecutionAuthority
from wilvor_ai.specialist_contracts import SpecialistResult
from wilvor_ai.specialist_runtime_contracts import HistoricalSpecialistRunResult
from wilvor_ai.sprint3c_evidence_response import PRODUCTION_MA4_ADMISSION_AVAILABLE
from wilvor_ai.sprint3c_grant_ledger import DurableConsumedAttempt
from wilvor_ai.sprint3d_source_evidence import (
    ABSENT_RISK_IS_LOW_RISK,
    EMPTY_PAGE_CREATES_VERIFIED_ZERO,
    GLOBAL_EVIDENCE_ADMISSION_ENABLED,
    IMPACT_COUNT_ADMITTED,
    REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
    SOURCE_LABEL_ESTABLISHES_GEOGRAPHY,
    CompletenessVerdict,
    CorrectnessVerdict,
    EvidenceVerdict,
    FreshnessVerdict,
    GeographicCoverage,
    RejectedClaim,
    SourceAuthenticity,
    SourceEvidenceAssessment,
    SourceEvidenceHost,
    evaluate_source_evidence,
    shared_contract_blockers,
)
from wilvor_ai.master_trusted_read_executor import ReadReceiptCandidate


STAGE12_EVIDENCE_RECONCILIATION_SCHEMA_VERSION = "wilvor.ai.stage12.evidence_reconciliation.v1"
STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED = False
STAGE12_CLAIMS_ADMITTED = False
STAGE12_LOCAL_AUTHENTICITY_IS_MASTER_AUTHENTICITY = False
STAGE12_MODEL_TEXT_IS_AVIATION_EVIDENCE = False
STAGE12_MATCHING_IDS_ESTABLISH_OPERATIONAL_FACTS = False
STAGE12_EMPTY_PAGE_CREATES_VERIFIED_ZERO = False
STAGE12_ABSENT_RISK_IS_LOW_RISK = False
STAGE12_REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION = False
STAGE12_SOURCE_LABEL_ESTABLISHES_GEOGRAPHY = False

_CLOCK_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_PLACE_MARKERS = ("california", "sigmet", "census", "region")
_LOW_RISK_LABELS = frozenset({"LOW", "LOW_RISK"})
_REQUIRED_LIMITATION_TEXT = (
    MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED.value,
    MasterResponseLimitation.PRODUCTION_AUTHORITY_DENIED.value,
    MasterResponseLimitation.NO_OPERATIONAL_CLAIM.value,
    MasterResponseLimitation.EXECUTION_DENIED.value,
    MasterResponseLimitation.REQUEST_COVERAGE_NOT_ESTABLISHED.value,
)
_REQUIRED_RESPONSE_LIMITATIONS = (
    MasterResponseLimitation.SOURCE_AUTHENTICITY_NOT_ESTABLISHED,
    MasterResponseLimitation.PRODUCTION_AUTHORITY_DENIED,
    MasterResponseLimitation.NO_OPERATIONAL_CLAIM,
    MasterResponseLimitation.EXECUTION_DENIED,
    MasterResponseLimitation.REQUEST_COVERAGE_NOT_ESTABLISHED,
    MasterResponseLimitation.SUPPLIED_EVIDENCE_NOT_AUTHENTICATED,
)


class Stage12EvidenceDecision(str, Enum):
    """Decision for Agent F. None of these values admits an operational fact."""

    REJECTED = "REJECTED"
    CONFLICTING = "CONFLICTING"
    WITHHELD = "WITHHELD"
    NOT_COMPARABLE = "NOT_COMPARABLE"
    LOCAL_ASSESSMENT_BESIDE_CLOSED_ADMISSION = "LOCAL_ASSESSMENT_BESIDE_CLOSED_ADMISSION"
    CANDIDATE_RECORDED = "CANDIDATE_RECORDED"


class Stage12EvidenceClass(str, Enum):
    """How the supplied material was classified. Authenticated is unreachable."""

    INDEPENDENTLY_AUTHENTICATED = "INDEPENDENTLY_AUTHENTICATED"
    CANDIDATE = "CANDIDATE"
    LOCAL_HOST_OBSERVATION = "LOCAL_HOST_OBSERVATION"
    LOCAL_SOURCE_ASSESSMENT = "LOCAL_SOURCE_ASSESSMENT"
    SYNTHETIC = "SYNTHETIC"
    UNTRUSTED = "UNTRUSTED"
    NATIVE_SPECIALIST_ARTIFACT = "NATIVE_SPECIALIST_ARTIFACT"
    ABSENT = "ABSENT"


class Stage12CorrelationDefect(str, Enum):
    """Why the joined material cannot become an operational fact."""

    MISSING_CONSUMED_ATTEMPT = "MISSING_CONSUMED_ATTEMPT"
    MISSING_RECEIPT = "MISSING_RECEIPT"
    MISSING_NATIVE_ARTIFACT = "MISSING_NATIVE_ARTIFACT"
    REQUEST_MISMATCH = "REQUEST_MISMATCH"
    INVOCATION_MISMATCH = "INVOCATION_MISMATCH"
    STEP_MISMATCH = "STEP_MISMATCH"
    PLANNING_SESSION_MISMATCH = "PLANNING_SESSION_MISMATCH"
    PRINCIPAL_MISMATCH = "PRINCIPAL_MISMATCH"
    CORRELATION_MISMATCH = "CORRELATION_MISMATCH"
    GRANT_NONCE_MISMATCH = "GRANT_NONCE_MISMATCH"
    IDEMPOTENCY_MISMATCH = "IDEMPOTENCY_MISMATCH"
    SPECIALIST_MISMATCH = "SPECIALIST_MISMATCH"
    PURPOSE_MISMATCH = "PURPOSE_MISMATCH"
    FENCE_NOT_STARTED = "FENCE_NOT_STARTED"
    FORGED_RECEIPT = "FORGED_RECEIPT"
    CLOCK_MISMATCH = "CLOCK_MISMATCH"
    SOURCE_VERSION_MISMATCH = "SOURCE_VERSION_MISMATCH"
    SOURCE_VERSION_ABSENT = "SOURCE_VERSION_ABSENT"
    AIRCRAFT_ID_MISMATCH = "AIRCRAFT_ID_MISMATCH"
    PAGINATION_INCOMPLETE = "PAGINATION_INCOMPLETE"
    POPULATION_INCOMPLETE = "POPULATION_INCOMPLETE"
    STALE_OBSERVATION = "STALE_OBSERVATION"
    EXPIRED_OBSERVATION = "EXPIRED_OBSERVATION"
    EMPTY_PAGE = "EMPTY_PAGE"
    VERIFIED_ZERO_CLAIM = "VERIFIED_ZERO_CLAIM"
    MISSING_RISK = "MISSING_RISK"
    LOW_RISK_LABEL = "LOW_RISK_LABEL"
    REGIONAL_NAME_NOT_COVERAGE = "REGIONAL_NAME_NOT_COVERAGE"
    DUPLICATE_EVIDENCE = "DUPLICATE_EVIDENCE"
    CONTRADICTORY_RECORDS = "CONTRADICTORY_RECORDS"
    HISTORICAL_NOT_FINAL = "HISTORICAL_NOT_FINAL"
    DECISION_TARGET_NOT_ISSUED = "DECISION_TARGET_NOT_ISSUED"
    LOCAL_AUTHENTICITY_NOT_MASTER = "LOCAL_AUTHENTICITY_NOT_MASTER"
    MODEL_TEXT_NOT_EVIDENCE = "MODEL_TEXT_NOT_EVIDENCE"
    SYNTHETIC_OR_CANDIDATE = "SYNTHETIC_OR_CANDIDATE"
    SPECIALIST_NOT_COMPARABLE = "SPECIALIST_NOT_COMPARABLE"
    PRODUCTION_ADMISSION_CLOSED = "PRODUCTION_ADMISSION_CLOSED"
    LIVE_OPS_VERIFIED_NOT_SOURCE_AUTHENTICATION = "LIVE_OPS_VERIFIED_NOT_SOURCE_AUTHENTICATION"


_REJECTING = frozenset(
    {
        Stage12CorrelationDefect.MISSING_CONSUMED_ATTEMPT,
        Stage12CorrelationDefect.MISSING_NATIVE_ARTIFACT,
        Stage12CorrelationDefect.REQUEST_MISMATCH,
        Stage12CorrelationDefect.INVOCATION_MISMATCH,
        Stage12CorrelationDefect.STEP_MISMATCH,
        Stage12CorrelationDefect.PLANNING_SESSION_MISMATCH,
        Stage12CorrelationDefect.PRINCIPAL_MISMATCH,
        Stage12CorrelationDefect.CORRELATION_MISMATCH,
        Stage12CorrelationDefect.GRANT_NONCE_MISMATCH,
        Stage12CorrelationDefect.IDEMPOTENCY_MISMATCH,
        Stage12CorrelationDefect.SPECIALIST_MISMATCH,
        Stage12CorrelationDefect.PURPOSE_MISMATCH,
        Stage12CorrelationDefect.FENCE_NOT_STARTED,
        Stage12CorrelationDefect.FORGED_RECEIPT,
        Stage12CorrelationDefect.CLOCK_MISMATCH,
        Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH,
        Stage12CorrelationDefect.AIRCRAFT_ID_MISMATCH,
        Stage12CorrelationDefect.HISTORICAL_NOT_FINAL,
        Stage12CorrelationDefect.DECISION_TARGET_NOT_ISSUED,
    }
)
_CONFLICTING = frozenset(
    {
        Stage12CorrelationDefect.DUPLICATE_EVIDENCE,
        Stage12CorrelationDefect.CONTRADICTORY_RECORDS,
    }
)
_WITHHOLDING = frozenset(
    {
        Stage12CorrelationDefect.MISSING_RECEIPT,
        Stage12CorrelationDefect.SOURCE_VERSION_ABSENT,
        Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
        Stage12CorrelationDefect.POPULATION_INCOMPLETE,
        Stage12CorrelationDefect.STALE_OBSERVATION,
        Stage12CorrelationDefect.EXPIRED_OBSERVATION,
        Stage12CorrelationDefect.EMPTY_PAGE,
        Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
        Stage12CorrelationDefect.MISSING_RISK,
        Stage12CorrelationDefect.LOW_RISK_LABEL,
        Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE,
        Stage12CorrelationDefect.MODEL_TEXT_NOT_EVIDENCE,
    }
)
_HOST_DEFECTS = {
    HostEvidenceLimitation.INVOCATION_MISMATCH: Stage12CorrelationDefect.INVOCATION_MISMATCH,
    HostEvidenceLimitation.SPECIALIST_MISMATCH: Stage12CorrelationDefect.SPECIALIST_MISMATCH,
    HostEvidenceLimitation.PURPOSE_MISMATCH: Stage12CorrelationDefect.PURPOSE_MISMATCH,
    HostEvidenceLimitation.AIRCRAFT_ID_MISMATCH: Stage12CorrelationDefect.AIRCRAFT_ID_MISMATCH,
    HostEvidenceLimitation.CLOCKS_SWAPPED: Stage12CorrelationDefect.CLOCK_MISMATCH,
    HostEvidenceLimitation.ZERO_ROWS_NOT_VERIFIED_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
    HostEvidenceLimitation.SCOPED_COMPLETE_ZERO_NOT_ESTABLISHED: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
    HostEvidenceLimitation.MISSING_RECORD_NOT_ZERO_ROWS: Stage12CorrelationDefect.POPULATION_INCOMPLETE,
    HostEvidenceLimitation.REGIONAL_TEXT_NOT_POLYGON_INTERSECTION: (
        Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE
    ),
    HostEvidenceLimitation.CLAIMED_LOW_RISK_NOT_ESTABLISHED: Stage12CorrelationDefect.LOW_RISK_LABEL,
}
_GAP_DEFECTS = {
    ReadReceiptGap.SOURCE_VERSION_MISMATCH: Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH,
    ReadReceiptGap.MISSING_SOURCE_VERSION: Stage12CorrelationDefect.SOURCE_VERSION_ABSENT,
    ReadReceiptGap.PAGINATION_INCOMPLETE: Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
    ReadReceiptGap.PARTIAL_RESULT: Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
    ReadReceiptGap.SOURCE_STALE: Stage12CorrelationDefect.STALE_OBSERVATION,
    ReadReceiptGap.QUERY_RETURNED_ZERO_ROWS: Stage12CorrelationDefect.EMPTY_PAGE,
    ReadReceiptGap.SCOPED_EMPTY_NOT_VERIFIED_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
    ReadReceiptGap.FORGED_REGIONAL_IMPACT: Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE,
    ReadReceiptGap.CONTRADICTORY_ROW_COUNT: Stage12CorrelationDefect.CONTRADICTORY_RECORDS,
    ReadReceiptGap.WRONG_CLOCK: Stage12CorrelationDefect.CLOCK_MISMATCH,
    ReadReceiptGap.NOT_FOUND_NOT_VERIFIED_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
}
_POPULATION_DEFECTS = {
    PopulationCondition.PAGINATION_INCOMPLETE: Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
    PopulationCondition.PARTIAL_RESULT: Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
    PopulationCondition.SOURCE_STALE: Stage12CorrelationDefect.STALE_OBSERVATION,
    PopulationCondition.SOURCE_VERSION_MISMATCH: Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH,
    PopulationCondition.SOURCE_VERSION_ABSENT: Stage12CorrelationDefect.SOURCE_VERSION_ABSENT,
    PopulationCondition.QUERY_RETURNED_ZERO_ROWS: Stage12CorrelationDefect.EMPTY_PAGE,
    PopulationCondition.SOURCE_OMITTED_RECORD: Stage12CorrelationDefect.POPULATION_INCOMPLETE,
    PopulationCondition.NOT_FOUND_NOT_VERIFIED_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
}
_REJECTED_CLAIM_DEFECTS = {
    RejectedClaim.VERIFIED_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
    RejectedClaim.EMPTY_PAGE_ZERO: Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM,
    RejectedClaim.STALE_OBSERVATION: Stage12CorrelationDefect.STALE_OBSERVATION,
    RejectedClaim.PARTIAL_OBSERVATION: Stage12CorrelationDefect.PAGINATION_INCOMPLETE,
    RejectedClaim.CONFLICTING_OBSERVATION: Stage12CorrelationDefect.CONTRADICTORY_RECORDS,
    RejectedClaim.REGIONAL_TEXT_GEOGRAPHY: Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE,
    RejectedClaim.SOURCE_LABEL_GEOGRAPHY: Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE,
    RejectedClaim.IMPACT_COUNT: Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE,
    RejectedClaim.FORGED_EVIDENCE: Stage12CorrelationDefect.FORGED_RECEIPT,
}


class _VerifyClock:
    def __init__(self, instant: str) -> None:
        self._instant = instant

    def now_utc(self) -> str:
        return self._instant


def stage12_downstream_types() -> tuple[str, ...]:
    """Types Agent F consumes. None of them is an operational-fact certificate."""

    return (
        "Stage12EvidenceReconciliation",
        "Stage12EvidenceDecision",
        "Stage12CorrelationDefect",
        "HostEvidenceIntegration",
        "MasterEvidenceAdmissionCollection",
        "MasterEvidenceCorroborationInput",
        "MasterEvidenceCorroborationCollection",
        "MasterComparisonAssessment",
        "SourceEvidenceAssessment",
        "MasterResponseLimitation",
    )


def stage12_blocked_authority_transitions() -> tuple[str, ...]:
    """Authority moves this module cannot perform while B1 stays unresolved."""

    return (
        "MasterSourceAuthenticity remains NOT_ESTABLISHED",
        "MasterAdmissionStatus has no ADMITTED member",
        "MasterEvidenceAdmission.source_authenticity cannot leave NOT_ESTABLISHED",
        "claims_admitted remains false",
        "SourceAuthenticity.ESTABLISHED is not MasterSourceAuthenticity",
        "ReadReceiptCandidate remains NOT_ESTABLISHED",
        "HostIssuedReadReceipt remains NOT_ESTABLISHED",
        "matching identifiers do not admit operational facts",
        "local and forged receipts do not admit operational facts",
        "model explanation is not aviation evidence",
        "empty page is not a verified zero",
        "missing risk is not LOW",
        "regional text is not SIGMET polygon coverage",
        "PRODUCTION_MA4_ADMISSION_AVAILABLE stays false",
        "GLOBAL_EVIDENCE_ADMISSION_ENABLED stays false",
        "SOURCE_AUTHENTICATED_READ_AVAILABLE stays false",
        "PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED stays false",
    )


def _assert_closed_constants() -> None:
    if STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED is not False:
        raise ContractValidationError("production_fact_admission_closed")
    if STAGE12_CLAIMS_ADMITTED is not False or STAGE12_LOCAL_AUTHENTICITY_IS_MASTER_AUTHENTICITY is not False:
        raise ContractValidationError("operational_claim_not_admitted")
    if STAGE12_MODEL_TEXT_IS_AVIATION_EVIDENCE is not False:
        raise ContractValidationError("model_text_not_aviation_evidence")
    if STAGE12_MATCHING_IDS_ESTABLISH_OPERATIONAL_FACTS is not False:
        raise ContractValidationError("matching_ids_not_operational_facts")
    closed = (
        STAGE12_EMPTY_PAGE_CREATES_VERIFIED_ZERO,
        STAGE12_ABSENT_RISK_IS_LOW_RISK,
        STAGE12_REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
        STAGE12_SOURCE_LABEL_ESTABLISHES_GEOGRAPHY,
        GLOBAL_EVIDENCE_ADMISSION_ENABLED,
        EMPTY_PAGE_CREATES_VERIFIED_ZERO,
        ABSENT_RISK_IS_LOW_RISK,
        SOURCE_LABEL_ESTABLISHES_GEOGRAPHY,
        REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
        IMPACT_COUNT_ADMITTED,
        PRODUCTION_MA4_ADMISSION_AVAILABLE,
        SOURCE_AUTHENTICATED_READ_AVAILABLE,
        PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED,
        TOOL_RESULT_IS_READ_RECEIPT,
        CALLER_SUPPLIED_TRACE_ADMITTED,
    )
    if any(item is not False for item in closed):
        raise ContractValidationError("production_fact_admission_closed")
    if list(MasterSourceAuthenticity) != [MasterSourceAuthenticity.NOT_ESTABLISHED]:
        raise ContractValidationError("source_authenticity_not_established")
    if any(item.value == "ADMITTED" for item in MasterAdmissionStatus):
        raise ContractValidationError("admission_status_not_closed")


def _ordered(enum_type: type[Enum], selected: set[Enum]) -> tuple[Enum, ...]:
    return tuple(item for item in enum_type if item in selected)


def _lookup(subject: object, name: str) -> object:
    if isinstance(subject, Mapping):
        return subject.get(name)
    try:
        return getattr(subject, name)
    except Exception:
        return None


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip() and value == value.strip():
        return value
    return None


def _nested_text(subject: object, name: str) -> str | None:
    found = _text(_lookup(subject, name))
    if found is not None:
        return found
    for container_name in ("bridge", "binding", "identity", "result", "request"):
        container = _lookup(subject, container_name)
        if container is None:
            continue
        found = _text(_lookup(container, name))
        if found is not None:
            return found
        inner = _lookup(container, "binding")
        if inner is not None:
            found = _text(_lookup(inner, name))
            if found is not None:
                return found
    return None


def _parse_clock(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, _CLOCK_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _place_text(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    folded = value.casefold()
    return any(marker in folded for marker in _PLACE_MARKERS)


def _low_label(value: object) -> bool:
    return isinstance(value, str) and value.strip().upper() in _LOW_RISK_LABELS


def _records(subject: object) -> tuple[object, ...]:
    records = _lookup(subject, "records")
    if isinstance(records, tuple):
        return records
    receipt = _lookup(subject, "receipt")
    nested = _lookup(receipt, "records") if receipt is not None else None
    if isinstance(nested, tuple):
        return nested
    return ()


def _record_ids(subject: object) -> tuple[str, ...]:
    found: list[str] = []
    direct = _lookup(subject, "record_ids")
    if isinstance(direct, tuple):
        found.extend(item for item in direct if isinstance(item, str))
    for record in _records(subject):
        record_id = _text(_lookup(record, "record_id"))
        if record_id is not None:
            found.append(record_id)
    return tuple(found)


def _aircraft_ids(subject: object) -> tuple[str, ...]:
    found: list[str] = []
    for name in ("effective_decision_aircraft_id", "decision_target_scope", "aircraft_id"):
        value = _text(_lookup(subject, name))
        if value is not None and value not in found:
            found.append(value)
    arguments = _lookup(subject, "executed_arguments")
    if not isinstance(arguments, tuple):
        arguments = _lookup(subject, "requested_arguments")
    if not isinstance(arguments, tuple):
        arguments = _lookup(subject, "requested_query")
    if isinstance(arguments, tuple):
        for item in arguments:
            if isinstance(item, tuple) and len(item) == 2 and item[0] == "aircraft_id" and isinstance(item[1], str):
                if item[1] not in found:
                    found.append(item[1])
    for record in _records(subject):
        aircraft_id = _text(_lookup(record, "aircraft_id"))
        if aircraft_id is not None and aircraft_id not in found:
            found.append(aircraft_id)
    return tuple(found)


def _source_versions(subject: object) -> tuple[str, ...]:
    found: list[str] = []
    for name in ("source_version", "response_source_version", "expected_source_version"):
        value = _text(_lookup(subject, name))
        if value is not None and value not in found:
            found.append(value)
    versions = _lookup(subject, "source_versions")
    if isinstance(versions, tuple):
        for item in versions:
            if isinstance(item, str) and item not in found:
                found.append(item)
    for record in _records(subject):
        value = _text(_lookup(record, "source_version"))
        if value is not None and value not in found:
            found.append(value)
    return tuple(found)


def _promotion_claimed(subject: object) -> bool:
    if subject is None:
        return False
    flags = (
        "aviation_evidence_admitted",
        "verified_zero_minted",
        "verified_zero",
        "claims_admitted",
        "local_fake_is_aviation_evidence",
        "geographic_impact_verified",
        "approved_source_adapter",
        "factual_claims_admitted",
    )
    if any(_lookup(subject, name) is True for name in flags):
        return True
    authenticity = _lookup(subject, "source_authenticity")
    if authenticity not in (None, MasterSourceAuthenticity.NOT_ESTABLISHED, "NOT_ESTABLISHED"):
        if authenticity is not SourceAuthenticity.ESTABLISHED and authenticity != SourceAuthenticity.ESTABLISHED.value:
            return True
        if authenticity is SourceAuthenticity.ESTABLISHED or authenticity == SourceAuthenticity.ESTABLISHED.value:
            return False
    return False


@dataclass(frozen=True)
class Stage12ProvenanceLink:
    """Identity of one original object. The link does not copy the object."""

    role: str
    type_name: str
    object_id: int
    master_request_id: str | None
    invocation_id: str | None
    step_id: str | None


@dataclass(frozen=True)
class Stage12EvidenceReconciliationRequest:
    """Inputs from the consumed attempt, the receipt, and the native artifact.

    Caller claims, including ``model_explanation``, are untrusted. They are
    not aviation evidence and they do not create an invocation.
    """

    authorization: MasterInvocationAuthorization
    consumed_attempt: DurableConsumedAttempt | None = None
    receipt: object | None = None
    native_artifact: object | None = None
    native_live_ops: object | None = None
    live_ops_sources: LiveOpsAdmissionSources | None = None
    local_read_host: LocalTrustedReadHost | None = None
    expected_clocks: ExpectedObservationClocks | None = None
    expected_source_version: str | None = None
    expected_aircraft_id: str | None = None
    expected_step_id: str | None = None
    expected_tool_call_id: str | None = None
    expected_population_ids: tuple[str, ...] = ()
    source_evidence_host: SourceEvidenceHost | None = None
    source_evidence_subject: object | None = None
    comparison_request: MasterComparisonRequest | None = None
    comparison_right: MasterEvidenceAdmissionInput | None = None
    historical_run: HistoricalSpecialistRunResult | None = None
    untrusted_claim: object | None = None
    model_explanation: str | None = None
    caller_verified_zero: bool = False
    caller_impact_count: int | None = None
    caller_risk_label: str | None = None
    caller_region_text: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.authorization, MasterInvocationAuthorization):
            raise ContractValidationError("invalid_authorization")
        if self.consumed_attempt is not None and type(self.consumed_attempt) is not DurableConsumedAttempt:
            raise ContractValidationError("invalid_consumed_attempt")
        if self.live_ops_sources is not None and type(self.live_ops_sources) is not LiveOpsAdmissionSources:
            raise ContractValidationError("invalid_live_ops_sources")
        if self.local_read_host is not None and type(self.local_read_host) is not LocalTrustedReadHost:
            raise ContractValidationError("invalid_read_host")
        if self.expected_clocks is not None and type(self.expected_clocks) is not ExpectedObservationClocks:
            raise ContractValidationError("invalid_observation_clocks")
        if self.source_evidence_host is not None and type(self.source_evidence_host) is not SourceEvidenceHost:
            raise ContractValidationError("invalid_evidence_host")
        if self.comparison_request is not None and type(self.comparison_request) is not MasterComparisonRequest:
            raise ContractValidationError("invalid_comparison_request")
        if self.comparison_right is not None and type(self.comparison_right) is not MasterEvidenceAdmissionInput:
            raise ContractValidationError("invalid_admission_inputs")
        if self.historical_run is not None and type(self.historical_run) is not HistoricalSpecialistRunResult:
            raise ContractValidationError("invalid_historical_run")
        if not isinstance(self.expected_population_ids, tuple) or any(
            not isinstance(item, str) or not item.strip() for item in self.expected_population_ids
        ):
            raise ContractValidationError("invalid_population")
        if type(self.caller_verified_zero) is not bool:
            raise ContractValidationError("invalid_verified_zero_claim")
        if self.caller_impact_count is not None and type(self.caller_impact_count) is not int:
            raise ContractValidationError("impact_count_not_established")
        if self.model_explanation is not None and not isinstance(self.model_explanation, str):
            raise ContractValidationError("model_text_not_aviation_evidence")
        for name in (
            "expected_source_version",
            "expected_aircraft_id",
            "expected_step_id",
            "expected_tool_call_id",
            "caller_risk_label",
            "caller_region_text",
        ):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ContractValidationError(f"invalid_{name}")


@dataclass(frozen=True)
class Stage12EvidenceReconciliation:
    """Closed evidence decision for Agent F.

    ``corroboration_inputs`` are the MA4 inputs. They are not a caller-built
    ``MasterEvidenceAdmission`` used as a certificate. ``local_source_assessment``
    stays a separate object. Its Sprint 3D authenticity is not Master authenticity.
    """

    schema_version: str
    decision: Stage12EvidenceDecision
    evidence_classes: tuple[Stage12EvidenceClass, ...]
    correlation_defects: tuple[Stage12CorrelationDefect, ...]
    limitation_codes: tuple[str, ...]
    response_limitations: tuple[MasterResponseLimitation, ...]
    host_integration: HostEvidenceIntegration | None
    admissions: MasterEvidenceAdmissionCollection
    corroboration_inputs: tuple[MasterEvidenceCorroborationInput, ...]
    corroboration: MasterEvidenceCorroborationCollection
    comparison: MasterComparisonAssessment | None
    local_source_assessment: SourceEvidenceAssessment | None
    provenance: MasterProvenanceClassification | None
    provenance_links: tuple[Stage12ProvenanceLink, ...]
    read_verification: ReadReceiptVerification | None
    native_artifact: object
    native_live_ops: object | None
    live_ops_sources: LiveOpsAdmissionSources | None
    receipt: object | None
    consumed_attempt: DurableConsumedAttempt | None
    invocation_ids: tuple[str, ...]
    shared_contract_blockers: tuple[str, ...]
    blocked_authority_transitions: tuple[str, ...]
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    evidence_verified: bool = False
    production_authority: MasterProductionAuthority = MasterProductionAuthority.DENIED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    request_coverage: MasterRequestCoverage = MasterRequestCoverage.NOT_ESTABLISHED
    claims_admitted: bool = False
    operational_fact_admitted: bool = False
    verified_zero_established: bool = False
    impact_count_admitted: bool = False
    low_risk_admitted: bool = False
    geographic_impact_established: bool = False
    production_fact_admission_enabled: bool = False
    local_authenticity_promoted: bool = False
    model_explanation_ignored: bool = False

    def __post_init__(self) -> None:
        _assert_closed_constants()
        if self.schema_version != STAGE12_EVIDENCE_RECONCILIATION_SCHEMA_VERSION:
            raise ContractValidationError("invalid_schema_version")
        if not isinstance(self.decision, Stage12EvidenceDecision):
            raise ContractValidationError("invalid_evidence_decision")
        if self.decision.value in {"ADMITTED", "VERIFIED", "OPERATIONAL_FACT"}:
            raise ContractValidationError("operational_claim_not_admitted")
        if Stage12EvidenceClass.INDEPENDENTLY_AUTHENTICATED in self.evidence_classes:
            raise ContractValidationError("source_authenticity_not_established")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            raise ContractValidationError("source_authenticity_not_established")
        if self.evidence_verified is not False:
            raise ContractValidationError("synthetic_evidence_not_verified")
        if self.production_authority is not MasterProductionAuthority.DENIED:
            raise ContractValidationError("production_authority_not_issued")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            raise ContractValidationError("execution_authority_not_granted")
        if self.request_coverage is not MasterRequestCoverage.NOT_ESTABLISHED:
            raise ContractValidationError("request_coverage_not_established")
        closed = (
            self.claims_admitted,
            self.operational_fact_admitted,
            self.verified_zero_established,
            self.impact_count_admitted,
            self.low_risk_admitted,
            self.geographic_impact_established,
            self.production_fact_admission_enabled,
            self.local_authenticity_promoted,
        )
        if any(item is not False for item in closed):
            raise ContractValidationError("operational_claim_not_admitted")
        if not isinstance(self.admissions, MasterEvidenceAdmissionCollection):
            raise ContractValidationError("invalid_admissions")
        if self.admissions.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            raise ContractValidationError("source_authenticity_not_established")
        for admission in self.admissions.admissions:
            if admission.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
                raise ContractValidationError("source_authenticity_not_established")
            if MasterAdmissionReason.SOURCE_AUTHENTICITY_NOT_ESTABLISHED not in admission.reason_codes:
                raise ContractValidationError("source_authenticity_not_established")
            if MasterTemporalLimitation.FRESHNESS_UNKNOWN not in admission.temporal_limitations:
                raise ContractValidationError("freshness_unknown_required")
        if any(not isinstance(item, MasterEvidenceCorroborationInput) for item in self.corroboration_inputs):
            raise ContractValidationError("invalid_corroboration_inputs")
        if self.local_source_assessment is not None:
            if type(self.local_source_assessment) is not SourceEvidenceAssessment:
                raise ContractValidationError("invalid_source_assessment")
            if self.local_source_assessment.shared_source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
                raise ContractValidationError("source_authenticity_not_established")
            if self.local_source_assessment.authenticity is SourceAuthenticity.ESTABLISHED and (
                self.admissions.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED
            ):
                raise ContractValidationError("source_authenticity_not_established")
        if any(code not in self.limitation_codes for code in _REQUIRED_LIMITATION_TEXT):
            raise ContractValidationError("source_authenticity_not_established")
        if any(item not in self.response_limitations for item in _REQUIRED_RESPONSE_LIMITATIONS[:4]):
            raise ContractValidationError("source_authenticity_not_established")
        if not self.invocation_ids or any(not isinstance(item, str) or not item for item in self.invocation_ids):
            raise ContractValidationError("invalid_invocation_id")
        if self.shared_contract_blockers != shared_contract_blockers():
            raise ContractValidationError("shared_contract_blockers_changed")
        if self.blocked_authority_transitions != stage12_blocked_authority_transitions():
            raise ContractValidationError("authority_transition_not_blocked")

    def __bool__(self) -> bool:
        return False


def _link(role: str, subject: object) -> Stage12ProvenanceLink | None:
    if subject is None:
        return None
    return Stage12ProvenanceLink(
        role=role,
        type_name=type(subject).__name__,
        object_id=id(subject),
        master_request_id=_nested_text(subject, "master_request_id"),
        invocation_id=_nested_text(subject, "invocation_id"),
        step_id=_nested_text(subject, "step_id"),
    )


def _compare_pair(left: object, right: object, defects: set[Stage12CorrelationDefect]) -> None:
    pairs = (
        ("master_request_id", Stage12CorrelationDefect.REQUEST_MISMATCH),
        ("invocation_id", Stage12CorrelationDefect.INVOCATION_MISMATCH),
        ("step_id", Stage12CorrelationDefect.STEP_MISMATCH),
        ("planning_session_id", Stage12CorrelationDefect.PLANNING_SESSION_MISMATCH),
        ("principal_ref", Stage12CorrelationDefect.PRINCIPAL_MISMATCH),
        ("correlation_id", Stage12CorrelationDefect.CORRELATION_MISMATCH),
        ("grant_nonce", Stage12CorrelationDefect.GRANT_NONCE_MISMATCH),
        ("idempotency_key", Stage12CorrelationDefect.IDEMPOTENCY_MISMATCH),
        ("specialist_request_id", Stage12CorrelationDefect.INVOCATION_MISMATCH),
    )
    for name, defect in pairs:
        left_value = _nested_text(left, name)
        right_value = _nested_text(right, name)
        if left_value is not None and right_value is not None and left_value != right_value:
            defects.add(defect)
    left_specialist = _lookup(left, "specialist")
    right_specialist = _lookup(right, "specialist")
    if (
        isinstance(left_specialist, MasterSpecialist)
        and isinstance(right_specialist, MasterSpecialist)
        and left_specialist is not right_specialist
    ):
        defects.add(Stage12CorrelationDefect.SPECIALIST_MISMATCH)
    left_purpose = _lookup(left, "purpose")
    right_purpose = _lookup(right, "purpose")
    if left_purpose is not None and right_purpose is not None and type(left_purpose) is type(right_purpose):
        if left_purpose != right_purpose:
            defects.add(Stage12CorrelationDefect.PURPOSE_MISMATCH)


def _admission_artifact(request: Stage12EvidenceReconciliationRequest) -> object:
    native = request.native_artifact
    if type(native).__name__ == "MasterLiveOpsNativeResult":
        return request.live_ops_sources
    if type(native).__name__ == "MasterDecisionTargetResolution":
        return None
    if native is not None:
        return native
    return request.live_ops_sources


def _inspect_identity(
    request: Stage12EvidenceReconciliationRequest,
    defects: set[Stage12CorrelationDefect],
) -> None:
    authorization = request.authorization
    peers = [
        request.consumed_attempt,
        request.receipt,
        request.native_artifact,
        request.native_live_ops,
        request.source_evidence_subject,
    ]
    for peer in peers:
        if peer is None:
            continue
        _compare_pair(authorization, peer, defects)
    if request.consumed_attempt is not None:
        for peer in (request.receipt, request.native_artifact, request.native_live_ops, request.source_evidence_subject):
            if peer is not None:
                _compare_pair(request.consumed_attempt, peer, defects)
        if request.consumed_attempt.state is not MasterExecutionLedgerState.STARTED:
            defects.add(Stage12CorrelationDefect.FENCE_NOT_STARTED)
    else:
        defects.add(Stage12CorrelationDefect.MISSING_CONSUMED_ATTEMPT)
    if request.expected_step_id is not None:
        for peer in (request.consumed_attempt, request.receipt, request.native_artifact, request.native_live_ops):
            if peer is None:
                continue
            actual = _nested_text(peer, "step_id")
            if actual is not None and actual != request.expected_step_id:
                defects.add(Stage12CorrelationDefect.STEP_MISMATCH)
    if request.receipt is None and request.source_evidence_subject is None:
        defects.add(Stage12CorrelationDefect.MISSING_RECEIPT)
    artifact = _admission_artifact(request)
    if artifact is None:
        defects.add(Stage12CorrelationDefect.MISSING_NATIVE_ARTIFACT)
    if type(request.native_artifact).__name__ == "MasterDecisionTargetResolution" or (
        request.native_artifact is not None and _lookup(request.native_artifact, "decision_request") is None
        and _lookup(request.native_artifact, "trusted_target_issued") is False
    ):
        defects.add(Stage12CorrelationDefect.DECISION_TARGET_NOT_ISSUED)
    if isinstance(artifact, HistoricalSpecialistRunResult) or isinstance(request.native_artifact, HistoricalSpecialistRunResult):
        defects.add(Stage12CorrelationDefect.HISTORICAL_NOT_FINAL)
    if request.live_ops_sources is not None:
        _compare_pair(authorization, request.live_ops_sources, defects)


def _inspect_aviation(
    request: Stage12EvidenceReconciliationRequest,
    assessment: SourceEvidenceAssessment | None,
    defects: set[Stage12CorrelationDefect],
) -> None:
    subjects = [
        subject
        for subject in (
            request.receipt,
            request.native_artifact,
            request.native_live_ops,
            request.source_evidence_subject,
        )
        if subject is not None
    ]
    record_ids: list[str] = []
    aircraft_ids: list[str] = []
    versions: list[str] = []
    for subject in subjects:
        record_ids.extend(_record_ids(subject))
        aircraft_ids.extend(_aircraft_ids(subject))
        versions.extend(_source_versions(subject))
        if _lookup(subject, "has_more") is True or _lookup(subject, "truncated") is True:
            defects.add(Stage12CorrelationDefect.PAGINATION_INCOMPLETE)
            defects.add(Stage12CorrelationDefect.POPULATION_INCOMPLETE)
        if _lookup(subject, "partial_pagination") is True or _lookup(subject, "page_empty") is True:
            if _lookup(subject, "partial_pagination") is True:
                defects.add(Stage12CorrelationDefect.PAGINATION_INCOMPLETE)
            if _lookup(subject, "page_empty") is True or _lookup(subject, "rows_returned") == 0:
                defects.add(Stage12CorrelationDefect.EMPTY_PAGE)
                defects.add(Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM)
        page_index = _lookup(subject, "page_index")
        page_count = _lookup(subject, "page_count")
        if isinstance(page_index, int) and page_index != 0:
            defects.add(Stage12CorrelationDefect.PAGINATION_INCOMPLETE)
        if isinstance(page_count, int) and page_count != 1:
            defects.add(Stage12CorrelationDefect.PAGINATION_INCOMPLETE)
            defects.add(Stage12CorrelationDefect.POPULATION_INCOMPLETE)
        if _lookup(subject, "contradictory_row_count") is True:
            defects.add(Stage12CorrelationDefect.CONTRADICTORY_RECORDS)
        freshness = _lookup(subject, "freshness")
        if freshness in {FreshnessVerdict.STALE, "STALE"} or getattr(freshness, "value", None) == "STALE":
            defects.add(Stage12CorrelationDefect.STALE_OBSERVATION)
        observed = _parse_clock(
            _lookup(subject, "source_reported_observed_at_utc")
            or _lookup(subject, "observation_clock_utc")
        )
        deadline = _parse_clock(_lookup(subject, "deadline_utc"))
        if deadline is None and request.consumed_attempt is not None:
            deadline = _parse_clock(request.consumed_attempt.deadline_utc)
        accepted = _parse_clock(_lookup(subject, "accepted_at_utc"))
        if observed is not None and deadline is not None and observed > deadline:
            defects.add(Stage12CorrelationDefect.EXPIRED_OBSERVATION)
        if observed is not None and accepted is not None and observed == accepted:
            defects.add(Stage12CorrelationDefect.CLOCK_MISMATCH)
        if _place_text(_lookup(subject, "region_text")) or _place_text(_lookup(subject, "source_name")):
            defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
        if _lookup(subject, "claimed_polygon_intersection") is True or _lookup(subject, "untrusted_claimed_intersection") is True:
            defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
        if _lookup(subject, "claimed_impacted_aircraft_count") is not None or _lookup(
            subject, "untrusted_claimed_impact_count"
        ) is not None:
            defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
        if _lookup(subject, "claimed_verified_zero") is True or _lookup(subject, "untrusted_claimed_verified_zero") is True:
            defects.add(Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM)
            defects.add(Stage12CorrelationDefect.EMPTY_PAGE)
        claimed_risk = _lookup(subject, "claimed_risk_level")
        if claimed_risk is None:
            claimed_risk = _lookup(subject, "untrusted_claimed_risk")
        if _low_label(claimed_risk):
            defects.add(Stage12CorrelationDefect.LOW_RISK_LABEL)
        matches = _lookup(subject, "regional_string_matches")
        if isinstance(matches, tuple) and matches:
            defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
        outcome = _lookup(subject, "verification_outcome")
        if getattr(outcome, "value", None) == "ALL_VERIFIED" or outcome == "ALL_VERIFIED":
            defects.add(Stage12CorrelationDefect.LIVE_OPS_VERIFIED_NOT_SOURCE_AUTHENTICATION)
        for record in _records(subject):
            if _text(_lookup(record, "aircraft_id")) is not None and _lookup(record, "risk_level") is None:
                defects.add(Stage12CorrelationDefect.MISSING_RISK)
            if _low_label(_lookup(record, "risk_level")):
                defects.add(Stage12CorrelationDefect.LOW_RISK_LABEL)
            if _place_text(_lookup(record, "record_id")):
                defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
    if len(record_ids) != len(set(record_ids)):
        defects.add(Stage12CorrelationDefect.DUPLICATE_EVIDENCE)
    positions: dict[str, tuple[object, object]] = {}
    risk_by_aircraft: dict[str, object] = {}
    for subject in subjects:
        for record in _records(subject):
            aircraft_id = _text(_lookup(record, "aircraft_id"))
            if aircraft_id is None:
                continue
            point = (_lookup(record, "longitude"), _lookup(record, "latitude"))
            if point[0] is not None and aircraft_id in positions and positions[aircraft_id] != point:
                defects.add(Stage12CorrelationDefect.CONTRADICTORY_RECORDS)
            if point[0] is not None:
                positions[aircraft_id] = point
            risk = _lookup(record, "risk_level")
            if aircraft_id in risk_by_aircraft and risk_by_aircraft[aircraft_id] != risk:
                defects.add(Stage12CorrelationDefect.CONTRADICTORY_RECORDS)
            risk_by_aircraft[aircraft_id] = risk
            version = _text(_lookup(record, "source_version"))
            if (
                request.expected_source_version is not None
                and version is not None
                and version != request.expected_source_version
            ):
                defects.add(Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH)
    if request.expected_population_ids:
        observed = set(aircraft_ids)
        if any(item not in observed for item in request.expected_population_ids):
            defects.add(Stage12CorrelationDefect.POPULATION_INCOMPLETE)
    if request.expected_aircraft_id is not None and aircraft_ids:
        if request.expected_aircraft_id not in aircraft_ids:
            defects.add(Stage12CorrelationDefect.AIRCRAFT_ID_MISMATCH)
    if request.expected_source_version is not None:
        comparable = tuple(dict.fromkeys(versions))
        if not comparable:
            defects.add(Stage12CorrelationDefect.SOURCE_VERSION_ABSENT)
        elif comparable != (request.expected_source_version,):
            defects.add(Stage12CorrelationDefect.SOURCE_VERSION_MISMATCH)
    if request.caller_verified_zero is True:
        defects.add(Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM)
    if request.caller_impact_count is not None or _place_text(request.caller_region_text):
        defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
    if request.caller_risk_label is not None:
        if _low_label(request.caller_risk_label):
            defects.add(Stage12CorrelationDefect.LOW_RISK_LABEL)
        elif request.caller_risk_label.strip().upper() in {"", "MISSING", "ABSENT", "NONE", "UNKNOWN"}:
            defects.add(Stage12CorrelationDefect.MISSING_RISK)
    if request.model_explanation:
        defects.add(Stage12CorrelationDefect.MODEL_TEXT_NOT_EVIDENCE)
    if assessment is not None:
        if assessment.authenticity is SourceAuthenticity.ESTABLISHED or assessment.factual_claims_admitted is True:
            defects.add(Stage12CorrelationDefect.LOCAL_AUTHENTICITY_NOT_MASTER)
        if assessment.verdict is EvidenceVerdict.FORGED:
            defects.add(Stage12CorrelationDefect.FORGED_RECEIPT)
        if assessment.correctness is CorrectnessVerdict.CONFLICTING:
            defects.add(Stage12CorrelationDefect.CONTRADICTORY_RECORDS)
        if assessment.completeness is CompletenessVerdict.EMPTY_PAGE:
            defects.add(Stage12CorrelationDefect.EMPTY_PAGE)
            defects.add(Stage12CorrelationDefect.VERIFIED_ZERO_CLAIM)
        if assessment.completeness is CompletenessVerdict.PARTIAL:
            defects.add(Stage12CorrelationDefect.PAGINATION_INCOMPLETE)
            defects.add(Stage12CorrelationDefect.POPULATION_INCOMPLETE)
        if assessment.freshness is FreshnessVerdict.STALE:
            defects.add(Stage12CorrelationDefect.STALE_OBSERVATION)
        if assessment.geographic_coverage is not GeographicCoverage.NOT_ESTABLISHED:
            defects.add(Stage12CorrelationDefect.LOCAL_AUTHENTICITY_NOT_MASTER)
        for claim in assessment.rejected_claims:
            mapped = _REJECTED_CLAIM_DEFECTS.get(claim)
            if mapped is not None:
                defects.add(mapped)
        if assessment.verified_zero_established is not False or assessment.low_risk_admitted is not False:
            raise ContractValidationError("operational_claim_not_admitted")
        if assessment.impact_count_admitted is not False:
            raise ContractValidationError("impact_count_not_established")


def _apply_integration(
    integration: HostEvidenceIntegration | None,
    defects: set[Stage12CorrelationDefect],
) -> None:
    if integration is None:
        return
    for limitation in integration.limitations:
        mapped = _HOST_DEFECTS.get(limitation)
        if mapped is not None:
            defects.add(mapped)
    for gap in integration.gaps:
        mapped = _GAP_DEFECTS.get(gap)
        if mapped is not None:
            defects.add(mapped)
    for condition in integration.population_conditions:
        mapped = _POPULATION_DEFECTS.get(condition)
        if mapped is not None:
            defects.add(mapped)
    if GeographicLimitation.REGIONAL_TEXT_NOT_POLYGON in integration.geographic_limitations:
        defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)
    if GeographicLimitation.IMPACT_COUNT_NOT_ESTABLISHED in integration.geographic_limitations:
        defects.add(Stage12CorrelationDefect.REGIONAL_NAME_NOT_COVERAGE)


def _evidence_classes(
    request: Stage12EvidenceReconciliationRequest,
    assessment: SourceEvidenceAssessment | None,
) -> tuple[Stage12EvidenceClass, ...]:
    selected: set[Stage12EvidenceClass] = set()
    receipt = request.receipt
    if type(receipt) is ReadReceiptCandidate:
        selected.add(Stage12EvidenceClass.CANDIDATE)
        selected.add(Stage12EvidenceClass.SYNTHETIC)
    elif type(receipt) is HostIssuedReadReceipt:
        selected.add(Stage12EvidenceClass.LOCAL_HOST_OBSERVATION)
        selected.add(Stage12EvidenceClass.SYNTHETIC)
    elif receipt is None and assessment is None and request.source_evidence_subject is None:
        selected.add(Stage12EvidenceClass.ABSENT)
    elif type(receipt).__name__ in {"SyntheticWorkerResult", "SyntheticWorkflowResult"}:
        selected.add(Stage12EvidenceClass.SYNTHETIC)
    elif receipt is not None:
        selected.add(Stage12EvidenceClass.UNTRUSTED)
    if assessment is not None or request.source_evidence_subject is not None:
        selected.add(Stage12EvidenceClass.LOCAL_SOURCE_ASSESSMENT)
    artifact = _admission_artifact(request)
    if artifact is not None and type(artifact).__name__ not in {"SyntheticWorkerResult", "SyntheticWorkflowResult"}:
        selected.add(Stage12EvidenceClass.NATIVE_SPECIALIST_ARTIFACT)
    if _promotion_claimed(receipt) or _promotion_claimed(request.untrusted_claim):
        selected.add(Stage12EvidenceClass.UNTRUSTED)
    return tuple(item for item in Stage12EvidenceClass if item in selected)


def _decision(
    defects: set[Stage12CorrelationDefect],
    admissions: MasterEvidenceAdmissionCollection,
    *,
    has_comparison: bool,
    has_assessment: bool,
) -> Stage12EvidenceDecision:
    if any(item.admission_status is MasterAdmissionStatus.REJECTED for item in admissions.admissions):
        return Stage12EvidenceDecision.REJECTED
    if defects & _REJECTING:
        return Stage12EvidenceDecision.REJECTED
    if defects & _CONFLICTING:
        return Stage12EvidenceDecision.CONFLICTING
    if defects & _WITHHOLDING:
        return Stage12EvidenceDecision.WITHHELD
    if any(item.admission_status is MasterAdmissionStatus.BINDING_UNRESOLVED for item in admissions.admissions):
        return Stage12EvidenceDecision.WITHHELD
    if has_comparison:
        return Stage12EvidenceDecision.NOT_COMPARABLE
    if has_assessment:
        return Stage12EvidenceDecision.LOCAL_ASSESSMENT_BESIDE_CLOSED_ADMISSION
    return Stage12EvidenceDecision.CANDIDATE_RECORDED


def _limitation_codes(
    defects: set[Stage12CorrelationDefect],
    admissions: MasterEvidenceAdmissionCollection,
    corroboration: MasterEvidenceCorroborationCollection,
    comparison: MasterComparisonAssessment | None,
    assessment: SourceEvidenceAssessment | None,
    integration: HostEvidenceIntegration | None,
) -> tuple[str, ...]:
    codes = list(_REQUIRED_LIMITATION_TEXT)
    extras: set[str] = set()
    for admission in admissions.admissions:
        extras.update(item.value for item in admission.reason_codes)
        extras.update(item.value for item in admission.temporal_limitations)
        extras.update(item.value for item in admission.binding_defects)
    for result in corroboration.results:
        extras.update(item.value for item in result.reason_codes)
    if comparison is not None:
        extras.update(item.value for item in comparison.reason_codes)
        extras.add(MasterResponseLimitation.COMPARABILITY_NOT_OPERATIONAL_AGREEMENT.value)
    if assessment is not None:
        extras.update(assessment.ma5_limitations)
    if integration is not None:
        extras.update(item.value for item in integration.limitations)
        extras.update(item.value for item in integration.gaps)
    extras.update(item.value for item in defects)
    extras.add(Stage12CorrelationDefect.PRODUCTION_ADMISSION_CLOSED.value)
    for code in sorted(extras):
        if code not in codes:
            codes.append(code)
    return tuple(codes)


def _response_limitations(
    admissions: MasterEvidenceAdmissionCollection,
    *,
    has_comparison: bool,
) -> tuple[MasterResponseLimitation, ...]:
    selected = set(_REQUIRED_RESPONSE_LIMITATIONS)
    if has_comparison:
        selected.add(MasterResponseLimitation.COMPARABILITY_NOT_OPERATIONAL_AGREEMENT)
    for admission in admissions.admissions:
        if MasterAdmissionReason.LIVE_OPS_EVIDENCE_REFS_ARE_NOT_TOOL_RESULTS in admission.reason_codes:
            selected.add(MasterResponseLimitation.LIVE_OPS_REFS_NOT_TOOL_RESULTS)
        if MasterAdmissionReason.HISTORICAL_RUN_NOT_FINAL_ARTIFACT in admission.reason_codes:
            selected.add(MasterResponseLimitation.HISTORICAL_RUN_NOT_FABRICATED)
    return tuple(item for item in MasterResponseLimitation if item in selected)


def _verify_and_integrate(
    request: Stage12EvidenceReconciliationRequest,
) -> tuple[HostEvidenceIntegration | None, ReadReceiptVerification | None, set[Stage12CorrelationDefect]]:
    defects: set[Stage12CorrelationDefect] = set()
    receipt = request.receipt
    if receipt is None:
        return None, None, defects
    verification: ReadReceiptVerification | None = None
    if type(receipt) is not HostIssuedReadReceipt:
        host = request.local_read_host
        if host is None:
            host = LocalTrustedReadHost(_VerifyClock("2026-01-15T00:00:00Z"))
        verification = verify_read_receipt(
            host,
            receipt,
            expected_master_request_id=request.authorization.master_request_id,
            expected_step_id=request.expected_step_id,
        )
    try:
        integration = integrate_host_read_evidence(
            receipt,
            request.authorization,
            local_host=request.local_read_host if type(receipt) is HostIssuedReadReceipt else None,
            expected_clocks=request.expected_clocks,
            expected_source_version=request.expected_source_version,
            expected_aircraft_id=request.expected_aircraft_id,
            expected_step_id=request.expected_step_id,
            expected_tool_call_id=request.expected_tool_call_id,
            untrusted_claim=request.untrusted_claim,
        )
    except ContractValidationError as exc:
        if "forged_read_receipt" in exc.errors or "read_observation_is_not_source_authentication" in exc.errors:
            defects.add(Stage12CorrelationDefect.FORGED_RECEIPT)
            return None, verification, defects
        raise
    if verification is None:
        verification = integration.serialized_observation
    return integration, verification, defects


def _provenance(
    request: Stage12EvidenceReconciliationRequest,
) -> MasterProvenanceClassification | None:
    subject = request.receipt if request.receipt is not None else request.untrusted_claim
    if not isinstance(subject, (ToolResult, Evidence, ProposedDispatcherExecutionEvent)):
        return None
    return classify_master_provenance(subject, authorization=request.authorization)


def reconcile_stage12_evidence(
    request: Stage12EvidenceReconciliationRequest,
) -> Stage12EvidenceReconciliation:
    """Correlate one attempt, receipt, and native artifact, then admit nothing as fact.

    Production source authenticity stays ``NOT_ESTABLISHED``. The returned
    corroboration inputs are what Agent F puts on the MA5 bundle. A previous
    admission object is not a certificate that admission succeeded.
    """

    _assert_closed_constants()
    if type(request) is not Stage12EvidenceReconciliationRequest:
        raise ContractValidationError("invalid_reconciliation_request")
    defects: set[Stage12CorrelationDefect] = {
        Stage12CorrelationDefect.PRODUCTION_ADMISSION_CLOSED,
    }
    if _promotion_claimed(request.receipt) or _promotion_claimed(request.untrusted_claim) or _promotion_claimed(
        request.native_artifact
    ):
        defects.add(Stage12CorrelationDefect.FORGED_RECEIPT)
    if type(request.receipt) in {ReadReceiptCandidate, HostIssuedReadReceipt} or type(request.receipt).__name__ in {
        "SyntheticWorkerResult",
        "SyntheticWorkflowResult",
    }:
        defects.add(Stage12CorrelationDefect.SYNTHETIC_OR_CANDIDATE)
    _inspect_identity(request, defects)
    integration, verification, integrate_defects = _verify_and_integrate(request)
    defects.update(integrate_defects)
    _apply_integration(integration, defects)
    assessment: SourceEvidenceAssessment | None = None
    if request.source_evidence_host is not None:
        assessment = evaluate_source_evidence(request.source_evidence_host, request.source_evidence_subject)
        defects.add(Stage12CorrelationDefect.LOCAL_AUTHENTICITY_NOT_MASTER)
    _inspect_aviation(request, assessment, defects)
    artifact = _admission_artifact(request)
    admission_input = MasterEvidenceAdmissionInput(request.authorization, artifact)
    historical_run = None
    if (
        request.historical_run is not None
        and request.authorization.specialist is MasterSpecialist.HISTORICAL_ANALYTICS
        and isinstance(artifact, SpecialistResult)
    ):
        historical_run = request.historical_run
    elif (
        isinstance(artifact, HistoricalSpecialistRunResult)
        and request.authorization.specialist is MasterSpecialist.HISTORICAL_ANALYTICS
    ):
        historical_run = artifact
    corroboration_input = MasterEvidenceCorroborationInput(admission_input, historical_run=historical_run)
    corroboration_inputs = (corroboration_input,)
    admissions = admit_master_evidence((admission_input,))
    corroboration = corroborate_master_evidence(corroboration_inputs)
    if any(item.corroboration_status is MasterCorroborationStatus.INCONSISTENT for item in corroboration.results):
        defects.add(Stage12CorrelationDefect.CONTRADICTORY_RECORDS)
    comparison: MasterComparisonAssessment | None = None
    if request.comparison_request is not None and request.comparison_right is not None:
        try:
            comparison = assess_master_evidence_comparability(
                request.comparison_request,
                admission_input,
                request.comparison_right,
            )
        except ContractValidationError as exc:
            comparable_errors = {
                "decision_fanout_not_permitted",
                "duplicate_invocation_id",
                "master_request_mismatch",
            }
            if not comparable_errors.intersection(exc.errors):
                raise
            defects.add(Stage12CorrelationDefect.SPECIALIST_NOT_COMPARABLE)
            if "master_request_mismatch" in exc.errors:
                defects.add(Stage12CorrelationDefect.REQUEST_MISMATCH)
        else:
            if comparison.eligibility in {
                MasterComparisonEligibility.BLOCKED,
                MasterComparisonEligibility.UNSUPPORTED,
                MasterComparisonEligibility.NOT_ESTABLISHED,
            }:
                defects.add(Stage12CorrelationDefect.SPECIALIST_NOT_COMPARABLE)
    elif request.comparison_request is not None or request.comparison_right is not None:
        defects.add(Stage12CorrelationDefect.SPECIALIST_NOT_COMPARABLE)
    provenance = _provenance(request)
    invocation_ids = [request.authorization.invocation_id]
    if request.comparison_right is not None:
        other = request.comparison_right.authorization.invocation_id
        if other not in invocation_ids:
            invocation_ids.append(other)
    links = tuple(
        link
        for link in (
            _link("authorization", request.authorization),
            _link("consumed_attempt", request.consumed_attempt),
            _link("receipt", request.receipt),
            _link("native_artifact", request.native_artifact),
            _link("native_live_ops", request.native_live_ops),
            _link("live_ops_sources", request.live_ops_sources),
            _link("source_evidence_subject", request.source_evidence_subject),
            _link("local_source_assessment", assessment),
        )
        if link is not None
    )
    has_comparison = comparison is not None or Stage12CorrelationDefect.SPECIALIST_NOT_COMPARABLE in defects
    decision = _decision(
        defects,
        admissions,
        has_comparison=has_comparison,
        has_assessment=assessment is not None,
    )
    return Stage12EvidenceReconciliation(
        schema_version=STAGE12_EVIDENCE_RECONCILIATION_SCHEMA_VERSION,
        decision=decision,
        evidence_classes=_evidence_classes(request, assessment),
        correlation_defects=_ordered(Stage12CorrelationDefect, defects),
        limitation_codes=_limitation_codes(defects, admissions, corroboration, comparison, assessment, integration),
        response_limitations=_response_limitations(admissions, has_comparison=has_comparison),
        host_integration=integration,
        admissions=admissions,
        corroboration_inputs=corroboration_inputs,
        corroboration=corroboration,
        comparison=comparison,
        local_source_assessment=assessment,
        provenance=provenance,
        provenance_links=links,
        read_verification=verification,
        native_artifact=request.native_artifact,
        native_live_ops=request.native_live_ops,
        live_ops_sources=request.live_ops_sources,
        receipt=request.receipt,
        consumed_attempt=request.consumed_attempt,
        invocation_ids=tuple(invocation_ids),
        shared_contract_blockers=shared_contract_blockers(),
        blocked_authority_transitions=stage12_blocked_authority_transitions(),
        model_explanation_ignored=bool(request.model_explanation),
    )
