"""Retained-plan ingress admissions.

Each retained invocation is admitted through the existing proof port.
A second proof id is a second admission. Reusing a proof id is rejected.
Closing or invalidating the session after admission does not erase that
proof and does not return a binding.
"""

from __future__ import annotations

import threading

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_application_principal import (
    HOST_INGRESS_PROOF_REQUIREMENTS,
    NonproductionPrincipalProofPort,
    PrincipalRecordKind,
    issue_production_application_principal,
)
from wilvor_ai.master_contracts import MasterInvocationAuthorization, MasterPurpose
from wilvor_ai.master_execution_grants import issue_production_execution_grant
from wilvor_ai.master_host_ingress_policy_integration import (
    NonproductionIdentityPolicyBinding,
)
from wilvor_ai.master_planning_session import MasterPlanningSessionRegistry
from wilvor_ai.master_routing import MasterRouteExecutionAuthority, MasterRoutePlan
from wilvor_ai.master_runtime_policy import (
    MasterRuntimePolicyDecision,
    PolicyAuthorityOrigin,
)
from wilvor_ai.master_session_origin_boundary import (
    AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE,
    INVOCATION_SELECTION_LIMIT,
)
from wilvor_ai.sprint3c_ingress_principal import Sprint3CIngressPrincipalResult
from wilvor_ai.stage12_ingress_principal import (
    Stage12IngressPrincipalResult,
    issue_stage12_production_principal,
)
from tests.contracts.test_master_planning_session import (
    LIVE,
    _context,
    _live,
    _proposal,
    _work,
)
from tests.contracts.test_stage12_ingress_principal import (
    APPLICATION_TIME,
    CORRELATION,
    EVALUATION_EPOCH,
    GATEWAY_REQUEST,
    MASTER_REQUEST,
    OTHER_CORRELATION,
    OTHER_ISSUER,
    OTHER_REQUEST,
    SCOPE,
    _DirectInvokeContext,
    _errors,
    _event,
    _host,
    _manifest,
    _port,
    _server,
)


PROOF_ONE = "proof-retained-live-1"
PROOF_TWO = "proof-retained-live-2"


def _open_retained(
    *,
    register: bool = True,
    master_request_id: str = MASTER_REQUEST,
    correlation_id: str = CORRELATION,
):
    registry = MasterPlanningSessionRegistry()
    record = registry.open_session(
        _proposal(_work(LIVE), (_live("live-1"), _live("live-2"))),
        _context(
            master_request_id=master_request_id,
            correlation_id=correlation_id,
            application_request_time_utc=APPLICATION_TIME,
        ),
    )
    plan = registry.plan_for(record)
    first, second = plan.steps[0].invocation, plan.steps[1].invocation
    if register:
        retained = registry.associate_plan_invocations(record, (first, second))
        assert retained == (first, second)
        assert retained[0] is first and retained[1] is second
    return registry, record, plan, first, second


def _proof(port):
    return port._inner._inner._proof


_UNSET = object()


def _evaluate_member(port, registry, record, invocation, proof_id, **overrides):
    host_identity = overrides.pop("host_identity", _UNSET)
    if host_identity is _UNSET:
        host_identity = _host(record, proof_id=proof_id)
    values = {
        "manifest": _manifest(),
        "event": _event(),
        "host_identity": host_identity,
        "registry": registry,
        "planning_record": record,
        "invocation": invocation,
        "server": _server(),
        "evaluation_epoch": EVALUATION_EPOCH,
        "lambda_context": _DirectInvokeContext(),
        "trusted": True,
    }
    values.update(overrides)
    return port.evaluate_retained_member(**values)


def _legacy_evaluate(port, registry, record, invocation, proof_id):
    return port.evaluate(
        manifest=_manifest(),
        event=_event(),
        host_identity=_host(record, proof_id=proof_id),
        registry=registry,
        planning_record=record,
        invocation=invocation,
        server=_server(),
        evaluation_epoch=EVALUATION_EPOCH,
        lambda_context=_DirectInvokeContext(),
        trusted=True,
    )


