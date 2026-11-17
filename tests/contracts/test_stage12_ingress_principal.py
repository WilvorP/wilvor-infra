"""Stage 12 ingress principal and runtime-policy contracts.

Forged gateway material, browser ids, client claims, and an injected
synthetic principal stay non-production. Public policy evaluation stays
DENY. No test calls AWS or a model.
"""

from __future__ import annotations

import ast
import copy
import os
from pathlib import Path

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.master_application_principal import (
    IndependentlyHostAuthenticatedIdentityInput,
    PrincipalRecordKind,
    ServerOwnedPrincipalDescriptor,
    issue_production_application_principal,
    mint_nonproduction_contract_seal,
)
from wilvor_ai.master_contracts import MasterPurpose, MasterRequirement, MasterSpecialist
from wilvor_ai.master_execution_grants import issue_production_execution_grant
from wilvor_ai.master_gateway_identity import (
    MasterGatewayIdentityConfiguration,
    issue_application_principal,
)
from wilvor_ai.master_gateway_runtime_boundary import (
    ISSUANCE_CONTROL_IDS,
    ConfigurationDenialReason,
    ConfigurationRestrictionDecision,
    RejectedInvocationProof,
    current_disabled_route_manifest,
    expected_execution_arn,
    expected_invoke_arn,
    expected_source_arn,
)
from wilvor_ai.master_gateway_runtime_boundary import InvokePermissionStatement
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.master_read_resource_guard import ReadOperation, server_read_budget
from wilvor_ai.master_routing import (
    MasterPlanningContext,
    MasterProposedCapability,
    MasterProposedStep,
    MasterRouteProposal,
    MasterRouteTemporalIntent,
)
from wilvor_ai.master_runtime_policy import (
    POLICY_REVISION,
    MasterRuntimePolicyDecision,
    MasterRuntimePolicyDenialReason,
    MasterRuntimePolicyEnvelope,
    PolicyAuthorityOrigin,
    TargetObligationKind,
    evaluate_master_runtime_policy,
    promote_policy_evaluation_to_permit,
)
from wilvor_ai.sprint3c_grant_ledger import (
    Sprint3CIdentityBinding,
    bind_recorded_deny_identity,
)
from wilvor_ai.sprint3c_ingress_principal import mint_sprint3c_production_principal
from wilvor_ai.sprint3d_auth_grants import route_enablement_permitted
from wilvor_ai.sprint5_copilot_host import Sprint5VerifiedPrincipal
from wilvor_ai.sprint5_identity import (
    Sprint5HostOwnedIdentities,
    Sprint5UntrustedClientLabels,
    mint_host_owned_identities,
)
from wilvor_ai.stage12_ingress_principal import (
    STAGE12_GRANT_ISSUANCE_ENABLED,
    STAGE12_INGRESS_ATTESTATION_AVAILABLE,
    STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
    STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
    Stage12IdentitySource,
    Stage12IngressPrincipalResult,
    Stage12PrincipalPolicyHandoff,
    issue_stage12_production_principal,
    mint_stage12_production_principal,
    open_stage12_ingress_principal_port,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE = (
    REPO_ROOT
    / "functions"
    / "shared"
    / "wilvor_ai"
    / "stage12_ingress_principal.py"
)

EVALUATION_EPOCH = 1_767_225_600
ISSUED_AT = EVALUATION_EPOCH - 30
NOT_BEFORE = EVALUATION_EPOCH - 10
EXPIRES_AT = EVALUATION_EPOCH + 300
MISLEADING_TIME_EPOCH_MS = 1_700_000_000_000
ISSUER = "https://idp.wilvor.test/realms/ops"
OTHER_ISSUER = "https://issuer.other.example/realms/ops"
AUDIENCE = "wilvor-master-ai"
OTHER_AUDIENCE = "wilvor-other-ai"
SUBJECT = "subject-stage12-1"
OTHER_SUBJECT = "subject-stage12-2"
SCOPE = "wilvor.ai.query"
ESCALATED_SCOPE = "wilvor.ai.admin"
ROUTE_KEY = "POST /ai/query"
MASTER_REQUEST = "master-req-stage12-1"
OTHER_REQUEST = "master-req-stage12-2"
CORRELATION = "corr-stage12-1"
OTHER_CORRELATION = "corr-stage12-2"
GATEWAY_REQUEST = "gw-req-stage12-1"
PROOF_ID = "proof-stage12-1"
PROVENANCE = "wilvor-host-stage12-nonproduction"
APPLICATION_TIME = "2026-01-15T00:00:00Z"
ACCEPTED = "2026-01-15T00:00:00Z"
DEADLINE = "2026-01-15T00:05:00Z"
IDEMPOTENCY = "idem-stage12-1"
TEXT = "Which aircraft are currently affected by hazards?"
ACCOUNT = "123456789012"
FORGED_ACCOUNT = "999999999999"
API_ID = "abc123def0"
REGION = "us-west-1"
PARTITION = "aws"
NAME_PREFIX = "wilvor-dev"
FUNCTION_ARN = f"arn:{PARTITION}:lambda:{REGION}:{ACCOUNT}:function:wilvor-ai-query"
LOG_GROUP = "/aws/lambda/wilvor-ai-query"
FORGED_HEADER = "Bearer forged-header.not-a-subject"
Reason = MasterRuntimePolicyDenialReason


class _DirectInvokeContext:
    """Stand-in for a Lambda context object. Not an invoke attestation."""

    function_name = "wilvor-ai-query"
    aws_request_id = "direct-invoke-not-gateway"
    invoked_function_arn = FUNCTION_ARN


def _configuration() -> MasterGatewayIdentityConfiguration:
    return MasterGatewayIdentityConfiguration(
        issuer=ISSUER,
        audience=AUDIENCE,
        required_scopes=(SCOPE,),
        method="POST",
        raw_path="/ai/query",
        route_key=ROUTE_KEY,
    )


def _manifest():
    source = expected_source_arn(
        expected_execution_arn(PARTITION, REGION, ACCOUNT, API_ID),
        "$default",
    )
    return _manifest_type()(
        enable_ai_query_route=True,
        name_prefix=NAME_PREFIX,
        partition=PARTITION,
        region=REGION,
        account_id=ACCOUNT,
        api_id=API_ID,
        stage_name="$default",
        route_key=ROUTE_KEY,
        issuer=ISSUER,
        audiences=(AUDIENCE,),
        required_scopes=(SCOPE,),
        authorizer_issuer=ISSUER,
        authorizer_audiences=(AUDIENCE,),
        authorizer_type="JWT",
        authorization_type="JWT",
        identity_source="$request.header.Authorization",
        function_arn=FUNCTION_ARN,
        invoke_arn=expected_invoke_arn(FUNCTION_ARN),
        integration_type="AWS_PROXY",
        integration_method="POST",
        payload_format_version="2.0",
        invoke_permissions=(
            InvokePermissionStatement(
                statement_id="AllowApiGatewayInvokeAiQuery",
                action="lambda:InvokeFunction",
                principal="apigateway.amazonaws.com",
                source_arn=source,
                function_arn=FUNCTION_ARN,
                qualifier="",
            ),
        ),
        identity_policy_invoke_principals=(),
        additional_invoke_sources=(),
        function_url_enabled=False,
        ai_log_group_name=LOG_GROUP,
    )


def _manifest_type():
    from wilvor_ai.master_gateway_runtime_boundary import ServerOwnedGatewayManifest

    return ServerOwnedGatewayManifest


def _event(**overrides: object) -> dict[str, object]:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": SUBJECT,
        "exp": str(EXPIRES_AT),
        "iat": str(ISSUED_AT),
        "nbf": str(NOT_BEFORE),
        "scope": SCOPE,
    }
    scopes = [SCOPE]
    route_key = ROUTE_KEY
    raw_path = "/ai/query"
    claim_overrides = overrides.pop("claims", {})
    scope_overrides = overrides.pop("scopes", None)
    if type(claim_overrides) is dict:
        claims.update(claim_overrides)
    if scope_overrides is not None:
        scopes = list(scope_overrides)  # type: ignore[arg-type]
        claims["scope"] = " ".join(scopes)
    if "route_key" in overrides:
        route_key = str(overrides.pop("route_key"))
        raw_path = route_key.split(" ", 1)[1]
    event: dict[str, object] = {
        "version": "2.0",
        "routeKey": route_key,
        "rawPath": raw_path,
        "rawQueryString": "",
        "headers": {"authorization": FORGED_HEADER},
        "requestContext": {
            "accountId": FORGED_ACCOUNT,
            "apiId": "zzzzzzzzzz",
            "authorizer": {"jwt": {"claims": claims, "scopes": scopes}},
            "http": {"method": "POST", "path": raw_path, "protocol": "HTTP/1.1"},
            "requestId": GATEWAY_REQUEST,
            "routeKey": route_key,
            "stage": "prod",
            "timeEpoch": MISLEADING_TIME_EPOCH_MS,
        },
        "isBase64Encoded": False,
    }
    event.update(overrides)
    return event


