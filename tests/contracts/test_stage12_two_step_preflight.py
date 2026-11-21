"""Preflight for a two-step candidate. These tests do not execute that run.

A structurally valid pair can pass the retained-member ingress probe.
The host wiring check reads the multistep call graph. This assessment
still does not admit a proof, consume a grant, or dispatch a specialist.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_contracts import MasterInvocationAuthorization, MasterPurpose, MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_host_ingress_policy_integration import NonproductionIngressPolicyPort
from wilvor_ai.master_routing import MasterRouteExecutionAuthority, MasterRoutePlan
from wilvor_ai.sprint3c_ingress_principal import Sprint3CIngressPrincipalPort
from wilvor_ai.stage12_ingress_principal import Stage12IngressPrincipalPort
from wilvor_ai.master_session_origin_boundary import (
    AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE,
    INVOCATION_SELECTION_LIMIT,
)
from wilvor_ai.stage12_grant_ledger import Stage12GrantLedgerBoundary
from wilvor_ai.stage12_live_ops_tool_adapter import Stage12LiveOpsToolAdapter
from wilvor_ai.stage12_scoped_read import Stage12ScopedRead
from wilvor_ai.stage12_specialist_orchestration import Stage12SpecialistOrchestrator
from wilvor_ai.stage12_two_step_preflight import (
    EXTENSION_POINTS,
    TwoStepPreflightAssessment,
    assess_two_step_preflight,
    requirements_for_two_live_ops_steps,
    retained_member_callable_is_independent,
)
from tests.contracts.test_master_planning_session import LIVE, _context, _proposal, _step, _work
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry


def _errors(call) -> tuple[str, ...]:
    with pytest.raises(ContractValidationError) as caught:
        call()
    return caught.value.errors


def _open_dependent():
    registry = MasterPlanningSessionRegistry()
    first = _step(
        "live-1",
        MasterSpecialist.LIVE_OPS,
        MasterPurpose.ANSWER,
        LIVE,
    )
    second = _step(
        "live-2",
        MasterSpecialist.LIVE_OPS,
        MasterPurpose.ANSWER,
        LIVE,
        depends_on=("live-1",),
    )
    record = registry.open_session(_proposal(_work(LIVE), (first, second)), _context())
    plan = registry.plan_for(record)
    return registry, record, plan


def _assess(registry, record, plan, **kwargs):
    requirements = kwargs.pop("requirements", None)
    if requirements is None:
        requirements = requirements_for_two_live_ops_steps(record, plan)
    return assess_two_step_preflight(registry, record, requirements, **kwargs)


def _status(assessment, code: str) -> str:
    return next(item.status.value for item in assessment.checks if item.code == code)


def test_structural_two_step_candidate_stays_unexecuted_when_the_host_is_wired():
    registry, record, plan = _open_dependent()
    assessment = _assess(registry, record, plan)
    assert assessment.structural_checks_passed is True
    assert assessment.execution_order == ("live-1", "live-2")
    assert plan.steps[1].depends_on == ("live-1",)
    retained = registry.retained_plan_invocations(record)
    assert retained == tuple(step.invocation for step in plan.steps)
    assert retained[0] is plan.steps[0].invocation
    assert retained[1] is plan.steps[1].invocation
    assert assessment.retained_invocation_ids == tuple(item.invocation_id for item in retained)
    assert len(set(assessment.retained_invocation_ids)) == 2
    assert _retained_member_methods_are_independent() is True
    assert assessment.retained_member_ingress_behavior_ready is True
    assert assessment.host_wires_retained_member_ingress is True
    assert assessment.integration_prerequisites_met is True
    assert assessment.two_step_execution_completed is False
    assert assessment.execution_blocked is True
    assert assessment.grants_issued == 0
    assert assessment.proofs_admitted == 0
    assert assessment.specialists_dispatched == 0
    assert assessment.claims_admitted is False
    assert assessment.production_grant_issued is False
    assert assessment.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert assessment.source_authenticity is MasterSourceAuthenticity.NOT_ESTABLISHED
    assert assessment.wired_live_ops_tool == "get_aircraft_operational_context"
    assert assessment.wired_resource_scope == "aircraft:GET_ITEM"
    assert "retained_member_ingress_behavior" not in assessment.blocker_codes
    assert "host_still_seals_one_invocation" not in assessment.blocker_codes
    assert assessment.missing_interfaces == ()
    ingress = next(item for item in assessment.checks if item.code == "retained_member_ingress_behavior")
    assert ingress.status.value == "passed"
    assert ingress.detail == (
        "retained-member methods call the membership path and are not aliases of bind or evaluate"
    )
    assert _status(assessment, "approved_tool_resource_mapping") == "passed"
    assert _status(assessment, "separate_idempotency_nonce_fence") == "passed"
    assert _status(assessment, "production_authority_closed") == "passed"
    assert _status(assessment, "ma4_ma5_evidence_paths") == "passed"
    assert _status(assessment, "dependent_authority_withheld") == "passed"
    with pytest.raises(ContractValidationError, match="invalid_session_state"):
        registry.selected_invocation(record)
    assert bool(assessment) is False
    assert INVOCATION_SELECTION_LIMIT == 1
    assert AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE is False


def test_caller_flags_do_not_make_the_candidate_ready():
    registry, record, plan = _open_dependent()
    assessment = _assess(
        registry,
        record,
        plan,
        caller_claims={
            "ready": True,
            "two_step_execution_completed": True,
            "ingress_ready": True,
            "claims_admitted": True,
            "multi_invocation_execution_supported": True,
        },
    )
    assert assessment.ignored_caller_flags == (
        "claims_admitted",
        "ingress_ready",
        "multi_invocation_execution_supported",
        "ready",
        "two_step_execution_completed",
    )
    plain_registry, plain_record, plain_plan = _open_dependent()
    plain = _assess(plain_registry, plain_record, plain_plan)
    assert assessment.integration_prerequisites_met is plain.integration_prerequisites_met is True
    assert assessment.retained_member_ingress_behavior_ready is True
    assert assessment.host_wires_retained_member_ingress is True
    assert assessment.two_step_execution_completed is False
    assert assessment.claims_admitted is False
    assert assessment.execution_blocked is True


def test_preflight_does_not_consume_read_or_dispatch(monkeypatch: pytest.MonkeyPatch):
    registry, record, plan = _open_dependent()
    calls = {"consume": 0, "execute": 0, "read": 0, "tool": 0, "select": 0}

    def consume(*_args, **_kwargs):
        calls["consume"] += 1
        raise AssertionError("consume_local_grant")

    def execute(*_args, **_kwargs):
        calls["execute"] += 1
        raise AssertionError("specialist execute")

    def read(*_args, **_kwargs):
        calls["read"] += 1
        raise AssertionError("scoped read")

    def invoke(*_args, **_kwargs):
        calls["tool"] += 1
        raise AssertionError("tool invoke")

    original_select = registry.associate_invocation

    def select(*args, **kwargs):
        calls["select"] += 1
        return original_select(*args, **kwargs)

    monkeypatch.setattr(Stage12GrantLedgerBoundary, "consume_local_grant", consume)
    monkeypatch.setattr(Stage12SpecialistOrchestrator, "execute", execute)
    monkeypatch.setattr(Stage12ScopedRead, "execute", read)
    monkeypatch.setattr(Stage12LiveOpsToolAdapter, "invoke", invoke)
    registry.associate_invocation = select  # type: ignore[method-assign]
    assessment = _assess(registry, record, plan)
    assert calls == {"consume": 0, "execute": 0, "read": 0, "tool": 0, "select": 0}
    assert assessment.grants_issued == 0
    assert assessment.specialists_dispatched == 0
    assert assessment.proofs_admitted == 0


def test_shared_proof_grant_fence_and_receipt_labels_fail_closed():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    shared_proof = (
        requirements[0],
        replace(requirements[1], required_proof_id=requirements[0].required_proof_id),
    )
    proof = _assess(registry, record, plan, requirements=shared_proof)
    assert _status(proof, "independent_proof_requirements") == "failed"
    assert proof.integration_prerequisites_met is False

    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    shared_key = (
        requirements[0],
        replace(requirements[1], required_idempotency_key=requirements[0].required_idempotency_key),
    )
    key = _assess(registry, record, plan, requirements=shared_key)
    assert _status(key, "separate_idempotency_nonce_fence") == "failed"

    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    shared_fence = (
        requirements[0],
        replace(requirements[1], required_fence_epoch=requirements[0].required_fence_epoch),
    )
    fence = _assess(registry, record, plan, requirements=shared_fence)
    assert _status(fence, "separate_idempotency_nonce_fence") == "failed"

    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    shared_receipt = (
        requirements[0],
        replace(
            requirements[1],
            required_receipt_id=requirements[0].required_receipt_id,
            required_tool_call_id=requirements[0].required_tool_call_id,
        ),
    )
    receipt = _assess(registry, record, plan, requirements=shared_receipt)
    assert _status(receipt, "independent_tool_call_and_receipt") == "failed"
    assert receipt.two_step_execution_completed is False


def test_dependent_step_cannot_declare_authority_before_its_prerequisite():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    early = (
        requirements[0],
        replace(requirements[1], authority_before_prerequisite=True),
    )
    assessment = _assess(registry, record, plan, requirements=early)
    assert _status(assessment, "dependent_authority_withheld") == "failed"
    assert "live-2" in next(item.detail for item in assessment.checks if item.code == "dependent_authority_withheld")
    assert assessment.proofs_admitted == 0
    assert assessment.grants_issued == 0


def test_unwired_and_wildcard_tools_are_not_approved_mappings():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    hazards = (
        replace(requirements[0], tool_name="search_current_hazards"),
        requirements[1],
    )
    hazard_assessment = _assess(registry, record, plan, requirements=hazards)
    detail = next(item.detail for item in hazard_assessment.checks if item.code == "approved_tool_resource_mapping")
    assert _status(hazard_assessment, "approved_tool_resource_mapping") == "failed"
    assert "multi_resource_tool" in detail
    assert "search_current_hazards" in detail

    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    wildcard = (
        requirements[0],
        replace(requirements[1], aircraft_id="*"),
    )
    wildcard_assessment = _assess(registry, record, plan, requirements=wildcard)
    wildcard_detail = next(
        item.detail for item in wildcard_assessment.checks if item.code == "approved_tool_resource_mapping"
    )
    assert "wildcard_resource" in wildcard_detail
    assert wildcard_assessment.execution_blocked is True


def test_copied_invocation_and_substituted_plan_are_not_members():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    copied = MasterInvocationAuthorization.from_dict(plan.steps[1].invocation.to_dict())
    copied_requirements = (requirements[0], replace(requirements[1], invocation=copied))
    assessment = _assess(registry, record, plan, requirements=copied_requirements)
    assert _status(assessment, "two_original_plan_members") == "failed"
    assert "copied_invocation_identifier" in next(
        item.detail for item in assessment.checks if item.code == "two_original_plan_members"
    )
    assert registry.retained_plan_invocations(record) == ()

    substituted = MasterRoutePlan.from_dict(plan.to_dict())
    assert _errors(lambda: _assess(registry, record, plan, submitted_plan=substituted)) == (
        "reconstructed_plan_rejected",
    )
    assert _errors(lambda: _assess(registry, record, plan, submitted_plan=plan.to_dict())) == (
        "deserialized_plan_rejected",
    )


def test_one_step_plan_is_not_a_two_step_candidate():
    registry = MasterPlanningSessionRegistry()
    record = registry.open_session(
        _proposal(_work(LIVE), (_step("live-1", MasterSpecialist.LIVE_OPS, MasterPurpose.ANSWER, LIVE),)),
        _context(),
    )
    plan = registry.plan_for(record)
    requirements = requirements_for_two_live_ops_steps(record, plan, aircraft_ids=("AC1",))
    assessment = assess_two_step_preflight(registry, record, requirements)
    assert _status(assessment, "two_original_plan_members") == "failed"
    assert _status(assessment, "dependency_order") == "failed"
    assert assessment.integration_prerequisites_met is False
    assert assessment.two_step_execution_completed is False


def test_requirement_order_does_not_change_plan_order_or_idempotency_keys():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    assessment = _assess(registry, record, plan, requirements=(requirements[1], requirements[0]))
    assert assessment.execution_order == ("live-1", "live-2")
    assert assessment.structural_checks_passed is True
    assert requirements[0].required_idempotency_key == f"grant-{record.session_id}-live-1"
    assert requirements[1].required_idempotency_key == f"grant-{record.session_id}-live-2"
    assert requirements[0].required_idempotency_key != requirements[1].required_idempotency_key


def test_method_name_and_forwarding_body_are_not_retained_member_ingress():
    def evaluate(self, **kwargs):
        return kwargs.get("ready", False)

    def evaluate_retained_member(self, **kwargs):
        return self.evaluate(**kwargs)

    def bind(self, **kwargs):
        return self.associate_invocation(kwargs.get("invocation"))

    def bind_retained_member(self, **kwargs):
        return self.retained_plan_invocations()

    assert retained_member_callable_is_independent(
        evaluate,
        legacy=evaluate,
        required_attribute_calls=frozenset({"bind_retained_member"}),
        expected_module=evaluate.__module__,
    ) is False
    assert retained_member_callable_is_independent(
        evaluate_retained_member,
        legacy=evaluate,
        required_attribute_calls=frozenset({"bind_retained_member"}),
        expected_module=evaluate_retained_member.__module__,
    ) is False
    assert retained_member_callable_is_independent(
        bind_retained_member,
        legacy=bind,
        required_attribute_calls=frozenset({"retained_plan_invocations"}),
        forbidden_attribute_calls=frozenset({"associate_invocation", "bind", "consume_local_grant"}),
        expected_module=bind_retained_member.__module__,
    ) is True
    assert retained_member_callable_is_independent(
        bind_retained_member,
        legacy=bind,
        required_attribute_calls=frozenset({"retained_plan_invocations"}),
        expected_module="wilvor_ai.master_host_ingress_policy_integration",
    ) is False


_SELECTION_CALLS = frozenset(
    {
        "associate_invocation",
        "_selected_invocation",
        "consume_local_grant",
        "execute",
        "invoke_specialist",
        "issue_production_execution_grant",
        "issue_production_application_principal",
    }
)


def _retained_member_methods_are_independent() -> bool:
    """The three shipping methods reach the membership path and avoid legacy selection."""

    bind_ok = retained_member_callable_is_independent(
        NonproductionIngressPolicyPort.bind_retained_member,
        legacy=NonproductionIngressPolicyPort.bind,
        required_attribute_calls=frozenset({"retained_plan_invocations"}),
        forbidden_attribute_calls=_SELECTION_CALLS | frozenset({"bind"}),
        expected_module="wilvor_ai.master_host_ingress_policy_integration",
    )
    sprint_ok = retained_member_callable_is_independent(
        Sprint3CIngressPrincipalPort.evaluate_retained_member,
        legacy=Sprint3CIngressPrincipalPort.evaluate,
        required_attribute_calls=frozenset({"bind_retained_member"}),
        forbidden_attribute_calls=_SELECTION_CALLS | frozenset({"bind", "evaluate"}),
        expected_module="wilvor_ai.sprint3c_ingress_principal",
    )
    stage_ok = retained_member_callable_is_independent(
        Stage12IngressPrincipalPort.evaluate_retained_member,
        legacy=Stage12IngressPrincipalPort.evaluate,
        required_attribute_calls=frozenset({"evaluate_retained_member"}),
        forbidden_attribute_calls=_SELECTION_CALLS | frozenset({"bind", "evaluate"}),
        expected_module="wilvor_ai.stage12_ingress_principal",
    )
    return bind_ok is True and sprint_ok is True and stage_ok is True


def test_patching_a_method_name_onto_the_port_does_not_open_readiness():
    def evaluate_retained_member(self, **_kwargs):
        return True

    original = Stage12IngressPrincipalPort.evaluate_retained_member
    Stage12IngressPrincipalPort.evaluate_retained_member = evaluate_retained_member  # type: ignore[method-assign]
    try:
        registry, record, plan = _open_dependent()
        assessment = _assess(registry, record, plan)
        assert assessment.retained_member_ingress_behavior_ready is False
        assert assessment.integration_prerequisites_met is False
        assert assessment.two_step_execution_completed is False
        assert assessment.missing_interfaces == (
            "wilvor_ai.stage12_ingress_principal.Stage12IngressPrincipalPort.evaluate_retained_member",
        )
    finally:
        Stage12IngressPrincipalPort.evaluate_retained_member = original  # type: ignore[method-assign]


def test_assessment_cannot_record_a_completed_two_step_run():
    registry, record, plan = _open_dependent()
    assessment = _assess(registry, record, plan)
    with pytest.raises(ContractValidationError, match="execution_not_granted"):
        replace(assessment, two_step_execution_completed=True)
    with pytest.raises(ContractValidationError, match="execution_not_granted"):
        replace(assessment, grants_issued=2)
    assert "Stage12IntegrationHost.run_nonproduction_multistep" in EXTENSION_POINTS
    assert "Stage12IntegrationHost._consume_step" in EXTENSION_POINTS
    assert "reconcile_stage12_evidence" in EXTENSION_POINTS
    assert "compose_stage12_grounded_response" in EXTENSION_POINTS


def test_unknown_caller_claim_is_rejected():
    registry, record, plan = _open_dependent()
    assert _errors(lambda: _assess(registry, record, plan, caller_claims={"permit": True})) == (
        "invalid_caller_claim",
    )


def test_idempotency_key_must_match_the_host_formula():
    registry, record, plan = _open_dependent()
    requirements = requirements_for_two_live_ops_steps(record, plan)
    renamed = (
        replace(requirements[0], required_idempotency_key="grant-other-live-1"),
        replace(requirements[1], required_idempotency_key="grant-other-live-2"),
    )
    assessment = _assess(registry, record, plan, requirements=renamed)
    assert _status(assessment, "separate_idempotency_nonce_fence") == "failed"
    assert "grant-{planning_session_id}-{step_id}" in next(
        item.detail for item in assessment.checks if item.code == "separate_idempotency_nonce_fence"
    )