def test_two_retained_members_receive_independent_synthetic_admissions():
    registry, record, _plan, first, second = _open_retained()
    port = _port()
    left = _evaluate_member(
        port,
        registry,
        record,
        first,
        PROOF_ONE,
        server=_server(idempotency_key="idem-retained-1"),
    )
    right = _evaluate_member(
        port,
        registry,
        record,
        second,
        PROOF_TWO,
        server=_server(idempotency_key="idem-retained-2"),
    )

    assert type(left) is Stage12IngressPrincipalResult
    assert type(right) is Stage12IngressPrincipalResult
    assert type(left.sprint3c_result) is Sprint3CIngressPrincipalResult
    assert type(right.sprint3c_result) is Sprint3CIngressPrincipalResult
    assert type(left.sprint3c_result.binding) is NonproductionIdentityPolicyBinding
    assert type(right.sprint3c_result.binding) is NonproductionIdentityPolicyBinding
    assert left.principal is not right.principal
    assert left.principal_ref != right.principal_ref
    assert left.principal_ref.startswith("synthetic-")
    assert right.principal_ref.startswith("synthetic-")
    assert left.handoff.proof_id == PROOF_ONE
    assert right.handoff.proof_id == PROOF_TWO
    assert left.handoff.proof_id != right.handoff.proof_id
    assert left.handoff.master_request_id == right.handoff.master_request_id == MASTER_REQUEST
    assert left.handoff.planning_session_id == right.handoff.planning_session_id == record.session_id
    assert left.handoff.correlation_id == right.handoff.correlation_id == CORRELATION
    assert left.handoff.gateway_request_id == right.handoff.gateway_request_id == GATEWAY_REQUEST
    assert left.handoff.invocation_id == first.invocation_id
    assert right.handoff.invocation_id == second.invocation_id
    assert left.handoff.invocation_id != right.handoff.invocation_id
    assert left.handoff.step_id == "live-1"
    assert right.handoff.step_id == "live-2"
    assert (
        left.sprint3c_result.binding.specialist_request_id
        != right.sprint3c_result.binding.specialist_request_id
    )
    assert left.sprint3c_result.binding.server_inputs.idempotency_key == "idem-retained-1"
    assert right.sprint3c_result.binding.server_inputs.idempotency_key == "idem-retained-2"
    assert _proof(port)._proofs == {PROOF_ONE, PROOF_TWO}
    with pytest.raises(ContractValidationError, match="invalid_session_state"):
        registry.selected_invocation(record)


def test_both_admissions_stay_deny_and_issue_no_production_grant():
    registry, record, _plan, first, second = _open_retained()
    port = _port()
    results = (
        _evaluate_member(port, registry, record, first, PROOF_ONE),
        _evaluate_member(port, registry, record, second, PROOF_TWO),
    )
    for result in results:
        binding = result.sprint3c_result.binding
        assert result.policy_evaluation.decision is MasterRuntimePolicyDecision.DENY
        assert binding.policy_decision is MasterRuntimePolicyDecision.DENY
        assert result.policy_evaluation.authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
        assert binding.policy_authority_origin is PolicyAuthorityOrigin.NOT_ESTABLISHED
        assert binding.execution_authority is MasterRouteExecutionAuthority.DENIED
        assert result.grant_eligible is False
        assert result.production_principal_issued is False
        assert result.principal.production_principal is False
        assert result.principal.execution_permitted is False
        assert binding.permit_issued is False
        assert binding.redeemable is False
        assert binding.allows_specialist_execution() is False
        assert binding.unmet_host_ingress_proofs == HOST_INGRESS_PROOF_REQUIREMENTS
        assert result.sprint3c_result.unmet_host_ingress_proofs == HOST_INGRESS_PROOF_REQUIREMENTS
    assert INVOCATION_SELECTION_LIMIT == 1
    assert AUTHORIZED_MULTI_INVOCATION_EXECUTION_AVAILABLE is False
    assert _errors(lambda: issue_production_execution_grant()) == (
        "production_grant_issuance_closed",
    )
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: issue_production_application_principal(results[0].principal)
    )
    assert "production_principal_issuance_unavailable" in _errors(
        lambda: issue_stage12_production_principal(results[1].principal)
    )