def _plan():
    capability = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
    proposal = MasterRouteProposal(
        user_text=TEXT,
        capabilities=(MasterProposedCapability(capability, MasterRequirement.REQUIRED),),
        steps=(
            MasterProposedStep(
                step_id="live-1",
                specialist=MasterSpecialist.LIVE_OPS,
                purpose=MasterPurpose.ANSWER,
                requirement=MasterRequirement.REQUIRED,
                capability=capability,
                temporal_intent=MasterRouteTemporalIntent.CURRENT,
            ),
        ),
    )
    context = MasterPlanningContext(
        master_request_id=MASTER_REQUEST,
        correlation_id=CORRELATION,
        application_request_time_utc=APPLICATION_TIME,
        canonical_user_text=TEXT,
    )
    registry = MasterPlanningSessionRegistry()
    record = registry.open_session(proposal, context)
    plan = registry.plan_for(record)
    return registry, record, context, plan, plan.steps[0].invocation


def _host(record, **overrides: object) -> IndependentlyHostAuthenticatedIdentityInput:
    values: dict[str, object] = {
        "issuer": ISSUER,
        "audience": AUDIENCE,
        "subject": SUBJECT,
        "scopes": (SCOPE,),
        "gateway_request_id": GATEWAY_REQUEST,
        "master_request_id": MASTER_REQUEST,
        "planning_session_id": record.session_id,
        "correlation_id": CORRELATION,
        "method": "POST",
        "raw_path": "/ai/query",
        "route_key": ROUTE_KEY,
        "purpose": MasterPurpose.ANSWER,
        "policy_revision": POLICY_REVISION,
        "authorization_provenance": PROVENANCE,
        "proof_id": PROOF_ID,
        "issued_at_epoch": ISSUED_AT,
        "not_before_epoch": NOT_BEFORE,
        "expires_at_epoch": EXPIRES_AT,
        "application_request_time_utc": APPLICATION_TIME,
    }
    values.update(overrides)
    return IndependentlyHostAuthenticatedIdentityInput(**values)  # type: ignore[arg-type]


