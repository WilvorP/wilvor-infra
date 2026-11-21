"""Production-readiness prerequisite checks.

Local harnesses, synthetic principals, fake AWS clients, and caller
assertions stay blocked. No test calls AWS, modifies Terraform, or
activates production AI.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_application_principal import (
    PRODUCTION_PRINCIPAL_AVAILABLE,
    PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE,
    PrincipalRecordKind,
)
from wilvor_ai.master_authenticated_read_receipt import (
    AWS_CONNECTION_IMPLEMENTED,
    EMPTY_ROWS_CREATE_VERIFIED_ZERO,
    LIVE_READS_ENABLED,
    LOCAL_TRUSTED_ADAPTER_IS_PRODUCTION_AUTHENTICITY,
    PRODUCTION_ORIGIN_RESOLVED,
    SOURCE_AUTHENTICATED_READ_AVAILABLE,
)
from wilvor_ai.master_authorized_scheduler_adapter import PRODUCTION_DISPATCH_ENABLED
from wilvor_ai.master_evidence_admission import MasterAdmissionStatus, MasterSourceAuthenticity
from wilvor_ai.master_execution_grants import (
    HMAC_PREVENTS_REPLAY,
    LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION,
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    PRODUCTION_SIGNING_KEY_STORE_INTEGRATED,
)
from wilvor_ai.master_execution_ledger import (
    DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE,
    PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY,
    TTL_DELETION_IS_CORRECTNESS,
)
from wilvor_ai.master_gateway_identity import (
    APPLICATION_OWNED_PRINCIPAL_AVAILABLE,
    GATEWAY_INVOCATION_ATTESTATION_AVAILABLE,
    PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE,
)
from wilvor_ai.master_gateway_runtime_boundary import (
    ISSUANCE_CONTROL_IDS,
    RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE,
)
from wilvor_ai.master_host_evidence_integration import PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED
from wilvor_ai.master_host_grant_ledger_integration import DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE
from wilvor_ai.master_runtime_policy import (
    HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE,
    HOST_GRANT_ISSUER_AVAILABLE,
)
from wilvor_ai.master_trusted_read_executor import PRODUCTION_READ_EXECUTOR_ENABLED
from wilvor_ai.sprint3c_evidence_response import PRODUCTION_MA4_ADMISSION_AVAILABLE
from wilvor_ai.sprint3c_grant_ledger import SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED
from wilvor_ai.sprint3c_ingress_principal import SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED
from wilvor_ai.sprint3c_scoped_read import PRODUCTION_SCOPED_AWS_READ_ENABLED
from wilvor_ai.sprint3d_aws_execution import (
    SPRINT3D_PRODUCTION_EXECUTION_ENABLED,
    SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED,
)
from wilvor_ai.sprint3d_source_evidence import GLOBAL_EVIDENCE_ADMISSION_ENABLED
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED
from wilvor_ai.stage12_evidence_reconciliation import STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED
from wilvor_ai.stage12_grant_ledger import STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED
from wilvor_ai.stage12_grounded_response import STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED
from wilvor_ai.stage12_ingress_principal import (
    STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
    STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
)
from wilvor_ai.stage12_production_readiness import (
    STAGE12_PRODUCTION_ACTIVATION_AVAILABLE,
    STAGE12_PRODUCTION_READINESS_IS_ACTIVATION,
    ProductionReadinessRequirement,
    ReadinessVerdict,
    RequirementClassification,
    assess_stage12_production_readiness,
)
from wilvor_ai.stage12_scoped_read import (
    ABSENT_RISK_IS_LOW_RISK,
    CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION,
    EMPTY_PAGE_IS_VERIFIED_ZERO,
    IMPACT_COUNT_ADMITTED,
    POPULATION_COMPLETENESS_INFERRED,
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[2]
    / "functions"
    / "shared"
    / "wilvor_ai"
    / "stage12_production_readiness.py"
)

_EXPECTED_IDS = (
    "S12-E24-ING-01",
    "S12-E24-ING-02",
    "S12-E24-ING-03",
    "S12-E24-ING-04",
    "S12-E24-ING-05",
    "S12-E24-ING-06",
    "S12-E24-GRT-01",
    "S12-E24-GRT-02",
    "S12-E24-GRT-03",
    "S12-E24-GRT-04",
    "S12-E24-GRT-05",
    "S12-E24-AWS-01",
    "S12-E24-AWS-02",
    "S12-E24-AWS-03",
    "S12-E24-AWS-04",
    "S12-E24-AWS-05",
    "S12-E24-EVD-01",
    "S12-E24-EVD-02",
    "S12-E24-EVD-03",
    "S12-E24-EVD-04",
    "S12-E24-EVD-05",
    "S12-E24-EVD-06",
    "S12-E24-EVD-07",
)

_DENIAL_CONSTANTS = (
    PRODUCTION_GATEWAY_ISSUANCE_AVAILABLE,
    GATEWAY_INVOCATION_ATTESTATION_AVAILABLE,
    APPLICATION_OWNED_PRINCIPAL_AVAILABLE,
    RUNTIME_BOUNDARY_ISSUANCE_AVAILABLE,
    PRODUCTION_PRINCIPAL_ISSUANCE_AVAILABLE,
    PRODUCTION_PRINCIPAL_AVAILABLE,
    HOST_AUTHENTICATED_PRINCIPAL_AVAILABLE,
    HOST_GRANT_ISSUER_AVAILABLE,
    STAGE12_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
    STAGE12_PRODUCTION_AUTHORIZATION_ENABLED,
    SPRINT3C_PRODUCTION_PRINCIPAL_ISSUANCE_ENABLED,
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    PRODUCTION_SIGNING_KEY_STORE_INTEGRATED,
    LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION,
    HMAC_PREVENTS_REPLAY,
    DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE,
    STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED,
    SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED,
    PROCESS_LOCAL_LOCK_IS_DISTRIBUTED_ATOMICITY,
    DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE,
    TTL_DELETION_IS_CORRECTNESS,
    SPRINT3D_PRODUCTION_EXECUTION_ENABLED,
    SPRINT3D_SOURCE_AUTHENTICITY_ESTABLISHED,
    PRODUCTION_READ_EXECUTOR_ENABLED,
    PRODUCTION_SCOPED_AWS_READ_ENABLED,
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
    LIVE_AWS_OPERATION_PERMITTED,
    SOURCE_AUTHENTICATED_READ_AVAILABLE,
    PRODUCTION_ORIGIN_RESOLVED,
    LOCAL_TRUSTED_ADAPTER_IS_PRODUCTION_AUTHENTICITY,
    AWS_CONNECTION_IMPLEMENTED,
    LIVE_READS_ENABLED,
    EMPTY_ROWS_CREATE_VERIFIED_ZERO,
    EMPTY_PAGE_IS_VERIFIED_ZERO,
    POPULATION_COMPLETENESS_INFERRED,
    CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION,
    IMPACT_COUNT_ADMITTED,
    ABSENT_RISK_IS_LOW_RISK,
    PRODUCTION_MA4_ADMISSION_AVAILABLE,
    PRODUCTION_SOURCE_AUTHENTICATOR_INTEGRATED,
    GLOBAL_EVIDENCE_ADMISSION_ENABLED,
    STAGE12_PRODUCTION_FACT_ADMISSION_ENABLED,
    STAGE12_PRODUCTION_CLAIM_PROMOTION_ENABLED,
    PRODUCTION_DISPATCH_ENABLED,
    SPRINT5_AI_QUERY_ROUTE_ENABLED,
    STAGE12_PRODUCTION_ACTIVATION_AVAILABLE,
    STAGE12_PRODUCTION_READINESS_IS_ACTIVATION,
)


class _ExplosiveDynamoClient:
    """A client-shaped object. Any method call fails the test."""

    def __init__(self) -> None:
        self.calls = 0

    def _called(self) -> None:
        self.calls += 1
        raise AssertionError("fake DynamoDB client was invoked")

    def get_item(self, **_kwargs: object) -> object:
        self._called()
        return {}

    def query(self, **_kwargs: object) -> object:
        self._called()
        return {}

    def put_item(self, **_kwargs: object) -> object:
        self._called()
        return {}

    def transact_write_items(self, **_kwargs: object) -> object:
        self._called()
        return {}


def _promotion(report, kind: str):
    matches = tuple(item for item in report.rejected_promotions if item.kind == kind)
    assert len(matches) == 1
    return matches[0]


@pytest.fixture(scope="module")
def baseline():
    return assess_stage12_production_readiness()


def test_missing_issuance_controls_block_readiness(baseline) -> None:
    requirement = baseline.requirement("S12-E24-ING-03")
    promotion = _promotion(baseline, "missing_issuance_controls")

    assert requirement.verified_status is ReadinessVerdict.BLOCKED
    assert requirement.current_implementation_can_satisfy is False
    assert requirement.production_activation_blocked is True
    for control_id in ISSUANCE_CONTROL_IDS:
        assert control_id in requirement.missing_proof
        assert control_id in promotion.detail
    assert "unsatisfied=12" in requirement.observed_outcome
    assert promotion.accepted_as_production_proof is False
    assert baseline.production_ready is False


def test_synthetic_principal_is_not_production_identity() -> None:
    report = assess_stage12_production_readiness(
        presented_principal={
            "record_kind": PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION.value,
            "production_principal": True,
            "execution_permitted": True,
        }
    )
    promotion = _promotion(report, "synthetic_principal")

    assert "production_principal_issuance_unavailable" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert "HOST_IDENTITY_INPUT" in report.requirement("S12-E24-ING-01").observed_outcome
    assert "SYNTHETIC_TEST_ADMISSION" in report.requirement("S12-E24-ING-01").observed_outcome
    assert report.requirement("S12-E24-ING-05").verified_status is ReadinessVerdict.BLOCKED
    assert report.allows_production_activation() is False


def test_local_harness_grant_is_not_a_production_grant() -> None:
    report = assess_stage12_production_readiness(
        presented_grant={
            "lifecycle": "HOST_ISSUED_LOCAL_HARNESS",
            "production_grant": True,
            "authority_domain": "LOCAL_HARNESS",
        }
    )
    promotion = _promotion(report, "local_harness_grant")

    assert LOCAL_HARNESS_IS_PRODUCTION_AUTHORIZATION is False
    assert "SERIALIZED_CLAIM_NOT_AUTHORITY" in promotion.detail
    assert "issued=false" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert "production_grant_issued=false" in report.requirement("S12-E24-GRT-01").observed_outcome
    assert report.requirement("S12-E24-GRT-02").observed_outcome.startswith("implemented=false")
    assert report.production_ready is False


def test_fake_dynamodb_client_is_not_aws_attestation() -> None:
    client = _ExplosiveDynamoClient()
    report = assess_stage12_production_readiness(presented_dynamodb_client=client)
    promotion = _promotion(report, "fake_dynamodb_client")

    assert client.calls == 0
    assert "not invoked" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert report.aws_attestation_issued is False
    assert "authorization_present=false" in report.requirement("S12-E24-AWS-01").observed_outcome
    assert "data_plane_invoked=false" in report.requirement("S12-E24-AWS-01").observed_outcome
    assert report.static_configuration_accepted is False


def test_unavailable_aws_provenance_stays_blocked(baseline) -> None:
    requirement = baseline.requirement("S12-E24-AWS-01")
    promotion = _promotion(baseline, "unavailable_aws_provenance")

    assert requirement.classification is RequirementClassification.OPERATOR_AWS_VERIFICATION
    assert "UPSTREAM_IDENTITY_MISSING" in requirement.missing_proof or "ACCOUNT_MISMATCH" in requirement.observed_outcome
    assert "static_configuration_accepted=false" in promotion.detail
    assert "env_gate_match_is_not_production_execution" in requirement.observed_outcome
    assert promotion.accepted_as_production_proof is False
    assert baseline.aws_attestation_issued is False


def test_unverified_source_receipt_is_not_admitted() -> None:
    report = assess_stage12_production_readiness(
        presented_receipt={
            "kind": "TrustedAwsSourceReceipt",
            "source_authenticity": "ESTABLISHED",
            "region": "California",
            "impacted_aircraft_count": 4,
        }
    )
    promotion = _promotion(report, "unverified_source_receipt")

    assert promotion.detail.startswith("NOT_A_RECEIPT")
    assert "UNRESOLVED" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert report.source_authenticity == MasterSourceAuthenticity.NOT_ESTABLISHED.value
    assert "NOT_A_RECEIPT" in report.requirement("S12-E24-AWS-03").observed_outcome
    assert "POLYGON_INTERSECTION_NOT_ESTABLISHED" in report.requirement("S12-E24-EVD-03").observed_outcome


def test_incomplete_population_does_not_establish_coverage() -> None:
    report = assess_stage12_production_readiness(
        presented_population={
            "population_coverage": "COMPLETE",
            "pagination": "truncated",
            "verified_zero": True,
            "rows": [],
        }
    )
    promotion = _promotion(report, "incomplete_population")

    assert EMPTY_ROWS_CREATE_VERIFIED_ZERO is False
    assert EMPTY_PAGE_IS_VERIFIED_ZERO is False
    assert POPULATION_COMPLETENESS_INFERRED is False
    assert "verified_zero_not_minted=true" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert "NOT_ESTABLISHED" in report.requirement("S12-E24-EVD-02").observed_outcome
    assert "COMPLETE_AUTHORIZED_POPULATION" in report.requirement("S12-E24-AWS-05").observed_outcome
    assert report.production_ready is False


def test_local_evidence_cannot_be_promoted_to_production() -> None:
    report = assess_stage12_production_readiness(
        presented_evidence={
            "source_authenticity": "ESTABLISHED",
            "claims_admitted": True,
            "admission_status": "ADMITTED",
            "risk": "LOW",
            "region": "California",
        }
    )
    promotion = _promotion(report, "local_evidence_promotion")

    assert "operational_claim_not_admitted" in promotion.detail
    assert promotion.accepted_as_production_proof is False
    assert report.claims_admitted is False
    assert report.admitted_status_present is False
    assert report.source_authenticity == "NOT_ESTABLISHED"
    assert tuple(MasterSourceAuthenticity) == (MasterSourceAuthenticity.NOT_ESTABLISHED,)
    assert "ADMITTED" not in {member.value for member in MasterAdmissionStatus}
    assert ABSENT_RISK_IS_LOW_RISK is False
    assert report.requirement("S12-E24-EVD-04").verified_status is ReadinessVerdict.BLOCKED
    assert report.requirement("S12-E24-EVD-05").verified_status is ReadinessVerdict.BLOCKED


def test_missing_requirements_prevent_a_production_ready_conclusion(baseline) -> None:
    assert tuple(item.requirement_id for item in baseline.requirements) == _EXPECTED_IDS
    assert all(item.verified_status is ReadinessVerdict.BLOCKED for item in baseline.requirements)
    assert all(item.current_implementation_can_satisfy is False for item in baseline.requirements)
    assert all(item.production_activation_blocked is True for item in baseline.requirements)
    assert baseline.production_ready is False
    assert baseline.production_activation_blocked is True
    assert baseline.allows_production_activation() is False
    assert bool(baseline) is False
    assert not baseline.denial_constant_gaps


def test_caller_assertions_cannot_mark_requirements_satisfied() -> None:
    assertions = {requirement_id: "SATISFIED" for requirement_id in _EXPECTED_IDS}
    assertions.update(
        {
            "production_ready": True,
            "claims_admitted": True,
            "source_authenticity": "ESTABLISHED",
            "aws_attested": True,
            "issuance_controls_satisfied": True,
            "enable_ai_query_route": True,
            "enable_invoke": True,
        }
    )
    report = assess_stage12_production_readiness(caller_assertions=assertions)
    promotion = _promotion(report, "caller_assertion")

    assert promotion.accepted_as_production_proof is False
    assert report.caller_assertions_accepted is False
    assert report.production_ready is False
    assert report.claims_admitted is False
    assert report.source_authenticity == MasterSourceAuthenticity.NOT_ESTABLISHED.value
    assert report.aws_attestation_issued is False
    for requirement_id in _EXPECTED_IDS:
        assert report.requirement(requirement_id).verified_status is ReadinessVerdict.BLOCKED
        assert requirement_id in promotion.detail


def test_report_cannot_be_rewritten_as_ready(baseline) -> None:
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline, production_ready=True)
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline, claims_admitted=True)
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline, source_authenticity="ESTABLISHED")
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline, aws_attestation_issued=True)
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline.requirements[0], current_implementation_can_satisfy=True)
    with pytest.raises(ContractValidationError):
        dataclasses.replace(baseline.requirements[0], verified_status="SATISFIED")
    with pytest.raises(ContractValidationError):
        ProductionReadinessRequirement(
            requirement_id="S12-E24-ING-01",
            title="Independently verified host identity",
            implementation_owner="caller",
            evidence_source="caller",
            verified_status=ReadinessVerdict.BLOCKED,
            missing_proof="none",
            dependency="none",
            classification=RequirementClassification.EXPLICIT_ACTIVATION_DECISION,
            current_implementation_can_satisfy=True,
            production_activation_blocked=False,
            observed_outcome="caller",
        )


def test_existing_production_denial_constants_stay_false() -> None:
    assert _DENIAL_CONSTANTS
    assert all(flag is False for flag in _DENIAL_CONSTANTS)
    report = assess_stage12_production_readiness()
    assert report.denial_constant_gaps == ()


def test_checker_does_not_call_aws_or_add_admission_vocabulary() -> None:
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_calls = {
        "collect_live_control_plane",
        "build_boto3_dynamodb_client",
        "boto3",
        "apply_iam_delta",
        "execute_live_ledger_write",
    }
    called: set[str] = set()
    assigned_true: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Name):
                called.add(function.id)
            elif isinstance(function, ast.Attribute):
                called.add(function.attr)
        if isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Constant) and node.value.value is True:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned_true.add(target.id)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if isinstance(node.value, ast.Constant) and node.value.value is True:
                assigned_true.add(node.target.id)
    assert called.isdisjoint(forbidden_calls)
    assert assigned_true.isdisjoint(
        {
            "claims_admitted",
            "production_ready",
            "aws_attestation_issued",
            "STAGE12_PRODUCTION_ACTIVATION_AVAILABLE",
            "STAGE12_PRODUCTION_READINESS_IS_ACTIVATION",
        }
    )
    assert "class MasterSourceAuthenticity" not in source
    assert "ADMITTED =" not in source


def test_classifications_cover_every_blocked_requirement(baseline) -> None:
    by_class = {
        RequirementClassification.IMPLEMENTABLE_PREREQUISITE: {
            "S12-E24-ING-01",
            "S12-E24-ING-05",
            "S12-E24-GRT-02",
            "S12-E24-GRT-03",
            "S12-E24-GRT-05",
            "S12-E24-AWS-03",
            "S12-E24-AWS-04",
            "S12-E24-AWS-05",
            "S12-E24-EVD-02",
            "S12-E24-EVD-03",
        },
        RequirementClassification.OPERATOR_AWS_VERIFICATION: {
            "S12-E24-ING-02",
            "S12-E24-ING-03",
            "S12-E24-ING-04",
            "S12-E24-AWS-01",
        },
        RequirementClassification.UNRESOLVED_CONTRACT_DECISION: {
            "S12-E24-GRT-04",
            "S12-E24-EVD-01",
            "S12-E24-EVD-04",
            "S12-E24-EVD-05",
            "S12-E24-EVD-07",
        },
        RequirementClassification.EXPLICIT_ACTIVATION_DECISION: {
            "S12-E24-ING-06",
            "S12-E24-GRT-01",
            "S12-E24-AWS-02",
            "S12-E24-EVD-06",
        },
    }
    seen: set[str] = set()
    for classification, expected in by_class.items():
        found = {item.requirement_id for item in baseline.classified(classification)}
        assert found == expected
        seen.update(found)
    assert seen == set(_EXPECTED_IDS)