def test_replayed_proof_and_same_invocation_are_rejected():
    registry, record, _plan, first, second = _open_retained()
    port = _port()
    admitted = _evaluate_member(port, registry, record, first, PROOF_ONE)
    replayed_same = _errors(
        lambda: _evaluate_member(port, registry, record, first, PROOF_ONE)
    )
    replayed_other = _errors(
        lambda: _evaluate_member(port, registry, record, second, PROOF_ONE)
    )
    presented = _errors(lambda: port.present_again(admitted))

    assert replayed_same == ("replayed_principal",)
    assert replayed_other == ("replayed_principal",)
    assert presented == ("replayed_principal",)
    assert admitted.principal.record_kind is PrincipalRecordKind.SYNTHETIC_TEST_ADMISSION
    assert admitted.sprint3c_result.binding.consumed_record_kind is (
        PrincipalRecordKind.CONSUMED_SYNTHETIC_ADMISSION
    )
    assert _proof(port)._proofs == {PROOF_ONE}
    second = _evaluate_member(port, registry, record, second, PROOF_TWO)
    assert second.handoff.proof_id == PROOF_TWO
    assert _proof(port)._proofs == {PROOF_ONE, PROOF_TWO}


def test_copied_unregistered_and_foreign_members_are_rejected():
    registry, record, plan, first, second = _open_retained()
    port = _port()
    copied = MasterInvocationAuthorization.from_dict(first.to_dict())
    reconstructed = MasterRoutePlan.from_dict(plan.to_dict()).steps[0].invocation
    bare_registry, bare_record, _bare_plan, bare_first, _bare_second = _open_retained(register=False)
    foreign_registry, foreign_record, _foreign_plan, foreign, _foreign_second = _open_retained(
        master_request_id="master-req-foreign",
        correlation_id="corr-foreign",
    )
    _collision_registry, _collision_record, _collision_plan, collision, _collision_second = (
        _open_retained()
    )

    assert copied is not first and copied.invocation_id == first.invocation_id
    assert reconstructed is not first
    assert foreign.invocation_id != first.invocation_id
    assert collision is not first and collision.invocation_id == first.invocation_id
    assert _errors(
        lambda: _evaluate_member(port, registry, record, copied, "proof-copied")
    ) == ("copied_invocation_identifier",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, reconstructed, "proof-reconstructed")
    ) == ("copied_invocation_identifier",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, collision, "proof-collision")
    ) == ("copied_invocation_identifier",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, first.invocation_id, "proof-string")
    ) == ("copied_invocation_identifier",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, object(), "proof-forged")
    ) == ("forged_invocation_rejected",)
    assert _errors(
        lambda: _evaluate_member(port, bare_registry, bare_record, bare_first, "proof-unregistered")
    ) == ("invocation_not_retained",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, foreign, "proof-foreign")
    ) == ("wrong_invocation",)
    assert _errors(
        lambda: _evaluate_member(
            port,
            foreign_registry,
            foreign_record,
            first,
            "proof-foreign-record",
        )
    ) == ("wrong_invocation",)
    assert second is plan.steps[1].invocation
    assert _proof(port)._proofs == set()


def test_cross_principal_and_cross_session_substitution_is_rejected():
    registry, record, _plan, first, second = _open_retained()
    other_registry, other_record, _other_plan, _other_first, _other_second = _open_retained()
    port = _port()
    admitted = _evaluate_member(port, registry, record, first, PROOF_ONE)

    assert _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            second,
            "proof-injected-principal",
            host_identity=admitted.principal,
        )
    ) == ("synthetic_admission_not_production_principal",)
    assert "cross_session_principal" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            second,
            "proof-other-session",
            host_identity=_host(
                record,
                planning_session_id=other_record.session_id,
                proof_id="proof-other-session",
            ),
        )
    )
    assert "confused_deputy" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            second,
            "proof-other-request",
            host_identity=_host(
                record,
                master_request_id=OTHER_REQUEST,
                proof_id="proof-other-request",
            ),
        )
    )
    assert "confused_deputy" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            second,
            "proof-other-correlation",
            host_identity=_host(
                record,
                correlation_id=OTHER_CORRELATION,
                proof_id="proof-other-correlation",
            ),
        )
    )
    assert "purpose_mismatch" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            second,
            "proof-other-purpose",
            host_identity=_host(
                record,
                purpose=MasterPurpose.DISCOVERY,
                proof_id="proof-other-purpose",
            ),
        )
    )
    assert _errors(
        lambda: _evaluate_member(
            port,
            other_registry,
            record,
            second,
            "proof-foreign-registry",
        )
    ) == ("foreign_session",)
    assert _proof(port)._proofs == {PROOF_ONE}