def _server(**overrides: object):
    values: dict[str, object] = {
        "evaluation_utc": ACCEPTED,
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "executions_used": 0,
        "model_turns_used": 0,
        "tool_calls_used": 0,
        "cancelled": False,
        "region_codes": frozenset(),
        "tool_name": "get_aircraft_operational_context",
        "resource_id": "aircraft",
        "operation": ReadOperation.GET_ITEM,
        "arguments": (("aircraft_id", "N123"),),
        "target_kind": TargetObligationKind.NOT_APPLICABLE,
        "target_id": None,
        "idempotency_key": IDEMPOTENCY,
    }
    values.update(overrides)
    from wilvor_ai.master_runtime_policy import seal_server_policy_inputs

    return seal_server_policy_inputs(**values)  # type: ignore[arg-type]


def _port():
    return open_stage12_ingress_principal_port(
        _configuration(),
        authorization_provenance=PROVENANCE,
        seal=mint_nonproduction_contract_seal(),
    )


def _errors(func: object) -> tuple[str, ...]:
    with pytest.raises(ContractValidationError) as caught:
        func()  # type: ignore[operator]
    return caught.value.errors


def _evaluate(port, registry, record, invocation, **overrides: object):
    values: dict[str, object] = {
        "manifest": _manifest(),
        "event": _event(),
        "host_identity": _host(record),
        "registry": registry,
        "planning_record": record,
        "invocation": invocation,
        "server": _server(),
        "evaluation_epoch": EVALUATION_EPOCH,
        "lambda_context": _DirectInvokeContext(),
        "trusted": True,
    }
    values.update(overrides)
    return port.evaluate(**values)  # type: ignore[arg-type]


