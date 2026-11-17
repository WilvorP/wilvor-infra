"""Stage 12 grant/ledger boundary. A local fence is not specialist success."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError, TemporalScope
from wilvor_ai.master_execution_grants import (
    DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE,
    HMAC_PREVENTS_REPLAY,
    PRODUCTION_GRANT_ISSUANCE_AVAILABLE,
    PRODUCTION_SIGNING_KEY_STORE_INTEGRATED,
    GrantEvaluationClock,
    GrantLifecycle,
    GrantRejectionReason,
    LocalHarnessGrantIssuer,
    LogicalReadOperation,
    MasterExecutionGrantEnvelope,
    bind_production_grant_to_master_ledger,
    issue_production_execution_grant,
    parse_execution_grant,
)
from wilvor_ai.master_execution_ledger import (
    CONDITIONAL_PUT_ABSENT,
    CONDITIONAL_REPLACE_EXACT,
    DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE,
    DYNAMODB_LEDGER_TABLE_NAME,
    GRANT_NONCE_ROTATES_ON_TAKEOVER,
    TTL_DELETION_IS_CORRECTNESS,
    MasterExecutionLedgerOutcome,
    MasterExecutionLedgerRejection,
    MasterExecutionLedgerState,
    conditional_replace_expression,
    ledger_item_key,
)
from wilvor_ai.master_host_grant_ledger_integration import required_atomic_single_use_interface
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.master_routing import MasterRouteExecutionAuthority
from wilvor_ai.master_contracts import MasterPurpose, MasterSpecialist
from wilvor_ai.sprint3c_grant_ledger import (
    agent_a_identity_fixture,
    consumption_marker_key,
    ledger_envelope_from_grant,
    signed_grant_nonce,
)
from wilvor_ai.stage12_grant_ledger import (
    STAGE12_DISTRIBUTED_EXACTLY_ONCE,
    STAGE12_LEDGER_AUTHORIZES_SPECIALIST_SUCCESS,
    STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED,
    STAGE12_SPECIALIST_EXECUTION_AUTHORIZED,
    STAGE12_VERIFIED_AWS_PROVENANCE,
    Stage12AttemptDisposition,
    Stage12GrantLedgerBoundary,
    Stage12MissingAuthority,
    stage12_consumption_guarantees,
)


ACCEPTED = "2026-10-27T19:00:00Z"
NOW = "2026-10-27T20:00:00Z"
LEASE_EXPIRED_AT = "2026-10-27T20:01:00Z"
EXPIRES = "2026-10-27T21:00:00Z"
DEADLINE = "2026-10-27T21:00:00Z"
LIVE = AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT
LEASE = 60


class Sequence:
    def __init__(self) -> None:
        self._n = 0
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:
            self._n += 1
            return f"tokenseq{self._n:04d}"


class TransactionCanceledException(Exception):
    def __init__(self) -> None:
        super().__init__("transaction canceled")
        self.response = {"Error": {"Code": "TransactionCanceledException"}}


class FakeDynamoClient:
    """Injected ledger double. It is not an AWS account or a production table."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, dict[str, object]]] = {}
        self.operations: list[str] = []
        self.put_expressions: list[str] = []
        self.transact_expressions: list[str] = []
        self.fail = False
        self._lock = threading.Lock()

    def get_item(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("get_item")
            assert kwargs["ConsistentRead"] is True
            assert kwargs["TableName"] == DYNAMODB_LEDGER_TABLE_NAME
            if self.fail:
                raise RuntimeError("unavailable")
            key = _item_key(kwargs["Key"])
            item = self.items.get(key)
            if item is None:
                return {}
            return {"Item": dict(item)}

    def put_item(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("put_item")
            self.put_expressions.append(str(kwargs["ConditionExpression"]))
            assert kwargs["TableName"] == DYNAMODB_LEDGER_TABLE_NAME
            if self.fail:
                raise RuntimeError("unavailable")
            item = kwargs["Item"]
            assert isinstance(item, dict)
            key = (_text(item["pk"]), _text(item["sk"]))
            current = self.items.get(key)
            names = kwargs["ExpressionAttributeNames"]
            values = kwargs.get("ExpressionAttributeValues", {})
            assert isinstance(names, dict)
            if not _condition_holds(current, str(kwargs["ConditionExpression"]), names, values):
                raise ConditionalCheckFailedException()
            self.items[key] = dict(item)
            return {}

    def transact_write_items(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("transact_write_items")
            if self.fail:
                raise RuntimeError("unavailable")
            items = kwargs["TransactItems"]
            assert isinstance(items, list) and items
            planned: list[tuple[tuple[str, str], dict[str, dict[str, object]]]] = []
            for entry in items:
                assert isinstance(entry, dict)
                assert "Delete" not in entry
                assert "Update" not in entry
                assert set(entry) == {"Put"}
                put = entry["Put"]
                assert put["TableName"] == DYNAMODB_LEDGER_TABLE_NAME
                expression = str(put["ConditionExpression"])
                self.transact_expressions.append(expression)
                item = put["Item"]
                assert isinstance(item, dict)
                key = (_text(item["pk"]), _text(item["sk"]))
                names = put["ExpressionAttributeNames"]
                values = put.get("ExpressionAttributeValues", {})
                current = self.items.get(key)
                if not _condition_holds(current, expression, names, values):
                    raise TransactionCanceledException()
                planned.append((key, dict(item)))
            for key, item in planned:
                self.items[key] = item
            return {}

    def scan(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("scan")

    def query(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("query")

    def delete_item(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("delete_item")

    def update_item(self, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("update_item")

    def simulate_ttl_of_attempt(self, partition_key: str, sort_key: str) -> None:
        with self._lock:
            key = (partition_key, sort_key)
            item = self.items[key]
            assert "retention_expires_at_epoch" in item
            del self.items[key]


class ConditionalCheckFailedException(Exception):
    pass


class PartialWriteClient(FakeDynamoClient):
    """Writes one item, then fails. That is not a consumed transaction."""

    def transact_write_items(self, **kwargs: object) -> dict[str, object]:
        with self._lock:
            self.operations.append("transact_write_items")
            items = kwargs["TransactItems"]
            assert isinstance(items, list) and len(items) == 2
            first = items[0]["Put"]["Item"]
            key = (_text(first["pk"]), _text(first["sk"]))
            self.items[key] = dict(first)
            raise RuntimeError("partial write")


def _text(attribute: object) -> str:
    assert isinstance(attribute, dict)
    value = attribute["S"]
    assert isinstance(value, str)
    return value


def _item_key(key: object) -> tuple[str, str]:
    assert isinstance(key, dict)
    return _text(key["pk"]), _text(key["sk"])


def _decode(attribute: object) -> object:
    assert isinstance(attribute, dict)
    if "S" in attribute:
        return attribute["S"]
    if "N" in attribute:
        return int(str(attribute["N"]))
    if "BOOL" in attribute:
        return attribute["BOOL"]
    if "NULL" in attribute:
        return None
    raise AssertionError(attribute)


def _condition_holds(
    current: dict[str, dict[str, object]] | None,
    expression: str,
    names: dict[object, object],
    values: dict[object, object],
) -> bool:
    for part in expression.split(" AND "):
        clause = part.strip()
        if clause.startswith("attribute_not_exists(") and clause.endswith(")"):
            attribute = names[clause[len("attribute_not_exists(") : -1]]
            if current is not None and attribute in current and "NULL" not in current[attribute]:
                return False
            continue
        if " <= " in clause:
            left, right = clause.split(" <= ")
            if current is None or _decode(current[str(names[left])]) > _decode(values[right]):
                return False
            continue
        if " > " in clause:
            left, right = clause.split(" > ")
            if current is None or not _decode(current[str(names[left])]) > _decode(values[right]):
                return False
            continue
        if " = " in clause:
            left, right = clause.split(" = ")
            if current is None or _decode(current[str(names[left])]) != _decode(values[right]):
                return False
            continue
        raise AssertionError(clause)
    return True


def _clock() -> GrantEvaluationClock:
    return GrantEvaluationClock(datetime(2026, 10, 27, 20, 0, tzinfo=timezone.utc))


def _envelope(**overrides: object) -> MasterExecutionGrantEnvelope:
    values: dict[str, object] = {
        "master_request_id": "request-1",
        "planning_session_id": "session-1",
        "step_id": "step-1",
        "invocation_id": "invocation-1",
        "specialist": MasterSpecialist.LIVE_OPS,
        "purpose": MasterPurpose.ANSWER,
        "capability": LIVE,
        "principal_ref": "principal-1",
        "policy_revision": "policy-rev-1",
        "tool_name": "get_aircraft_operational_context",
        "resource_scope": (LogicalReadOperation("aircraft", ReadOperation.GET_ITEM),),
        "region_scope": ("CA",),
        "temporal_scopes": (TemporalScope.CURRENT,),
        "historical_window": None,
        "decision_target_scope": None,
        "accepted_at_utc": ACCEPTED,
        "deadline_utc": DEADLINE,
        "expires_at_utc": EXPIRES,
        "idempotency_key": "idem-1",
        "max_model_turns": 1,
        "max_tool_calls": 1,
        "correlation_id": "correlation-1",
    }
    values.update(overrides)
    return MasterExecutionGrantEnvelope(**values)  # type: ignore[arg-type]


def _boundary(**envelope_overrides: object):
    client = FakeDynamoClient()
    issuer = LocalHarnessGrantIssuer(_clock())
    boundary = Stage12GrantLedgerBoundary(issuer=issuer, client=client, token_source=Sequence())
    envelope = _envelope(**envelope_overrides)
    principal = issuer.seal_principal(envelope.principal_ref)
    identity = agent_a_identity_fixture(
        master_request_id=envelope.master_request_id,
        planning_session_id=envelope.planning_session_id,
        step_id=envelope.step_id,
        invocation_id=envelope.invocation_id,
        principal_ref=envelope.principal_ref,
        policy_revision=envelope.policy_revision,
        purpose=envelope.purpose,
        accepted_at_utc=envelope.accepted_at_utc,
        deadline_utc=envelope.deadline_utc,
    )
    grant = issuer.issue(issuer.prepare(envelope, principal))
    return boundary, issuer, client, envelope, principal, identity, grant


def _consume(boundary, grant, envelope, principal, identity, **overrides: object):
    values: dict[str, object] = {
        "envelope": envelope,
        "principal": principal,
        "identity": identity,
        "owner_id": "worker-a",
        "now_utc": NOW,
        "lease_seconds": LEASE,
    }
    values.update(overrides)
    return boundary.consume_local_grant(grant, **values)  # type: ignore[arg-type]


def _assert_not_execution(outcome) -> None:
    assert bool(outcome) is False
    assert outcome.fresh_consumption is (outcome.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED)
    assert outcome.specialist_execution_succeeded is False
    assert outcome.ledger_authorizes_specialist_success is False
    assert outcome.production_grant is False
    assert outcome.verified_aws_provenance is False
    assert outcome.distributed_exactly_once is False
    assert outcome.execution_permitted is False
    assert outcome.dispatch_permitted is False
    assert outcome.local_grant_is_production_grant is False
    assert outcome.fake_client_is_verified_aws_provenance is False
    assert outcome.partial_write_is_consumption is False
    assert outcome.opens_second_start is False
    assert outcome.grant_nonce_rotates_on_takeover is False
    assert outcome.ttl_absence_is_first_use is False
    assert outcome.execution_authority is MasterRouteExecutionAuthority.DENIED
    assert Stage12MissingAuthority.SPECIALIST_EXECUTION_NOT_GRANTED in outcome.unavailable_authorities
    assert Stage12MissingAuthority.VERIFIED_AWS_PROVENANCE_NOT_ESTABLISHED in outcome.unavailable_authorities
    assert Stage12MissingAuthority.ATOMIC_SINGLE_USE_NOT_IMPLEMENTED in outcome.unavailable_authorities
    assert Stage12MissingAuthority.DISTRIBUTED_EXACTLY_ONCE_NOT_ACHIEVED in outcome.unavailable_authorities
    downstream = outcome.downstream
    assert bool(downstream) is False
    assert downstream.specialist_executed is False
    assert downstream.ledger_authorizes_specialist_success is False
    assert downstream.opens_second_start is False
    assert downstream.production_grant is False
    assert downstream.verified_aws_provenance is False
    assert downstream.distributed_exactly_once is False


def test_valid_local_consume_preserves_bindings_and_is_not_specialist_success():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    nonce = signed_grant_nonce(grant)
    evaluation = boundary.evaluate_bounds(envelope)
    assert envelope.lifecycle is GrantLifecycle.DESCRIPTIVE
    assert envelope.establishes_authority is False
    assert envelope.production_grant is False
    assert evaluation.bounds_accepted is True
    assert evaluation.lifecycle is GrantLifecycle.EVALUATED
    assert evaluation.establishes_authority is False
    assert evaluation.execution_permitted is False
    outcome = _consume(boundary, grant, envelope, principal, identity)
    _assert_not_execution(outcome)
    assert outcome.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    assert outcome.fresh_consumption is True
    assert outcome.consume is not None
    assert outcome.consume.outcome is MasterExecutionLedgerOutcome.CLAIMED
    assert outcome.fence is not None
    assert outcome.fence.matches_current_attempt is True
    assert outcome.fence.authorizes_execution is False
    downstream = outcome.downstream
    assert downstream.current_fence_readable is True
    assert downstream.attempt is not None
    assert downstream.attempt.state is MasterExecutionLedgerState.STARTED
    assert downstream.grant_nonce == nonce
    assert downstream.owner_id == "worker-a"
    assert downstream.fence_epoch == 1
    assert downstream.principal_ref == identity.principal_ref
    assert downstream.master_request_id == identity.master_request_id
    assert downstream.planning_session_id == identity.planning_session_id
    assert downstream.step_id == identity.step_id
    assert downstream.invocation_id == identity.invocation_id
    assert downstream.policy_revision == identity.policy_revision
    assert downstream.idempotency_key == envelope.idempotency_key
    assert downstream.correlation_id == envelope.correlation_id
    assert downstream.deadline_utc == identity.deadline_utc
    assert downstream.resource_scope == "aircraft:GET_ITEM"
    assert downstream.region_scope == "CA"
    assert downstream.attempt.specialist_executed is False
    assert downstream.attempt.execution_permitted is False
    assert downstream.attempt.dispatch_permitted is False
    ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=envelope.principal_ref)
    stored = client.items[ledger_item_key(ledger_envelope)]
    assert _text(stored["grant_nonce"]) == nonce
    assert _text(stored["state"]) == "STARTED"
    assert _decode(stored["specialist_executed"]) is False
    marker = client.items[consumption_marker_key(nonce, ledger_envelope)]
    assert _decode(marker["specialist_executed"]) is False
    assert _decode(marker["distributed_exactly_once"]) is False
    assert _decode(marker["verified_aws_provenance"]) is False
    assert "put_item" not in client.operations
    assert client.transact_expressions
    assert set(client.transact_expressions) == {CONDITIONAL_PUT_ABSENT}
    assert set(client.operations) <= {"get_item", "transact_write_items"}


def test_replay_keeps_the_same_fence_and_does_not_open_a_second_start():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    first = _consume(boundary, grant, envelope, principal, identity)
    assert first.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    transacts = client.operations.count("transact_write_items")
    replay = _consume(boundary, grant, envelope, principal, identity)
    _assert_not_execution(replay)
    assert replay.disposition is Stage12AttemptDisposition.REPLAYED
    assert replay.fresh_consumption is False
    assert replay.downstream.current_fence_readable is True
    assert replay.downstream.attempt_token == first.downstream.attempt_token
    assert replay.downstream.fence_epoch == first.downstream.fence_epoch
    assert replay.downstream.grant_nonce == first.downstream.grant_nonce
    assert replay.downstream.owner_id == first.downstream.owner_id
    assert replay.consume is not None
    assert replay.consume.outcome is MasterExecutionLedgerOutcome.REPLAYED
    assert client.operations.count("transact_write_items") == transacts
    held = _consume(boundary, grant, envelope, principal, identity, owner_id="worker-b")
    assert held.disposition is Stage12AttemptDisposition.REJECTED
    assert held.ledger_rejection is MasterExecutionLedgerRejection.CLAIM_HELD
    assert held.downstream.current_fence_readable is False
    assert held.fresh_consumption is False


def test_stale_fence_is_rejected_and_current_fence_does_not_authorize_execution():
    boundary, _issuer, _client, envelope, principal, identity, grant = _boundary()
    first = _consume(boundary, grant, envelope, principal, identity)
    attempt = first.downstream.attempt
    assert attempt is not None
    stale = boundary.check_fence(
        envelope,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch + 1,
        grant_nonce=attempt.grant_nonce,
        attempt=attempt,
    )
    _assert_not_execution(stale)
    assert stale.disposition is Stage12AttemptDisposition.REJECTED
    assert stale.fence is not None
    assert stale.fence.matches_current_attempt is False
    assert stale.fence.rejection is MasterExecutionLedgerRejection.FENCED_OUT
    assert stale.fence.authorizes_execution is False
    assert stale.downstream.current_fence_readable is False
    current = boundary.check_fence(
        envelope,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch,
        grant_nonce=attempt.grant_nonce,
        attempt=attempt,
    )
    assert current.disposition is Stage12AttemptDisposition.REPLAYED
    assert current.fresh_consumption is False
    assert current.downstream.current_fence_readable is True
    assert current.ledger_authorizes_specialist_success is False
    stale_fail = boundary.fail_attempt(
        envelope,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch + 1,
        now_utc=NOW,
        reason="worker_failed",
    )
    assert stale_fail.disposition is Stage12AttemptDisposition.REJECTED
    assert stale_fail.ledger_rejection is MasterExecutionLedgerRejection.FENCED_OUT
    assert stale_fail.downstream.attempt is None


def test_expired_deadline_and_lease_expiry_do_not_mint_a_new_nonce():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    expired = _consume(boundary, grant, envelope, principal, identity, now_utc=DEADLINE)
    _assert_not_execution(expired)
    assert expired.disposition is Stage12AttemptDisposition.EXPIRED
    assert expired.ledger_rejection is MasterExecutionLedgerRejection.DEADLINE_EXPIRED
    assert expired.downstream.attempt is None
    assert expired.fresh_consumption is False
    assert client.items == {}
    assert "transact_write_items" not in client.operations
    started = _consume(boundary, grant, envelope, principal, identity)
    nonce = started.downstream.grant_nonce
    assert started.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    leased = _consume(
        boundary,
        grant,
        envelope,
        principal,
        identity,
        now_utc=LEASE_EXPIRED_AT,
        owner_id="worker-b",
    )
    _assert_not_execution(leased)
    assert leased.disposition is Stage12AttemptDisposition.EXPIRED
    assert leased.ledger_rejection is MasterExecutionLedgerRejection.NON_IDEMPOTENT_REPEAT_PROHIBITED
    assert leased.downstream.current_fence_readable is False
    assert leased.fresh_consumption is False
    ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=envelope.principal_ref)
    stored = client.items[ledger_item_key(ledger_envelope)]
    assert _text(stored["grant_nonce"]) == nonce
    assert _text(stored["state"]) == "STARTED"
    assert _decode(stored["fence_epoch"]) == 1
    assert boundary.grant_nonce_rotates_on_takeover is False
    assert GRANT_NONCE_ROTATES_ON_TAKEOVER is False


def test_duplicate_request_does_not_open_a_second_start():
    boundary, issuer, client, envelope, principal, identity, grant = _boundary()
    first = _consume(boundary, grant, envelope, principal, identity)
    same = _consume(boundary, grant, envelope, principal, identity)
    assert same.disposition is Stage12AttemptDisposition.REPLAYED
    assert same.downstream.payload_fingerprint == first.downstream.payload_fingerprint
    assert same.downstream.idempotency_key == "idem-1"
    conflict_envelope = _envelope(idempotency_key="idem-2", correlation_id="correlation-2")
    conflict_grant = issuer.issue(issuer.prepare(conflict_envelope, principal))
    conflict_identity = agent_a_identity_fixture()
    conflict = _consume(boundary, conflict_grant, conflict_envelope, principal, conflict_identity)
    _assert_not_execution(conflict)
    assert conflict.disposition is Stage12AttemptDisposition.REJECTED
    assert conflict.ledger_rejection is MasterExecutionLedgerRejection.CONFLICTING_DUPLICATE
    assert conflict.downstream.attempt is None
    assert conflict.fresh_consumption is False
    ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=envelope.principal_ref)
    stored = client.items[ledger_item_key(ledger_envelope)]
    assert _text(stored["idempotency_key"]) == "idem-1"
    assert _text(stored["grant_nonce"]) == first.downstream.grant_nonce
    assert _text(stored["state"]) == "STARTED"


def test_concurrent_attempts_consume_once():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    barrier = threading.Barrier(8)
    outcomes = []
    guard = threading.Lock()
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait()
            result = _consume(boundary, grant, envelope, principal, identity, owner_id=f"worker-{index}")
            with guard:
                outcomes.append(result)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    consumed = [item for item in outcomes if item.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED]
    other = [item for item in outcomes if item.disposition is not Stage12AttemptDisposition.NEWLY_CONSUMED]
    assert len(consumed) == 1
    assert consumed[0].downstream.ledger_state is MasterExecutionLedgerState.STARTED
    assert consumed[0].specialist_execution_succeeded is False
    assert len(other) == 7
    assert all(item.fresh_consumption is False for item in other)
    assert all(item.opens_second_start is False for item in outcomes)
    assert all(item.distributed_exactly_once is False for item in outcomes)
    assert "scan" not in client.operations
    assert "delete_item" not in client.operations
    assert set(client.transact_expressions) == {CONDITIONAL_PUT_ABSENT}


def test_cross_principal_session_and_scope_are_rejected_before_write():
    boundary, issuer, client, envelope, principal, identity, grant = _boundary()
    other_identity = agent_a_identity_fixture(principal_ref="principal-other")
    other_principal = issuer.seal_principal("principal-other")
    crossed = _consume(boundary, grant, envelope, other_principal, other_identity)
    assert crossed.disposition is Stage12AttemptDisposition.REJECTED
    assert crossed.grant_reason is GrantRejectionReason.PRINCIPAL_MISMATCH
    assert crossed.downstream.attempt is None
    session = agent_a_identity_fixture(planning_session_id="session-other")
    crossed_session = _consume(boundary, grant, envelope, principal, session)
    assert crossed_session.disposition is Stage12AttemptDisposition.REJECTED
    assert crossed_session.grant_reason is GrantRejectionReason.SESSION_MISMATCH
    scoped = _envelope(region_scope=("NV",))
    scope_identity = agent_a_identity_fixture()
    scope_rejected = _consume(boundary, grant, scoped, principal, scope_identity)
    assert scope_rejected.disposition is Stage12AttemptDisposition.REJECTED
    assert scope_rejected.grant_reason is GrantRejectionReason.REGION_MISMATCH
    assert client.items == {}
    assert "transact_write_items" not in client.operations
    assert identity.principal_ref == "principal-1"


def test_cancellation_and_fenced_failure_are_not_specialist_success():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    started = _consume(boundary, grant, envelope, principal, identity)
    attempt = started.downstream.attempt
    assert attempt is not None
    cancelled = boundary.cancel_attempt(
        envelope,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch,
        now_utc=NOW,
    )
    _assert_not_execution(cancelled)
    assert cancelled.disposition is Stage12AttemptDisposition.CANCELED
    assert cancelled.downstream.current_fence_readable is False
    assert cancelled.terminal is not None
    assert cancelled.terminal.state is MasterExecutionLedgerState.FAILED
    assert cancelled.terminal.specialist_executed is False
    assert cancelled.terminal.specialist_execution_permitted is False
    ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=envelope.principal_ref)
    stored = client.items[ledger_item_key(ledger_envelope)]
    assert _text(stored["state"]) == "FAILED"
    assert _text(stored["failure_reason"]) == "host_cancelled"
    assert _text(stored["grant_nonce"]) == attempt.grant_nonce
    assert CONDITIONAL_REPLACE_EXACT in client.put_expressions
    assert conditional_replace_expression("any", False) == CONDITIONAL_REPLACE_EXACT
    stale = boundary.fail_attempt(
        envelope,
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch + 1,
        now_utc=NOW,
        reason="worker_failed",
    )
    assert stale.disposition is Stage12AttemptDisposition.REJECTED
    assert stale.ledger_rejection is MasterExecutionLedgerRejection.FENCED_OUT
    retry = _consume(boundary, grant, envelope, principal, identity, owner_id="worker-b")
    assert retry.disposition is Stage12AttemptDisposition.REJECTED
    assert retry.ledger_rejection is MasterExecutionLedgerRejection.ALREADY_SETTLED
    assert retry.fresh_consumption is False
    failed_boundary, _issuer2, failed_client, failed_envelope, failed_principal, failed_identity, failed_grant = _boundary(
        invocation_id="invocation-fail",
        idempotency_key="idem-fail",
        correlation_id="correlation-fail",
    )
    failed_start = _consume(failed_boundary, failed_grant, failed_envelope, failed_principal, failed_identity)
    failed_attempt = failed_start.downstream.attempt
    assert failed_attempt is not None
    failed = failed_boundary.fail_attempt(
        failed_envelope,
        owner_id=failed_attempt.owner_id,
        attempt_token=failed_attempt.attempt_token,
        fence_epoch=failed_attempt.fence_epoch,
        now_utc=NOW,
        reason="worker_failed",
    )
    _assert_not_execution(failed)
    assert failed.disposition is Stage12AttemptDisposition.FAILED
    assert failed.store_unavailable is False
    assert failed.terminal is not None
    assert failed.terminal.state is MasterExecutionLedgerState.FAILED
    assert failed.terminal.specialist_executed is False
    assert failed.downstream.attempt is None
    failed_stored = failed_client.items[
        ledger_item_key(ledger_envelope_from_grant(failed_envelope, principal_ref=failed_envelope.principal_ref))
    ]
    assert _text(failed_stored["failure_reason"]) == "worker_failed"
    assert _decode(failed_stored["specialist_executed"]) is False


def test_partial_ledger_failure_is_not_a_consumed_attempt():
    client = PartialWriteClient()
    issuer = LocalHarnessGrantIssuer(_clock())
    boundary = Stage12GrantLedgerBoundary(issuer=issuer, client=client, token_source=Sequence())
    envelope = _envelope()
    principal = issuer.seal_principal(envelope.principal_ref)
    identity = agent_a_identity_fixture()
    grant = issuer.issue(issuer.prepare(envelope, principal))
    outcome = _consume(boundary, grant, envelope, principal, identity)
    _assert_not_execution(outcome)
    assert outcome.disposition is Stage12AttemptDisposition.FAILED
    assert outcome.store_unavailable is True
    assert outcome.downstream.attempt is None
    assert outcome.downstream.current_fence_readable is False
    assert outcome.fresh_consumption is False
    assert outcome.consume is None
    assert outcome.partial_write_is_consumption is False
    assert len(client.items) == 1
    assert outcome.specialist_execution_succeeded is False
    guarantees = stage12_consumption_guarantees()
    assert guarantees["separate_writes_described_as_atomic"] is False
    assert guarantees["atomic_single_use_implemented"] is False
    assert guarantees["injected_client_is_verified_aws_provenance"] is False


def test_production_promotion_is_blocked_and_deny_is_not_issued(monkeypatch: pytest.MonkeyPatch):
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    calls: list[object] = []

    def _forbidden(*args: object, **kwargs: object) -> None:
        calls.append((args, kwargs))
        raise AssertionError("policy evaluation was passed to a production issuer")

    monkeypatch.setattr("wilvor_ai.stage12_grant_ledger.issue_production_execution_grant", _forbidden)
    monkeypatch.setattr("wilvor_ai.stage12_grant_ledger.bind_production_grant_to_master_ledger", _forbidden)
    issued = boundary.issue_from_policy(identity)
    promoted = boundary.reject_production_promotion(grant, identity)
    consumed = _consume(boundary, grant, envelope, principal, identity)
    flagged = _consume(boundary, grant, envelope, principal, identity, production_requested=True)
    live = _consume(boundary, grant, envelope, principal, identity, live_aws_requested=True)
    allow = _consume(
        boundary,
        grant,
        envelope,
        principal,
        agent_a_identity_fixture(policy_decision="ALLOW"),
    )
    assert calls == []
    assert issued.disposition is Stage12AttemptDisposition.BLOCKED
    assert issued.grant_reason is GrantRejectionReason.EVALUATION_NOT_A_GRANT
    assert Stage12MissingAuthority.POLICY_EVALUATION_NOT_A_PERMIT in issued.missing_authority
    assert promoted.disposition is Stage12AttemptDisposition.BLOCKED
    assert promoted.grant_reason is GrantRejectionReason.LOCAL_HARNESS_GRANT_NOT_PRODUCTION
    assert promoted.production_grant is False
    assert promoted.downstream.attempt is None
    assert Stage12MissingAuthority.PRODUCTION_GRANT_ISSUANCE_CLOSED in promoted.missing_authority
    assert Stage12MissingAuthority.LEDGER_NOT_INTEGRATED in promoted.missing_authority
    assert Stage12MissingAuthority.ATOMIC_SINGLE_USE_NOT_IMPLEMENTED in promoted.missing_authority
    assert Stage12MissingAuthority.VERIFIED_AWS_PROVENANCE_NOT_ESTABLISHED in promoted.missing_authority
    assert consumed.disposition is Stage12AttemptDisposition.NEWLY_CONSUMED
    assert consumed.local_grant_is_production_grant is False
    assert flagged.disposition is Stage12AttemptDisposition.BLOCKED
    assert flagged.grant_reason is GrantRejectionReason.PRODUCTION_ISSUANCE_CLOSED
    assert live.disposition is Stage12AttemptDisposition.BLOCKED
    assert allow.disposition is Stage12AttemptDisposition.BLOCKED
    assert allow.grant_reason is GrantRejectionReason.EVALUATION_NOT_A_GRANT
    assert "transact_write_items" in client.operations
    monkeypatch.undo()
    with pytest.raises(ContractValidationError, match="production_grant_issuance_closed"):
        issue_production_execution_grant(envelope, principal)
    with pytest.raises(ContractValidationError, match="ledger_not_integrated"):
        bind_production_grant_to_master_ledger(grant, boundary)
    boundary.closed_production_entrypoints_still_raise()
    assert PRODUCTION_GRANT_ISSUANCE_AVAILABLE is False
    assert PRODUCTION_SIGNING_KEY_STORE_INTEGRATED is False
    assert DURABLE_MASTER_LEDGER_CONSUMPTION_AVAILABLE is False
    assert STAGE12_PRODUCTION_GRANT_ISSUANCE_ENABLED is False
    assert STAGE12_DISTRIBUTED_EXACTLY_ONCE is False
    assert STAGE12_VERIFIED_AWS_PROVENANCE is False
    assert STAGE12_SPECIALIST_EXECUTION_AUTHORIZED is False
    assert STAGE12_LEDGER_AUTHORIZES_SPECIALIST_SUCCESS is False
    assert boundary.production_grant_issuance_enabled is False
    assert boundary.verified_aws_provenance is False
    assert boundary.specialist_execution_authorized is False
    assert boundary.ledger_authorizes_specialist_success is False
    interface = required_atomic_single_use_interface()
    assert interface.implemented is False
    assert interface.distributed_exactly_once is False


def test_signature_mismatch_ttl_deletion_and_closed_expressions():
    boundary, _issuer, client, envelope, principal, identity, grant = _boundary()
    document = grant.serialized_claim()
    document["signature"] = "0" * 64
    tampered = parse_execution_grant(document)
    denied = _consume(boundary, tampered, envelope, principal, identity)
    assert denied.disposition is Stage12AttemptDisposition.REJECTED
    assert denied.grant_reason in {GrantRejectionReason.TAMPERED, GrantRejectionReason.FORGED}
    mutated = dict(grant.serialized_claim())
    mutated["invocation_id"] = "invocation-forged"
    forged = parse_execution_grant(mutated)
    forged_result = _consume(boundary, forged, envelope, principal, identity)
    assert forged_result.disposition is Stage12AttemptDisposition.REJECTED
    assert forged_result.grant_reason is GrantRejectionReason.TAMPERED
    assert client.items == {}
    started = _consume(boundary, grant, envelope, principal, identity)
    nonce = started.downstream.grant_nonce
    assert nonce is not None
    ledger_envelope = ledger_envelope_from_grant(envelope, principal_ref=envelope.principal_ref)
    attempt_key = ledger_item_key(ledger_envelope)
    client.simulate_ttl_of_attempt(*attempt_key)
    assert consumption_marker_key(nonce, ledger_envelope) in client.items
    again = _consume(boundary, grant, envelope, principal, identity, owner_id="worker-b")
    _assert_not_execution(again)
    assert again.disposition is Stage12AttemptDisposition.REJECTED
    assert again.ledger_rejection is MasterExecutionLedgerRejection.RETENTION_GAP
    assert again.ttl_absence_is_first_use is False
    assert again.fresh_consumption is False
    assert again.downstream.attempt is None
    check = boundary.check_fence(
        envelope,
        owner_id="worker-a",
        attempt_token=started.downstream.attempt_token,  # type: ignore[arg-type]
        fence_epoch=started.downstream.fence_epoch,  # type: ignore[arg-type]
        grant_nonce=nonce,
    )
    assert check.fence is not None
    assert check.fence.ttl_deleted is True
    assert check.fence.absence_is_first_use is False
    assert check.fence.matches_current_attempt is False
    guarantees = stage12_consumption_guarantees()
    assert guarantees["conditional_put_absent"] == CONDITIONAL_PUT_ABSENT
    assert guarantees["conditional_replace_exact"] == conditional_replace_expression("any", False)
    assert guarantees["conditional_replace_unexpired"] == conditional_replace_expression("unexpired", False)
    assert guarantees["conditional_replace_expired"] == conditional_replace_expression("expired", False)
    assert "Scan" in guarantees["prohibited_apis"]
    assert "DeleteItem" in guarantees["prohibited_apis"]
    assert HMAC_PREVENTS_REPLAY is False
    assert DURABLE_ADAPTER_TYPE_IS_VERIFIED_AWS_PROVENANCE is False
    assert TTL_DELETION_IS_CORRECTNESS is False
    with pytest.raises(AssertionError, match="scan"):
        client.scan(TableName=DYNAMODB_LEDGER_TABLE_NAME)
    with pytest.raises(AssertionError, match="delete_item"):
        client.delete_item(TableName=DYNAMODB_LEDGER_TABLE_NAME)
    assert set(client.transact_expressions) == {CONDITIONAL_PUT_ABSENT}