def test_missing_issuer_audience_scopes_and_host_proof_are_rejected():
    registry, record, _plan, first, _second = _open_retained()
    port = _port()
    missing_issuer = _event()
    issuer_claims = missing_issuer["requestContext"]["authorizer"]["jwt"]["claims"]  # type: ignore[index]
    del issuer_claims["iss"]
    missing_audience = _event()
    audience_claims = missing_audience["requestContext"]["authorizer"]["jwt"]["claims"]  # type: ignore[index]
    del audience_claims["aud"]

    assert "missing_claim" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-missing-issuer",
            event=missing_issuer,
        )
    )
    assert "missing_claim" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-missing-audience",
            event=missing_audience,
        )
    )
    assert "issuer_mismatch" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-host-issuer",
            host_identity=_host(record, issuer=OTHER_ISSUER, proof_id="proof-host-issuer"),
        )
    )
    assert "missing_required_scope" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-missing-scope",
            event=_event(scopes=["wilvor.ai.other"]),
            host_identity=_host(
                record,
                scopes=("wilvor.ai.other",),
                proof_id="proof-missing-scope",
            ),
        )
    )
    assert "scope_mismatch" in _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-extra-scope",
            event=_event(scopes=[SCOPE, "wilvor.ai.admin"]),
            host_identity=_host(
                record,
                scopes=(SCOPE, "wilvor.ai.admin"),
                proof_id="proof-extra-scope",
            ),
        )
    )
    assert _errors(
        lambda: _evaluate_member(
            port,
            registry,
            record,
            first,
            "proof-missing-host",
            host_identity=None,
        )
    ) == ("untrusted_identity_not_authority",)
    assert _proof(port)._proofs == set()

    admitted = _evaluate_member(port, registry, record, first, PROOF_ONE)
    assert admitted.sprint3c_result.unmet_host_ingress_proofs == HOST_INGRESS_PROOF_REQUIREMENTS
    assert admitted.sprint3c_result.host_ingress_proof_standing.value == "UNRESOLVED"


def test_session_closed_or_invalidated_before_admission_records_no_proof():
    closed_registry, closed_record, _closed_plan, closed_first, _closed_second = _open_retained()
    invalid_registry, invalid_record, _invalid_plan, invalid_first, _invalid_second = _open_retained()
    closed_port = _port()
    invalid_port = _port()
    closed_registry.close(closed_record)
    invalid_registry.invalidate(invalid_record)

    assert _errors(
        lambda: _evaluate_member(
            closed_port,
            closed_registry,
            closed_record,
            closed_first,
            "proof-closed-before",
        )
    ) == ("session_closed",)
    assert _errors(
        lambda: _evaluate_member(
            invalid_port,
            invalid_registry,
            invalid_record,
            invalid_first,
            "proof-invalid-before",
        )
    ) == ("session_invalidated",)
    assert _proof(closed_port)._proofs == set()
    assert _proof(invalid_port)._proofs == set()


def _admit_while_blocked(port, registry, record, invocation, mutate):
    """Block inside the real admit, mutate the session, then finish admission.

    The proof class has slots, so the instance method cannot be replaced.
    The class function is restored before this helper returns.
    """

    proof = _proof(port)
    original = NonproductionPrincipalProofPort.admit
    started = threading.Event()
    release = threading.Event()
    saved: dict[str, object] = {}
    outcome: dict[str, object] = {}

    def wrapped(self, observation, authority, **kwargs):
        if self is not proof:
            return original(self, observation, authority, **kwargs)
        saved["observation"] = observation
        saved["authority"] = authority
        saved["kwargs"] = kwargs
        started.set()
        assert release.wait(timeout=3)
        descriptor = original(self, observation, authority, **kwargs)
        saved["descriptor"] = descriptor
        return descriptor

    def run():
        try:
            _evaluate_member(port, registry, record, invocation, PROOF_DURING)
            outcome["returned"] = True
        except ContractValidationError as error:
            outcome["errors"] = error.errors
        except Exception as error:  # noqa: BLE001 - the test reports an unexpected failure
            outcome["unexpected"] = error

    NonproductionPrincipalProofPort.admit = wrapped
    worker = threading.Thread(target=run, daemon=True)
    lock_held = True
    try:
        worker.start()
        assert started.wait(timeout=3)
        invalidator = threading.Thread(target=mutate, daemon=True)
        invalidator.start()
        invalidator.join(timeout=2)
        lock_held = invalidator.is_alive()
    finally:
        release.set()
        worker.join(timeout=5)
        NonproductionPrincipalProofPort.admit = original

    def replay(observation, authority, **kwargs):
        return original(proof, observation, authority, **kwargs)

    return proof, replay, saved, outcome, lock_held, worker.is_alive()