def test_nonproduction_contract_evaluation_preserves_identity_and_denies():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(_port(), registry, record, invocation)
    handoff = result.agent_b_handoff()
    evaluation = result.policy_evaluation
    recorded = bind_recorded_deny_identity(result.recorded_deny_handoff)
    fields = handoff.agent_b_identity_fields()

    assert result.independently_verified_identity is False
    assert result.production_principal_issued is False
    assert result.grant_eligible is False
    assert result.route_enablement_permitted is False
    assert handoff.production_authorization_enabled is False
    assert handoff.verified_identity is False
    assert result.principal.record_kind is PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION
    assert result.principal.production_principal is False
    assert result.principal.execution_permitted is False
    assert result.scope_binding.production_scope_grant is False
    assert result.scope_binding is result.principal.scope
    assert evaluation.decision is MasterRuntimePolicyDecision.DENY
    assert evaluation.authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
    assert evaluation.principal_ref is None
    assert Reason.PRINCIPAL_NOT_HOST_AUTHENTICATED in evaluation.denial_reasons
    assert evaluation.allows_specialist_execution() is False
    assert evaluation.grant_issued is False
    assert evaluation.permit_issued is False
    assert handoff.principal_ref == result.principal_ref
    assert handoff.principal_ref != SUBJECT
    assert handoff.principal_ref != FORGED_ACCOUNT
    assert handoff.planning_session_id == record.session_id
    assert handoff.planning_session_id != evaluation.planning_session_id
    assert handoff.master_request_id == MASTER_REQUEST
    assert handoff.master_request_id == invocation.master_request_id
    assert handoff.step_id == "live-1"
    assert handoff.invocation_id == invocation.invocation_id
    assert handoff.purpose is MasterPurpose.ANSWER
    assert handoff.policy_revision == POLICY_REVISION
    assert handoff.accepted_at_utc == ACCEPTED
    assert handoff.deadline_utc == DEADLINE
    assert handoff.correlation_id == CORRELATION
    assert handoff.gateway_request_id == GATEWAY_REQUEST
    assert handoff.issuer == ISSUER
    assert handoff.audience == AUDIENCE
    assert handoff.subject == SUBJECT
    assert handoff.scopes == (SCOPE,)
    assert handoff.route_key == ROUTE_KEY
    assert handoff.authorization_provenance == PROVENANCE
    assert handoff.issued_at_epoch == ISSUED_AT
    assert handoff.not_before_epoch == NOT_BEFORE
    assert handoff.expires_at_epoch == EXPIRES_AT
    assert handoff.application_request_time_utc == APPLICATION_TIME
    assert handoff.proof_id == PROOF_ID
    assert handoff.identity_assessment.production_authenticated is False
    assert handoff.identity_assessment.raw_authorization.accepted_as_authentication is False
    assert handoff.identity_assessment.raw_authorization.payload_decoded is False
    assert recorded.verified_identity is False
    assert recorded.production_principal is False
    assert recorded.policy_decision == "DENY"
    assert recorded.authority_origin == "NOT_ESTABLISHED"
    assert recorded.principal_ref == handoff.principal_ref
    assert Sprint3CIdentityBinding(**fields).principal_ref == recorded.principal_ref  # type: ignore[arg-type]
    assert bool(result) is False
    assert bool(handoff) is False
    sources = {item.name: item.source for item in result.classified_inputs}
    assert sources["http_api_event"] is Stage12IdentitySource.UNTRUSTED_GATEWAY_EVENT
    assert sources["authorizer_jwt"] is Stage12IdentitySource.CLIENT_CLAIM
    assert sources["authorization_header"] is Stage12IdentitySource.CLIENT_CLAIM
    assert sources["lambda_context"] is Stage12IdentitySource.UNTRUSTED_GATEWAY_EVENT
    assert sources["trusted_flag"] is Stage12IdentitySource.CLIENT_CLAIM
    assert sources["nonproduction_host_identity_input"] is (
        Stage12IdentitySource.NONPRODUCTION_HOST_IDENTITY_INPUT
    )
    assert all(item.independently_verified is False for item in result.classified_inputs)
    assert all(item.accepted_as_production_authority is False for item in result.classified_inputs)


