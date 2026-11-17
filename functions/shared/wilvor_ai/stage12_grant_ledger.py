"""Stage 12 grant and durable-ledger boundary for Agents C and D.

This module does not issue production grants and does not construct a
second ledger. Local consumption goes through ``Sprint4SecurityLedgerPort``
into ``Sprint3CDurableGrantLedger``, whose reviewed write is one
``TransactWriteItems`` of two ``CONDITIONAL_PUT_ABSENT`` puts. A later
fenced replace uses ``conditional_replace_expression``. Those calls are
not described as the missing production single-use consume.

A consumed attempt fences one ledger record. It does not mean a
specialist ran. ``required_atomic_single_use_interface().implemented``
stays false. An injected client is not verified AWS provenance. A local
harness grant is not a production grant.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_execution_grants import (
    DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE,
    HMAC_PREVENTS_REPLAY,
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    PRODUCTION_SIGNING_KEY_STORE_INTEGRATED,
    GrantLifecycle,
    GrantRejectionReason,
    LocalHarnessGrantIssuer,
    MasterExecutionGrantEnvelope,
    MasterExecutionGrantEvaluation,
    bind_production_grant_to_master_ledger,
    evaluate_grant_envelope,
    issue_production_execution_grant,
    refuse_production_grant_issuance,
)
from wilvor_ai.master_execution_ledger import (
    CONDITIONAL_PUT_ABSENT,
    DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE,
    GRANT_NONCE_ROTATES_ON_TAKEOVER,
    TTL_DELETION_IS_CORRECTNESS,
    LedgerStoreUnavailable,
    MasterExecutionAttemptFenceCheck,
    MasterExecutionLedgerOutcome,
    MasterExecutionLedgerRejection,
    MasterExecutionLedgerResult,
    MasterExecutionLedgerState,
    conditional_replace_expression,
)
from wilvor_ai.master_host_grant_ledger_integration import required_atomic_single_use_interface
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.sprint3c_grant_ledger import (
    HOST_CANCEL_REASON,
    SPRINT3C_DISTRIBUTED_EXACTLY_ONCE,
    SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED,
    DurableConsumeResult,
    DurableConsumedAttempt,
    Sprint3CDurableGrantLedger,
    Sprint3CIdentityBinding,
    bind_recorded_deny_identity,
    ledger_envelope_from_grant,
)
from wilvor_ai.sprint4_security_ledger import (
    SPRINT4_ATOMIC_ADMISSION_IS_NATIVE_EXECUTION,
    SPRINT4_DISTRIBUTED_EXACTLY_ONCE,
    SPRINT4_LEDGER_WRITES_ENABLED,
    SPRINT4_LIVE_AWS_ENABLED,
    Sprint4AdmissionKind,
    Sprint4AdmissionResult,
    Sprint4SecurityLedgerPort,
    Sprint4TimeoutClass,
)


STAGE12_GRANT_LEDGER_SCHEMA_VERSION = "wilvor.ai.stage12.grant_ledger.v1"
STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED = False
STAGE12_DISTRIBUTED_EXACTLY_ONCE = False
STAGE12_VERIFIED_AWS_PROVENANCE = False
STAGE12_SPECIALIST_EXECUTION_AUTHORIZED = False
STAGE12_LEDGER_AUTHORIZES_SPECIALIST_SUCCESS = False

_PROHIBITED_LEDGER_APIS = ("Scan", "Query", "DeleteItem", "BatchWriteItem", "UpdateItem")
_EXPIRY_REJECTIONS = frozenset(
    {
        MasterExecutionLedgerRejection.DEADLINE_EXPIRED,
        MasterExecutionLedgerRejection.LEASE_EXPIRED,
        MasterExecutionLedgerRejection.NON_IDEMPOTENT_REPEAT_PROHIBITED,
    }
)
_EXPIRY_TIMEOUTS = frozenset(
    {
        Sprint4TimeoutClass.DEADLINE_BEFORE_START,
        Sprint4TimeoutClass.LEASE_EXPIRED_STARTED,
        Sprint4TimeoutClass.LEASE_EXPIRED_TAKEOVER_PROHIBITED,
    }
)


class Stage12AttemptDisposition(str, Enum):
    """What this call did. None of these values is specialist success."""

    NEWLY_CONSUMED = "NEWLY_CONSUMED"
    REPLAYED = "REPLAYED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELED = "CANCELED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class Stage12MissingAuthority(str, Enum):
    """Authority this boundary cannot establish. Reporting it does not grant it."""

    PRODUCTION_GRANT_ISSUANCE_CLOSED = "production_grant_issuance_closed"
    LEDGER_NOT_INTEGRATED = "ledger_not_integrated"
    ATOMIC_SINGLE_USE_NOT_IMPLEMENTED = "required_atomic_single_use_not_implemented"
    VERIFIED_AWS_PROVENANCE_NOT_ESTABLISHED = "verified_aws_provenance_not_established"
    DISTRIBUTED_EXACTLY_ONCE_NOT_ACHIEVED = "distributed_exactly_once_not_achieved"
    POLICY_EVALUATION_NOT_A_PERMIT = "policy_evaluation_is_not_a_permit"
    SPECIALIST_EXECUTION_NOT_GRANTED = "specialist_execution_not_granted"
    DURABLE_MASTER_LEDGER_CONSUMPTION_UNAVAILABLE = "durable_master_ledger_consumption_unavailable"


_ALWAYS_UNAVAILABLE = (
    Stage12MissingAuthority.PRODUCTION_GRANT_ISSUANCE_CLOSED,
    Stage12MissingAuthority.LEDGER_NOT_INTEGRATED,
    Stage12MissingAuthority.ATOMIC_SINGLE_USE_NOT_IMPLEMENTED,
    Stage12MissingAuthority.VERIFIED_AWS_PROVENANCE_NOT_ESTABLISHED,
    Stage12MissingAuthority.DISTRIBUTED_EXACTLY_ONCE_NOT_ACHIEVED,
    Stage12MissingAuthority.SPECIALIST_EXECUTION_NOT_GRANTED,
    Stage12MissingAuthority.DURABLE_MASTER_LEDGER_CONSUMPTION_UNAVAILABLE,
)


def _assert_closed() -> None:
    if STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED is not False:
        raise ContractValidationError("production_grant_issuance_closed")
    if STAGE12_DISTRIBUTED_EXACTLY_ONCE is not False:
        raise ContractValidationError("distributed_exactly_once_not_achieved")
    if STAGE12_VERIFIED_AWS_PROVENANCE is not False:
        raise ContractValidationError("durable_adapter_type_is_not_aws_provenance")
    if STAGE12_SPECIALIST_EXECUTION_AUTHORIZED is not False:
        raise ContractValidationError("specialist_execution_not_granted")
    if STAGE12_LEDGER_AUTHORIZES_SPECIALIST_SUCCESS is not False:
        raise ContractValidationError("ledger_transaction_is_not_native_execution")
    if PRODUCTION_GRANT_ISSUANCE_AVAILABLE is not False:
        raise ContractValidationError("production_grant_issuance_closed")
    if PRODUCTION_SIGNING_KEY_STORE_INTEGRATED is not False:
        raise ContractValidationError("production_grant_issuance_closed")
    if DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE is not False:
        raise ContractValidationError("ledger_not_integrated")
    if HMAC_PREVENTS_REPLAY is not False:
        raise ContractValidationError("hmac_does_not_prevent_replay")
    if GRANT_NONCE_ROTATES_ON_TAKEOVER is not False:
        raise ContractValidationError("grant_nonce_rotated_on_takeover")
    if DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE is not False:
        raise ContractValidationError("durable_adapter_type_is_not_aws_provenance")
    if TTL_DELETION_IS_CORRECTNESS is not False:
        raise ContractValidationError("ttl_deletion_is_not_correctness")
    if SPRINT3C_PRODUCTION_GRANT_LEDGER_ENABLED is not False:
        raise ContractValidationError("production_grant_issuance_closed")
    if SPRINT3C_DISTRIBUTED_EXACTLY_ONCE is not False:
        raise ContractValidationError("distributed_exactly_once_not_achieved")
    if SPRINT4_LEDGER_WRITES_ENABLED is not False or SPRINT4_LIVE_AWS_ENABLED is not False:
        raise ContractValidationError("sprint4_live_aws_not_executed")
    if SPRINT4_DISTRIBUTED_EXACTLY_ONCE is not False or SPRINT4_ATOMIC_ADMISSION_IS_NATIVE_EXECUTION is not False:
        raise ContractValidationError("atomic_admission_is_not_native_execution")
    interface = required_atomic_single_use_interface()
    if interface.implemented is not False or interface.distributed_exactly_once is not False:
        raise ContractValidationError("required_atomic_single_use_not_implemented")


def stage12_consumption_guarantees() -> dict[str, object]:
    """State which consume guarantees this boundary actually has.

    The conditional expressions are the existing ones. The production
    single-use interface, AWS provenance, and specialist success are not.
    """

    _assert_closed()
    interface = required_atomic_single_use_interface()
    return {
        "schema_version": STAGE12_GRANT_LEDGER_SCHEMA_VERSION,
        "conditional_put_absent": CONDITIONAL_PUT_ABSENT,
        "conditional_replace_exact": conditional_replace_expression("any", False),
        "conditional_replace_unexpired": conditional_replace_expression("unexpired", False),
        "conditional_replace_expired": conditional_replace_expression("expired", False),
        "consume_transaction": "Sprint3CDurableGrantLedger.transact_write_items",
        "separate_writes_described_as_atomic": False,
        "atomic_single_use_implemented": interface.implemented,
        "distributed_exactly_once": False,
        "verified_aws_provenance": False,
        "local_grant_is_production_grant": False,
        "injected_client_is_verified_aws_provenance": False,
        "grant_nonce_rotates_on_takeover": False,
        "hmac_prevents_replay": False,
        "ttl_deletion_is_correctness": False,
        "specialist_execution_authorized": False,
        "ledger_authorizes_specialist_success": False,
        "production_grant_issuance_enabled": False,
        "prohibited_apis": _PROHIBITED_LEDGER_APIS,
        "host_cancel_reason": HOST_CANCEL_REASON,
        "execution_authority": MasterRouteExecutionAuthority.DENIED.value,
    }


@dataclass(frozen=True)
class Stage12DownstreamConsumedAttempt:
    """Fence Agents C and D may read. Readable does not dispatch a specialist.

    ``current_fence_readable`` is true only for a ``STARTED`` attempt this
    boundary still binds to the same owner, token, fence, and nonce.
    ``fresh_consumption`` is true only for ``NEWLY_CONSUMED``. A replay
    keeps that fence and does not open a second start.
    """

    disposition: Stage12AttemptDisposition
    fresh_consumption: bool
    current_fence_readable: bool
    attempt: DurableConsumedAttempt | None = None
    owner_id: str | None = None
    attempt_token: str | None = None
    fence_epoch: int | None = None
    grant_nonce: str | None = None
    idempotency_key: str | None = None
    payload_fingerprint: str | None = None
    principal_ref: str | None = None
    master_request_id: str | None = None
    planning_session_id: str | None = None
    step_id: str | None = None
    invocation_id: str | None = None
    policy_revision: str | None = None
    resource_scope: str | None = None
    region_scope: str | None = None
    deadline_utc: str | None = None
    correlation_id: str | None = None
    ledger_state: MasterExecutionLedgerState | None = None
    opens_second_start: bool = False
    specialist_executed: bool = False
    execution_permitted: bool = False
    dispatch_permitted: bool = False
    production_grant: bool = False
    verified_aws_provenance: bool = False
    distributed_exactly_once: bool = False
    ledger_authorizes_specialist_success: bool = False

    def __post_init__(self) -> None:
        _assert_closed()
        if not isinstance(self.disposition, Stage12AttemptDisposition):
            raise ContractValidationError("invalid_stage12_disposition")
        if type(self.fresh_consumption) is not bool or type(self.current_fence_readable) is not bool:
            raise ContractValidationError("invalid_stage12_disposition")
        for flag in (
            self.opens_second_start,
            self.specialist_executed,
            self.execution_permitted,
            self.dispatch_permitted,
            self.production_grant,
            self.verified_aws_provenance,
            self.distributed_exactly_once,
            self.ledger_authorizes_specialist_success,
        ):
            if flag is not False:
                raise ContractValidationError("execution_not_granted")
        if self.fresh_consumption and self.disposition is not Stage12AttemptDisposition.NEWLY_CONSUMED:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.current_fence_readable:
            attempt = self.attempt
            if attempt is None or attempt.state is not MasterExecutionLedgerState.STARTED:
                raise ContractValidationError("invalid_stage12_disposition")
            if self.disposition not in {
                Stage12AttemptDisposition.NEWLY_CONSUMED,
                Stage12AttemptDisposition.REPLAYED,
            }:
                raise ContractValidationError("invalid_stage12_disposition")
            if self.fresh_consumption is not (self.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED):
                raise ContractValidationError("invalid_stage12_disposition")
            expected = (
                (self.owner_id, attempt.owner_id),
                (self.attempt_token, attempt.attempt_token),
                (self.fence_epoch, attempt.fence_epoch),
                (self.grant_nonce, attempt.grant_nonce),
                (self.idempotency_key, attempt.idempotency_key),
                (self.payload_fingerprint, attempt.payload_fingerprint),
                (self.principal_ref, attempt.principal_ref),
                (self.master_request_id, attempt.master_request_id),
                (self.planning_session_id, attempt.planning_session_id),
                (self.step_id, attempt.step_id),
                (self.invocation_id, attempt.invocation_id),
                (self.policy_revision, attempt.policy_revision),
                (self.resource_scope, attempt.resource_scope),
                (self.region_scope, attempt.region_scope),
                (self.deadline_utc, attempt.deadline_utc),
                (self.correlation_id, attempt.correlation_id),
                (self.ledger_state, attempt.state),
            )
            if any(left != right for left, right in expected):
                raise ContractValidationError("invalid_stage12_disposition")
            if attempt.specialist_executed or attempt.execution_permitted or attempt.dispatch_permitted:
                raise ContractValidationError("execution_not_granted")
            return
        if self.fresh_consumption or self.attempt is not None or self.ledger_state is not None:
            raise ContractValidationError("invalid_stage12_disposition")
        if any(
            value is not None
            for value in (
                self.owner_id,
                self.attempt_token,
                self.fence_epoch,
                self.grant_nonce,
                self.idempotency_key,
                self.payload_fingerprint,
                self.principal_ref,
                self.master_request_id,
                self.planning_session_id,
                self.step_id,
                self.invocation_id,
                self.policy_revision,
                self.resource_scope,
                self.region_scope,
                self.deadline_utc,
                self.correlation_id,
            )
        ):
            raise ContractValidationError("invalid_stage12_disposition")

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Stage12ConsumedAttemptOutcome:
    """One boundary result. Boolean context is never acceptance."""

    disposition: Stage12AttemptDisposition
    downstream: Stage12DownstreamConsumedAttempt
    fresh_consumption: bool
    unavailable_authorities: tuple[Stage12MissingAuthority, ...] = _ALWAYS_UNAVAILABLE
    missing_authority: tuple[Stage12MissingAuthority, ...] = ()
    consume: DurableConsumeResult | None = None
    terminal: MasterExecutionLedgerResult | None = None
    fence: MasterExecutionAttemptFenceCheck | None = None
    grant_reason: GrantRejectionReason | None = None
    ledger_rejection: MasterExecutionLedgerRejection | None = None
    store_unavailable: bool = False
    partial_write_is_consumption: bool = False
    local_grant_is_production_grant: bool = False
    fake_client_is_verified_aws_provenance: bool = False
    specialist_execution_succeeded: bool = False
    ledger_authorizes_specialist_success: bool = False
    production_grant: bool = False
    verified_aws_provenance: bool = False
    distributed_exactly_once: bool = False
    execution_permitted: bool = False
    dispatch_permitted: bool = False
    grant_nonce_rotates_on_takeover: bool = False
    ttl_absence_is_first_use: bool = False
    opens_second_start: bool = False
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED

    def __post_init__(self) -> None:
        _assert_closed()
        if not isinstance(self.disposition, Stage12AttemptDisposition):
            raise ContractValidationError("invalid_stage12_disposition")
        if type(self.downstream) is not Stage12DownstreamConsumedAttempt:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.downstream.disposition is not self.disposition:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.downstream.fresh_consumption is not self.fresh_consumption:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.unavailable_authorities != _ALWAYS_UNAVAILABLE:
            raise ContractValidationError("invalid_stage12_disposition")
        if not isinstance(self.missing_authority, tuple) or any(
            not isinstance(item, Stage12MissingAuthority) for item in self.missing_authority
        ):
            raise ContractValidationError("invalid_stage12_disposition")
        for flag in (
            self.partial_write_is_consumption,
            self.local_grant_is_production_grant,
            self.fake_client_is_verified_aws_provenance,
            self.specialist_execution_succeeded,
            self.ledger_authorizes_specialist_success,
            self.production_grant,
            self.verified_aws_provenance,
            self.distributed_exactly_once,
            self.execution_permitted,
            self.dispatch_permitted,
            self.grant_nonce_rotates_on_takeover,
            self.ttl_absence_is_first_use,
            self.opens_second_start,
        ):
            if flag is not False:
                raise ContractValidationError("execution_not_granted")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            raise ContractValidationError("execution_authority_not_granted")
        if self.store_unavailable and self.disposition is not Stage12AttemptDisposition.FAILED:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.disposition is Stage12AttemptDisposition.BLOCKED and not self.missing_authority:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.disposition is not Stage12AttemptDisposition.BLOCKED and self.missing_authority:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.ledger_rejection in _EXPIRY_REJECTIONS and self.disposition is not Stage12AttemptDisposition.EXPIRED:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.grant_reason is GrantRejectionReason.EXPIRED and self.disposition is not Stage12AttemptDisposition.EXPIRED:
            raise ContractValidationError("invalid_stage12_disposition")
        if self.fresh_consumption is not (self.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED):
            raise ContractValidationError("invalid_stage12_disposition")
        if self.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED:
            if not self.downstream.current_fence_readable or self.consume is None:
                raise ContractValidationError("invalid_stage12_disposition")
        if self.disposition is Stage12AttemptDisposition.CANCELED:
            if self.downstream.current_fence_readable or self.terminal is None:
                raise ContractValidationError("invalid_stage12_disposition")
            if self.terminal.state is not MasterExecutionLedgerState.FAILED or self.terminal.specialist_executed:
                raise ContractValidationError("invalid_stage12_disposition")
        if self.consume is not None and (
            self.consume.specialist_executed or self.consume.distributed_exactly_once or self.consume.production_grant
        ):
            raise ContractValidationError("execution_not_granted")
        if self.terminal is not None and (self.terminal.specialist_executed or self.terminal.dispatch_permitted):
            raise ContractValidationError("execution_not_granted")
        if self.fence is not None and (self.fence.authorizes_execution or self.fence.specialist_execution_permitted):
            raise ContractValidationError("execution_not_granted")

    def __bool__(self) -> bool:
        return False


def _closed_downstream(disposition: Stage12AttemptDisposition) -> Stage12DownstreamConsumedAttempt:
    return Stage12DownstreamConsumedAttempt(
        disposition=disposition,
        fresh_consumption=False,
        current_fence_readable=False,
    )


def _readable_downstream(
    disposition: Stage12AttemptDisposition,
    attempt: DurableConsumedAttempt,
) -> Stage12DownstreamConsumedAttempt:
    fresh = disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    return Stage12DownstreamConsumedAttempt(
        disposition=disposition,
        fresh_consumption=fresh,
        current_fence_readable=True,
        attempt=attempt,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch,
        grant_nonce=attempt.grant_nonce,
        idempotency_key=attempt.idempotency_key,
        payload_fingerprint=attempt.payload_fingerprint,
        principal_ref=attempt.principal_ref,
        master_request_id=attempt.master_request_id,
        planning_session_id=attempt.planning_session_id,
        step_id=attempt.step_id,
        invocation_id=attempt.invocation_id,
        policy_revision=attempt.policy_revision,
        resource_scope=attempt.resource_scope,
        region_scope=attempt.region_scope,
        deadline_utc=attempt.deadline_utc,
        correlation_id=attempt.correlation_id,
        ledger_state=attempt.state,
    )


def _outcome(
    disposition: Stage12AttemptDisposition,
    *,
    downstream: Stage12DownstreamConsumedAttempt | None = None,
    missing_authority: tuple[Stage12MissingAuthority, ...] = (),
    consume: DurableConsumeResult | None = None,
    terminal: MasterExecutionLedgerResult | None = None,
    fence: MasterExecutionAttemptFenceCheck | None = None,
    grant_reason: GrantRejectionReason | None = None,
    ledger_rejection: MasterExecutionLedgerRejection | None = None,
    store_unavailable: bool = False,
) -> Stage12ConsumedAttemptOutcome:
    view = downstream if downstream is not None else _closed_downstream(disposition)
    return Stage12ConsumedAttemptOutcome(
        disposition=disposition,
        downstream=view,
        fresh_consumption=disposition is Stage12AttemptDisposition.NEWLY_CONSUMED,
        missing_authority=missing_authority,
        consume=consume,
        terminal=terminal,
        fence=fence,
        grant_reason=grant_reason,
        ledger_rejection=ledger_rejection,
        store_unavailable=store_unavailable,
    )


def _blocked(
    missing_authority: tuple[Stage12MissingAuthority, ...],
    *,
    grant_reason: GrantRejectionReason,
) -> Stage12ConsumedAttemptOutcome:
    return _outcome(
        Stage12AttemptDisposition.BLOCKED,
        missing_authority=missing_authority,
        grant_reason=grant_reason,
    )


def _identity_binding(identity: object) -> Sprint3CIdentityBinding:
    if type(identity) is Sprint3CIdentityBinding:
        return identity
    return bind_recorded_deny_identity(identity)


def _policy_blocks_issuance(identity: Sprint3CIdentityBinding) -> bool:
    return identity.policy_decision != "DENY" or identity.authority_origin != "NOT_ESTABLISHED"


def _started_attempt(consume: DurableConsumeResult | None) -> DurableConsumedAttempt | None:
    if consume is None or consume.attempt is None:
        return None
    if consume.attempt.state is not MasterExecutionLedgerState.STARTED:
        return None
    if consume.attempt.specialist_executed or consume.attempt.execution_permitted:
        return None
    return consume.attempt


def _bindings_hold(
    attempt: DurableConsumedAttempt,
    identity: Sprint3CIdentityBinding,
    envelope: MasterExecutionGrantEnvelope,
) -> GrantRejectionReason | None:
    pairs = (
        (attempt.principal_ref, identity.principal_ref, envelope.principal_ref, GrantRejectionReason.PRINCIPAL_MISMATCH),
        (
            attempt.master_request_id,
            identity.master_request_id,
            envelope.master_request_id,
            GrantRejectionReason.MASTER_REQUEST_MISMATCH,
        ),
        (
            attempt.planning_session_id,
            identity.planning_session_id,
            envelope.planning_session_id,
            GrantRejectionReason.SESSION_MISMATCH,
        ),
        (attempt.step_id, identity.step_id, envelope.step_id, GrantRejectionReason.STEP_MISMATCH),
        (
            attempt.invocation_id,
            identity.invocation_id,
            envelope.invocation_id,
            GrantRejectionReason.INVOCATION_MISMATCH,
        ),
        (
            attempt.policy_revision,
            identity.policy_revision,
            envelope.policy_revision,
            GrantRejectionReason.POLICY_REVISION_MISMATCH,
        ),
    )
    for stored, bound, presented, reason in pairs:
        if stored != bound or stored != presented:
            return reason
    if attempt.idempotency_key != envelope.idempotency_key:
        return GrantRejectionReason.IDEMPOTENCY_MISMATCH
    if attempt.correlation_id != envelope.correlation_id:
        return GrantRejectionReason.CORRELATION_MISMATCH
    if attempt.deadline_utc != identity.deadline_utc or attempt.deadline_utc != envelope.deadline_utc:
        return GrantRejectionReason.DEADLINE_MISMATCH
    if identity.purpose is not envelope.purpose or attempt.purpose is not envelope.purpose:
        return GrantRejectionReason.PURPOSE_MISMATCH
    projected = ledger_envelope_from_grant(envelope, principal_ref=identity.principal_ref)
    if attempt.resource_scope != projected.resource_scope:
        return GrantRejectionReason.RESOURCE_SCOPE_MISMATCH
    if attempt.region_scope != projected.region_scope:
        return GrantRejectionReason.REGION_MISMATCH
    if attempt.payload_fingerprint != projected.fingerprint:
        return GrantRejectionReason.IDEMPOTENCY_MISMATCH
    return None


class Stage12GrantLedgerBoundary:
    """Bind a recorded DENY identity to one local consume and one ledger fence.

    The client is injected. This object never constructs a boto3 client and
    never calls ``issue_production_execution_grant`` with a policy evaluation.
    """

    def __init__(
        self,
        *,
        issuer: object,
        client: object,
        token_source: Callable[[], str] | None = None,
    ) -> None:
        _assert_closed()
        self._production_grant_issuance_enabled = False
        self._distributed_exactly_once = False
        self._verified_aws_provenance = False
        self._specialist_execution_authorized = False
        self._ledger_authorizes_specialist_success = False
        if (
            self._production_grant_issuance_enabled is not False
            or self._distributed_exactly_once is not False
            or self._verified_aws_provenance is not False
            or self._specialist_execution_authorized is not False
            or self._ledger_authorizes_specialist_success is not False
        ):
            raise ContractValidationError("execution_not_granted")
        if type(issuer) is not LocalHarnessGrantIssuer:
            raise ContractValidationError("invalid_grant_issuer")
        ledger = Sprint3CDurableGrantLedger(issuer=issuer, client=client, token_source=token_source)
        self._port = Sprint4SecurityLedgerPort(ledger)
        self._issuer = issuer

    @property
    def production_grant_issuance_enabled(self) -> bool:
        return False

    @property
    def distributed_exactly_once(self) -> bool:
        return False

    @property
    def verified_aws_provenance(self) -> bool:
        return False

    @property
    def specialist_execution_authorized(self) -> bool:
        return False

    @property
    def ledger_authorizes_specialist_success(self) -> bool:
        return False

    @property
    def grant_nonce_rotates_on_takeover(self) -> bool:
        return False

    def evaluate_bounds(self, envelope: object) -> MasterExecutionGrantEvaluation:
        """Check ceilings. ``bounds_accepted`` does not issue a grant.

        The envelope lifecycle stays ``DESCRIPTIVE``. The evaluation object
        uses the existing ``EVALUATED`` lifecycle and ``establishes_authority``
        stays false. This method does not relabel that evaluation as a permit.
        """

        _assert_closed()
        if type(envelope) is MasterExecutionGrantEnvelope:
            if envelope.lifecycle is not GrantLifecycle.DESCRIPTIVE or envelope.establishes_authority:
                raise ContractValidationError("execution_not_granted")
            if envelope.production_grant is not False:
                raise ContractValidationError("execution_not_granted")
        evaluation = evaluate_grant_envelope(envelope)
        if (
            evaluation.establishes_authority
            or evaluation.execution_permitted
            or evaluation.dispatch_permitted
            or evaluation.production_grant_issued
            or evaluation.specialist_dispatched
        ):
            raise ContractValidationError("execution_not_granted")
        if evaluation.lifecycle is not GrantLifecycle.EVALUATED:
            raise ContractValidationError("invalid_grant_lifecycle")
        return evaluation

    def issue_from_policy(self, identity: object) -> Stage12ConsumedAttemptOutcome:
        """A policy evaluation is not issued. DENY is not passed to the production issuer."""

        _assert_closed()
        binding = _identity_binding(identity)
        reason = (
            GrantRejectionReason.EVALUATION_NOT_A_GRANT
            if binding.policy_decision == "DENY"
            else GrantRejectionReason.PRODUCTION_ISSUANCE_CLOSED
        )
        return _blocked(
            _ALWAYS_UNAVAILABLE + (Stage12MissingAuthority.POLICY_EVALUATION_NOT_A_PERMIT,),
            grant_reason=reason,
        )

    def reject_production_promotion(self, candidate: object, identity: object) -> Stage12ConsumedAttemptOutcome:
        """Refuse promotion. The closed issuers are not used as a bypass.

        ``refuse_production_grant_issuance`` records why the candidate is not
        a production grant. ``issue_production_execution_grant`` and
        ``bind_production_grant_to_master_ledger`` stay uncalled here so a
        DENY evaluation is not handed to them.
        """

        _assert_closed()
        binding = _identity_binding(identity)
        refusal = refuse_production_grant_issuance(candidate)
        if refusal.production_grant_issued or refusal.establishes_authority or refusal.execution_permitted:
            raise ContractValidationError("execution_not_granted")
        missing = _ALWAYS_UNAVAILABLE
        if binding.policy_decision == "DENY" or binding.authority_origin == "NOT_ESTABLISHED":
            missing = missing + (Stage12MissingAuthority.POLICY_EVALUATION_NOT_A_PERMIT,)
        return _blocked(missing, grant_reason=refusal.reason)

    def consume_local_grant(
        self,
        claim: object,
        *,
        envelope: object,
        principal: object,
        identity: object,
        owner_id: str,
        now_utc: str,
        lease_seconds: int,
        production_requested: bool = False,
        live_aws_requested: bool = False,
    ) -> Stage12ConsumedAttemptOutcome:
        """Verify one local grant and consume it through the existing transaction.

        Production and live-AWS requests return ``BLOCKED`` and do not write.
        A transport failure is ``FAILED`` and is not a consumed attempt.
        """

        _assert_closed()
        if type(production_requested) is not bool or type(live_aws_requested) is not bool:
            raise ContractValidationError("invalid_production_requested")
        binding = _identity_binding(identity)
        if production_requested or live_aws_requested:
            return _blocked(
                _ALWAYS_UNAVAILABLE + (Stage12MissingAuthority.POLICY_EVALUATION_NOT_A_PERMIT,),
                grant_reason=GrantRejectionReason.PRODUCTION_ISSUANCE_CLOSED,
            )
        if _policy_blocks_issuance(binding):
            return _blocked(
                _ALWAYS_UNAVAILABLE + (Stage12MissingAuthority.POLICY_EVALUATION_NOT_A_PERMIT,),
                grant_reason=GrantRejectionReason.EVALUATION_NOT_A_GRANT,
            )
        if type(envelope) is not MasterExecutionGrantEnvelope:
            raise ContractValidationError("invalid_grant_envelope")
        evaluation = self.evaluate_bounds(envelope)
        if not evaluation.bounds_accepted:
            reason = evaluation.reasons[0] if evaluation.reasons else GrantRejectionReason.DENIED_BY_DEFAULT
            return _outcome(Stage12AttemptDisposition.REJECTED, grant_reason=reason)
        try:
            admission = self._port.admit_started(
                claim,
                envelope=envelope,
                principal=principal,
                identity=binding,
                owner_id=owner_id,
                now_utc=now_utc,
                lease_seconds=lease_seconds,
                production_requested=False,
                live_aws_requested=False,
            )
        except LedgerStoreUnavailable:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        return self._from_admission(admission, binding, envelope)

    def check_fence(
        self,
        envelope: object,
        *,
        owner_id: str,
        attempt_token: str,
        fence_epoch: int,
        grant_nonce: str,
        attempt: DurableConsumedAttempt | None = None,
    ) -> Stage12ConsumedAttemptOutcome:
        """Read the current fence. A match is not a new start and not a permit."""

        _assert_closed()
        if type(envelope) is not MasterExecutionGrantEnvelope:
            raise ContractValidationError("invalid_grant_envelope")
        check = self._port.fenced_attempt_matches(
            envelope,
            owner_id=owner_id,
            attempt_token=attempt_token,
            fence_epoch=fence_epoch,
            grant_nonce=grant_nonce,
        )
        if check.ttl_deleted or check.absence_is_first_use:
            return _outcome(
                Stage12AttemptDisposition.REJECTED,
                fence=check,
                ledger_rejection=check.rejection or MasterExecutionLedgerRejection.RETENTION_GAP,
            )
        if not check.matches_current_attempt:
            return _outcome(
                Stage12AttemptDisposition.REJECTED,
                fence=check,
                ledger_rejection=check.rejection or MasterExecutionLedgerRejection.FENCED_OUT,
            )
        if (
            attempt is None
            or attempt.state is not MasterExecutionLedgerState.STARTED
            or attempt.owner_id != owner_id
            or attempt.attempt_token != attempt_token
            or attempt.fence_epoch != fence_epoch
            or attempt.grant_nonce != grant_nonce
        ):
            return _outcome(
                Stage12AttemptDisposition.REJECTED,
                fence=check,
                ledger_rejection=MasterExecutionLedgerRejection.FENCED_OUT,
            )
        return _outcome(
            Stage12AttemptDisposition.REPLAYED,
            downstream=_readable_downstream(Stage12AttemptDisposition.REPLAYED, attempt),
            fence=check,
        )

    def cancel_attempt(
        self,
        envelope: object,
        *,
        owner_id: str,
        attempt_token: str,
        fence_epoch: int,
        now_utc: str,
    ) -> Stage12ConsumedAttemptOutcome:
        """Record host cancellation under the current fence. Not a second start.

        The existing ledger cancels a ``STARTED`` consume by writing
        ``FAILED`` with ``host_cancelled``. The disposition is ``CANCELED``.
        Agents C and D do not receive a readable fence.
        """

        _assert_closed()
        try:
            admission = self._port.record_host_cancel(
                envelope,
                owner_id=owner_id,
                attempt_token=attempt_token,
                fence_epoch=fence_epoch,
                now_utc=now_utc,
            )
        except LedgerStoreUnavailable:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        return self._from_terminal(admission, canceled=True)

    def fail_attempt(
        self,
        envelope: object,
        *,
        owner_id: str,
        attempt_token: str,
        fence_epoch: int,
        now_utc: str,
        reason: str,
    ) -> Stage12ConsumedAttemptOutcome:
        """Record a fenced ledger failure. Failure is not specialist success."""

        _assert_closed()
        try:
            admission = self._port.record_failure(
                envelope,
                owner_id=owner_id,
                attempt_token=attempt_token,
                fence_epoch=fence_epoch,
                now_utc=now_utc,
                reason=reason,
            )
        except LedgerStoreUnavailable:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        return self._from_terminal(admission, canceled=False)

    def closed_production_entrypoints_still_raise(self) -> None:
        """Probe the closed issuers with no policy evaluation.

        Callers that need a typed refusal use ``reject_production_promotion``.
        These probes still raise. They are not a promotion path.
        """

        _assert_closed()
        try:
            issue_production_execution_grant()
        except ContractValidationError as exc:
            if "production_grant_issuance_closed" not in str(exc):
                raise
        else:
            raise ContractValidationError("production_grant_issuance_closed")
        try:
            bind_production_grant_to_master_ledger()
        except ContractValidationError as exc:
            if "ledger_not_integrated" not in str(exc):
                raise
        else:
            raise ContractValidationError("ledger_not_integrated")

    def _from_admission(
        self,
        admission: Sprint4AdmissionResult,
        identity: Sprint3CIdentityBinding,
        envelope: MasterExecutionGrantEnvelope,
    ) -> Stage12ConsumedAttemptOutcome:
        if admission.store_unavailable or admission.kind is Sprint4AdmissionKind.STORE_UNAVAILABLE:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        if admission.distributed_exactly_once or admission.atomic_admission_is_native_execution or admission.live_aws_invoked:
            raise ContractValidationError("execution_not_granted")
        consume = admission.consume
        if consume is None:
            return _outcome(
                Stage12AttemptDisposition.REJECTED,
                grant_reason=GrantRejectionReason.DENIED_BY_DEFAULT,
            )
        if consume.specialist_executed or consume.production_grant or consume.verified_aws_provenance:
            raise ContractValidationError("execution_not_granted")
        disposition = self._disposition_for_consume(consume, admission.timeout_class)
        attempt = _started_attempt(consume)
        fence_holds = (
            admission.fence is not None
            and admission.fence.matches_current_attempt
            and admission.fence.authorizes_execution is False
        )
        if disposition in {Stage12AttemptDisposition.NEWLY_CONSUMED, Stage12AttemptDisposition.REPLAYED}:
            if attempt is None or not fence_holds:
                return _outcome(
                    Stage12AttemptDisposition.REJECTED,
                    consume=consume,
                    fence=admission.fence,
                    grant_reason=consume.grant_reason,
                    ledger_rejection=admission.fence.rejection if admission.fence is not None else MasterExecutionLedgerRejection.FENCED_OUT,
                )
            mismatch = _bindings_hold(attempt, identity, envelope)
            if mismatch is not None:
                return _outcome(
                    Stage12AttemptDisposition.REJECTED,
                    consume=consume,
                    fence=admission.fence,
                    grant_reason=mismatch,
                )
            return _outcome(
                disposition,
                downstream=_readable_downstream(disposition, attempt),
                consume=consume,
                fence=admission.fence,
                grant_reason=consume.grant_reason,
            )
        return _outcome(
            disposition,
            consume=consume,
            fence=admission.fence,
            grant_reason=consume.grant_reason,
            ledger_rejection=consume.ledger_rejection,
        )

    def _disposition_for_consume(
        self,
        consume: DurableConsumeResult,
        timeout_class: Sprint4TimeoutClass,
    ) -> Stage12AttemptDisposition:
        if consume.grant_reason is GrantRejectionReason.EXPIRED or timeout_class in _EXPIRY_TIMEOUTS:
            return Stage12AttemptDisposition.EXPIRED
        if consume.ledger_rejection in _EXPIRY_REJECTIONS:
            return Stage12AttemptDisposition.EXPIRED
        attempt = consume.attempt
        if (
            consume.outcome is MasterExecutionLedgerOutcome.CLAIMED
            and attempt is not None
            and attempt.state is MasterExecutionLedgerState.STARTED
        ):
            return Stage12AttemptDisposition.NEWLY_CONSUMED
        if (
            consume.outcome is MasterExecutionLedgerOutcome.REPLAYED
            and attempt is not None
            and attempt.state is MasterExecutionLedgerState.STARTED
        ):
            return Stage12AttemptDisposition.REPLAYED
        return Stage12AttemptDisposition.REJECTED

    def _from_terminal(
        self,
        admission: Sprint4AdmissionResult,
        *,
        canceled: bool,
    ) -> Stage12ConsumedAttemptOutcome:
        if admission.store_unavailable or admission.kind is Sprint4AdmissionKind.STORE_UNAVAILABLE:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        terminal = admission.terminal
        if terminal is None:
            return _outcome(Stage12AttemptDisposition.FAILED, store_unavailable=True)
        if terminal.specialist_executed or terminal.dispatch_permitted or terminal.specialist_execution_permitted:
            raise ContractValidationError("execution_not_granted")
        if terminal.outcome is MasterExecutionLedgerOutcome.REJECTED:
            rejection = terminal.rejection
            disposition = (
                Stage12AttemptDisposition.EXPIRED if rejection in _EXPIRY_REJECTIONS else Stage12AttemptDisposition.REJECTED
            )
            return _outcome(
                disposition,
                terminal=terminal,
                ledger_rejection=rejection,
            )
        if canceled and terminal.state is MasterExecutionLedgerState.FAILED:
            return _outcome(Stage12AttemptDisposition.CANCELED, terminal=terminal)
        if terminal.state is MasterExecutionLedgerState.FAILED:
            return _outcome(Stage12AttemptDisposition.FAILED, terminal=terminal)
        return _outcome(
            Stage12AttemptDisposition.REJECTED,
            terminal=terminal,
            ledger_rejection=terminal.rejection,
        )


_assert_closed()


__all__ = [
    "STAGE12_DISTRIBUTED_EXACTLY_ONCE",
    "STAGE12_GRANT_LEDGER_SCHEMA_VERSION",
    "STAGE12_LEDGER_AUTHORIZES_SPECIALIST_SUCCESS",
    "STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED",
    "STAGE12_SPECIALIST_EXECUTION_AUTHORIZED",
    "STAGE12_VERIFIED_AWS_PROVENANCE",
    "Stage12AttemptDisposition",
    "Stage12ConsumedAttemptOutcome",
    "Stage12DownstreamConsumedAttempt",
    "Stage12GrantLedgerBoundary",
    "Stage12MissingAuthority",
    "stage12_consumption_guarantees",
]