PROOF_DURING = "proof-during-admission"


def test_invalidation_during_admission_keeps_the_proof_consumed():
    registry, record, _plan, first, _second = _open_retained()
    port = _port()
    proof, original, saved, outcome, lock_held, worker_alive = _admit_while_blocked(
        port,
        registry,
        record,
        first,
        lambda: registry.invalidate(record),
    )

    assert lock_held is False
    assert worker_alive is False
    assert outcome.get("unexpected") is None
    assert outcome.get("returned") is None
    assert outcome["errors"] == ("session_invalidated",)
    assert PROOF_DURING in proof._proofs
    assert proof.lifecycle(saved["descriptor"]) is PrincipalRecordKind.CONSUMED_SYNTHETIC_ADMISSION
    assert _errors(
        lambda: original(saved["observation"], saved["authority"], **saved["kwargs"])
    ) == ("replayed_principal",)
    assert _errors(
        lambda: _evaluate_member(port, registry, record, first, "proof-after-invalidation")
    ) == ("session_invalidated",)
    assert "proof-after-invalidation" not in proof._proofs
    assert PROOF_DURING in proof._proofs


def test_close_during_admission_keeps_the_proof_consumed():
    registry, record, _plan, first, _second = _open_retained()
    port = _port()
    proof, original, saved, outcome, lock_held, worker_alive = _admit_while_blocked(
        port,
        registry,
        record,
        first,
        lambda: registry.close(record),
    )

    assert lock_held is False
    assert worker_alive is False
    assert outcome.get("unexpected") is None
    assert outcome["errors"] == ("session_closed",)
    assert PROOF_DURING in proof._proofs
    assert proof.lifecycle(saved["descriptor"]) is PrincipalRecordKind.CONSUMED_SYNTHETIC_ADMISSION
    assert _errors(
        lambda: original(saved["observation"], saved["authority"], **saved["kwargs"])
    ) == ("replayed_principal",)


def test_concurrent_retained_evaluations_admit_separate_proofs():
    registry, record, _plan, first, second = _open_retained()
    port = _port()
    barrier = threading.Barrier(2)
    results: list[Stage12IngressPrincipalResult] = []
    errors: list[BaseException] = []
    guard = threading.Lock()

    def run(invocation, proof_id):
        try:
            barrier.wait(timeout=5)
            result = _evaluate_member(port, registry, record, invocation, proof_id)
            with guard:
                results.append(result)
        except BaseException as error:  # noqa: BLE001 - reported below
            with guard:
                errors.append(error)

    threads = (
        threading.Thread(target=run, args=(first, "proof-concurrent-1"), daemon=True),
        threading.Thread(target=run, args=(second, "proof-concurrent-2"), daemon=True),
    )
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert {thread.is_alive() for thread in threads} == {False}
    assert len(results) == 2
    assert {item.handoff.proof_id for item in results} == {
        "proof-concurrent-1",
        "proof-concurrent-2",
    }
    assert results[0].principal is not results[1].principal
    assert results[0].principal_ref != results[1].principal_ref
    assert {item.handoff.gateway_request_id for item in results} == {GATEWAY_REQUEST}
    assert {item.handoff.planning_session_id for item in results} == {record.session_id}
    assert _proof(port)._proofs == {"proof-concurrent-1", "proof-concurrent-2"}


def test_legacy_api_rejects_a_second_selection():
    registry, record, _plan, first, second = _open_retained()
    port = _port()
    assert registry.associate_invocation(record, first) is first
    assert registry.selected_invocation(record) is first
    assert _errors(lambda: registry.associate_invocation(record, second)) == (
        "multiple_invocations_rejected",
    )
    assert "wrong_invocation" in _errors(
        lambda: _legacy_evaluate(port, registry, record, second, "proof-legacy-second")
    )
    assert "wrong_invocation" in _errors(
        lambda: port._inner._inner.bind(
            manifest=_manifest(),
            event=_event(),
            host_identity=_host(record, proof_id="proof-legacy-bind"),
            registry=registry,
            planning_record=record,
            invocation=second,
            server=_server(),
            evaluation_epoch=EVALUATION_EPOCH,
        )
    )
    assert _proof(port)._proofs == set()
    retained = _evaluate_member(port, registry, record, second, PROOF_TWO)
    assert retained.handoff.invocation_id == second.invocation_id
    assert retained.handoff.proof_id == PROOF_TWO
    assert registry.selected_invocation(record) is first