def test_forged_gateway_identity_does_not_change_principal_ref():
    registry, record, _context, _plan_object, invocation = _plan()
    port = _port()
    result = _evaluate(port, registry, record, invocation)
    principal_ref = result.principal_ref

    assert RejectedInvocationProof.REQUEST_CONTEXT in result.boundary_report.rejected_proofs
    assert RejectedInvocationProof.JWT_LOOKING_MATERIAL in result.boundary_report.rejected_proofs
    assert RejectedInvocationProof.AUTHORIZATION_HEADER in result.boundary_report.rejected_proofs
    assert RejectedInvocationProof.FORGED_HTTP_API_EVENT in result.boundary_report.rejected_proofs
    assert result.boundary_report.event_accepted_as_invocation_source is False
    assert result.policy_evaluation.principal_ref is None
    assert FORGED_ACCOUNT not in principal_ref
    assert result.identity_assessment.authorizer_claims.authenticates_caller is False
    assert result.identity_assessment.authorizer_claims.signature_verified is False

    forged_issuer = _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            event=_event(claims={"iss": OTHER_ISSUER}),
            host_identity=_host(record, issuer=OTHER_ISSUER, proof_id="proof-forged-issuer"),
        )
    )
    forged_subject = _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            event=_event(claims={"sub": OTHER_SUBJECT}),
            host_identity=_host(record, proof_id="proof-forged-subject"),
        )
    )
    forged_header = _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=FORGED_HEADER,
        )
    )
    forged_event = _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_event(),
        )
    )
    assert "invalid_issuer" in forged_issuer
    assert "subject_inconsistent" in forged_subject
    assert forged_header == ("header_only_identity",)
    assert forged_event == ("forged_gateway_claims",)
    assert result.principal_ref == principal_ref
    assert result.policy_evaluation.principal_ref is None


def test_direct_invoke_context_and_trusted_flag_are_not_authority():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(_port(), registry, record, invocation)
    proofs = result.boundary_report.rejected_proofs

    assert RejectedInvocationProof.LAMBDA_CONTEXT in proofs
    assert RejectedInvocationProof.TRUSTED_FLAG in proofs
    assert result.boundary_report.invocation_attested is False
    assert result.policy_evaluation.principal_ref is None
    assert "direct-invoke-not-gateway" not in result.principal_ref
    assert result.principal.execution_permitted is False
    assert result.handoff.execution_permitted is False


def test_missing_issuer_and_audience_proof_is_rejected():
    registry, record, _context, _plan_object, invocation = _plan()
    port = _port()
    missing_issuer = _event()
    issuer_claims = missing_issuer["requestContext"]["authorizer"]["jwt"]["claims"]  # type: ignore[index]
    del issuer_claims["iss"]
    missing_audience = _event()
    audience_claims = missing_audience["requestContext"]["authorizer"]["jwt"]["claims"]  # type: ignore[index]
    del audience_claims["aud"]

    assert "missing_claim" in _errors(
        lambda: _evaluate(port, registry, record, invocation, event=missing_issuer)
    )
    assert "missing_claim" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            event=missing_audience,
            host_identity=_host(record, proof_id="proof-missing-audience"),
        )
    )
    assert "issuer_mismatch" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_host(record, issuer=OTHER_ISSUER, proof_id="proof-host-issuer"),
        )
    )
    assert "audience_substitution" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_host(
                record,
                audience=OTHER_AUDIENCE,
                proof_id="proof-host-audience",
            ),
        )
    )


