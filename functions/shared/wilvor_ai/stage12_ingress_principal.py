"""Stage 12 identity-to-policy handoff. Not production authorization.

This module composes the existing ingress, principal, and runtime-policy
evaluators for one planning session. It does not mint a second principal
type and it does not issue a grant.

A Lambda event, ``requestContext``, ``authorizer.jwt``, an Authorization
header, Lambda context, ``trusted=True``, a browser session label, and a
Sprint 5 host token are untrusted observations. An
``IndependentlyHostAuthenticatedIdentityInput`` is accepted only behind the
existing ``NonproductionContractSeal``. The seal admits a synthetic test
principal. It does not verify production identity and it does not authorize
execution.

Public policy evaluation stays ``DENY`` with
``PolicyAuthorityOrigin.NOT_ESTABLISHED`` and ``principal_ref=None``.
Successful structural JWT parsing, matching identifiers, and an injected
test principal are not execution authority. Production principal issuance
stays closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_application_principal import (
    PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE,
    IndependentlyHostAuthenticatedIdentityInput,
    NonproductionContractSeal,
    PrincipalRecordKind,
    PrincipalScopeBinding,
    ServerOwnedPrincipalDescriptor,
    issue_production_application_principal,
    observe_untrusted_gateway_claims,
    reject_untrusted_authority,
)
from wilvor_ai.master_contracts import (
    MasterInvocationAuthorization,
    MasterProductionAuthority,
    MasterPurpose,
)
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_gateway_identity import (
    APPLICATION_OWNED_PRINCIPAL_AVAILABLE,
    GATEWAY_INVOCATION_ATTESTATION_AVAILABLE,
    PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE,
    UNVERIFIED_JWT_DECODING_IS_AUTHENTICATION,
    InvocationProvenanceStanding,
    MasterGatewayIdentityAssessment,
    MasterGatewayIdentityConfiguration,
    assess_master_gateway_identity,
    reject_claimed_principal,
)
from wilvor_ai.master_gateway_runtime_boundary import (
    ISSUANCE_CONTROL_IDS,
    REQUIRED_ROUTE_KEY,
    RUNTIME_ADMISSION_ATTESTATION_AVAILABLE,
    RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE,
    ConfigurationDenialReason,
    ConfigurationRestrictionDecision,
    GatewayRuntimeBoundaryReport,
    RejectedInvocationProof,
    ServerOwnedGatewayManifest,
    assess_gateway_runtime_boundary,
    current_disabled_route_manifest,
)
from wilvor_ai.master_host_ingress_policy_integration import (
    NONPRODUCTION_BINDING_REDEEMABLE,
    PRODUCTION_INGRESS_INTEGRATION_AVAILABLE,
    NonproductionIdentityPolicyBinding,
    _require_retained_member,
)
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
)
from wilvor_ai.master_read_resource_guard import server_read_budget
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.master_runtime_policy import (
    HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE,
    HOST_GRANT_ISSUER_AVAILABLE,
    POLICY_REVISION,
    MasterRuntimePolicyDecision,
    MasterRuntimePolicyEnvelope,
    MasterRuntimePolicyEvaluation,
    PolicyAuthorityOrigin,
    evaluate_master_runtime_policy,
)
from wilvor_ai.sprint3c_ingress_principal import (
    SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
    Sprint3CIngressPrincipalResult,
    Sprint3CPrincipalPolicyHandoff,
    mint_sprint3c_production_principal,
    open_sprint3c_ingress_principal_port,
)
from wilvor_ai.sprint3d_auth_grants import route_enablement_permitted
from wilvor_ai.sprint5_copilot_host import (
    BROWSER_SESSION_IS_AUTHENTICATION,
    JWT_CLAIMS_ARE_GRANT_AUTHORITY,
    SPRINT5_AI_QUERY_ROUTE_ENABLED,
    Sprint5VerifiedPrincipal,
    UNVERIFIED_JWT_DECODING_IS_AUTHENTICATION as COPILOT_JWT_IS_NOT_AUTHENTICATION,
)
from wilvor_ai.sprint5_identity import (
    BROWSER_IDS_ARE_HOST_IDENTITY,
    Sprint5HostOwnedIdentities,
    Sprint5UntrustedClientLabels,
)


STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION = "wilvor.ai.stage12.ingress_principal.v1"

# No constructor, environment variable, event field, or test principal assigns these.
STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED = False
STAGE12_INGRESS_ATTESTATION_AVAILABLE = False
STAGE12_PRODUCTION_AUTHORIZATION_ENABLED = False
STAGE12_GRANT_ISSUANCE_ENABLED = False

_BIND = object()
_UNTRUSTED_HOST_TYPES = (
    Sprint5HostOwnedIdentities,
    Sprint5VerifiedPrincipal,
    Sprint5UntrustedClientLabels,
    ServerOwnedPrincipalDescriptor,
)


class Stage12IdentitySource(str, Enum):
    """Where one input came from. These sources are not interchangeable."""

    SERVER_OWNED_CONFIGURATION = "SERVER_OWNED_CONFIGURATION"
    UNTRUSTED_GATEWAY_EVENT = "UNTRUSTED_GATEWAY_EVENT"
    BROWSER_SUPPLIED_ID = "BROWSER_SUPPLIED_ID"
    CLIENT_CLAIM = "CLIENT_CLAIM"
    NONPRODUCTION_HOST_IDENTITY_INPUT = "NONPRODUCTION_HOST_IDENTITY_INPUT"
    SYNTHETIC_NONPRODUCTION_ADMISSION = "SYNTHETIC_NONPRODUCTION_ADMISSION"


class Stage12IngressLimitation(str, Enum):
    """Standing limits. The full set is present on every handoff."""

    SYNTHETIC_ADMISSION_IS_NOT_A_PRODUCTION_PRINCIPAL = (
        "SYNTHETIC_ADMISSION_IS_NOT_A_PRODUCTION_PRINCIPAL"
    )
    GATEWAY_EVENT_IS_NOT_VERIFIED_IDENTITY = "GATEWAY_EVENT_IS_NOT_VERIFIED_IDENTITY"
    BROWSER_IDS_ARE_NOT_VERIFIED_IDENTITY = "BROWSER_IDS_ARE_NOT_VERIFIED_IDENTITY"
    CLIENT_CLAIMS_ARE_NOT_VERIFIED_IDENTITY = "CLIENT_CLAIMS_ARE_NOT_VERIFIED_IDENTITY"
    JWT_PARSE_IS_NOT_EXECUTION_AUTHORITY = "JWT_PARSE_IS_NOT_EXECUTION_AUTHORITY"
    MATCHING_IDENTIFIER_IS_NOT_PROOF = "MATCHING_IDENTIFIER_IS_NOT_PROOF"
    INJECTED_TEST_PRINCIPAL_IS_NOT_PRODUCTION_AUTHORITY = (
        "INJECTED_TEST_PRINCIPAL_IS_NOT_PRODUCTION_AUTHORITY"
    )
    PUBLIC_POLICY_REMAINS_DENY = "PUBLIC_POLICY_REMAINS_DENY"
    DENY_EVALUATION_IS_NOT_A_GRANT = "DENY_EVALUATION_IS_NOT_A_GRANT"
    ISSUANCE_CONTROLS_UNSATISFIED = "ISSUANCE_CONTROLS_UNSATISFIED"
    POST_AI_QUERY_REMAINS_DISABLED = "POST_AI_QUERY_REMAINS_DISABLED"
    PRODUCTION_GRANT_NOT_ISSUED = "PRODUCTION_GRANT_NOT_ISSUED"
    ROUTE_ENABLEMENT_REMAINS_DENIED = "ROUTE_ENABLEMENT_REMAINS_DENIED"


STAGE12_INGRESS_LIMITATIONS = tuple(Stage12IngressLimitation)


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _closed(value: object, expected: object, code: str) -> None:
    if value is not expected:
        _fail(code)


def _require_closed() -> None:
    if STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED is not False:
        _fail("production_principal_issuance_unavailable")
    if STAGE12_INGRESS_ATTESTATION_AVAILABLE is not False:
        _fail("ingress_attestation_unresolved")
    if STAGE12_PRODUCTION_AUTHORIZATION_ENABLED is not False:
        _fail("production_issuance_unavailable")
    if STAGE12_GRANT_ISSUANCE_ENABLED is not False:
        _fail("production_grant_issuance_closed")
    if SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED is not False:
        _fail("production_principal_issuance_unavailable")
    if route_enablement_permitted() is not False:
        _fail("route_enablement_blocked")
    if (
        PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE is not False
        or PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE is not False
        or APPLICATION_OWNED_PRINCIPAL_AVAILABLE is not False
        or GATEWAY_INVOCATION_ATTESTATION_AVAILABLE is not False
        or UNVERIFIED_JWT_DECODING_IS_AUTHENTICATION is not False
        or COPILOT_JWT_IS_NOT_AUTHENTICATION is not False
        or RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE is not False
        or RUNTIME_ADMISSION_ATTESTATION_AVAILABLE is not False
        or PRODUCTION_INGRESS_INTEGRATION_AVAILABLE is not False
        or NONPRODUCTION_BINDING_REDEEMABLE is not False
        or HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE is not False
        or HOST_GRANT_ISSUER_AVAILABLE is not False
        or BROWSER_IDS_ARE_HOST_IDENTITY is not False
        or BROWSER_SESSION_IS_AUTHENTICATION is not False
        or JWT_CLAIMS_ARE_GRANT_AUTHORITY is not False
        or SPRINT5_AI_QUERY_ROUTE_ENABLED is not False
    ):
        _fail("production_issuance_unavailable")


def _require_host_identity(
    host_identity: object,
) -> IndependentlyHostAuthenticatedIdentityInput:
    """Accept only the sealed nonproduction host input.

    Sprint 5 tokens, a previously minted synthetic descriptor, a gateway
    event, and a client claim are not that input.
    """

    if type(host_identity) in _UNTRUSTED_HOST_TYPES:
        reject_untrusted_authority(host_identity)
    if type(host_identity) is not IndependentlyHostAuthenticatedIdentityInput:
        reject_untrusted_authority(host_identity)
        raise AssertionError("unreachable")
    _closed(host_identity.production_principal, False, "caller_flag_not_authority")
    _closed(host_identity.execution_permitted, False, "execution_permission_not_available")
    _closed(host_identity.authenticates_caller, False, "caller_flag_not_authority")
    if host_identity.route_key != REQUIRED_ROUTE_KEY:
        _fail("unexpected_route")
    return host_identity


def _require_same_request(
    host_identity: IndependentlyHostAuthenticatedIdentityInput,
    registry: object,
    planning_record: object,
    invocation: object,
) -> None:
    """The host input, planning session, and invocation name one request."""

    if type(registry) is not MasterPlanningSessionRegistry:
        _fail("invalid_session")
    if type(planning_record) is not MasterPlanningSessionRecord:
        _fail("invalid_session")
    if type(invocation) is not MasterInvocationAuthorization:
        _fail("invalid_invocation_authorization")
    context = registry.context_for(planning_record)
    plan = registry.plan_for(planning_record)
    if host_identity.planning_session_id != planning_record.session_id:
        _fail("cross_session_principal")
    if host_identity.master_request_id != context.master_request_id:
        _fail("confused_deputy")
    if host_identity.correlation_id != context.correlation_id:
        _fail("confused_deputy")
    if invocation.master_request_id != context.master_request_id:
        _fail("confused_deputy")
    if invocation.correlation_id != context.correlation_id:
        _fail("confused_deputy")
    if host_identity.purpose is not invocation.purpose:
        _fail("purpose_mismatch")
    if host_identity.application_request_time_utc != context.application_request_time_utc:
        _fail("invalid_application_request_time")
    if not any(step.invocation is invocation for step in plan.steps):
        _fail("wrong_invocation")


def _reject_browser_ids(browser_ids: object) -> None:
    """Browser and Sprint 5 labels are not the application principal."""

    if browser_ids is None:
        return
    if type(browser_ids) is Sprint5UntrustedClientLabels:
        _closed(browser_ids.host_identity, False, "browser_ids_are_not_host_identity")
        _closed(browser_ids.registry_membership, False, "copied_session_identifier")
        _closed(browser_ids.grant_authority, False, "browser_ids_are_not_grant_authority")
        return
    reject_untrusted_authority(browser_ids)


def _reject_client_subject(client_subject: object, observed_subject: str) -> None:
    """A second subject is a client claim. Disagreement is ambiguity."""

    if client_subject is None:
        return
    if type(client_subject) is str and client_subject[:7].casefold() == "bearer ":
        _fail("header_only_identity")
    if type(client_subject) is not str:
        reject_untrusted_authority(client_subject)
        raise AssertionError("unreachable")
    if client_subject != observed_subject:
        _fail("subject_inconsistent")


def _require_untrusted_proofs(
    report: GatewayRuntimeBoundaryReport,
    event: object,
    *,
    lambda_context: object,
    trusted: object,
) -> None:
    """Gateway material stays a rejected proof. It cannot satisfy a control."""

    if report.invocation_standing is not InvocationProvenanceStanding.NOT_ATTESTED:
        _fail("gateway_invocation_not_attested")
    if report.event_accepted_as_invocation_source is not False:
        _fail("event_field_not_verified")
    if report.invocation_attested is not False:
        _fail("runtime_admission_not_attested")
    if report.allows_production_issuance() is not False:
        _fail("production_issuance_unavailable")
    if tuple(control.control_id for control in report.issuance_controls) != ISSUANCE_CONTROL_IDS:
        _fail("issuance_control_not_satisfied")
    if any(control.satisfied for control in report.issuance_controls):
        _fail("issuance_control_not_satisfied")
    proofs = set(report.rejected_proofs)
    if type(event) is dict:
        if "requestContext" in event and RejectedInvocationProof.REQUEST_CONTEXT not in proofs:
            _fail("event_field_not_verified")
        if RejectedInvocationProof.FORGED_HTTP_API_EVENT not in proofs:
            _fail("event_field_not_verified")
        context = event.get("requestContext")
        if (
            type(context) is dict
            and type(context.get("authorizer")) is dict
            and "jwt" in context["authorizer"]
            and RejectedInvocationProof.JWT_LOOKING_MATERIAL not in proofs
        ):
            _fail("event_field_not_verified")
        headers = event.get("headers")
        if (
            type(headers) is dict
            and any(type(key) is str and key.casefold() == "authorization" for key in headers)
            and RejectedInvocationProof.AUTHORIZATION_HEADER not in proofs
        ):
            _fail("event_field_not_verified")
    if lambda_context is not None and RejectedInvocationProof.LAMBDA_CONTEXT not in proofs:
        _fail("event_field_not_verified")
    if trusted is not None and RejectedInvocationProof.TRUSTED_FLAG not in proofs:
        _fail("event_field_not_verified")


def _require_identity_agreement(
    host_identity: IndependentlyHostAuthenticatedIdentityInput,
    configuration: MasterGatewayIdentityConfiguration,
    assessment: MasterGatewayIdentityAssessment,
) -> None:
    """Issuer, audience, subject, and scope come from one agreed binding.

    Structural claim parsing is not authentication. A missing claim fails
    before this comparison. Extra scopes are escalation, not a broader grant.
    """

    claims = assessment.authorizer_claims
    if assessment.production_authenticated is not False or assessment.execution_permitted:
        _fail("application_principal_not_issued")
    if assessment.invocation_provenance.standing is not InvocationProvenanceStanding.NOT_ATTESTED:
        _fail("gateway_invocation_not_attested")
    if assessment.raw_authorization.accepted_as_authentication is not False:
        _fail("authorization_header_not_authentication")
    if assessment.raw_authorization.payload_decoded is not False:
        _fail("unverified_jwt_not_authentication")
    if not claims.issuer or not claims.audience:
        _fail("missing_claim")
    if host_identity.issuer != configuration.issuer or claims.issuer != configuration.issuer:
        _fail("issuer_mismatch")
    if host_identity.issuer != claims.issuer:
        _fail("issuer_mismatch")
    if (
        host_identity.audience != configuration.audience
        or claims.audience != configuration.audience
        or host_identity.audience != claims.audience
    ):
        _fail("audience_substitution")
    if host_identity.subject != claims.subject:
        _fail("subject_inconsistent")
    if host_identity.scopes != configuration.required_scopes:
        _fail("scope_mismatch")
    if not set(configuration.required_scopes).issubset(host_identity.scopes):
        _fail("missing_required_scope")
    if host_identity.scopes != claims.scopes:
        _fail("scope_mismatch")
    observation = observe_untrusted_gateway_claims(assessment)
    if observation.authorization_header_accepted is not False:
        _fail("header_only_identity")
    if observation.structural_assessment_accepted_as_proof is not False:
        _fail("structural_jwt_assessment_not_principal")
    if observation.subject != host_identity.subject:
        _fail("subject_inconsistent")


def _confirm_public_deny(binding: NonproductionIdentityPolicyBinding) -> None:
    """Re-run the public evaluator. Do not copy any other decision onto the handoff."""

    session = binding.policy_session
    plan = session.route_plan
    matched = [step for step in plan.steps if step.step_id == binding.evaluated_step_id]
    if len(matched) != 1:
        _fail("wrong_invocation")
    step = matched[0]
    invocation = step.invocation
    if invocation.invocation_id != binding.invocation_id:
        _fail("wrong_invocation")
    server = binding.server_inputs
    _executions, turns, calls = server_read_budget(invocation.specialist)
    historical_window = None
    if step.historical_start_utc is not None and step.historical_end_utc is not None:
        historical_window = (step.historical_start_utc, step.historical_end_utc)
    envelope = MasterRuntimePolicyEnvelope(
        master_request_id=session.planning_context.master_request_id,
        planning_session_id=session.session_id,
        step_id=step.step_id,
        invocation_id=invocation.invocation_id,
        specialist=invocation.specialist,
        purpose=invocation.purpose,
        capability=step.capability,
        principal_ref=None,
        policy_revision=POLICY_REVISION,
        resource_scope=server.resource_id,
        region_scope=None,
        historical_window=historical_window,
        decision_target_scope=None,
        accepted_at_utc=server.accepted_at_utc,
        deadline_utc=server.deadline_utc,
        idempotency_key=server.idempotency_key,
        max_model_turns=turns,
        max_tool_calls=calls,
        correlation_id=session.planning_context.correlation_id,
    )
    confirmed = evaluate_master_runtime_policy(
        session,
        plan,
        step,
        invocation,
        server,
        envelope,
    )
    evaluation = binding.policy_evaluation
    if (
        confirmed.decision is not MasterRuntimePolicyDecision.DENY
        or evaluation.decision is not MasterRuntimePolicyDecision.DENY
    ):
        _fail("production_policy_result_must_deny")
    if (
        confirmed.authority_origin is not PolicyAuthorityOrigin.NOT_ESTABLISHED
        or evaluation.authority_origin is not PolicyAuthorityOrigin.NOT_ESTABLISHED
    ):
        _fail("principal_not_host_authenticated")
    if confirmed.principal_ref is not None or evaluation.principal_ref is not None:
        _fail("principal_not_host_authenticated")
    if confirmed.master_request_id != evaluation.master_request_id:
        _fail("master_request_mismatch")
    if confirmed.invocation_id != evaluation.invocation_id:
        _fail("wrong_invocation")
    if confirmed.policy_revision != POLICY_REVISION or evaluation.policy_revision != POLICY_REVISION:
        _fail("policy_revision_mismatch")
    if confirmed.allows_specialist_execution() is not False:
        _fail("policy_evaluation_is_not_a_permit")
    if evaluation.allows_specialist_execution() is not False:
        _fail("policy_evaluation_is_not_a_permit")
    if evaluation.grant_issued is not False or evaluation.permit_issued is not False:
        _fail("policy_evaluation_is_not_a_permit")
    if evaluation.execution_permitted is not False or confirmed.execution_permitted is not False:
        _fail("execution_permission_not_available")
    if (
        evaluation.execution_authority is not MasterRouteExecutionAuthority.DENIED
        or evaluation.production_authority is not MasterProductionAuthority.DENIED
        or evaluation.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED
    ):
        _fail("execution_authority_not_granted")


def _authorization_present(event: object) -> bool:
    if type(event) is not dict:
        return False
    headers = event.get("headers")
    if type(headers) is not dict:
        return False
    return any(type(key) is str and key.casefold() == "authorization" for key in headers)


def _classify_inputs(
    *,
    event: object,
    lambda_context: object,
    trusted: object,
    browser_ids: object,
    client_subject: object,
) -> tuple[Stage12IdentityInputRecord, ...]:
    rows = [
        Stage12IdentityInputRecord(
            "server_owned_gateway_manifest",
            Stage12IdentitySource.SERVER_OWNED_CONFIGURATION,
        ),
        Stage12IdentityInputRecord(
            "server_owned_identity_configuration",
            Stage12IdentitySource.SERVER_OWNED_CONFIGURATION,
        ),
        Stage12IdentityInputRecord(
            "http_api_event",
            Stage12IdentitySource.UNTRUSTED_GATEWAY_EVENT,
        ),
        Stage12IdentityInputRecord(
            "authorizer_jwt",
            Stage12IdentitySource.CLIENT_CLAIM,
        ),
    ]
    if _authorization_present(event):
        rows.append(
            Stage12IdentityInputRecord(
                "authorization_header",
                Stage12IdentitySource.CLIENT_CLAIM,
            )
        )
    if lambda_context is not None:
        rows.append(
            Stage12IdentityInputRecord(
                "lambda_context",
                Stage12IdentitySource.UNTRUSTED_GATEWAY_EVENT,
            )
        )
    if trusted is not None:
        rows.append(
            Stage12IdentityInputRecord(
                "trusted_flag",
                Stage12IdentitySource.CLIENT_CLAIM,
            )
        )
    if browser_ids is not None:
        rows.append(
            Stage12IdentityInputRecord(
                "browser_supplied_ids",
                Stage12IdentitySource.BROWSER_SUPPLIED_ID,
            )
        )
    if client_subject is not None:
        rows.append(
            Stage12IdentityInputRecord(
                "client_subject",
                Stage12IdentitySource.CLIENT_CLAIM,
            )
        )
    rows.append(
        Stage12IdentityInputRecord(
            "nonproduction_host_identity_input",
            Stage12IdentitySource.NONPRODUCTION_HOST_IDENTITY_INPUT,
        )
    )
    rows.append(
        Stage12IdentityInputRecord(
            "synthetic_principal",
            Stage12IdentitySource.SYNTHETIC_NONPRODUCTION_ADMISSION,
        )
    )
    return tuple(rows)


@dataclass(frozen=True)
class Stage12IdentityInputRecord:
    """One classified input. Neither flag can record production verification."""

    name: str
    source: Stage12IdentitySource
    accepted_as_production_authority: bool = False
    independently_verified: bool = False

    def __post_init__(self) -> None:
        if type(self.name) is not str or self.name == "":
            _fail("invalid_identity_material")
        if type(self.source) is not Stage12IdentitySource:
            _fail("invalid_identity_material")
        _closed(self.accepted_as_production_authority, False, "event_field_not_verified")
        _closed(self.independently_verified, False, "ingress_attestation_unresolved")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12PrincipalPolicyHandoff:
    """Identity and DENY policy for Agent B. Not a grant and not a production principal.

    ``planning_session_id`` is the planning-registry session. The policy
    evaluation's ``planning_session_id`` is a different label.
    ``policy_evaluation.principal_ref`` stays ``None``. ``principal_ref``
    on this handoff is the synthetic descriptor handle.
    """

    identity_assessment: MasterGatewayIdentityAssessment
    boundary_report: GatewayRuntimeBoundaryReport
    disabled_route_report: GatewayRuntimeBoundaryReport
    principal: ServerOwnedPrincipalDescriptor
    scope_binding: PrincipalScopeBinding
    policy_evaluation: MasterRuntimePolicyEvaluation
    recorded_deny_handoff: Sprint3CPrincipalPolicyHandoff
    master_request_id: str
    planning_session_id: str
    step_id: str
    invocation_id: str
    principal_ref: str
    policy_revision: str
    purpose: MasterPurpose
    accepted_at_utc: str
    deadline_utc: str
    correlation_id: str
    gateway_request_id: str
    issuer: str
    audience: str
    subject: str
    scopes: tuple[str, ...]
    route_key: str
    authorization_provenance: str
    issued_at_epoch: int
    not_before_epoch: int
    expires_at_epoch: int
    application_request_time_utc: str
    proof_id: str
    rejected_invocation_proofs: tuple[RejectedInvocationProof, ...]
    unsatisfied_issuance_control_ids: tuple[str, ...]
    production_principal: bool = False
    execution_permitted: bool = False
    grant_eligible: bool = False
    production_authorization_enabled: bool = False
    policy_decision: MasterRuntimePolicyDecision = MasterRuntimePolicyDecision.DENY
    authority_origin: PolicyAuthorityOrigin = PolicyAuthorityOrigin.NOT_ESTABLISHED
    verified_identity: bool = False
    route_enablement_permitted: bool = False
    limitations: tuple[Stage12IngressLimitation, ...] = STAGE12_INGRESS_LIMITATIONS
    schema_version: str = STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        _require_closed()
        if self._seal is not _BIND:
            _fail("public_constructor_not_production_principal")
        if self.schema_version != STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION:
            _fail("invalid_identity_input")
        if type(self.identity_assessment) is not MasterGatewayIdentityAssessment:
            _fail("invalid_assessment")
        if type(self.boundary_report) is not GatewayRuntimeBoundaryReport:
            _fail("invalid_report")
        if type(self.disabled_route_report) is not GatewayRuntimeBoundaryReport:
            _fail("invalid_report")
        if type(self.principal) is not ServerOwnedPrincipalDescriptor:
            _fail("synthetic_admission_not_production_principal")
        if type(self.scope_binding) is not PrincipalScopeBinding:
            _fail("scope_binding_not_a_principal")
        if self.scope_binding is not self.principal.scope:
            _fail("principal_descriptor_immutable")
        if type(self.policy_evaluation) is not MasterRuntimePolicyEvaluation:
            _fail("invalid_policy_evaluation")
        if type(self.recorded_deny_handoff) is not Sprint3CPrincipalPolicyHandoff:
            _fail("invalid_identity_binding")
        if self.principal.record_kind is not PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION:
            _fail("synthetic_admission_not_production_principal")
        _closed(self.principal.production_principal, False, "production_principal_not_issued")
        _closed(self.principal.execution_permitted, False, "execution_permission_not_available")
        _closed(self.scope_binding.production_scope_grant, False, "policy_evaluation_is_not_a_permit")
        _closed(self.production_principal, False, "production_principal_not_issued")
        _closed(self.execution_permitted, False, "execution_permission_not_available")
        _closed(self.grant_eligible, False, "policy_evaluation_is_not_a_permit")
        _closed(self.production_authorization_enabled, False, "production_issuance_unavailable")
        _closed(self.verified_identity, False, "verified_identity_not_established")
        _closed(self.route_enablement_permitted, False, "route_enablement_blocked")
        if self.policy_decision is not MasterRuntimePolicyDecision.DENY:
            _fail("production_policy_result_must_deny")
        if self.authority_origin is not PolicyAuthorityOrigin.NOT_ESTABLISHED:
            _fail("principal_not_host_authenticated")
        evaluation = self.policy_evaluation
        if evaluation.decision is not MasterRuntimePolicyDecision.DENY:
            _fail("production_policy_result_must_deny")
        if evaluation.authority_origin is not PolicyAuthorityOrigin.NOT_ESTABLISHED:
            _fail("principal_not_host_authenticated")
        if evaluation.principal_ref is not None:
            _fail("principal_not_host_authenticated")
        if evaluation.grant_issued is not False or evaluation.permit_issued is not False:
            _fail("policy_evaluation_is_not_a_permit")
        if self.recorded_deny_handoff.policy_evaluation is not evaluation:
            _fail("invalid_policy_evaluation")
        if self.recorded_deny_handoff.principal is not self.principal:
            _fail("principal_descriptor_immutable")
        if self.recorded_deny_handoff.grant_eligible is not False:
            _fail("policy_evaluation_is_not_a_permit")
        if self.recorded_deny_handoff.production_principal is not False:
            _fail("production_principal_not_issued")
        if self.principal_ref != self.principal.principal_ref:
            _fail("principal_descriptor_immutable")
        if self.principal_ref != self.recorded_deny_handoff.principal_ref:
            _fail("principal_descriptor_immutable")
        if self.principal_ref in {
            self.subject,
            self.gateway_request_id,
            self.master_request_id,
            self.planning_session_id,
            self.proof_id,
            self.correlation_id,
        }:
            _fail("matching_identifier_not_proof")
        if self.planning_session_id != self.principal.planning_session_id:
            _fail("cross_session_principal")
        if self.planning_session_id != self.recorded_deny_handoff.planning_session_id:
            _fail("cross_session_principal")
        if self.planning_session_id == evaluation.planning_session_id:
            _fail("matching_identifier_not_proof")
        if self.master_request_id != self.principal.master_request_id:
            _fail("confused_deputy")
        if self.master_request_id != evaluation.master_request_id:
            _fail("master_request_mismatch")
        if self.step_id != self.recorded_deny_handoff.step_id:
            _fail("wrong_invocation")
        if self.invocation_id != evaluation.invocation_id:
            _fail("wrong_invocation")
        if self.purpose is not self.principal.purpose:
            _fail("purpose_mismatch")
        if self.policy_revision != POLICY_REVISION:
            _fail("policy_revision_mismatch")
        if self.policy_revision != self.principal.policy_revision:
            _fail("policy_revision_mismatch")
        if self.policy_revision != evaluation.policy_revision:
            _fail("policy_revision_mismatch")
        if evaluation.accepted_at_utc != self.accepted_at_utc:
            _fail("invalid_policy_evaluation")
        if evaluation.deadline_utc != self.deadline_utc:
            _fail("invalid_policy_evaluation")
        if self.correlation_id != self.principal.correlation_id:
            _fail("confused_deputy")
        if self.correlation_id != evaluation.correlation_id:
            _fail("confused_deputy")
        if self.gateway_request_id != self.scope_binding.gateway_request_id:
            _fail("request_identity_mismatch")
        if self.issuer != self.principal.issuer or self.audience != self.principal.audience:
            _fail("principal_descriptor_immutable")
        if self.subject != self.principal.subject or self.scopes != self.principal.scopes:
            _fail("principal_descriptor_immutable")
        if self.route_key != REQUIRED_ROUTE_KEY or self.route_key != self.principal.route_key:
            _fail("unexpected_route")
        if self.authorization_provenance != self.principal.authorization_provenance:
            _fail("provenance_mismatch")
        if self.proof_id != self.principal.proof_id:
            _fail("principal_descriptor_immutable")
        if (
            self.issued_at_epoch != self.principal.accepted_at_epoch
            or self.not_before_epoch != self.principal.not_before_epoch
            or self.expires_at_epoch != self.principal.expires_at_epoch
        ):
            _fail("lifetime_mismatch")
        if type(self.application_request_time_utc) is not str:
            _fail("invalid_application_request_time")
        if self.application_request_time_utc != self.principal.application_request_time_utc:
            _fail("invalid_application_request_time")
        if self.identity_assessment.authorizer_claims.issuer != self.issuer:
            _fail("issuer_mismatch")
        if self.identity_assessment.authorizer_claims.audience != self.audience:
            _fail("audience_substitution")
        if self.identity_assessment.authorizer_claims.subject != self.subject:
            _fail("subject_inconsistent")
        if self.identity_assessment.production_authenticated is not False:
            _fail("application_principal_not_issued")
        if self.identity_assessment.execution_permitted is not False:
            _fail("execution_permission_not_available")
        if self.rejected_invocation_proofs != self.boundary_report.rejected_proofs:
            _fail("invalid_report")
        if self.unsatisfied_issuance_control_ids != ISSUANCE_CONTROL_IDS:
            _fail("issuance_control_not_satisfied")
        if any(control.satisfied for control in self.boundary_report.issuance_controls):
            _fail("issuance_control_not_satisfied")
        if (
            ConfigurationDenialReason.ROUTE_DISABLED_BY_DEFAULT
            not in self.disabled_route_report.denial_reasons
        ):
            _fail("production_issuance_unavailable")
        if self.disabled_route_report.allows_production_issuance() is not False:
            _fail("production_issuance_unavailable")
        if self.limitations != STAGE12_INGRESS_LIMITATIONS:
            _fail("invalid_identity_input")

    def __bool__(self) -> bool:
        return False

    def __copy__(self) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    def __deepcopy__(self, memo: object) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    def __reduce__(self) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    def agent_b_identity_fields(self) -> dict[str, object]:
        """Fields shared with the existing DENY identity binding. Not a grant."""

        return {
            "master_request_id": self.master_request_id,
            "planning_session_id": self.planning_session_id,
            "step_id": self.step_id,
            "invocation_id": self.invocation_id,
            "principal_ref": self.principal_ref,
            "policy_revision": self.policy_revision,
            "purpose": self.purpose,
            "accepted_at_utc": self.accepted_at_utc,
            "deadline_utc": self.deadline_utc,
            "policy_decision": self.policy_decision.value,
            "authority_origin": self.authority_origin.value,
            "production_principal": False,
            "record_kind": self.principal.record_kind.value,
            "verified_identity": False,
            "integration_owner_binding": False,
        }


@dataclass(frozen=True)
class Stage12IngressPrincipalResult:
    """Nonproduction ingress result. Truth value is not execution permission."""

    handoff: Stage12PrincipalPolicyHandoff
    sprint3c_result: Sprint3CIngressPrincipalResult
    classified_inputs: tuple[Stage12IdentityInputRecord, ...]
    production_principal_issued: bool = False
    production_authorization_enabled: bool = False
    grant_eligible: bool = False
    independently_verified_identity: bool = False
    route_enablement_permitted: bool = False
    schema_version: str = STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        _require_closed()
        if self._seal is not _BIND:
            _fail("public_constructor_not_production_principal")
        if self.schema_version != STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION:
            _fail("invalid_identity_input")
        if type(self.handoff) is not Stage12PrincipalPolicyHandoff:
            _fail("invalid_policy_evaluation")
        if type(self.sprint3c_result) is not Sprint3CIngressPrincipalResult:
            _fail("invalid_identity_binding")
        if self.sprint3c_result.agent_b_handoff() is not self.handoff.recorded_deny_handoff:
            _fail("invalid_identity_binding")
        _closed(self.production_principal_issued, False, "production_principal_not_issued")
        _closed(self.production_authorization_enabled, False, "production_issuance_unavailable")
        _closed(self.grant_eligible, False, "policy_evaluation_is_not_a_permit")
        _closed(self.independently_verified_identity, False, "ingress_attestation_unresolved")
        _closed(self.route_enablement_permitted, False, "route_enablement_blocked")
        if type(self.classified_inputs) is not tuple or not self.classified_inputs:
            _fail("invalid_identity_material")
        for record in self.classified_inputs:
            if type(record) is not Stage12IdentityInputRecord:
                _fail("invalid_identity_material")
            if record.accepted_as_production_authority is not False:
                _fail("event_field_not_verified")
            if record.independently_verified is not False:
                _fail("ingress_attestation_unresolved")
        if self.handoff.principal.production_principal is not False:
            _fail("production_principal_not_issued")
        if self.handoff.policy_evaluation.decision is not MasterRuntimePolicyDecision.DENY:
            _fail("production_policy_result_must_deny")

    def __bool__(self) -> bool:
        return False

    def __copy__(self) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    def __deepcopy__(self, memo: object) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    def __reduce__(self) -> object:
        _fail("copied_principal_not_accepted")
        raise AssertionError("unreachable")

    @property
    def principal(self) -> ServerOwnedPrincipalDescriptor:
        return self.handoff.principal

    @property
    def scope_binding(self) -> PrincipalScopeBinding:
        return self.handoff.scope_binding

    @property
    def policy_evaluation(self) -> MasterRuntimePolicyEvaluation:
        return self.handoff.policy_evaluation

    @property
    def identity_assessment(self) -> MasterGatewayIdentityAssessment:
        return self.handoff.identity_assessment

    @property
    def boundary_report(self) -> GatewayRuntimeBoundaryReport:
        return self.handoff.boundary_report

    @property
    def disabled_route_report(self) -> GatewayRuntimeBoundaryReport:
        return self.handoff.disabled_route_report

    @property
    def principal_ref(self) -> str:
        return self.handoff.principal_ref

    @property
    def recorded_deny_handoff(self) -> Sprint3CPrincipalPolicyHandoff:
        """Existing DENY handoff. A consumer may record it. It is not a grant."""

        return self.handoff.recorded_deny_handoff

    def agent_b_handoff(self) -> Stage12PrincipalPolicyHandoff:
        """Return the sealed Stage 12 identity. Not a production principal."""

        return self.handoff


def _handoff_from_inner(
    inner: Sprint3CIngressPrincipalResult,
) -> Stage12PrincipalPolicyHandoff:
    recorded = inner.agent_b_handoff()
    principal = recorded.principal
    scope = principal.scope
    if type(principal.application_request_time_utc) is not str:
        _fail("invalid_application_request_time")
    return Stage12PrincipalPolicyHandoff(
        identity_assessment=inner.identity_assessment,
        boundary_report=inner.boundary_report,
        disabled_route_report=inner.disabled_route_report,
        principal=principal,
        scope_binding=scope,
        policy_evaluation=recorded.policy_evaluation,
        recorded_deny_handoff=recorded,
        master_request_id=recorded.master_request_id,
        planning_session_id=recorded.planning_session_id,
        step_id=recorded.step_id,
        invocation_id=recorded.invocation_id,
        principal_ref=recorded.principal_ref,
        policy_revision=recorded.policy_revision,
        purpose=recorded.purpose,
        accepted_at_utc=recorded.accepted_at_utc,
        deadline_utc=recorded.deadline_utc,
        correlation_id=principal.correlation_id,
        gateway_request_id=scope.gateway_request_id,
        issuer=principal.issuer,
        audience=principal.audience,
        subject=principal.subject,
        scopes=principal.scopes,
        route_key=principal.route_key,
        authorization_provenance=principal.authorization_provenance,
        issued_at_epoch=principal.accepted_at_epoch,
        not_before_epoch=principal.not_before_epoch,
        expires_at_epoch=principal.expires_at_epoch,
        application_request_time_utc=principal.application_request_time_utc,
        proof_id=principal.proof_id,
        rejected_invocation_proofs=inner.boundary_report.rejected_proofs,
        unsatisfied_issuance_control_ids=ISSUANCE_CONTROL_IDS,
        production_principal=False,
        execution_permitted=False,
        grant_eligible=False,
        production_authorization_enabled=False,
        policy_decision=MasterRuntimePolicyDecision.DENY,
        authority_origin=PolicyAuthorityOrigin.NOT_ESTABLISHED,
        verified_identity=False,
        route_enablement_permitted=False,
        _seal=_BIND,
    )


class Stage12IngressPrincipalPort:
    """In-process Stage 12 seam. A seal string cannot open it."""

    __slots__ = ("_configuration", "_inner")

    def __init__(
        self,
        configuration: object,
        *,
        authorization_provenance: object,
        seal: object,
    ) -> None:
        _require_closed()
        if type(seal) is not NonproductionContractSeal:
            if type(seal) is str or type(seal) is bool or seal is None:
                _fail("environment_not_principal_authority")
            _fail("nonproduction_seal_required")
        if type(configuration) is not MasterGatewayIdentityConfiguration:
            _fail("configuration_not_taken_from_request")
        if configuration.route_key != REQUIRED_ROUTE_KEY:
            _fail("unexpected_route")
        self._configuration = configuration
        self._inner = open_sprint3c_ingress_principal_port(
            configuration,
            authorization_provenance=authorization_provenance,
            seal=seal,
        )

    def __bool__(self) -> bool:
        return False

    def __copy__(self) -> object:
        _fail("proof_port_not_copyable")
        raise AssertionError("unreachable")

    def __deepcopy__(self, memo: object) -> object:
        _fail("proof_port_not_copyable")
        raise AssertionError("unreachable")

    def evaluate(
        self,
        *,
        manifest: object,
        event: object,
        host_identity: object,
        registry: object,
        planning_record: object,
        invocation: object,
        server: object,
        evaluation_epoch: object,
        operator_controls: object = None,
        lambda_context: object = None,
        trusted: object = None,
        claimed_principal: object = None,
        browser_ids: object = None,
        client_subject: object = None,
        policy_step: object = None,
        policy_invocation: object = None,
        envelope_overrides: object = None,
    ) -> Stage12IngressPrincipalResult:
        """Bind one sealed host input to a synthetic principal and a DENY policy.

        Gateway fields, browser ids, and client claims are classified and
        then ignored as authority. Production issuance stays closed.
        """

        return self._evaluate(
            self._inner.evaluate,
            manifest=manifest,
            event=event,
            host_identity=host_identity,
            registry=registry,
            planning_record=planning_record,
            invocation=invocation,
            server=server,
            evaluation_epoch=evaluation_epoch,
            operator_controls=operator_controls,
            lambda_context=lambda_context,
            trusted=trusted,
            claimed_principal=claimed_principal,
            browser_ids=browser_ids,
            client_subject=client_subject,
            policy_step=policy_step,
            policy_invocation=policy_invocation,
            envelope_overrides=envelope_overrides,
            retained=False,
        )

    def evaluate_retained_member(
        self,
        *,
        manifest: object,
        event: object,
        host_identity: object,
        registry: object,
        planning_record: object,
        invocation: object,
        server: object,
        evaluation_epoch: object,
        operator_controls: object = None,
        lambda_context: object = None,
        trusted: object = None,
        claimed_principal: object = None,
        browser_ids: object = None,
        client_subject: object = None,
        policy_step: object = None,
        policy_invocation: object = None,
        envelope_overrides: object = None,
    ) -> Stage12IngressPrincipalResult:
        """Admit one retained plan member. Legacy ``evaluate`` stays one invocation.

        Keeps the same-request, browser-id, client-subject, and public DENY
        checks, then calls ``Sprint3CIngressPrincipalPort.evaluate_retained_member``.
        """

        return self._evaluate(
            self._inner.evaluate_retained_member,
            manifest=manifest,
            event=event,
            host_identity=host_identity,
            registry=registry,
            planning_record=planning_record,
            invocation=invocation,
            server=server,
            evaluation_epoch=evaluation_epoch,
            operator_controls=operator_controls,
            lambda_context=lambda_context,
            trusted=trusted,
            claimed_principal=claimed_principal,
            browser_ids=browser_ids,
            client_subject=client_subject,
            policy_step=policy_step,
            policy_invocation=policy_invocation,
            envelope_overrides=envelope_overrides,
            retained=True,
        )

    def _evaluate(
        self,
        evaluate_member,
        *,
        manifest: object,
        event: object,
        host_identity: object,
        registry: object,
        planning_record: object,
        invocation: object,
        server: object,
        evaluation_epoch: object,
        operator_controls: object = None,
        lambda_context: object = None,
        trusted: object = None,
        claimed_principal: object = None,
        browser_ids: object = None,
        client_subject: object = None,
        policy_step: object = None,
        policy_invocation: object = None,
        envelope_overrides: object = None,
        retained: bool,
    ) -> Stage12IngressPrincipalResult:
        """Shared Stage 12 checks. ``retained`` selects the membership gate."""

        _require_closed()
        if claimed_principal is not None:
            reject_claimed_principal(claimed_principal)
        host = _require_host_identity(host_identity)
        if type(manifest) is not ServerOwnedGatewayManifest:
            if type(manifest) is dict:
                _fail("configuration_not_taken_from_request")
            _fail("manifest_not_server_owned")
        if type(event) is not dict:
            _fail("invalid_event")
        if operator_controls is not None and type(operator_controls) is dict:
            _fail("event_field_not_verified")
        _reject_browser_ids(browser_ids)
        if retained:
            _require_retained_member(registry, planning_record, invocation)
        _require_same_request(host, registry, planning_record, invocation)
        disabled_manifest = current_disabled_route_manifest(name_prefix=manifest.name_prefix)
        if disabled_manifest.enable_ai_query_route is not False:
            _fail("production_issuance_unavailable")
        boundary_report = assess_gateway_runtime_boundary(
            manifest,
            event,
            lambda_context=lambda_context,
            trusted=trusted,
        )
        disabled_report = assess_gateway_runtime_boundary(
            disabled_manifest,
            event,
            lambda_context=lambda_context,
            trusted=trusted,
        )
        _require_untrusted_proofs(
            boundary_report,
            event,
            lambda_context=lambda_context,
            trusted=trusted,
        )
        if disabled_report.configuration_decision is not ConfigurationRestrictionDecision.DENIED:
            _fail("production_issuance_unavailable")
        if ConfigurationDenialReason.ROUTE_DISABLED_BY_DEFAULT not in disabled_report.denial_reasons:
            _fail("production_issuance_unavailable")
        if any(control.satisfied for control in disabled_report.issuance_controls):
            _fail("issuance_control_not_satisfied")
        assessment = assess_master_gateway_identity(
            event,
            self._configuration,
            evaluation_epoch=evaluation_epoch,
        )
        _require_identity_agreement(host, self._configuration, assessment)
        _reject_client_subject(client_subject, assessment.authorizer_claims.subject)
        inner = evaluate_member(
            manifest=manifest,
            event=event,
            host_identity=host,
            registry=registry,
            planning_record=planning_record,
            invocation=invocation,
            server=server,
            evaluation_epoch=evaluation_epoch,
            operator_controls=operator_controls,
            lambda_context=lambda_context,
            trusted=trusted,
            policy_step=policy_step,
            policy_invocation=policy_invocation,
            envelope_overrides=envelope_overrides,
        )
        if inner.identity_assessment.authorizer_claims.subject != host.subject:
            _fail("subject_inconsistent")
        if inner.policy_evaluation.principal_ref is not None:
            _fail("principal_not_host_authenticated")
        if inner.policy_evaluation.decision is not MasterRuntimePolicyDecision.DENY:
            _fail("production_policy_result_must_deny")
        if inner.principal.record_kind is not PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION:
            _fail("synthetic_admission_not_production_principal")
        if inner.principal.production_principal is not False:
            _fail("production_principal_not_issued")
        if inner.principal.execution_permitted is not False:
            _fail("execution_permission_not_available")
        if inner.grant_eligible is not False or inner.production_principal_issued is not False:
            _fail("policy_evaluation_is_not_a_permit")
        _confirm_public_deny(inner.binding)
        if route_enablement_permitted() is not False:
            _fail("route_enablement_blocked")
        return Stage12IngressPrincipalResult(
            handoff=_handoff_from_inner(inner),
            sprint3c_result=inner,
            classified_inputs=_classify_inputs(
                event=event,
                lambda_context=lambda_context,
                trusted=trusted,
                browser_ids=browser_ids,
                client_subject=client_subject,
            ),
            production_principal_issued=False,
            production_authorization_enabled=False,
            grant_eligible=False,
            independently_verified_identity=False,
            route_enablement_permitted=False,
            _seal=_BIND,
        )

    def present_again(self, result: object) -> None:
        """Present the same synthetic admission again. The proof port rejects it."""

        _require_closed()
        if type(result) is not Stage12IngressPrincipalResult:
            _fail("copied_principal_not_accepted")
        self._inner.present_again(result.sprint3c_result)


def open_stage12_ingress_principal_port(
    configuration: object,
    *,
    authorization_provenance: object,
    seal: object,
) -> Stage12IngressPrincipalPort:
    """Open the Stage 12 seam. ``seal`` must be minted in-process."""

    return Stage12IngressPrincipalPort(
        configuration,
        authorization_provenance=authorization_provenance,
        seal=seal,
    )


def issue_stage12_production_principal(*candidates: object, **kwargs: object) -> None:
    """Reject production principal issuance. Arguments cannot open it."""

    _require_closed()
    issue_production_application_principal(*candidates, **kwargs)


def mint_stage12_production_principal(*candidates: object, **kwargs: object) -> None:
    """Reject production minting. The Sprint 3C issuer stays closed."""

    _require_closed()
    mint_sprint3c_production_principal(*candidates, **kwargs)


__all__ = [
    "STAGE12_GRANT_ISSUANCE_ENABLED",
    "STAGE12_INGRESS_ATTESTATION_AVAILABLE",
    "STAGE12_INGRESS_LIMITATIONS",
    "STAGE12_INGRESS_PRINCIPAL_SCHEMA_VERSION",
    "STAGE12_PRODUCTION_AUTHORIZATION_ENABLED",
    "STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED",
    "Stage12IdentityInputRecord",
    "Stage12IdentitySource",
    "Stage12IngressLimitation",
    "Stage12IngressPrincipalPort",
    "Stage12IngressPrincipalResult",
    "Stage12PrincipalPolicyHandoff",
    "issue_stage12_production_principal",
    "mint_stage12_production_principal",
    "open_stage12_ingress_principal_port",
]
