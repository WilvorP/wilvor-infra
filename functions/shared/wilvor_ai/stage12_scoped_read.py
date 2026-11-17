"""Stage 12 Agent C: scoped reads under a consumed nonproduction attempt.

One consumed attempt may perform one allowlisted ``GET_ITEM`` or ``QUERY``.
The DynamoDB client is injected. This module calls it only when the client
is the sealed offline double from ``Sprint3CScopedReadPort``. Production
read execution and source authentication stay closed.

A California label, a SIGMET name, or a source name is not polygon
intersection. An empty page is not a verified zero. A missing record is not
LOW risk. This module does not calculate aircraft risk, geometry
intersection, or population completeness.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_authorized_scope import LocalTestHostScope
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_ledger import MasterExecutionLedgerState
from wilvor_ai.master_read_resource_guard import (
    MasterReadDenialReason,
    ReadOperation,
    server_read_argument_names,
    server_read_budget,
    server_read_resources,
    server_read_tools,
)
from wilvor_ai.master_trusted_read_executor import (
    PRODUCTION_READ_EXECUTOR_ENABLED,
    MasterTrustedReadExecutor,
    ReadBoundaryDenial,
    ReadExecutionOutcome,
    ReadReceiptCandidate,
    UntrustedReadRequest,
    bind_nonproduction_host_clock,
    bind_nonproduction_read_registry,
)
from wilvor_ai.sprint3c_grant_ledger import DurableConsumedAttempt
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_SCOPED_AWS_READ_ENABLED,
    AwsReadPlan,
    ConsumedAttemptReadBinding,
    ScopedAwsReadRefusal,
    ScopedAwsReadResult,
    Sprint3CScopedReadPort,
    describe_consumed_attempt_read_binding,
    interpret_server_owned_aws_page,
    plan_server_owned_aws_read,
)
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED as LIVE_OPS_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
    authorize_live_ops_tool,
)
from wilvor_ai.sprint4_live_ops_tools import wrap_authorized_tables
from wilvor_ai.sprint5_decision_reads import wrap_decision_tables_reject_scan


STAGE12_SCOPED_READ_SCHEMA_VERSION = "wilvor.ai.stage12.scoped_read.v1"

PRODUCTION_STAGE12_SCOPED_READ_ENABLED = False
SOURCE_AUTHENTICATION_ENABLED = False
APPROVED_SOURCE_ADAPTER = False
EMPTY_PAGE_IS_VERIFIED_ZERO = False
ABSENT_RISK_IS_LOW_RISK = False
CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION = False
POPULATION_COMPLETENESS_INFERRED = False
IMPACT_COUNT_ADMITTED = False

_WRITE_METHODS = frozenset(
    {
        "put_item",
        "delete_item",
        "update_item",
        "batch_write_item",
        "transact_write_items",
        "execute_statement",
        "execute_transaction",
    }
)
_SQL_ARGUMENT_NAMES = frozenset({"sql", "statement", "query_string", "FilterExpression"})
_WILDCARD_TOKENS = frozenset({"all", "all_tables", "any", "unrestricted", "table", "tables"})
_AUTH_DENIALS = {
    "scan_not_permitted": (ReadBoundaryDenial.SCAN_NOT_PERMITTED, MasterReadDenialReason.SCAN_NOT_PERMITTED),
    "arbitrary_sql": (ReadBoundaryDenial.ARBITRARY_SQL, MasterReadDenialReason.ARGUMENT_NOT_ALLOWLISTED),
    "write_not_permitted": (ReadBoundaryDenial.ARBITRARY_AWS_METHOD, MasterReadDenialReason.OPERATION_NOT_ALLOWLISTED),
    "arbitrary_table_arn": (ReadBoundaryDenial.ARBITRARY_TABLE_ARN, MasterReadDenialReason.ARBITRARY_TABLE_ARN),
    "wildcard_resource": (ReadBoundaryDenial.WILDCARD_RESOURCE, MasterReadDenialReason.WILDCARD_RESOURCE),
    "resource_not_allowlisted": (ReadBoundaryDenial.RESOURCE_MISMATCH, MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED),
    "identity_mismatch": (ReadBoundaryDenial.IDENTITY_MISMATCH, MasterReadDenialReason.MATCHING_IDENTIFIER_NOT_AUTHORIZATION),
    "argument_not_allowlisted": (
        ReadBoundaryDenial.ARGUMENT_NOT_ALLOWLISTED,
        MasterReadDenialReason.ARGUMENT_NOT_ALLOWLISTED,
    ),
    "tool_not_allowlisted": (ReadBoundaryDenial.RESOURCE_MISMATCH, MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED),
    "query_limit_exceeded": (ReadBoundaryDenial.QUERY_LIMIT_EXCEEDED, MasterReadDenialReason.ARGUMENT_INVALID),
}


def _closed() -> None:
    flags = (
        PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
        SOURCE_AUTHENTICATION_ENABLED,
        APPROVED_SOURCE_ADAPTER,
        EMPTY_PAGE_IS_VERIFIED_ZERO,
        ABSENT_RISK_IS_LOW_RISK,
        CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION,
        POPULATION_COMPLETENESS_INFERRED,
        IMPACT_COUNT_ADMITTED,
        PRODUCTION_READ_EXECUTOR_ENABLED,
        PRODUCTION_SCOPED_AWS_READ_ENABLED,
        PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
        LIVE_AWS_OPERATION_PERMITTED,
        LIVE_OPS_AWS_OPERATION_PERMITTED,
    )
    if any(flag is not False for flag in flags):
        raise ContractValidationError("production_read_executor_not_enabled")


_closed()


class Stage12ReadRefusal(str, Enum):
    """Why this boundary did not return a completed page."""

    UNCONSUMED_ATTEMPT = "unconsumed_attempt"
    STALE_ATTEMPT = "stale_attempt"
    IDENTITY_MISMATCH = "identity_mismatch"
    SCOPE_MISMATCH = "scope_mismatch"
    TABLE_ESCALATION = "table_escalation"
    SCAN_NOT_PERMITTED = "scan_not_permitted"
    ARBITRARY_SQL = "arbitrary_sql"
    WRITE_NOT_PERMITTED = "write_not_permitted"
    WILDCARD_RESOURCE = "wildcard_resource"
    ARBITRARY_TABLE_ARN = "arbitrary_table_arn"
    RESOURCE_NOT_ALLOWLISTED = "resource_not_allowlisted"
    HISTORICAL_INTERVAL_ESCALATION = "historical_interval_escalation"
    BUDGET_EXHAUSTED = "budget_exhausted"
    CANCELLED = "cancelled"
    DEADLINE_EXPIRED = "deadline_expired"
    MALFORMED_SOURCE_METADATA = "malformed_source_metadata"
    LIVE_AWS_NOT_INITIATED = "live_aws_not_initiated"
    READ_NOT_COMPLETED = "read_not_completed"


class PagePopulation(str, Enum):
    """What this page showed. None of these values is a verified zero."""

    NOT_OBSERVED = "NOT_OBSERVED"
    MISSING_RECORD = "MISSING_RECORD"
    EMPTY_PAGE = "EMPTY_PAGE"
    INCOMPLETE_PAGE = "INCOMPLETE_PAGE"
    OBSERVED_PAGE = "OBSERVED_PAGE"


def open_production_stage12_scoped_read(*_args: object, **_kwargs: object) -> None:
    """Production scoped reads stay closed. No client is constructed."""

    _closed()
    raise ContractValidationError("production_read_executor_not_enabled")


def issue_production_stage12_read_invocation(*_args: object, **_kwargs: object) -> None:
    """Production read invocation stays closed. No client is constructed."""

    _closed()
    raise ContractValidationError("production_grant_issuer_not_integrated")


def guard_authorized_live_ops_tables(tables: object, authorization: object) -> object:
    """Apply the Sprint 4 Live Ops table guard. Scan stays rejected."""

    _closed()
    if PRODUCTION_LIVE_OPS_AWS_READ_ENABLED is not False or LIVE_OPS_AWS_OPERATION_PERMITTED is not False:
        raise ContractValidationError("live_aws_operation_not_initiated")
    return wrap_authorized_tables(tables, authorization)


def guard_authorized_decision_tables(tables: object) -> object:
    """Apply the Decision table guard. Scan stays rejected."""

    _closed()
    return wrap_decision_tables_reject_scan(tables)


def interpret_stage12_read_page(
    response: object,
    plan: AwsReadPlan,
    *,
    now_utc: str,
    row_limit: int,
) -> object:
    """Project one injected response. The page is not a verified zero."""

    _closed()
    return interpret_server_owned_aws_page(response, plan, now_utc=now_utc, row_limit=row_limit)


def _parse_utc(value: object, field_name: str) -> datetime:
    if not isinstance(value, str) or len(value) != 20 or not value.endswith("Z"):
        raise ContractValidationError(f"invalid_{field_name}")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise ContractValidationError(f"invalid_{field_name}") from None
    return parsed.replace(tzinfo=timezone.utc)


def _selected_target(value: str) -> bool:
    folded = value.casefold()
    return (
        folded.startswith("arn:")
        or folded.startswith("dynamodb:")
        or ":table/" in folded
        or "*" in value
        or folded in _WILDCARD_TOKENS
    )


def _unauthorized_request(request: UntrustedReadRequest) -> bool:
    if request.operation is ReadOperation.SCAN:
        return True
    if request.tool_name.casefold() in _WRITE_METHODS or request.resource_id.casefold() in _WRITE_METHODS:
        return True
    if _selected_target(request.resource_id) or _selected_target(request.tool_name):
        return True
    for name, _value in request.requested_arguments:
        if name in _SQL_ARGUMENT_NAMES or name.casefold() in _WRITE_METHODS:
            return True
        if isinstance(_value, str) and _selected_target(_value):
            return True
    return False


def _attempt_key(attempt: object) -> tuple[str, str, str]:
    if type(attempt) is DurableConsumedAttempt:
        return (attempt.idempotency_key, attempt.invocation_id, attempt.grant_nonce)
    if type(attempt) is ConsumedAttemptReadBinding:
        return (attempt.idempotency_key, attempt.invocation_id, attempt.grant_nonce)
    raise ContractValidationError("invalid_consumed_attempt")


def _identity_fields(attempt: object) -> tuple[str, str, int, str, str]:
    if type(attempt) is DurableConsumedAttempt or type(attempt) is ConsumedAttemptReadBinding:
        return (
            attempt.owner_id,
            attempt.attempt_token,
            attempt.fence_epoch,
            attempt.grant_nonce,
            attempt.idempotency_key,
        )
    raise ContractValidationError("invalid_consumed_attempt")


def _parse_resource_scope(resource_scope: str) -> tuple[str, ReadOperation]:
    if not isinstance(resource_scope, str) or resource_scope.count(":") != 1:
        if isinstance(resource_scope, str) and (_selected_target(resource_scope) or resource_scope.casefold().startswith("arn:")):
            raise ContractValidationError("arbitrary_table_arn")
        raise ContractValidationError("invalid_resource_scope")
    resource_id, operation_name = resource_scope.split(":", 1)
    if _selected_target(resource_id):
        code = "arbitrary_table_arn" if resource_id.casefold().startswith("arn:") or ":table/" in resource_id.casefold() else "wildcard_resource"
        raise ContractValidationError(code)
    if operation_name == "SCAN":
        raise ContractValidationError("scan_not_permitted")
    if operation_name not in {"GET_ITEM", "QUERY"}:
        raise ContractValidationError("invalid_operation")
    return resource_id, ReadOperation(operation_name)


def _server_tool(specialist: MasterSpecialist, resource_id: str, operation: ReadOperation, requested_tool: str) -> str:
    tools = server_read_tools(specialist)
    if requested_tool in tools and (resource_id, operation) in server_read_resources(specialist, requested_tool):
        return requested_tool
    owners = sorted(
        tool
        for tool in tools
        if (resource_id, operation) in server_read_resources(specialist, tool)
    )
    if not owners:
        raise ContractValidationError("resource_not_allowlisted")
    return owners[0]


def _binding_from_durable(attempt: DurableConsumedAttempt, request: UntrustedReadRequest) -> ConsumedAttemptReadBinding:
    resource_id, operation = _parse_resource_scope(attempt.resource_scope)
    tool_name = _server_tool(attempt.specialist, resource_id, operation, request.tool_name)
    regions = tuple(part.strip() for part in attempt.region_scope.split(",") if part.strip())
    return describe_consumed_attempt_read_binding(
        owner_id=attempt.owner_id,
        attempt_token=attempt.attempt_token,
        fence_epoch=attempt.fence_epoch,
        grant_nonce=attempt.grant_nonce,
        idempotency_key=attempt.idempotency_key,
        payload_fingerprint=attempt.payload_fingerprint,
        ledger_state=LEDGER_EXECUTION_STATE_STARTED,
        grant_consumption_lifecycle=GRANT_CONSUMPTION_LIFECYCLE,
        master_request_id=attempt.master_request_id,
        planning_session_id=attempt.planning_session_id,
        step_id=attempt.step_id,
        invocation_id=attempt.invocation_id,
        specialist=attempt.specialist,
        purpose=attempt.purpose,
        capability=attempt.capability,
        principal_ref=attempt.principal_ref,
        policy_revision=attempt.policy_revision,
        tool_name=tool_name,
        resource_id=resource_id,
        operation=operation,
        region_scope=regions,
        accepted_at_utc=attempt.accepted_at_utc,
        deadline_utc=attempt.deadline_utc,
        correlation_id=attempt.correlation_id,
    )


def _population(receipt: ReadReceiptCandidate) -> PagePopulation:
    if receipt.outcome is not ReadExecutionOutcome.COMPLETED:
        return PagePopulation.NOT_OBSERVED
    incomplete = receipt.has_more or receipt.truncated or receipt.partial_pagination
    if incomplete:
        return PagePopulation.INCOMPLETE_PAGE
    if receipt.page_empty:
        if receipt.operation is ReadOperation.GET_ITEM:
            return PagePopulation.MISSING_RECORD
        return PagePopulation.EMPTY_PAGE
    return PagePopulation.OBSERVED_PAGE


def _source_metadata_malformed(receipt: ReadReceiptCandidate) -> bool:
    if receipt.outcome is ReadExecutionOutcome.EXCEPTION and receipt.error_type in {
        "ContractValidationError",
        "invalid_read_page",
    }:
        return True
    version = receipt.source_version
    if version is None:
        return False
    if not isinstance(version, str) or not version or version != version.strip() or any(character.isspace() for character in version):
        return True
    return False


def _source_version_absent(receipt: ReadReceiptCandidate) -> bool:
    return (
        receipt.outcome is ReadExecutionOutcome.COMPLETED
        and bool(receipt.record_ids)
        and receipt.source_version is None
    )


def _specific_refusal(receipt: ReadReceiptCandidate) -> Stage12ReadRefusal | None:
    reasons = set(receipt.denial_reasons)
    guard = set(receipt.guard_denial_reasons)
    if ReadBoundaryDenial.SCAN_NOT_PERMITTED in reasons or MasterReadDenialReason.SCAN_NOT_PERMITTED in guard:
        return Stage12ReadRefusal.SCAN_NOT_PERMITTED
    if ReadBoundaryDenial.ARBITRARY_SQL in reasons:
        return Stage12ReadRefusal.ARBITRARY_SQL
    if ReadBoundaryDenial.ARBITRARY_AWS_METHOD in reasons:
        return Stage12ReadRefusal.WRITE_NOT_PERMITTED
    if ReadBoundaryDenial.ARBITRARY_TABLE_ARN in reasons or MasterReadDenialReason.ARBITRARY_TABLE_ARN in guard:
        return Stage12ReadRefusal.ARBITRARY_TABLE_ARN
    if ReadBoundaryDenial.WILDCARD_RESOURCE in reasons or MasterReadDenialReason.WILDCARD_RESOURCE in guard:
        return Stage12ReadRefusal.WILDCARD_RESOURCE
    if (
        ReadBoundaryDenial.HISTORICAL_WINDOW_OUTSIDE_HOST in reasons
        or ReadBoundaryDenial.HISTORICAL_WINDOW_ABSENT in reasons
        or MasterReadDenialReason.HISTORICAL_INTERVAL_ESCALATION in guard
    ):
        return Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION
    if ReadBoundaryDenial.BUDGET_EXHAUSTED in reasons or MasterReadDenialReason.BUDGET_EXHAUSTED in guard:
        return Stage12ReadRefusal.BUDGET_EXHAUSTED
    if ReadBoundaryDenial.CANCELLED in reasons or MasterReadDenialReason.CANCELLED in guard:
        return Stage12ReadRefusal.CANCELLED
    if ReadBoundaryDenial.DEADLINE_EXPIRED in reasons or MasterReadDenialReason.DEADLINE_EXPIRED in guard:
        return Stage12ReadRefusal.DEADLINE_EXPIRED
    if ReadBoundaryDenial.IDENTITY_MISMATCH in reasons:
        return Stage12ReadRefusal.IDENTITY_MISMATCH
    if (
        ReadBoundaryDenial.CALLER_SCOPE_NOT_AUTHORITY in reasons
        or MasterReadDenialReason.GEOGRAPHIC_SCOPE_NOT_ESTABLISHED in guard
        or MasterReadDenialReason.REGION_SUBSTITUTION in guard
        or MasterReadDenialReason.PRINCIPAL_NOT_TRUSTED in guard
    ):
        return Stage12ReadRefusal.SCOPE_MISMATCH
    if ReadBoundaryDenial.RESOURCE_MISMATCH in reasons or MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED in guard:
        return Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED
    return None


_PORT_REFUSAL = {
    ScopedAwsReadRefusal.SCAN_NOT_PERMITTED: Stage12ReadRefusal.SCAN_NOT_PERMITTED,
    ScopedAwsReadRefusal.ARBITRARY_SQL: Stage12ReadRefusal.ARBITRARY_SQL,
    ScopedAwsReadRefusal.WRITE_NOT_PERMITTED: Stage12ReadRefusal.WRITE_NOT_PERMITTED,
    ScopedAwsReadRefusal.RESOURCE_NOT_ALLOWLISTED: Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
    ScopedAwsReadRefusal.HISTORICAL_INTERVAL_ESCALATION: Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION,
    ScopedAwsReadRefusal.SCOPE_DENIED: Stage12ReadRefusal.SCOPE_MISMATCH,
    ScopedAwsReadRefusal.IDENTITY_MISMATCH: Stage12ReadRefusal.IDENTITY_MISMATCH,
    ScopedAwsReadRefusal.BUDGET_NOT_RESERVED: Stage12ReadRefusal.BUDGET_EXHAUSTED,
    ScopedAwsReadRefusal.GUARD_DENIED: Stage12ReadRefusal.SCOPE_MISMATCH,
    ScopedAwsReadRefusal.STOPPED_BEFORE_ADAPTER: Stage12ReadRefusal.CANCELLED,
    ScopedAwsReadRefusal.NOT_ENTERED: Stage12ReadRefusal.CANCELLED,
    ScopedAwsReadRefusal.LIVE_AWS_NOT_INITIATED: Stage12ReadRefusal.LIVE_AWS_NOT_INITIATED,
    ScopedAwsReadRefusal.READ_NOT_COMPLETED: Stage12ReadRefusal.READ_NOT_COMPLETED,
    ScopedAwsReadRefusal.PRODUCTION_AUTHORIZATION_UNAVAILABLE: Stage12ReadRefusal.LIVE_AWS_NOT_INITIATED,
    ScopedAwsReadRefusal.CONSUMED_ATTEMPT_NOT_A_PRODUCTION_GRANT: Stage12ReadRefusal.UNCONSUMED_ATTEMPT,
}


def _refusal_from_port(result: ScopedAwsReadResult) -> Stage12ReadRefusal | None:
    receipt = result.receipt
    if receipt is None:
        return Stage12ReadRefusal.READ_NOT_COMPLETED
    specific = _specific_refusal(receipt)
    if specific is not None:
        return specific
    if result.refusal is None and receipt.outcome is ReadExecutionOutcome.COMPLETED:
        return None
    if result.refusal is None:
        return Stage12ReadRefusal.READ_NOT_COMPLETED
    mapped = _PORT_REFUSAL.get(result.refusal, Stage12ReadRefusal.READ_NOT_COMPLETED)
    if mapped is Stage12ReadRefusal.CANCELLED and ReadBoundaryDenial.DEADLINE_EXPIRED in receipt.denial_reasons:
        return Stage12ReadRefusal.DEADLINE_EXPIRED
    return mapped


@dataclass(frozen=True)
class Stage12ScopedReadResult:
    """One read-receipt candidate bound to a consumed attempt.

    Closed authenticity flags cannot be set. ``population_complete`` stays
    false because a page is not a complete aircraft population.
    """

    refusal: Stage12ReadRefusal | None
    population: PagePopulation
    receipt: ReadReceiptCandidate
    owner_id: str
    attempt_token: str
    fence_epoch: int
    grant_nonce: str
    idempotency_key: str
    adapter_invoked: bool
    source_version_absent: bool
    source_metadata_malformed: bool
    regional_text_presented: bool
    binding: ConsumedAttemptReadBinding | None = None
    scoped: ScopedAwsReadResult | None = None
    server_plan: AwsReadPlan | None = None
    schema_version: str = STAGE12_SCOPED_READ_SCHEMA_VERSION
    approved_source_adapter: bool = False
    production_read_executed: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    verified_zero: bool = False
    geographic_impact_verified: bool = False
    population_complete: bool = False
    california_label_establishes_intersection: bool = False
    absent_risk_is_low: bool = False
    impact_count_admitted: bool = False
    affected_aircraft_count: int | None = None
    inferred_risk_level: object = None
    distributed_exactly_once: bool = False

    def __post_init__(self) -> None:
        _closed()
        if self.schema_version != STAGE12_SCOPED_READ_SCHEMA_VERSION:
            raise ContractValidationError("invalid_schema_version")
        if type(self.receipt) is not ReadReceiptCandidate:
            raise ContractValidationError("forged_read_receipt")
        if self.population not in set(PagePopulation):
            raise ContractValidationError("invalid_page_population")
        if self.refusal is not None and self.refusal not in set(Stage12ReadRefusal):
            raise ContractValidationError("invalid_read_refusal")
        closed = (
            self.approved_source_adapter,
            self.production_read_executed,
            self.verified_zero,
            self.geographic_impact_verified,
            self.population_complete,
            self.california_label_establishes_intersection,
            self.absent_risk_is_low,
            self.impact_count_admitted,
            self.distributed_exactly_once,
        )
        if any(flag is not False for flag in closed):
            raise ContractValidationError("scoped_read_is_not_source_authentication")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            raise ContractValidationError("source_authenticity_not_established")
        if self.affected_aircraft_count is not None or self.inferred_risk_level is not None:
            raise ContractValidationError("impact_count_not_admitted")
        if self.receipt.approved_source_adapter is not False or self.receipt.verified_zero_minted is not False:
            raise ContractValidationError("read_observation_is_not_source_authentication")
        if self.receipt.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            raise ContractValidationError("source_authenticity_not_established")
        if self.receipt.geographic_impact_verified is not False:
            raise ContractValidationError("regional_text_is_not_polygon_intersection")
        if self.adapter_invoked is not self.receipt.adapter_invoked:
            raise ContractValidationError("invalid_stage12_read_result")
        if self.scoped is not None and self.scoped.receipt is not self.receipt:
            raise ContractValidationError("invalid_stage12_read_result")
        if self.refusal is None and self.receipt.outcome is not ReadExecutionOutcome.COMPLETED:
            raise ContractValidationError("invalid_stage12_read_result")
        if self.refusal is not None and self.receipt.outcome is ReadExecutionOutcome.COMPLETED:
            raise ContractValidationError("invalid_stage12_read_result")
        self._check_population()

    def __bool__(self) -> bool:
        raise ContractValidationError("stage12_read_is_not_source_authentication")

    def _check_population(self) -> None:
        receipt = self.receipt
        incomplete = receipt.has_more or receipt.truncated or receipt.partial_pagination
        if self.population is PagePopulation.NOT_OBSERVED:
            if receipt.outcome is ReadExecutionOutcome.COMPLETED:
                raise ContractValidationError("invalid_page_population")
            return
        if receipt.outcome is not ReadExecutionOutcome.COMPLETED:
            raise ContractValidationError("invalid_page_population")
        if self.population is PagePopulation.INCOMPLETE_PAGE:
            if not incomplete:
                raise ContractValidationError("invalid_page_population")
            return
        if incomplete:
            raise ContractValidationError("invalid_page_population")
        if self.population is PagePopulation.MISSING_RECORD:
            if receipt.operation is not ReadOperation.GET_ITEM or receipt.page_empty is not True:
                raise ContractValidationError("invalid_page_population")
            return
        if self.population is PagePopulation.EMPTY_PAGE:
            if receipt.operation is not ReadOperation.QUERY or receipt.page_empty is not True:
                raise ContractValidationError("invalid_page_population")
            return
        if self.population is PagePopulation.OBSERVED_PAGE:
            if receipt.page_empty is not False or not receipt.record_ids:
                raise ContractValidationError("invalid_page_population")
            return
        raise ContractValidationError("invalid_page_population")


class Stage12ScopedRead:
    """Bind one consumed attempt to one deterministic keyed read."""

    def __init__(self, client: object, *, now_utc: str, remaining_ms: int = 30_000) -> None:
        _closed()
        _parse_utc(now_utc, "now_utc")
        self._now_utc = now_utc
        self._port = Sprint3CScopedReadPort(client, now_utc=now_utc, remaining_ms=remaining_ms)
        self._executor = MasterTrustedReadExecutor(
            bind_nonproduction_read_registry(()),
            bind_nonproduction_host_clock(now_utc),
        )
        self._cache: dict[tuple[str, str, str], Stage12ScopedReadResult] = {}
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        raise ContractValidationError("stage12_read_is_not_a_grant")

    def execute(
        self,
        attempt: object,
        request: object,
        host: object,
        *,
        tool_call_id: str,
        action_id: str,
        expected_owner_id: str | None = None,
        expected_attempt_token: str | None = None,
        expected_fence_epoch: int | None = None,
        expected_grant_nonce: str | None = None,
        cancellation: object = None,
        location_hint: str | None = None,
        census_region_name: str | None = None,
        sigmet_region_string: str | None = None,
        claims_geographic_coverage: bool = False,
        claims_exact_sigmet_polygon: bool = False,
        missing_risk_means_low: bool = False,
    ) -> Stage12ScopedReadResult:
        """Read one allowlisted item or page, or refuse before the adapter."""

        _closed()
        if type(request) is not UntrustedReadRequest:
            raise ContractValidationError("invalid_read_request")
        if type(host) is not LocalTestHostScope:
            raise ContractValidationError("host_not_issued")
        if type(attempt) is not DurableConsumedAttempt and type(attempt) is not ConsumedAttemptReadBinding:
            raise ContractValidationError("invalid_consumed_attempt")
        if expected_fence_epoch is not None and type(expected_fence_epoch) is not int:
            raise ContractValidationError("invalid_fence_epoch")
        key = _attempt_key(attempt)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
        result = self._execute_once(
            attempt,
            request,
            host,
            tool_call_id=tool_call_id,
            action_id=action_id,
            expected_owner_id=expected_owner_id,
            expected_attempt_token=expected_attempt_token,
            expected_fence_epoch=expected_fence_epoch,
            expected_grant_nonce=expected_grant_nonce,
            cancellation=cancellation,
            location_hint=location_hint,
            census_region_name=census_region_name,
            sigmet_region_string=sigmet_region_string,
            claims_geographic_coverage=claims_geographic_coverage,
            claims_exact_sigmet_polygon=claims_exact_sigmet_polygon,
            missing_risk_means_low=missing_risk_means_low,
        )
        with self._lock:
            self._cache.setdefault(key, result)
            return self._cache[key]

    def _execute_once(
        self,
        attempt: DurableConsumedAttempt | ConsumedAttemptReadBinding,
        request: UntrustedReadRequest,
        host: LocalTestHostScope,
        *,
        tool_call_id: str,
        action_id: str,
        expected_owner_id: str | None,
        expected_attempt_token: str | None,
        expected_fence_epoch: int | None,
        expected_grant_nonce: str | None,
        cancellation: object,
        location_hint: str | None,
        census_region_name: str | None,
        sigmet_region_string: str | None,
        claims_geographic_coverage: bool,
        claims_exact_sigmet_polygon: bool,
        missing_risk_means_low: bool,
    ) -> Stage12ScopedReadResult:
        regional = any(value is not None for value in (location_hint, census_region_name, sigmet_region_string))
        owner_id, attempt_token, fence_epoch, grant_nonce, idempotency_key = _identity_fields(attempt)
        if type(attempt) is DurableConsumedAttempt:
            early = self._durable_state(attempt, request, regional)
            if early is not None:
                return early
            try:
                binding = _binding_from_durable(attempt, request)
            except ContractValidationError as exc:
                return self._from_error(attempt, request, exc, regional)
            lease = _parse_utc(attempt.lease_expires_at_utc, "lease_expires_at_utc")
            if lease <= _parse_utc(self._now_utc, "now_utc"):
                return self._deny(
                    binding,
                    request,
                    Stage12ReadRefusal.STALE_ATTEMPT,
                    (ReadBoundaryDenial.IDENTITY_MISMATCH,),
                    (),
                    regional,
                )
        else:
            binding = attempt
        refused = self._binding_refusal(
            binding,
            request,
            host,
            expected_owner_id=expected_owner_id,
            expected_attempt_token=expected_attempt_token,
            expected_fence_epoch=expected_fence_epoch,
            expected_grant_nonce=expected_grant_nonce,
        )
        if refused is not None:
            refusal, denials, guard = refused
            return self._deny(binding, request, refusal, denials, guard, regional)
        if binding.specialist is MasterSpecialist.LIVE_OPS and not _unauthorized_request(request):
            auth_refusal = self._authorize_live_ops(binding, request)
            if auth_refusal is not None:
                return self._deny(binding, request, auth_refusal[0], (auth_refusal[1],), (auth_refusal[2],), regional)
        scoped = self._port.execute(
            binding,
            request,
            host,
            tool_call_id=tool_call_id,
            action_id=action_id,
            cancellation=cancellation,
            location_hint=location_hint,
            census_region_name=census_region_name,
            sigmet_region_string=sigmet_region_string,
            claims_geographic_coverage=claims_geographic_coverage,
            claims_exact_sigmet_polygon=claims_exact_sigmet_polygon,
            missing_risk_means_low=missing_risk_means_low,
        )
        return self._from_scoped(binding, scoped, regional)

    def _durable_state(
        self,
        attempt: DurableConsumedAttempt,
        request: UntrustedReadRequest,
        regional: bool,
    ) -> Stage12ScopedReadResult | None:
        if attempt.state is MasterExecutionLedgerState.STARTED:
            return None
        if attempt.state is MasterExecutionLedgerState.RESERVED:
            refusal = Stage12ReadRefusal.UNCONSUMED_ATTEMPT
            denial = ReadBoundaryDenial.HOST_AUTHORITY_ABSENT
        else:
            refusal = Stage12ReadRefusal.STALE_ATTEMPT
            denial = ReadBoundaryDenial.IDENTITY_MISMATCH
        receipt = self._executor.reject_unexecuted(request, (denial,))
        owner_id, attempt_token, fence_epoch, grant_nonce, idempotency_key = _identity_fields(attempt)
        return Stage12ScopedReadResult(
            refusal=refusal,
            population=PagePopulation.NOT_OBSERVED,
            receipt=receipt,
            owner_id=owner_id,
            attempt_token=attempt_token,
            fence_epoch=fence_epoch,
            grant_nonce=grant_nonce,
            idempotency_key=idempotency_key,
            adapter_invoked=False,
            source_version_absent=False,
            source_metadata_malformed=False,
            regional_text_presented=regional,
        )

    def _from_error(
        self,
        attempt: DurableConsumedAttempt,
        request: UntrustedReadRequest,
        exc: ContractValidationError,
        regional: bool,
    ) -> Stage12ScopedReadResult:
        code = exc.errors[0] if exc.errors else "invalid_consumed_attempt"
        mapped = {
            "scan_not_permitted": (
                Stage12ReadRefusal.SCAN_NOT_PERMITTED,
                ReadBoundaryDenial.SCAN_NOT_PERMITTED,
                MasterReadDenialReason.SCAN_NOT_PERMITTED,
            ),
            "arbitrary_table_arn": (
                Stage12ReadRefusal.ARBITRARY_TABLE_ARN,
                ReadBoundaryDenial.ARBITRARY_TABLE_ARN,
                MasterReadDenialReason.ARBITRARY_TABLE_ARN,
            ),
            "wildcard_resource": (
                Stage12ReadRefusal.WILDCARD_RESOURCE,
                ReadBoundaryDenial.WILDCARD_RESOURCE,
                MasterReadDenialReason.WILDCARD_RESOURCE,
            ),
            "resource_not_allowlisted": (
                Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
                ReadBoundaryDenial.RESOURCE_MISMATCH,
                MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED,
            ),
            "historical_interval_escalation": (
                Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION,
                ReadBoundaryDenial.HISTORICAL_WINDOW_OUTSIDE_HOST,
                MasterReadDenialReason.HISTORICAL_INTERVAL_ESCALATION,
            ),
        }.get(code)
        if mapped is None:
            raise exc
        refusal, denial, guard = mapped
        receipt = self._executor.reject_unexecuted(request, (denial,), guard_denial_reasons=(guard,))
        owner_id, attempt_token, fence_epoch, grant_nonce, idempotency_key = _identity_fields(attempt)
        return Stage12ScopedReadResult(
            refusal=refusal,
            population=PagePopulation.NOT_OBSERVED,
            receipt=receipt,
            owner_id=owner_id,
            attempt_token=attempt_token,
            fence_epoch=fence_epoch,
            grant_nonce=grant_nonce,
            idempotency_key=idempotency_key,
            adapter_invoked=False,
            source_version_absent=False,
            source_metadata_malformed=False,
            regional_text_presented=regional,
        )

    def _binding_refusal(
        self,
        binding: ConsumedAttemptReadBinding,
        request: UntrustedReadRequest,
        host: LocalTestHostScope,
        *,
        expected_owner_id: str | None,
        expected_attempt_token: str | None,
        expected_fence_epoch: int | None,
        expected_grant_nonce: str | None,
    ) -> tuple[Stage12ReadRefusal, tuple[ReadBoundaryDenial, ...], tuple[MasterReadDenialReason, ...]] | None:
        if binding.ledger_state != LEDGER_EXECUTION_STATE_STARTED:
            return (
                Stage12ReadRefusal.UNCONSUMED_ATTEMPT,
                (ReadBoundaryDenial.HOST_AUTHORITY_ABSENT,),
                (),
            )
        if expected_fence_epoch is not None and expected_fence_epoch != binding.fence_epoch:
            return (
                Stage12ReadRefusal.STALE_ATTEMPT,
                (ReadBoundaryDenial.IDENTITY_MISMATCH,),
                (),
            )
        if (
            (expected_owner_id is not None and expected_owner_id != binding.owner_id)
            or (expected_attempt_token is not None and expected_attempt_token != binding.attempt_token)
            or (expected_grant_nonce is not None and expected_grant_nonce != binding.grant_nonce)
        ):
            return (
                Stage12ReadRefusal.IDENTITY_MISMATCH,
                (ReadBoundaryDenial.IDENTITY_MISMATCH,),
                (),
            )
        if (
            request.master_request_id != binding.master_request_id
            or request.planning_session_id != binding.planning_session_id
            or request.step_id != binding.step_id
            or request.invocation_id != binding.invocation_id
            or (request.correlation_id is not None and request.correlation_id != binding.correlation_id)
        ):
            return (
                Stage12ReadRefusal.IDENTITY_MISMATCH,
                (ReadBoundaryDenial.IDENTITY_MISMATCH,),
                (),
            )
        if _parse_utc(self._now_utc, "now_utc") >= _parse_utc(binding.deadline_utc, "deadline_utc"):
            return (
                Stage12ReadRefusal.DEADLINE_EXPIRED,
                (ReadBoundaryDenial.DEADLINE_EXPIRED,),
                (MasterReadDenialReason.DEADLINE_EXPIRED,),
            )
        _executions, turns, tools = server_read_budget(binding.specialist)
        if binding.tool_calls_used >= tools or binding.model_turns_used >= turns:
            return (
                Stage12ReadRefusal.BUDGET_EXHAUSTED,
                (ReadBoundaryDenial.BUDGET_EXHAUSTED,),
                (MasterReadDenialReason.BUDGET_EXHAUSTED,),
            )
        if (
            host.principal_ref != binding.principal_ref
            or host.policy_revision != binding.policy_revision
            or host.specialist is not binding.specialist
            or host.purpose is not binding.purpose
            or host.capability is not binding.capability
            or host.region_state_codes != frozenset(binding.region_scope)
        ):
            guard: tuple[MasterReadDenialReason, ...]
            if host.principal_ref != binding.principal_ref:
                guard = (MasterReadDenialReason.PRINCIPAL_NOT_TRUSTED,)
            elif host.region_state_codes != frozenset(binding.region_scope):
                guard = (MasterReadDenialReason.GEOGRAPHIC_SCOPE_NOT_ESTABLISHED,)
            else:
                guard = (MasterReadDenialReason.CALLER_POLICY_NOT_AUTHORITY,)
            return (Stage12ReadRefusal.SCOPE_MISMATCH, (ReadBoundaryDenial.POLICY_EVALUATION_DENIED,), guard)
        if binding.tool_name not in server_read_tools(binding.specialist):
            return (
                Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
                (ReadBoundaryDenial.RESOURCE_MISMATCH,),
                (MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED,),
            )
        if (binding.resource_id, binding.operation) not in server_read_resources(binding.specialist, binding.tool_name):
            return (
                Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
                (ReadBoundaryDenial.RESOURCE_MISMATCH,),
                (MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED,),
            )
        published_arguments = server_read_argument_names(binding.specialist, binding.tool_name)
        if not isinstance(published_arguments, frozenset):
            raise ContractValidationError("invalid_server_allowlist")
        if not _unauthorized_request(request) and (
            request.resource_id != binding.resource_id or request.operation is not binding.operation
        ):
            return (
                Stage12ReadRefusal.TABLE_ESCALATION,
                (ReadBoundaryDenial.RESOURCE_MISMATCH,),
                (MasterReadDenialReason.RESOURCE_NOT_ALLOWLISTED,),
            )
        return None

    def _authorize_live_ops(
        self,
        binding: ConsumedAttemptReadBinding,
        request: UntrustedReadRequest,
    ) -> tuple[Stage12ReadRefusal, ReadBoundaryDenial, MasterReadDenialReason] | None:
        try:
            authorize_live_ops_tool(
                binding,
                tool_name=binding.tool_name,
                arguments={name: value for name, value in request.requested_arguments},
                requested_resource_id=binding.resource_id,
                requested_operation=binding.operation,
            )
        except ContractValidationError as exc:
            code = exc.errors[0] if exc.errors else ""
            mapped = _AUTH_DENIALS.get(code)
            if mapped is None:
                return (
                    Stage12ReadRefusal.SCOPE_MISMATCH,
                    ReadBoundaryDenial.POLICY_EVALUATION_DENIED,
                    MasterReadDenialReason.CALLER_POLICY_NOT_AUTHORITY,
                )
            denial, guard = mapped
            refusal = _specific_refusal_from_denial(denial)
            return (refusal, denial, guard)
        return None

    def _deny(
        self,
        binding: ConsumedAttemptReadBinding,
        request: UntrustedReadRequest,
        refusal: Stage12ReadRefusal,
        denials: tuple[ReadBoundaryDenial, ...],
        guard: tuple[MasterReadDenialReason, ...],
        regional: bool,
    ) -> Stage12ScopedReadResult:
        receipt = self._executor.reject_unexecuted(request, denials, guard_denial_reasons=guard)
        return Stage12ScopedReadResult(
            refusal=refusal,
            population=PagePopulation.NOT_OBSERVED,
            receipt=receipt,
            owner_id=binding.owner_id,
            attempt_token=binding.attempt_token,
            fence_epoch=binding.fence_epoch,
            grant_nonce=binding.grant_nonce,
            idempotency_key=binding.idempotency_key,
            adapter_invoked=False,
            source_version_absent=False,
            source_metadata_malformed=False,
            regional_text_presented=regional,
            binding=binding,
        )

    def _from_scoped(
        self,
        binding: ConsumedAttemptReadBinding,
        scoped: ScopedAwsReadResult,
        regional: bool,
    ) -> Stage12ScopedReadResult:
        if scoped.receipt is None:
            raise ContractValidationError("invalid_stage12_read_result")
        receipt = scoped.receipt
        malformed = _source_metadata_malformed(receipt)
        refusal = _refusal_from_port(scoped)
        if malformed and receipt.outcome is not ReadExecutionOutcome.COMPLETED:
            refusal = Stage12ReadRefusal.MALFORMED_SOURCE_METADATA
        plan = scoped.plan
        if receipt.adapter_invoked and receipt.outcome is ReadExecutionOutcome.COMPLETED:
            try:
                plan = plan_server_owned_aws_read(
                    binding.resource_id,
                    binding.operation,
                    {name: value for name, value in receipt.executed_arguments},
                )
            except ContractValidationError:
                plan = scoped.plan
        return Stage12ScopedReadResult(
            refusal=refusal,
            population=_population(receipt),
            receipt=receipt,
            owner_id=binding.owner_id,
            attempt_token=binding.attempt_token,
            fence_epoch=binding.fence_epoch,
            grant_nonce=binding.grant_nonce,
            idempotency_key=binding.idempotency_key,
            adapter_invoked=receipt.adapter_invoked,
            source_version_absent=_source_version_absent(receipt),
            source_metadata_malformed=malformed,
            regional_text_presented=regional,
            binding=binding,
            scoped=scoped,
            server_plan=plan,
        )


def _specific_refusal_from_denial(denial: ReadBoundaryDenial) -> Stage12ReadRefusal:
    return {
        ReadBoundaryDenial.SCAN_NOT_PERMITTED: Stage12ReadRefusal.SCAN_NOT_PERMITTED,
        ReadBoundaryDenial.ARBITRARY_SQL: Stage12ReadRefusal.ARBITRARY_SQL,
        ReadBoundaryDenial.ARBITRARY_AWS_METHOD: Stage12ReadRefusal.WRITE_NOT_PERMITTED,
        ReadBoundaryDenial.ARBITRARY_TABLE_ARN: Stage12ReadRefusal.ARBITRARY_TABLE_ARN,
        ReadBoundaryDenial.WILDCARD_RESOURCE: Stage12ReadRefusal.WILDCARD_RESOURCE,
        ReadBoundaryDenial.RESOURCE_MISMATCH: Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
        ReadBoundaryDenial.IDENTITY_MISMATCH: Stage12ReadRefusal.IDENTITY_MISMATCH,
        ReadBoundaryDenial.ARGUMENT_NOT_ALLOWLISTED: Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
        ReadBoundaryDenial.QUERY_LIMIT_EXCEEDED: Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED,
    }.get(denial, Stage12ReadRefusal.SCOPE_MISMATCH)


__all__ = [
    "ABSENT_RISK_IS_LOW_RISK",
    "APPROVED_SOURCE_ADAPTER",
    "CALIFORNIA_LABEL_PROVES_SIGMET_INTERSECTION",
    "EMPTY_PAGE_IS_VERIFIED_ZERO",
    "IMPACT_COUNT_ADMITTED",
    "POPULATION_COMPLETENESS_INFERRED",
    "PRODUCTION_STAGE12_SCOPED_READ_ENABLED",
    "SOURCE_AUTHENTICATION_ENABLED",
    "STAGE12_SCOPED_READ_SCHEMA_VERSION",
    "PagePopulation",
    "Stage12ReadRefusal",
    "Stage12ScopedRead",
    "Stage12ScopedReadResult",
    "guard_authorized_decision_tables",
    "guard_authorized_live_ops_tables",
    "interpret_stage12_read_page",
    "issue_production_stage12_read_invocation",
    "open_production_stage12_scoped_read",
]