def test_scope_escalation_is_rejected():
    registry, record, _context, _plan_object, invocation = _plan()
    escalated = (SCOPE, ESCALATED_SCOPE)
    errors = _errors(
        lambda: _evaluate(
            _port(),
            registry,
            record,
            invocation,
            event=_event(scopes=escalated),
            host_identity=_host(record, scopes=escalated, proof_id="proof-escalated-scope"),
        )
    )
    omitted = _errors(
        lambda: _evaluate(
            _port(),
            registry,
            record,
            invocation,
            event=_event(scopes=["wilvor.ai.other"]),
            host_identity=_host(
                record,
                scopes=("wilvor.ai.other",),
                proof_id="proof-omitted-scope",
            ),
        )
    )
    assert "scope_mismatch" in errors
    assert "missing_required_scope" in omitted


def test_cross_request_identity_substitution_is_rejected():
    registry, record, _context, _plan_object, invocation = _plan()
    other_registry, other_record, _other_context, _other_plan, other_invocation = _plan()
    port = _port()

    assert "confused_deputy" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_host(
                record,
                master_request_id=OTHER_REQUEST,
                proof_id="proof-other-request",
            ),
        )
    )
    assert "cross_session_principal" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_host(
                record,
                planning_session_id=other_record.session_id,
                proof_id="proof-other-session",
            ),
        )
    )
    assert "confused_deputy" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=_host(
                record,
                correlation_id=OTHER_CORRELATION,
                proof_id="proof-other-correlation",
            ),
        )
    )
    assert "wrong_invocation" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            other_invocation,
            host_identity=_host(record, proof_id="proof-other-invocation"),
        )
    )
    assert other_registry is not registry


def test_ambiguous_subject_and_client_claims_are_not_identity():
    registry, record, _context, _plan_object, invocation = _plan()
    port = _port()
    assert "subject_inconsistent" in _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            client_subject=OTHER_SUBJECT,
        )
    )
    assert _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            client_subject=Sprint5VerifiedPrincipal(
                subject=SUBJECT,
                issuer=ISSUER,
                audience=AUDIENCE,
            ),
        )
    ) == ("untrusted_identity_not_authority",)
    result = _evaluate(
        port,
        registry,
        record,
        invocation,
        client_subject=SUBJECT,
        host_identity=_host(record, proof_id="proof-matching-client-subject"),
    )
    assert result.policy_evaluation.principal_ref is None
    assert result.principal.subject == SUBJECT
    assert result.independently_verified_identity is False
    names = {item.name: item.source for item in result.classified_inputs}
    assert names["client_subject"] is Stage12IdentitySource.CLIENT_CLAIM


def test_browser_ids_and_sprint5_tokens_are_not_application_principals():
    registry, record, _context, _plan_object, invocation = _plan()
    port = _port()
    identities = mint_host_owned_identities()
    labels = Sprint5UntrustedClientLabels(
        master_request_id=MASTER_REQUEST,
        planning_session_id=record.session_id,
        conversation_id="browser-conversation",
        correlation_id=CORRELATION,
    )

    assert type(identities) is Sprint5HostOwnedIdentities
    assert not isinstance(identities, ServerOwnedPrincipalDescriptor)
    assert _errors(
        lambda: _evaluate(port, registry, record, invocation, host_identity=identities)
    ) == ("untrusted_identity_not_authority",)
    assert _errors(
        lambda: _evaluate(port, registry, record, invocation, browser_ids=identities)
    ) == ("untrusted_identity_not_authority",)
    assert _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            claimed_principal=identities,
        )
    ) == ("caller_principal_not_accepted",)

    result = _evaluate(
        port,
        registry,
        record,
        invocation,
        browser_ids=labels,
        host_identity=_host(record, proof_id="proof-browser-labels"),
    )
    assert result.principal_ref != labels.master_request_id
    assert result.principal_ref != labels.planning_session_id
    assert result.principal_ref != identities.master_request_id
    assert result.policy_evaluation.principal_ref is None
    assert result.principal.record_kind is PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION
    assert result.handoff.verified_identity is False
    sources = {item.name: item.source for item in result.classified_inputs}
    assert sources["browser_supplied_ids"] is Stage12IdentitySource.BROWSER_SUPPLIED_ID


def test_injected_synthetic_principal_is_not_production_authority():
    registry, record, _context, _plan_object, invocation = _plan()
    port = _port()
    result = _evaluate(port, registry, record, invocation)
    assert _errors(
        lambda: _evaluate(
            port,
            registry,
            record,
            invocation,
            host_identity=result.principal,
        )
    ) == ("synthetic_admission_not_production_principal",)
    assert result.principal.production_principal is False
    assert result.policy_evaluation.principal_ref is None
    assert result.policy_evaluation.production_principal_established is False


