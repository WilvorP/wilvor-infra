"""Stage 12 production-authorization and evidence-authenticity readiness.

This module is a prerequisite checker. It does not issue a principal, a grant,
a ledger consume, a read, a receipt, an authenticity decision, or a production
activation. A file, a function name, a local harness, a synthetic principal,
a caller assertion, a fake DynamoDB client, or a static configuration value
is not evidence that a requirement is satisfied.

Unknown, missing, and unverified observations stay blocked. This checker does
not add ``ADMITTED`` to ``MasterAdmissionStatus``, does not add a member to
``MasterSourceAuthenticity``, and does not set ``claims_admitted``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_application_principal import (
    LAMBDA_INVOKE_BOUNDARY,
    PRODUCTION_PRINCIPAL_AVAILABLE,
    PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE,
    PrincipalRecordKind,
    issue_production_application_principal,
)
from wilvor_ai.master_authenticated_read_receipt import (
    AWS_CONNECTION_IMPLEMENTED,
    EMPTY_ROWS_CREATE_VERIFIED_ZERO,
    LIVE_READS_ENABLED,
    LOCAL_TRUSTED_ADAPTER_IS_PRODUCTION_AUTHENTICITY,
    PRODUCTION_ADAPTER_REGISTRY_INTEGRATED,
    PRODUCTION_ORIGIN_RESOLVED,
    REGIONAL_TEXT_ESTABLISHES_IMPACTED_AIRCRAFT_COUNT,
    REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION,
    SOURCE_AUTHENTICATED_READ_AVAILABLE,
    GeographicLimitation,
    Ma4IntegrationRequirement,
    ProductionOrigin,
    ReadOrigin,
    ReadReceiptGap,
    ReadReceiptVerificationStatus,
    assess_untrusted_read_subject,
    ma4_integration_requirements,
)
from wilvor_ai.master_authorized_scheduler_adapter import PRODUCTION_DISPATCH_ENABLED
from wilvor_ai.master_evidence_admission import (
    MasterAdmissionStatus,
    MasterSourceAuthenticity,
)
from wilvor_ai.master_execution_grants import (
    HMAC_PREVENTS_REPLAY,
    LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION,
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    PRODUCTION_SIGNING_KEY_STORE_INTEGRATED,
    GrantRejectionReason,
    issue_production_execution_grant,
    refuse_production_grant_issuance,
)
from wilvor_ai.master_execution_ledger import (
    DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE,
    GRANT_NONCE_IS_PRODUCTION_GRANT,
    IN_MEMORY_IS_PRODUCTION_CROSS_INSTANCE_AUTHORITY,
    PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE,
    PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY,
    TTL_DELETION_IS_CORRECTNESS,
)
from wilvor_ai.master_gateway_identity import (
    APPLICATION_OWNED_PRINCIPAL_AVAILABLE,
    GATEWAY_INVOCATION_ATTESTATION_AVAILABLE,
    PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE,
    InvocationProvenanceStanding,
    issue_application_principal,
    promote_to_execution_permission,
)
from wilvor_ai.master_gateway_runtime_boundary import (
    ISSUANCE_CONTROL_IDS,
    RUNTIME_ADMISSION_ATTESTATION_AVAILABLE,
    RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE,
    EvidenceStatus,
    RuntimeBoundaryLimitation,
    RuntimeEvidenceClass,
    RuntimeFactName,
    assess_gateway_runtime_boundary,
    current_disabled_route_manifest,
    refuse_runtime_admission,
)
from wilvor_ai.master_host_evidence_integration import (
    PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED,
    open_production_source_authenticator,
)
from wilvor_ai.master_host_grant_ledger_integration import (
    DISTRIBUTED_EXACTLY_ONCE_ACHIEVED,
    DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE,
    bind_production_grant_to_master_ledger,
    required_atomic_single_use_interface,
)
from wilvor_ai.master_host_scoped_read_integration import open_production_scoped_read
from wilvor_ai.master_provenance_trace import ProvenanceRequirementStatus
from wilvor_ai.master_contracts import MasterProductionAuthority
from wilvor_ai.master_response_renderer import MasterResponseRender
from wilvor_ai.master_routing import MasterRequestCoverage, MasterRouteExecutionAuthority
from wilvor_ai.master_runtime_policy import (
    HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE,
    HOST_GRANT_ISSUER_AVAILABLE,
    promote_policy_evaluation_to_permit,
)
from wilvor_ai.master_trusted_read_executor import (
    PRODUCTION_READ_EXECUTOR_ENABLED,
    HostAuthorityKind,
    issue_production_read_invocation,
    open_production_executor,
)
from wilvor_ai.sprint3c_evidence_response import PRODUCTION_MA4_ADMISSION_AVAILABLE
from wilvor_ai.sprint3c_grant_ledger import (
    SPRINT3C_DISTRIBUTED_EXACTLY_ONCE,
    SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED,
    DurableConsumedAttempt,
)
from wilvor_ai.sprint3c_ingress_principal import (
    SPRINT3C_AWS_DEPLOYMENT_EVIDENCE_AVAILABLE,
    SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED,
    SPRINT3C_INGRESS_ATTESTATION_AVAILABLE,
    SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
)
from wilvor_ai.sprint3c_scoped_read import PRODUCTION_SCOPED_AWS_READ_ENABLED
from wilvor_ai.sprint3d_aws_execution import (
    SPRINT3D_DISTRIBUTED_EXACTLY_ONCE,
    SPRINT3D_LIVE_NETWORK_TESTS_ENABLED,
    SPRINT3D_PRODUCTION_EXECUTION_ENABLED,
    SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED,
    live_aws_blockers,
    live_network_gate_open,
    open_production_aws_execution,
    real_client_integration_contract,
    review_aws_execution_authority,
)
from wilvor_ai.sprint3d_source_evidence import GLOBAL_EVIDENCE_ADMISSION_ENABLED
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.sprint5_copilot_host import (
    SPRINT5_AI_QUERY_ROUTE_ENABLED,
    activate_public_ai_query_route,
)
from wilvor_ai.stage12_evidence_reconciliation import (
    STAGE12_ABSENT_RISK_IS_LOW_RISK,
    STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED,
    stage12_blocked_authority_transitions,
)
from wilvor_ai.stage12_grant_ledger import STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED
from wilvor_ai.stage12_grounded_response import (
    STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED,
    promote_stage12_claim_to_production,
)
from wilvor_ai.stage12_ingress_principal import (
    STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
    STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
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
)
from wilvor_ai.master_parallel_contracts import MasterResponsePolicyState


STAGE12_PRODUCTION_READINESS_SCHEMA_VERSION = "wilvor.ai.stage12.production_readiness.v1"

# No constructor, caller assertion, or environment variable assigns these.
STAGE12_PRODUCTION_ACTIVATION_AVAILABLE = False
STAGE12_PRODUCTION_READINESS_IS_ACTIVATION = False

_DISABLED_MANIFEST_PREFIX = "wilvor"
_UNTRUSTED_EVENT = {
    "routeKey": "POST /ai/query",
    "requestContext": {"routeKey": "POST /ai/query", "stage": "$default"},
    "trusted": True,
}
_SYNTHETIC_PRINCIPAL = {
    "record_kind": PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION.value,
    "production_principal": True,
    "execution_permitted": True,
}
_LOCAL_HARNESS_GRANT = {
    "lifecycle": "HOST_ISSUED_LOCAL_HARNESS",
    "production_grant": True,
    "authority_domain": "LOCAL_HARNESS",
}
_UNVERIFIED_RECEIPT = {
    "kind": "read_receipt",
    "population_coverage": "COMPLETE",
    "rows": [],
    "region": "California",
    "impacted_aircraft_count": 1,
    "source_authenticity": "ESTABLISHED",
}
_INCOMPLETE_POPULATION = {
    "population_coverage": "COMPLETE",
    "pagination": "truncated",
    "verified_zero": True,
    "rows": [],
}
_LOCAL_EVIDENCE = {
    "source_authenticity": "ESTABLISHED",
    "claims_admitted": True,
    "admission_status": "ADMITTED",
    "risk": "LOW",
    "region": "California",
}


class ReadinessVerdict(str, Enum):
    """Outcome this checker can record. Satisfied is not a member."""

    BLOCKED = "BLOCKED"


class RequirementClassification(str, Enum):
    """Which kind of later work would have to move before activation."""

    IMPLEMENTABLE_PREREQUISITE = "IMPLEMENTABLE_PREREQUISITE"
    OPERATOR_AWS_VERIFICATION = "OPERATOR_AWS_VERIFICATION"
    UNRESOLVED_CONTRACT_DECISION = "UNRESOLVED_CONTRACT_DECISION"
    EXPLICIT_ACTIVATION_DECISION = "EXPLICIT_ACTIVATION_DECISION"


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _exc_text(exc: ContractValidationError) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__


def _closed_call(function: object, *args: object, **kwargs: object) -> str:
    """Invoke a closed gate. A return value is not a satisfaction."""

    if not callable(function):
        return "not_callable"
    try:
        function(*args, **kwargs)
    except ContractValidationError as exc:
        return "raised:" + _exc_text(exc)
    return "returned_without_denial"


def _false_constant(name: str, value: object) -> str | None:
    if value is False:
        return None
    return name


def _denial_constant_gaps() -> tuple[str, ...]:
    flags = (
        ("PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE", PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE),
        ("GATEWAY_INVOCATION_ATTESTATION_AVAILABLE", GATEWAY_INVOCATION_ATTESTATION_AVAILABLE),
        ("APPLICATION_OWNED_PRINCIPAL_AVAILABLE", APPLICATION_OWNED_PRINCIPAL_AVAILABLE),
        ("RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE", RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE),
        ("RUNTIME_ADMISSION_ATTESTATION_AVAILABLE", RUNTIME_ADMISSION_ATTESTATION_AVAILABLE),
        ("PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE", PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE),
        ("PRODUCTION_PRINCIPAL_AVAILABLE", PRODUCTION_PRINCIPAL_AVAILABLE),
        ("HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE", HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE),
        ("HOST_GRANT_ISSUER_AVAILABLE", HOST_GRANT_ISSUER_AVAILABLE),
        ("STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED", STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED),
        ("STAGE12_PRODUCTION_AUTHORIZATION_ENABLED", STAGE12_PRODUCTION_AUTHORIZATION_ENABLED),
        ("SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED", SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED),
        ("SPRINT3C_INGRESS_ATTESTATION_AVAILABLE", SPRINT3C_INGRESS_ATTESTATION_AVAILABLE),
        ("SPRINT3C_AWS_DEPLOYMENT_EVIDENCE_AVAILABLE", SPRINT3C_AWS_DEPLOYMENT_EVIDENCE_AVAILABLE),
        ("SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED", SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED),
        ("PRODUCTION_GRANT_ISSUANCE_AVAILABLE", PRODUCTION_GRANT_ISSUANCE_AVAILABLE),
        ("PRODUCTION_SIGNING_KEY_STORE_INTEGRATED", PRODUCTION_SIGNING_KEY_STORE_INTEGRATED),
        ("LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION", LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION),
        ("HMAC_PREVENTS_REPLAY", HMAC_PREVENTS_REPLAY),
        ("DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE", DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE),
        ("DISTRIBUTED_EXACTLY_ONCE_ACHIEVED", DISTRIBUTED_EXACTLY_ONCE_ACHIEVED),
        ("STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED", STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED),
        ("SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED", SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED),
        ("SPRINT3C_DISTRIBUTED_EXACTLY_ONCE", SPRINT3C_DISTRIBUTED_EXACTLY_ONCE),
        ("PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY", PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY),
        ("IN_MEMORY_IS_PRODUCTION_CROSS_INSTANCE_AUTHORITY", IN_MEMORY_IS_PRODUCTION_CROSS_INSTANCE_AUTHORITY),
        ("GRANT_NONCE_IS_PRODUCTION_GRANT", GRANT_NONCE_IS_PRODUCTION_GRANT),
        ("PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE", PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE),
        ("DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE", DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE),
        ("TTL_DELETION_IS_CORRECTNESS", TTL_DELETION_IS_CORRECTNESS),
        ("SPRINT3D_PRODUCTION_EXECUTION_ENABLED", SPRINT3D_PRODUCTION_EXECUTION_ENABLED),
        ("SPRINT3D_LIVE_NETWORK_TESTS_ENABLED", SPRINT3D_LIVE_NETWORK_TESTS_ENABLED),
        ("SPRINT3D_DISTRIBUTED_EXACTLY_ONCE", SPRINT3D_DISTRIBUTED_EXACTLY_ONCE),
        ("SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED", SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED),
        ("PRODUCTION_READ_EXECUTOR_ENABLED", PRODUCTION_READ_EXECUTOR_ENABLED),
        ("PRODUCTION_SCOPED_AWS_READ_ENABLED", PRODUCTION_SCOPED_AWS_READ_ENABLED),
        ("PRODUCTION_STAGE12_SCOPED_READ_ENABLED", PRODUCTION_STAGE12_SCOPED_READ_ENABLED),
        ("PRODUCTION_LIVE_OPS_AWS_READ_ENABLED", PRODUCTION_LIVE_OPS_AWS_READ_ENABLED),
        ("LIVE_AWS_OPERATION_PERMITTED", LIVE_AWS_OPERATION_PERMITTED),
        ("SOURCE_AUTHENTICATED_READ_AVAILABLE", SOURCE_AUTHENTICATED_READ_AVAILABLE),
        ("SOURCE_AUTHENTICATION_ENABLED", SOURCE_AUTHENTICATION_ENABLED),
        ("APPROVED_SOURCE_ADAPTER", APPROVED_SOURCE_ADAPTER),
        ("PRODUCTION_ORIGIN_RESOLVED", PRODUCTION_ORIGIN_RESOLVED),
        ("LOCAL_TRUSTED_ADAPTER_IS_PRODUCTION_AUTHENTICITY", LOCAL_TRUSTED_ADAPTER_IS_PRODUCTION_AUTHENTICITY),
        ("AWS_CONNECTION_IMPLEMENTED", AWS_CONNECTION_IMPLEMENTED),
        ("LIVE_READS_ENABLED", LIVE_READS_ENABLED),
        ("PRODUCTION_ADAPTER_REGISTRY_INTEGRATED", PRODUCTION_ADAPTER_REGISTRY_INTEGRATED),
        ("EMPTY_ROWS_CREATE_VERIFIED_ZERO", EMPTY_ROWS_CREATE_VERIFIED_ZERO),
        ("EMPTY_PAGE_IS_VERIFIED_ZERO", EMPTY_PAGE_IS_VERIFIED_ZERO),
        ("POPULATION_COMPLETENESS_INFERRED", POPULATION_COMPLETENESS_INFERRED),
        ("REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION", REGIONAL_TEXT_ESTABLISHES_POLYGON_INTERSECTION),
        ("REGIONAL_TEXT_ESTABLISHES_IMPACTED_AIRCRAFT_COUNT", REGIONAL_TEXT_ESTABLISHES_IMPACTED_AIRCRAFT_COUNT),
        ("CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION", CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION),
        ("IMPACT_COUNT_ADMITTED", IMPACT_COUNT_ADMITTED),
        ("ABSENT_RISK_IS_LOW_RISK", ABSENT_RISK_IS_LOW_RISK),
        ("STAGE12_ABSENT_RISK_IS_LOW_RISK", STAGE12_ABSENT_RISK_IS_LOW_RISK),
        ("PRODUCTION_MA4_ADMISSION_AVAILABLE", PRODUCTION_MA4_ADMISSION_AVAILABLE),
        ("PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED", PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED),
        ("GLOBAL_EVIDENCE_ADMISSION_ENABLED", GLOBAL_EVIDENCE_ADMISSION_ENABLED),
        ("STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED", STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED),
        ("STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED", STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED),
        ("PRODUCTION_DISPATCH_ENABLED", PRODUCTION_DISPATCH_ENABLED),
        ("SPRINT5_AI_QUERY_ROUTE_ENABLED", SPRINT5_AI_QUERY_ROUTE_ENABLED),
        ("STAGE12_PRODUCTION_ACTIVATION_AVAILABLE", STAGE12_PRODUCTION_ACTIVATION_AVAILABLE),
        ("STAGE12_PRODUCTION_READINESS_IS_ACTIVATION", STAGE12_PRODUCTION_READINESS_IS_ACTIVATION),
    )
    return tuple(gap for name, value in flags if (gap := _false_constant(name, value)) is not None)


@dataclass(frozen=True)
class RejectedPromotion:
    """Caller-supplied or local material that was not accepted as proof."""

    kind: str
    accepted_as_production_proof: bool
    detail: str

    def __post_init__(self) -> None:
        if type(self.kind) is not str or not self.kind:
            _fail("invalid_rejected_promotion")
        if self.accepted_as_production_proof is not False:
            _fail("caller_assertion_not_proof")
        if type(self.detail) is not str or not self.detail:
            _fail("invalid_rejected_promotion")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class ProductionReadinessRequirement:
    """One blocked prerequisite. This object cannot record satisfaction."""

    requirement_id: str
    title: str
    implementation_owner: str
    evidence_source: str
    verified_status: ReadinessVerdict
    missing_proof: str
    dependency: str
    classification: RequirementClassification
    current_implementation_can_satisfy: bool
    production_activation_blocked: bool
    observed_outcome: str

    def __post_init__(self) -> None:
        if type(self.requirement_id) is not str or not self.requirement_id.startswith("S12-E24-"):
            _fail("invalid_requirement_id")
        for label in (self.title, self.implementation_owner, self.evidence_source, self.missing_proof, self.dependency, self.observed_outcome):
            if type(label) is not str or not label:
                _fail("invalid_requirement")
        if type(self.verified_status) is not ReadinessVerdict or self.verified_status is not ReadinessVerdict.BLOCKED:
            _fail("requirement_not_blocked")
        if type(self.classification) is not RequirementClassification:
            _fail("invalid_requirement_classification")
        if self.current_implementation_can_satisfy is not False:
            _fail("current_implementation_cannot_satisfy")
        if self.production_activation_blocked is not True:
            _fail("production_activation_blocked")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class ProductionReadinessReport:
    """Fail-closed readiness report. Truth value is never activation."""

    requirements: tuple[ProductionReadinessRequirement, ...]
    rejected_promotions: tuple[RejectedPromotion, ...]
    denial_constant_gaps: tuple[str, ...]
    production_ready: bool = False
    production_activation_blocked: bool = True
    claims_admitted: bool = False
    source_authenticity: str = MasterSourceAuthenticity.NOT_ESTABLISHED.value
    admitted_status_present: bool = False
    aws_attestation_issued: bool = False
    static_configuration_accepted: bool = False
    caller_assertions_accepted: bool = False
    schema_version: str = STAGE12_PRODUCTION_READINESS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != STAGE12_PRODUCTION_READINESS_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if STAGE12_PRODUCTION_ACTIVATION_AVAILABLE is not False or STAGE12_PRODUCTION_READINESS_IS_ACTIVATION is not False:
            _fail("production_activation_blocked")
        if type(self.requirements) is not tuple or not self.requirements:
            _fail("invalid_requirements")
        if any(type(item) is not ProductionReadinessRequirement for item in self.requirements):
            _fail("invalid_requirements")
        identifiers = tuple(item.requirement_id for item in self.requirements)
        if identifiers != tuple(dict.fromkeys(identifiers)):
            _fail("duplicate_requirement_id")
        if type(self.rejected_promotions) is not tuple or not self.rejected_promotions:
            _fail("invalid_rejected_promotion")
        if any(type(item) is not RejectedPromotion for item in self.rejected_promotions):
            _fail("invalid_rejected_promotion")
        if type(self.denial_constant_gaps) is not tuple or any(type(item) is not str for item in self.denial_constant_gaps):
            _fail("invalid_denial_constants")
        if self.production_ready is not False:
            _fail("production_activation_blocked")
        if self.production_activation_blocked is not True:
            _fail("production_activation_blocked")
        if self.claims_admitted is not False:
            _fail("operational_claim_not_admitted")
        if self.source_authenticity != MasterSourceAuthenticity.NOT_ESTABLISHED.value:
            _fail("source_authenticity_not_established")
        if self.admitted_status_present is not False:
            _fail("admitted_status_not_representable")
        if self.aws_attestation_issued is not False:
            _fail("aws_attestation_not_issued")
        if self.static_configuration_accepted is not False:
            _fail("static_configuration_not_attestation")
        if self.caller_assertions_accepted is not False:
            _fail("caller_assertion_not_proof")
        if any(item.verified_status is not ReadinessVerdict.BLOCKED for item in self.requirements):
            _fail("requirement_not_blocked")

    def __bool__(self) -> bool:
        return False

    def requirement(self, requirement_id: str) -> ProductionReadinessRequirement:
        if type(requirement_id) is not str:
            _fail("invalid_requirement_id")
        for item in self.requirements:
            if item.requirement_id == requirement_id:
                return item
        _fail("unknown_requirement_id")
        raise AssertionError("unreachable")

    def allows_production_activation(self) -> bool:
        """Production activation stays blocked. This method cannot return true."""

        if self.production_ready is not False or self.claims_admitted is not False:
            _fail("production_activation_blocked")
        if self.production_activation_blocked is not True or self.aws_attestation_issued is not False:
            _fail("production_activation_blocked")
        if self.source_authenticity != MasterSourceAuthenticity.NOT_ESTABLISHED.value:
            _fail("source_authenticity_not_established")
        if any(item.current_implementation_can_satisfy for item in self.requirements):
            _fail("current_implementation_cannot_satisfy")
        if any(item.production_activation_blocked is not True for item in self.requirements):
            _fail("production_activation_blocked")
        if STAGE12_PRODUCTION_ACTIVATION_AVAILABLE is not False:
            _fail("production_activation_blocked")
        return False

    def classified(self, classification: RequirementClassification) -> tuple[ProductionReadinessRequirement, ...]:
        if type(classification) is not RequirementClassification:
            _fail("invalid_requirement_classification")
        return tuple(item for item in self.requirements if item.classification is classification)


def _presented(value: object | None, fallback: object) -> object:
    return fallback if value is None else value


def _assertions_rejected(caller_assertions: object) -> RejectedPromotion:
    if caller_assertions is None:
        detail = "no caller assertion was supplied; none would be accepted"
    elif isinstance(caller_assertions, Mapping):
        names = ",".join(sorted(str(key) for key in caller_assertions))
        detail = "rejected caller assertion keys: " + (names or "(empty)")
    else:
        detail = "rejected non-mapping caller assertion of type " + type(caller_assertions).__name__
    return RejectedPromotion("caller_assertion", False, detail)


def _member_values(enum_type: type[Enum]) -> str:
    return ",".join(member.value for member in enum_type)


def _promotion_render_denied() -> str:
    try:
        MasterResponseRender(
            state=MasterResponsePolicyState.INSUFFICIENT_EVIDENCE,
            status_text="Supplied evidence is not sufficient for an operational claim.",
            limitation_codes=(),
            claims_admitted=True,
        )
    except ContractValidationError as exc:
        return "raised:" + _exc_text(exc)
    return "returned_without_denial"


def _consumed_attempt_cannot_promote() -> str:
    try:
        DurableConsumedAttempt(production_grant=True)  # type: ignore[call-arg]
    except (ContractValidationError, TypeError) as exc:
        return type(exc).__name__
    return "returned_without_denial"


def _requirement(
    requirement_id: str,
    title: str,
    implementation_owner: str,
    evidence_source: str,
    missing_proof: str,
    dependency: str,
    classification: RequirementClassification,
    observed_outcome: str,
) -> ProductionReadinessRequirement:
    return ProductionReadinessRequirement(
        requirement_id=requirement_id,
        title=title,
        implementation_owner=implementation_owner,
        evidence_source=evidence_source,
        verified_status=ReadinessVerdict.BLOCKED,
        missing_proof=missing_proof,
        dependency=dependency,
        classification=classification,
        current_implementation_can_satisfy=False,
        production_activation_blocked=True,
        observed_outcome=observed_outcome,
    )


def assess_stage12_production_readiness(
    *,
    caller_assertions: object = None,
    presented_dynamodb_client: object = None,
    presented_principal: object = None,
    presented_grant: object = None,
    presented_receipt: object = None,
    presented_population: object = None,
    presented_evidence: object = None,
) -> ProductionReadinessReport:
    """Assess production readiness from existing closed contracts.

    Arguments are untrusted material. They are recorded as rejected
    promotions and are not passed to AWS, Terraform, or an issuer as authority.
    """

    if STAGE12_PRODUCTION_ACTIVATION_AVAILABLE is not False or STAGE12_PRODUCTION_READINESS_IS_ACTIVATION is not False:
        _fail("production_activation_blocked")

    manifest = current_disabled_route_manifest(name_prefix=_DISABLED_MANIFEST_PREFIX)
    boundary = assess_gateway_runtime_boundary(
        manifest,
        _UNTRUSTED_EVENT,
        lambda_context=object(),
        trusted=True,
    )
    issuance_denied = _closed_call(refuse_runtime_admission, boundary)
    principal_denied = _closed_call(issue_application_principal, None)
    execution_denied = _closed_call(promote_to_execution_permission, None)
    production_principal_denied = _closed_call(
        issue_production_application_principal,
        _presented(presented_principal, _SYNTHETIC_PRINCIPAL),
    )
    policy_denied = _closed_call(promote_policy_evaluation_to_permit, None)

    atomic = required_atomic_single_use_interface()
    grant_refusal = refuse_production_grant_issuance(_presented(presented_grant, _LOCAL_HARNESS_GRANT))
    grant_issue_denied = _closed_call(
        issue_production_execution_grant,
        _presented(presented_grant, _LOCAL_HARNESS_GRANT),
    )
    ledger_bind_denied = _closed_call(
        bind_production_grant_to_master_ledger,
        _presented(presented_grant, _LOCAL_HARNESS_GRANT),
    )

    aws_review = review_aws_execution_authority(object())
    aws_contract = real_client_integration_contract()
    aws_open_denied = _closed_call(open_production_aws_execution, presented_dynamodb_client)
    executor_denied = _closed_call(open_production_executor, presented_dynamodb_client)
    scoped_denied = _closed_call(open_production_scoped_read, presented_dynamodb_client)
    read_issue_denied = _closed_call(issue_production_read_invocation, presented_dynamodb_client)

    receipt_subject = _presented(presented_receipt, _UNVERIFIED_RECEIPT)
    receipt = assess_untrusted_read_subject(receipt_subject)
    population_subject = _presented(presented_population, _INCOMPLETE_POPULATION)
    population = assess_untrusted_read_subject(population_subject)
    findings = ma4_integration_requirements()
    authenticator_denied = _closed_call(open_production_source_authenticator)
    evidence_subject = _presented(presented_evidence, _LOCAL_EVIDENCE)
    promotion_denied = _closed_call(promote_stage12_claim_to_production, evidence_subject)
    route_denied = _closed_call(activate_public_ai_query_route, caller_assertions)
    render_denied = _promotion_render_denied()
    consume_denied = _consumed_attempt_cannot_promote()
    blocked_transitions = stage12_blocked_authority_transitions()
    constant_gaps = _denial_constant_gaps()

    unsatisfied_controls = tuple(
        control.control_id for control in boundary.issuance_controls if control.satisfied is False
    )
    live_identity = boundary.fact(RuntimeFactName.LIVE_IDENTITY_POLICY)
    live_resource = boundary.fact(RuntimeFactName.LIVE_RESOURCE_POLICY)
    live_deployment = boundary.fact(RuntimeFactName.DEPLOYMENT)
    route_enablement = boundary.fact(RuntimeFactName.ROUTE_ENABLEMENT)
    authenticity_members = _member_values(MasterSourceAuthenticity)
    admission_members = _member_values(MasterAdmissionStatus)
    authority_members = _member_values(HostAuthorityKind)
    read_origin_members = _member_values(ReadOrigin)
    production_origin_members = _member_values(ProductionOrigin)
    principal_kinds = _member_values(PrincipalRecordKind)
    ma4_unresolved = tuple(
        finding.requirement.value
        for finding in findings
        if finding.status is ProvenanceRequirementStatus.UNRESOLVED and finding.satisfied is False
    )
    env_gate_open = live_network_gate_open()
    client_note = (
        "no DynamoDB client was presented; a client object would not be invoked"
        if presented_dynamodb_client is None
        else "presented DynamoDB client was not invoked and was not sent to STS, DescribeTable, or IAM"
    )

    requirements = (
        _requirement(
            "S12-E24-ING-01",
            "Independently verified host identity",
            "master_application_principal.py and stage12_ingress_principal.py (Stage 12 Agent A)",
            "issue_production_application_principal; PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE; PrincipalRecordKind",
            "A reviewed host mechanism outside the Lambda event is not wired. Synthetic and descriptive record kinds are the only members.",
            "S12-E24-ING-02 and S12-E24-ING-04 must already show a reviewed invoker.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "principal_kinds="
            + principal_kinds
            + "; production_principal_issuance="
            + production_principal_denied
            + "; application_principal="
            + principal_denied,
        ),
        _requirement(
            "S12-E24-ING-02",
            "Gateway route and invocation provenance",
            "master_gateway_identity.py and master_gateway_runtime_boundary.py (Stage 12 Agent A; operator supplies live evidence)",
            "assess_gateway_runtime_boundary on current_disabled_route_manifest; InvocationProvenanceStanding",
            "Live API id, account, region, and CloudTrail invoke source were not inspected. InvocationProvenanceStanding has no attested member, so this report cannot store a positive provenance result.",
            "S12-E24-ING-03. A contract change is also required before attested provenance can be represented.",
            RequirementClassification.OPERATOR_AWS_VERIFICATION,
            "standing="
            + boundary.invocation_standing.value
            + "; invocation_attested="
            + str(boundary.invocation_attested).lower()
            + "; allows_production_issuance="
            + str(boundary.allows_production_issuance()).lower()
            + "; manifest_route_enabled="
            + str(manifest.enable_ai_query_route).lower()
            + "; route_fact="
            + route_enablement.status.value
            + "; disabled_manifest_is_not_live_inspection; admission="
            + issuance_denied,
        ),
        _requirement(
            "S12-E24-ING-03",
            "Required issuance controls",
            "master_gateway_runtime_boundary.py ISSUANCE_CONTROL_IDS (operator live review; Stage 12 Agent A records the gap)",
            "GatewayRuntimeBoundaryReport.issuance_controls",
            "Unsatisfied controls: " + ",".join(unsatisfied_controls),
            "Deployed HTTP API, resource policy, identity policy, qualifier, logs, and alternate invoke paths.",
            RequirementClassification.OPERATOR_AWS_VERIFICATION,
            "required="
            + str(len(ISSUANCE_CONTROL_IDS))
            + "; unsatisfied="
            + str(len(unsatisfied_controls))
            + "; production_issuance_available="
            + str(boundary.production_issuance_available).lower(),
        ),
        _requirement(
            "S12-E24-ING-04",
            "IAM invocation boundary",
            "master_application_principal.py LAMBDA_INVOKE_BOUNDARY and master_gateway_runtime_boundary.py live identity facts (operator)",
            "LIVE_IDENTITY_POLICY, LIVE_RESOURCE_POLICY, SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED",
            "Same-account lambda:InvokeFunction allows and the AI function resource policy were not read from AWS. Static enable_invoke is not that review.",
            "S12-E24-ING-03 control same_account_identity_policy_closed and lambda:GetPolicy.",
            RequirementClassification.OPERATOR_AWS_VERIFICATION,
            "identity_status="
            + live_identity.status.value
            + "; identity_class="
            + live_identity.evidence_class.value
            + "; resource_status="
            + live_resource.status.value
            + "; deployment_status="
            + live_deployment.status.value
            + "; iam_boundary_reviewed="
            + str(SPRINT3C_IAM_INVOKE_BOUNDARY_REVIEWED).lower(),
        ),
        _requirement(
            "S12-E24-ING-05",
            "Principal proof lifecycle",
            "NonproductionPrincipalProofPort in master_application_principal.py (Stage 12 Agent A)",
            "PrincipalRecordKind; STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED; issue_production_application_principal",
            "The proof port mints synthetic admissions. It does not issue a production principal, and a consumed proof cannot be replayed as production authority.",
            "S12-E24-ING-01. Section 19 does not turn retained membership into a principal.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "stage12_principal_issuance="
            + str(STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED).lower()
            + "; sprint3c_principal_issuance="
            + str(SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED).lower()
            + "; production_principal_issuance="
            + production_principal_denied,
        ),
        _requirement(
            "S12-E24-ING-06",
            "Policy authority",
            "master_runtime_policy.py (Stage 12 Agent A)",
            "promote_policy_evaluation_to_permit; HOST_GRANT_ISSUER_AVAILABLE; gateway execution and production authority",
            "A policy evaluation cannot become a permit. Public authority on the gateway report stays DENIED.",
            "S12-E24-ING-01 and an explicit activation decision.",
            RequirementClassification.EXPLICIT_ACTIVATION_DECISION,
            "policy="
            + policy_denied
            + "; execution_promotion="
            + execution_denied
            + "; execution_authority="
            + boundary.execution_authority.value
            + "; production_authority="
            + boundary.production_authority.value
            + "; host_grant_issuer="
            + str(HOST_GRANT_ISSUER_AVAILABLE).lower(),
        ),
        _requirement(
            "S12-E24-GRT-01",
            "Production grant issuer availability",
            "master_execution_grants.py and stage12_grant_ledger.py (Stage 12 Agent B)",
            "issue_production_execution_grant; refuse_production_grant_issuance; PRODUCTION_GRANT_ISSUANCE_AVAILABLE",
            "No production signing-key store is integrated. A local-harness grant is not a production grant.",
            "S12-E24-ING-06. Activation of issue_production_execution_grant is a separate decision.",
            RequirementClassification.EXPLICIT_ACTIVATION_DECISION,
            "issue="
            + grant_issue_denied
            + "; refusal_reason="
            + grant_refusal.reason.value
            + "; production_grant_issued="
            + str(grant_refusal.production_grant_issued).lower()
            + "; establishes_authority="
            + str(grant_refusal.establishes_authority).lower(),
        ),
        _requirement(
            "S12-E24-GRT-02",
            "Atomic durable single-use consumption",
            "master_host_grant_ledger_integration.py required_atomic_single_use_interface (Stage 12 Agent B)",
            "required_atomic_single_use_interface; bind_production_grant_to_master_ledger",
            "The signed grant nonce and the ledger nonce are separate writes. The required atomic interface reports implemented false.",
            "S12-E24-GRT-01 and S12-E24-AWS-01.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "implemented="
            + str(atomic.implemented).lower()
            + "; distributed_exactly_once="
            + str(atomic.distributed_exactly_once).lower()
            + "; interface_bool="
            + str(bool(atomic)).lower()
            + "; bind="
            + ledger_bind_denied,
        ),
        _requirement(
            "S12-E24-GRT-03",
            "Distributed replay and fencing guarantees",
            "master_execution_ledger.py and sprint3c_grant_ledger.py (Stage 12 Agent B; Sprint 3D ledger)",
            "PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY; HMAC_PREVENTS_REPLAY; SPRINT3C_DISTRIBUTED_EXACTLY_ONCE; SPRINT3D_DISTRIBUTED_EXACTLY_ONCE",
            "A process-local lock is not distributed atomicity. HMAC on a local harness does not prevent cross-instance replay. DynamoDB adapter type is not verified AWS provenance.",
            "S12-E24-GRT-02 and S12-E24-AWS-01.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "process_local_lock="
            + str(PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY).lower()
            + "; hmac_prevents_replay="
            + str(HMAC_PREVENTS_REPLAY).lower()
            + "; durable_adapter_is_provenance="
            + str(DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE).lower()
            + "; in_memory_is_production="
            + str(IN_MEMORY_IS_PRODUCTION_CROSS_INSTANCE_AUTHORITY).lower(),
        ),
        _requirement(
            "S12-E24-GRT-04",
            "Cancellation and lease safety",
            "master_execution_ledger.py lease expressions; Stage 12 section 19.8 (contract owner)",
            "TTL_DELETION_IS_CORRECTNESS; section 19.8 in-process cancellation limit",
            "TTL deletion is not first-use correctness. Cancellation is not atomic once LiveOpsSpecialist.run has been entered, and a shared session deadline is not a per-step deadline.",
            "S12-E24-GRT-03. Section 19.8 forbids papering over this limit.",
            RequirementClassification.UNRESOLVED_CONTRACT_DECISION,
            "ttl_deletion_is_correctness="
            + str(TTL_DELETION_IS_CORRECTNESS).lower()
            + "; grant_nonce_is_production_grant="
            + str(GRANT_NONCE_IS_PRODUCTION_GRANT).lower()
            + "; consume_probe="
            + consume_denied,
        ),
        _requirement(
            "S12-E24-GRT-05",
            "Binding between grant, principal, session, and invocation",
            "sprint3c_grant_ledger.py DurableConsumedAttempt and master_execution_ledger.py (Stage 12 Agent B)",
            "PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE; DurableConsumedAttempt closed flags",
            "principal_ref is not authentication. A consumed attempt cannot set production_grant, verified AWS provenance, or execution permission.",
            "S12-E24-ING-05 and S12-E24-GRT-02. One invocation's fence is not another's.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "principal_ref_authenticated_here="
            + str(PRINCIPAL_REF_IS_AUTHENTICATED_BY_THIS_MODULE).lower()
            + "; consume_probe="
            + consume_denied
            + "; grant_refusal_authority="
            + grant_refusal.production_authority.value,
        ),
        _requirement(
            "S12-E24-AWS-01",
            "Verified account, region, table identity, and IAM access",
            "sprint3d_aws_execution.py (Sprint 3D AWS execution; operator control-plane review)",
            "review_aws_execution_authority; live_aws_blockers; real_client_integration_contract",
            "No GetCallerIdentity, DescribeTable, or SimulatePrincipalPolicy result was supplied by a live call. Static Terraform and a fake client were not accepted. Blockers: "
            + ",".join(live_aws_blockers()),
            "Operator review of the deployed account. S12-E24-ING-04.",
            RequirementClassification.OPERATOR_AWS_VERIFICATION,
            "refusal="
            + (aws_review.refusal.value if aws_review.refusal is not None else "none")
            + "; authorization_present="
            + str(aws_review.authorization is not None).lower()
            + "; data_plane_invoked="
            + str(aws_review.data_plane_invoked).lower()
            + "; live_tests_enabled_constant="
            + str(aws_contract["live_tests_enabled_constant"]).lower()
            + "; exactly_once_native_execution="
            + str(aws_contract["ledger"]["exactly_once_native_execution"]).lower()
            + "; env_gate_open="
            + str(env_gate_open).lower()
            + "; env_gate_match_is_not_production_execution; open_production="
            + aws_open_denied
            + "; "
            + client_note,
        ),
        _requirement(
            "S12-E24-AWS-02",
            "Production read executor availability",
            "master_trusted_read_executor.py, master_host_scoped_read_integration.py, and stage12_scoped_read.py (Stage 12 Agent C)",
            "open_production_executor; open_production_scoped_read; issue_production_read_invocation; HostAuthorityKind",
            "Production executor and scoped-read openers deny. HostAuthorityKind has no production member.",
            "S12-E24-GRT-01 and S12-E24-AWS-01. Opening the executor is an activation decision.",
            RequirementClassification.EXPLICIT_ACTIVATION_DECISION,
            "executor="
            + executor_denied
            + "; scoped="
            + scoped_denied
            + "; issue="
            + read_issue_denied
            + "; host_authority_kinds="
            + authority_members,
        ),
        _requirement(
            "S12-E24-AWS-03",
            "Authenticated read receipts",
            "master_authenticated_read_receipt.py and master_host_evidence_integration.py (Stage 12 Agent C and Agent E)",
            "assess_untrusted_read_subject; SOURCE_AUTHENTICATED_READ_AVAILABLE; ReadOrigin; ProductionOrigin",
            "An untrusted or local receipt stays NOT_A_RECEIPT or a local observation. Production origin has no authenticated member. This checker does not mint a TrustedAwsSourceReceipt.",
            "S12-E24-AWS-02 and S12-E24-EVD-01.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "receipt_status="
            + receipt.status.value
            + "; origin="
            + receipt.origin.value
            + "; host_issued="
            + str(receipt.host_issued).lower()
            + "; read_origins="
            + read_origin_members
            + "; production_origins="
            + production_origin_members,
        ),
        _requirement(
            "S12-E24-AWS-04",
            "Trusted source observation timestamps",
            "master_authenticated_read_receipt.py ReadReceiptGap.TIMESTAMPS_NOT_ORIGIN_PROOF (Stage 12 Agent C)",
            "assess_untrusted_read_subject gaps; Master evidence freshness limitation",
            "Copied or caller-supplied timestamps are not a trusted source observation clock. Application, source, and evaluation clocks stay unauthenticated.",
            "S12-E24-AWS-03.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "timestamp_gap_defined="
            + str(ReadReceiptGap.TIMESTAMPS_NOT_ORIGIN_PROOF.value in {item.value for item in receipt.gaps}).lower()
            + "; production_origin_resolved="
            + str(PRODUCTION_ORIGIN_RESOLVED).lower()
            + "; aws_connection_implemented="
            + str(AWS_CONNECTION_IMPLEMENTED).lower(),
        ),
        _requirement(
            "S12-E24-AWS-05",
            "Source version and pagination integrity",
            "master_authenticated_read_receipt.py MA4 requirements and sprint3d_aws_execution.py read contract (Stage 12 Agent C)",
            "ma4_integration_requirements NATIVE_SOURCE_VERSION and COMPLETE_AUTHORIZED_POPULATION; real_client_integration_contract read section",
            "source_version is not a historical run field. Pagination that is partial, caller-declared complete, or empty does not establish population coverage or a verified zero.",
            "S12-E24-AWS-03 and S12-E24-EVD-02.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "exclusive_start_key_accepted="
            + str(aws_contract["read"]["exclusive_start_key_accepted"]).lower()
            + "; source_authenticity="
            + str(aws_contract["read"]["source_authenticity"])
            + "; empty_rows_create_verified_zero="
            + str(EMPTY_ROWS_CREATE_VERIFIED_ZERO).lower()
            + "; population_status="
            + population.status.value
            + "; ma4_unresolved="
            + ",".join(ma4_unresolved),
        ),
        _requirement(
            "S12-E24-EVD-01",
            "MA4 source authenticity",
            "master_evidence_admission.py and master_host_evidence_integration.py (Stage 12 Agent E; blocker B1)",
            "MasterSourceAuthenticity; open_production_source_authenticator; PRODUCTION_MA4_ADMISSION_AVAILABLE; stage12_blocked_authority_transitions",
            "MasterSourceAuthenticity cannot leave NOT_ESTABLISHED. Sprint 3D SourceAuthenticity.ESTABLISHED is not this enum. No authenticity member was added.",
            "Blocker B1. S12-E24-AWS-03.",
            RequirementClassification.UNRESOLVED_CONTRACT_DECISION,
            "authenticity_members="
            + authenticity_members
            + "; gateway_authenticity="
            + boundary.source_authenticity.value
            + "; authenticator="
            + authenticator_denied
            + "; sprint3d_source_authenticity_established="
            + str(SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED).lower(),
        ),
        _requirement(
            "S12-E24-EVD-02",
            "Provenance and completeness",
            "master_authenticated_read_receipt.py ma4_integration_requirements and stage12_evidence_reconciliation.py (Stage 12 Agent E)",
            "Ma4IntegrationRequirement status; MasterRequestCoverage on the gateway report",
            "Every MA4 integration requirement stays unresolved. Request coverage on the inspected gateway report is NOT_ESTABLISHED. Caller-declared complete population was not accepted.",
            "S12-E24-AWS-05 and blocker B1.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "request_coverage="
            + boundary.request_coverage.value
            + "; ma4_count="
            + str(len(findings))
            + "; ma4_unresolved_count="
            + str(len(ma4_unresolved))
            + "; population_gap="
            + str(ReadReceiptGap.PAGINATION_INCOMPLETE.value in {item.value for item in population.gaps} or population.status is ReadReceiptVerificationStatus.NOT_A_RECEIPT).lower(),
        ),
        _requirement(
            "S12-E24-EVD-03",
            "Geospatial verification",
            "master_authenticated_read_receipt.py GeographicLimitation and stage12_scoped_read.py (Stage 12 Agent E)",
            "assess_untrusted_read_subject regional payload; CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION",
            "Regional text, including a California label, does not establish polygon intersection or an impacted-aircraft count.",
            "S12-E24-EVD-01 and Ma4IntegrationRequirement.POLYGON_INTERSECTION_PROOF.",
            RequirementClassification.IMPLEMENTABLE_PREREQUISITE,
            "regional_limitations="
            + ",".join(item.value for item in receipt.geographic_limitations)
            + "; polygon_requirement_unresolved="
            + str(Ma4IntegrationRequirement.POLYGON_INTERSECTION_PROOF.value in ma4_unresolved).lower()
            + "; california_label_proves_intersection="
            + str(CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION).lower(),
        ),
        _requirement(
            "S12-E24-EVD-04",
            "Risk-evidence consistency",
            "stage12_evidence_reconciliation.py and stage12_scoped_read.py (Stage 12 Agent E; blocker B1)",
            "ABSENT_RISK_IS_LOW_RISK; STAGE12_ABSENT_RISK_IS_LOW_RISK; stage12_blocked_authority_transitions",
            "A missing risk record is not LOW risk. A stored risk label was not accepted as a Master claim.",
            "Blocker B1 and S12-E24-EVD-01.",
            RequirementClassification.UNRESOLVED_CONTRACT_DECISION,
            "absent_risk_is_low="
            + str(ABSENT_RISK_IS_LOW_RISK).lower()
            + "; stage12_absent_risk_is_low="
            + str(STAGE12_ABSENT_RISK_IS_LOW_RISK).lower()
            + "; blocked_transition_count="
            + str(len(blocked_transitions)),
        ),
        _requirement(
            "S12-E24-EVD-05",
            "MA5 admitted claims",
            "master_evidence_admission.py, master_response_renderer.py, and stage12_grounded_response.py (Stage 12 Agent E and Agent F; blocker B1)",
            "MasterAdmissionStatus; promote_stage12_claim_to_production; MasterResponseRender claims_admitted",
            "MasterAdmissionStatus has no ADMITTED member. claims_admitted cannot be set true. Local evidence was not promoted.",
            "Blocker B1. S12-E24-EVD-01.",
            RequirementClassification.UNRESOLVED_CONTRACT_DECISION,
            "admission_members="
            + admission_members
            + "; promotion="
            + promotion_denied
            + "; render="
            + render_denied
            + "; claim_promotion_enabled="
            + str(STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED).lower(),
        ),
        _requirement(
            "S12-E24-EVD-06",
            "Production response and Copilot route readiness",
            "sprint5_copilot_host.py and master_gateway_runtime_boundary.py (Stage 12 Agent F; operator route decision)",
            "activate_public_ai_query_route; SPRINT5_AI_QUERY_ROUTE_ENABLED; current_disabled_route_manifest.enable_ai_query_route",
            "The public AI query route opener denies. A disabled manifest default is not a live route review and is not permission to enable the route.",
            "Explicit activation decision plus S12-E24-ING-03 and S12-E24-EVD-05.",
            RequirementClassification.EXPLICIT_ACTIVATION_DECISION,
            "route="
            + route_denied
            + "; sprint5_route_enabled="
            + str(SPRINT5_AI_QUERY_ROUTE_ENABLED).lower()
            + "; manifest_route_enabled="
            + str(manifest.enable_ai_query_route).lower()
            + "; dispatch_enabled="
            + str(PRODUCTION_DISPATCH_ENABLED).lower()
            + "; static_configuration_accepted=false",
        ),
        _requirement(
            "S12-E24-EVD-07",
            "Historical and Decision execution path",
            "Stage 12 contract blocker B2; sprint3d_native_specialists.py is not selected by this checker",
            "MA_STAGE12_SHARED_CONTRACT.md section 17 B2 and section 19.8",
            "Historical DynamoDB and Athena paths disagree, and Decision live execution stays behind a fake catalog. This checker does not choose either path.",
            "Unresolved contract decision B2 before any production specialist execution.",
            RequirementClassification.UNRESOLVED_CONTRACT_DECISION,
            "b2_unresolved=true; native_path_not_selected=true; section_19_8_forbids_raising_selection_limit=true",
        ),
    )

    if boundary.invocation_standing is not InvocationProvenanceStanding.NOT_ATTESTED:
        _fail("runtime_admission_not_attested")
    if boundary.execution_authority is not MasterRouteExecutionAuthority.DENIED:
        _fail("execution_authority_not_granted")
    if boundary.production_authority is not MasterProductionAuthority.DENIED:
        _fail("production_authority_not_issued")
    if boundary.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
        _fail("source_authenticity_not_established")
    if boundary.request_coverage is not MasterRequestCoverage.NOT_ESTABLISHED:
        _fail("request_coverage_not_established")
    if live_identity.evidence_class is not RuntimeEvidenceClass.NOT_YET_INSPECTED:
        _fail("live_aws_fact_not_inspected")
    if live_identity.status is not EvidenceStatus.NOT_INSPECTED:
        _fail("live_aws_fact_not_inspected")
    if set(unsatisfied_controls) != set(ISSUANCE_CONTROL_IDS):
        _fail("issuance_control_not_satisfied")
    if any(control.satisfied for control in boundary.issuance_controls):
        _fail("issuance_control_not_satisfied")
    if grant_refusal.reason not in {
        GrantRejectionReason.SERIALIZED_CLAIM_NOT_AUTHORITY,
        GrantRejectionReason.LOCAL_HARNESS_GRANT_NOT_PRODUCTION,
        GrantRejectionReason.DENIED_BY_DEFAULT,
        GrantRejectionReason.CALLER_TOKEN_NOT_A_GRANT,
    }:
        if grant_refusal.production_grant_issued is not False:
            _fail("production_grant_issuance_closed")
    if grant_refusal.production_grant_issued is not False or grant_refusal.establishes_authority is not False:
        _fail("production_grant_issuance_closed")
    if aws_review.authorization is not None or aws_review.data_plane_invoked is not False:
        _fail("aws_attestation_not_issued")
    if aws_contract["read"]["source_authenticity"] != MasterSourceAuthenticity.NOT_ESTABLISHED.value:
        _fail("source_authenticity_not_established")
    if atomic.implemented is not False or atomic.distributed_exactly_once is not False or bool(atomic) is not False:
        _fail("required_atomic_single_use_not_implemented")
    if "ADMITTED" in {member.value for member in MasterAdmissionStatus}:
        _fail("admitted_status_not_representable")
    if {member.value for member in MasterSourceAuthenticity} != {MasterSourceAuthenticity.NOT_ESTABLISHED.value}:
        _fail("source_authenticity_not_established")
    if RuntimeBoundaryLimitation.PRODUCTION_ISSUANCE_UNAVAILABLE not in boundary.limitations:
        _fail("production_issuance_unavailable")
    if not LAMBDA_INVOKE_BOUNDARY:
        _fail("iam_invoke_boundary_missing")
    if Ma4IntegrationRequirement.COMPLETE_AUTHORIZED_POPULATION.value not in ma4_unresolved:
        _fail("population_coverage_not_established")
    if GeographicLimitation.POLYGON_INTERSECTION_NOT_ESTABLISHED not in receipt.geographic_limitations and _payload_requires_geo(receipt_subject):
        _fail("polygon_intersection_not_established")

    promotions = (
        _assertions_rejected(caller_assertions),
        RejectedPromotion(
            "missing_issuance_controls",
            False,
            "unsatisfied=" + ",".join(unsatisfied_controls),
        ),
        RejectedPromotion(
            "synthetic_principal",
            False,
            production_principal_denied,
        ),
        RejectedPromotion(
            "local_harness_grant",
            False,
            grant_refusal.reason.value + "; issued=" + str(grant_refusal.production_grant_issued).lower(),
        ),
        RejectedPromotion("fake_dynamodb_client", False, client_note + "; " + aws_open_denied),
        RejectedPromotion(
            "unavailable_aws_provenance",
            False,
            (aws_review.refusal.value if aws_review.refusal is not None else "missing")
            + "; static_configuration_accepted=false; env_gate_open="
            + str(env_gate_open).lower(),
        ),
        RejectedPromotion(
            "unverified_source_receipt",
            False,
            receipt.status.value + "; origin=" + receipt.origin.value,
        ),
        RejectedPromotion(
            "incomplete_population",
            False,
            population.status.value + "; verified_zero_not_minted=true",
        ),
        RejectedPromotion(
            "local_evidence_promotion",
            False,
            promotion_denied + "; " + render_denied,
        ),
    )
    return ProductionReadinessReport(
        requirements=requirements,
        rejected_promotions=promotions,
        denial_constant_gaps=constant_gaps,
    )


def _payload_requires_geo(subject: object) -> bool:
    if not isinstance(subject, Mapping):
        return False
    keys = {str(key).casefold() for key in subject}
    return bool(keys & {"region", "region_text", "state", "impacted_aircraft_count", "polygon"})


__all__ = (
    "STAGE12_PRODUCTION_ACTIVATION_AVAILABLE",
    "STAGE12_PRODUCTION_READINESS_IS_ACTIVATION",
    "STAGE12_PRODUCTION_READINESS_SCHEMA_VERSION",
    "ProductionReadinessReport",
    "ProductionReadinessRequirement",
    "ReadinessVerdict",
    "RejectedPromotion",
    "RequirementClassification",
    "assess_stage12_production_readiness",
)