def test_policy_denial_is_not_a_grant():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(
        _port(),
        registry,
        record,
        invocation,
        envelope_overrides={
            "authorized": True,
            "caller_policy_decision": "ALLOW",
            "claimed_test_mode": True,
            "principal_ref": "injected-principal",
        },
    )
    evaluation = result.policy_evaluation
    assert evaluation.decision is MasterRuntimePolicyDecision.DENY
    assert evaluation.authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
    assert evaluation.principal_ref is None
    assert Reason.PRINCIPAL_NOT_HOST_AUTHENTICATED in evaluation.denial_reasons
    assert Reason.CALLER_AUTHORIZED_FLAG_NOT_AUTHORITY in evaluation.denial_reasons
    assert Reason.CALLER_PROOF_NOT_AUTHORITY in evaluation.denial_reasons
    assert Reason.CLAIMED_TEST_MODE_NOT_AUTHORITY in evaluation.denial_reasons
    assert Reason.PRINCIPAL_LABEL_NOT_AUTHENTICATION in evaluation.denial_reasons
    assert result.grant_eligible is False
    assert result.handoff.grant_eligible is False
    assert result.handoff.policy_decision is MasterRuntimePolicyDecision.DENY
    assert _errors(lambda: promote_policy_evaluation_to_permit(evaluation)) == (
        "policy_evaluation_is_not_a_permit",
    )
    assert _errors(lambda: issue_production_execution_grant(evaluation, result.handoff)) == (
        "production_grant_issuance_closed",
    )


def test_public_runtime_policy_remains_deny():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(_port(), registry, record, invocation)
    binding = result.sprint3c_result.binding
    session = binding.policy_session
    plan = session.route_plan
    step = plan.steps[0]
    server = binding.server_inputs
    _executions, turns, calls = server_read_budget(step.invocation.specialist)
    confirmed = evaluate_master_runtime_policy(
        session,
        plan,
        step,
        step.invocation,
        server,
        MasterRuntimePolicyEnvelope(
            master_request_id=session.planning_context.master_request_id,
            planning_session_id=session.session_id,
            step_id=step.step_id,
            invocation_id=step.invocation.invocation_id,
            specialist=step.invocation.specialist,
            purpose=step.invocation.purpose,
            capability=step.capability,
            principal_ref=None,
            policy_revision=POLICY_REVISION,
            resource_scope=server.resource_id,
            region_scope=None,
            historical_window=None,
            decision_target_scope=None,
            accepted_at_utc=server.accepted_at_utc,
            deadline_utc=server.deadline_utc,
            idempotency_key=server.idempotency_key,
            max_model_turns=turns,
            max_tool_calls=calls,
            correlation_id=session.planning_context.correlation_id,
        ),
    )
    assert confirmed.decision is MasterRuntimePolicyDecision.DENY
    assert confirmed.authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
    assert confirmed.principal_ref is None
    assert result.policy_evaluation.decision is confirmed.decision
    assert result.policy_evaluation.authority_origin is confirmed.authority_origin
    assert result.policy_evaluation.principal_ref is None


def test_production_grant_and_principal_issuance_remain_closed():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(_port(), registry, record, invocation)
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: issue_production_application_principal(result.principal)
    )
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: mint_sprint3c_production_principal(result.principal)
    )
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: issue_stage12_production_principal(result.principal)
    )
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: mint_stage12_production_principal(result.handoff)
    )
    assert _errors(lambda: issue_application_principal(result.identity_assessment)) == (
        "ingress_attestation_unresolved",
        "application_principal_not_issued",
    )
    assert _errors(lambda: issue_production_execution_grant(result.policy_evaluation)) == (
        "production_grant_issuance_closed",
    )
    assert route_enablement_permitted() is False
    assert STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED is False
    assert STAGE12_INGRESS_ATTESTATION_AVAILABLE is False
    assert STAGE12_PRODUCTION_AUTHORIZATION_ENABLED is False
    assert STAGE12_GRANT_ISSUANCE_ENABLED is False
    assert result.production_authorization_enabled is False
    assert current_disabled_route_manifest(name_prefix=NAME_PREFIX).enable_ai_query_route is False


def test_disabled_route_and_issuance_controls_stay_unsatisfied():
    registry, record, _context, _plan_object, invocation = _plan()
    result = _evaluate(_port(), registry, record, invocation)
    disabled = current_disabled_route_manifest(name_prefix=NAME_PREFIX)
    assert disabled.enable_ai_query_route is False
    assert (
        result.disabled_route_report.configuration_decision
        is ConfigurationRestrictionDecision.DENIED
    )
    assert (
        ConfigurationDenialReason.ROUTE_DISABLED_BY_DEFAULT
        in result.disabled_route_report.denial_reasons
    )
    assert result.handoff.unsatisfied_issuance_control_ids == ISSUANCE_CONTROL_IDS
    assert len(ISSUANCE_CONTROL_IDS) == 12
    assert all(control.satisfied is False for control in result.boundary_report.issuance_controls)
    assert result.boundary_report.allows_production_issuance() is False
    assert result.disabled_route_report.allows_production_issuance() is False
    assert _errors(lambda: _evaluate(
        _port(),
        registry,
        record,
        invocation,
        manifest={"requestContext": {"accountId": FORGED_ACCOUNT}, "trusted": True},
        host_identity=_host(record, proof_id="proof-event-manifest"),
    )) == ("configuration_not_taken_from_request",)


def test_environment_flags_replay_and_public_constructor_are_rejected():
    os.environ["WILVOR_TEST_MODE"] = "1"
    os.environ["WILVOR_PRODUCTION_PRINCIPAL"] = "true"
    os.environ["WILVOR_ALLOW_SYNTHETIC_PRINCIPAL"] = "1"
    registry, record, _context, _plan_object, invocation = _plan()
    assert _errors(
        lambda: open_stage12_ingress_principal_port(
            _configuration(),
            authorization_provenance=PROVENANCE,
            seal="true",
        )
    ) == ("environment_not_principal_authority",)
    port = _port()
    result = _evaluate(port, registry, record, invocation)
    assert STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED is False
    assert result.independently_verified_identity is False
    assert "replayed_principal" in _errors(lambda: port.present_again(result))
    with pytest.raises(TypeError):
        Stage12PrincipalPolicyHandoff()  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Stage12IngressPrincipalResult()  # type: ignore[call-arg]
    assert _errors(lambda: copy.copy(result)) == ("copied_principal_not_accepted",)
    assert _errors(lambda: copy.copy(result.handoff)) == ("copied_principal_not_accepted",)
    assert _errors(lambda: copy.deepcopy(result)) == ("copied_principal_not_accepted",)


def test_module_does_not_import_live_clients_or_grant_issuers():
    source = MODULE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = {
        "boto3",
        "botocore",
        "jose",
        "jwt",
        "os",
        "wilvor_ai.master_execution_grants",
        "wilvor_ai.master_execution_ledger",
        "wilvor_ai.live_ops_specialist",
        "wilvor_ai.historical_specialist",
        "wilvor_ai.decision_specialist",
        "wilvor_ai.stage12_grant_ledger",
        "wilvor_ai.stage12_scoped_read",
        "wilvor_ai.stage12_specialist_orchestration",
        "wilvor_ai.stage12_evidence_reconciliation",
        "wilvor_ai.stage12_grounded_response",
    }
    assert forbidden.isdisjoint(imported)
    assert "os.environ" not in source
    assert "jwt.decode" not in source
    assert "boto3" not in source
    assert "_evaluate_hypothetical_runtime_policy" not in source
    assert "issue_production_execution_grant" not in source
    assert "enable_ai_query_route = True" not in source
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert "assess_master_gateway_identity" in called
    assert "assess_gateway_runtime_boundary" in called
    assert "current_disabled_route_manifest" in called
    assert "observe_untrusted_gateway_claims" in called
    assert "reject_claimed_principal" in called
    assert "reject_untrusted_authority" in called
    assert "evaluate_master_runtime_policy" in called
    assert "route_enablement_permitted" in called
    assert "open_sprint3c_ingress_principal_port" in called
