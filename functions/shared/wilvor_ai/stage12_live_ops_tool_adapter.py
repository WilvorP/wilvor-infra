"""Nonproduction bridge from one Live Ops tool call to Agent C.

The native specialist still proposes a tool through ``LiveOpsAdapter``.
That adapter calls ``handler(call, **arguments)`` with a ``LiveOpsCall``.
This module is that handler for one allowlisted tool.

``get_aircraft_operational_context`` is the only Live Ops tool whose
server allowlist is a single keyed read: ``aircraft`` ``GET_ITEM``.
Agent C performs that read. The handler returns a native ``ToolResult``
built only from the receipt fields Agent C actually observed. The
original ``Stage12ScopedReadResult`` stays beside that result for
Agent E. A tool result is not a read receipt.

Every other Live Ops tool is refused. Multi-resource tools are not
rewritten as one partial page. This module does not read
``OperationalTables``, does not issue production authority, and does
not mint a verified zero, a SIGMET intersection, or a risk level.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from wilvor_ai.contracts import (
    ConfidenceLevel,
    ContractValidationError,
    Evidence,
    FreshnessStatus,
    SourceRecord,
    TemporalScope,
    ToolResult,
    ToolResultStatus,
)
from wilvor_ai.live_ops import LiveOpsCall
from wilvor_ai.live_ops_public_contracts import live_ops_reference_utc
from wilvor_ai.master_live_ops_execution_readiness import LIVE_OPS_READ_ONLY_TOOL_NAMES
from wilvor_ai.live_ops_tool_projection import project_live_ops_tool_result
from wilvor_ai.master_authorized_scope import bind_local_test_host
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_read_resource_guard import (
    ReadOperation,
    server_read_argument_names,
    server_read_budget,
    server_read_resources,
    server_read_tools,
)
from wilvor_ai.master_trusted_read_executor import (
    PRODUCTION_READ_EXECUTOR_ENABLED,
    UntrustedReadRequest,
    bind_nonproduction_cancellation,
)
from wilvor_ai.sprint3c_grant_ledger import DurableConsumedAttempt
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_AWS_OPERATION_PERMITTED,
    PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
)
from wilvor_ai.sprint4_live_ops_source import (
    EMPTY_PAGE_NOT_VERIFIED_ZERO,
    RELATED_RESOURCE_NOT_ALLOWLISTED,
)
from wilvor_ai.stage12_scoped_read import (
    PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
    SOURCE_AUTHENTICATION_ENABLED,
    Stage12ReadRefusal,
    Stage12ScopedRead,
    Stage12ScopedReadResult,
)


STAGE12_LIVE_OPS_TOOL_ADAPTER_SCHEMA_VERSION = "wilvor.ai.stage12.live_ops_tool_adapter.v1"
WIRED_LIVE_OPS_TOOL = "get_aircraft_operational_context"
WIRED_RESOURCE_ID = "aircraft"
WIRED_OPERATION = ReadOperation.GET_ITEM
WIRED_RESOURCE_SCOPE = f"{WIRED_RESOURCE_ID}:{WIRED_OPERATION.value}"

_FRESHNESS_NOT_ESTABLISHED = "FRESHNESS_NOT_ESTABLISHED"
_CATALOG_NAMES = frozenset(LIVE_OPS_READ_ONLY_TOOL_NAMES)
_REFUSAL_BLOCKS = {
    Stage12ReadRefusal.UNCONSUMED_ATTEMPT: "unconsumed_attempt",
    Stage12ReadRefusal.STALE_ATTEMPT: "stale_attempt",
    Stage12ReadRefusal.IDENTITY_MISMATCH: "identity_mismatch",
    Stage12ReadRefusal.SCOPE_MISMATCH: "scope_mismatch",
    Stage12ReadRefusal.TABLE_ESCALATION: "table_escalation",
    Stage12ReadRefusal.SCAN_NOT_PERMITTED: "scan_not_permitted",
    Stage12ReadRefusal.ARBITRARY_SQL: "arbitrary_sql",
    Stage12ReadRefusal.WRITE_NOT_PERMITTED: "write_not_permitted",
    Stage12ReadRefusal.WILDCARD_RESOURCE: "wildcard_resource",
    Stage12ReadRefusal.ARBITRARY_TABLE_ARN: "arbitrary_table_arn",
    Stage12ReadRefusal.RESOURCE_NOT_ALLOWLISTED: "resource_not_allowlisted",
    Stage12ReadRefusal.HISTORICAL_INTERVAL_ESCALATION: "historical_interval_escalation",
    Stage12ReadRefusal.BUDGET_EXHAUSTED: "budget_exhausted",
    Stage12ReadRefusal.CANCELLED: "cancelled",
    Stage12ReadRefusal.DEADLINE_EXPIRED: "deadline_expired",
    Stage12ReadRefusal.MALFORMED_SOURCE_METADATA: "malformed_source_metadata",
    Stage12ReadRefusal.LIVE_AWS_NOT_INITIATED: "live_aws_not_initiated",
    Stage12ReadRefusal.READ_NOT_COMPLETED: "read_not_completed",
}


def _closed() -> None:
    flags = (
        PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
        SOURCE_AUTHENTICATION_ENABLED,
        PRODUCTION_READ_EXECUTOR_ENABLED,
        PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
        LIVE_AWS_OPERATION_PERMITTED,
    )
    if any(flag is not False for flag in flags):
        raise ContractValidationError("production_read_executor_not_enabled")


_closed()


def describe_live_ops_tool_support(tool_name: str) -> tuple[str, str] | None:
    """Why this tool cannot be one Agent C read.

    ``None`` means the tool is the single wired ``aircraft`` ``GET_ITEM``
    call. Any other return is a refusal code and the contract mismatch.
    """

    if not isinstance(tool_name, str) or tool_name not in server_read_tools(MasterSpecialist.LIVE_OPS):
        return (
            "tool_not_allowlisted",
            f"{tool_name} is not an allowlisted Live Ops read",
        )
    resources = server_read_resources(MasterSpecialist.LIVE_OPS, tool_name)
    if not resources:
        return (
            "unbounded_population",
            f"{tool_name} has no single allowlisted GET_ITEM or QUERY",
        )
    if len(resources) != 1:
        listed = ", ".join(sorted(f"{resource_id}:{operation.value}" for resource_id, operation in resources))
        return (
            "multi_resource_tool",
            f"{tool_name} maps to {listed}; one Agent C read cannot represent that tool as complete",
        )
    resource_id, operation = next(iter(resources))
    if (
        tool_name != WIRED_LIVE_OPS_TOOL
        or resource_id != WIRED_RESOURCE_ID
        or operation is not WIRED_OPERATION
    ):
        return (
            "tool_not_wired",
            f"{tool_name} is {resource_id}:{operation.value}; "
            f"this adapter only executes {WIRED_LIVE_OPS_TOOL} as {WIRED_RESOURCE_SCOPE}",
        )
    return None


@dataclass(frozen=True)
class Stage12LiveOpsToolAdaptation:
    """One handler outcome. A tool result does not replace the receipt."""

    schema_version: str
    tool_name: str
    tool_call_id: str
    blocked: bool
    block_code: str | None
    contract_mismatch: str | None
    tool_result: ToolResult
    read: Stage12ScopedReadResult | None
    dynamodb_operations: tuple[str, ...]
    production_read_executed: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    verified_zero: bool = False

    def __post_init__(self) -> None:
        _closed()
        if self.schema_version != STAGE12_LIVE_OPS_TOOL_ADAPTER_SCHEMA_VERSION:
            raise ContractValidationError("invalid_schema_version")
        if type(self.tool_result) is not ToolResult:
            raise ContractValidationError("invalid_tool_result")
        if self.tool_result.tool_name != self.tool_name or self.tool_result.tool_call_id != self.tool_call_id:
            raise ContractValidationError("tool_result_identity_mismatch")
        if self.tool_result.temporal_scope is not TemporalScope.CURRENT:
            raise ContractValidationError("invalid_temporal_scope")
        if self.read is not None and type(self.read) is not Stage12ScopedReadResult:
            raise ContractValidationError("invalid_stage12_read_result")
        if self.production_read_executed or self.verified_zero:
            raise ContractValidationError("execution_not_granted")
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            raise ContractValidationError("source_authenticity_not_established")
        if self.blocked:
            if self.block_code is None:
                raise ContractValidationError("invalid_live_ops_tool_block")
        elif self.read is None or self.read.adapter_invoked is not True or self.read.refusal is not None:
            raise ContractValidationError("scoped_read_not_a_live_ops_tool_adapter")
        if self.read is not None and self.read.receipt.tool_call_id not in {None, self.tool_call_id}:
            raise ContractValidationError("tool_call_id_mismatch")
        if not isinstance(self.dynamodb_operations, tuple):
            raise ContractValidationError("invalid_dynamodb_operation")

    def __bool__(self) -> bool:
        return False


class Stage12LiveOpsToolAdapter:
    """Dispatch one consumed attempt through Agent C for the wired tool.

    The native handler signature is ``(LiveOpsCall, **arguments) -> ToolResult``.
    A second call for the same attempt does not execute another read.
    """

    def __init__(
        self,
        attempt: DurableConsumedAttempt,
        client: object,
        *,
        now_utc: str,
        observation_utc: str,
        evaluation_utc: str,
        population_entity_ids: frozenset[str],
        region_scope: tuple[str, ...],
        callsign_aircraft_ids: frozenset[str] = frozenset(),
        tool_calls_used: int = 0,
        request_master_request_id: str | None = None,
        request_planning_session_id: str | None = None,
        request_invocation_id: str | None = None,
        principal_ref: str | None = None,
        expected_fence_epoch: int | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        _closed()
        if type(attempt) is not DurableConsumedAttempt:
            raise ContractValidationError("invalid_consumed_attempt")
        if attempt.specialist is not MasterSpecialist.LIVE_OPS:
            raise ContractValidationError("invalid_specialist")
        if type(tool_calls_used) is not int or tool_calls_used < 0:
            raise ContractValidationError("invalid_tool_calls_used")
        if cancelled is not None and not callable(cancelled):
            raise ContractValidationError("invalid_cancelled")
        regions = tuple(part.strip() for part in attempt.region_scope.split(",") if part.strip())
        if region_scope != regions:
            raise ContractValidationError("invalid_region_scope")
        self._attempt = attempt
        self._client = client
        self._now_utc = now_utc
        self._tool_calls_used = tool_calls_used
        self._request_master_request_id = request_master_request_id
        self._request_planning_session_id = request_planning_session_id
        self._request_invocation_id = request_invocation_id
        self._expected_fence_epoch = attempt.fence_epoch if expected_fence_epoch is None else expected_fence_epoch
        self._cancelled = cancelled
        self._reader = Stage12ScopedRead(client, now_utc=now_utc)
        self._host = bind_local_test_host(
            principal_ref=attempt.principal_ref if principal_ref is None else principal_ref,
            policy_revision=attempt.policy_revision,
            specialist=attempt.specialist,
            purpose=attempt.purpose,
            capability=attempt.capability,
            population_entity_ids=population_entity_ids,
            region_state_codes=frozenset(regions),
            observation_utc=observation_utc,
            evaluation_utc=evaluation_utc,
            callsign_aircraft_ids=callsign_aircraft_ids,
        )
        self._spent = False
        self._adaptations: list[Stage12LiveOpsToolAdaptation] = []

    @property
    def adaptations(self) -> tuple[Stage12LiveOpsToolAdaptation, ...]:
        return tuple(self._adaptations)

    def handlers(self) -> dict[str, Callable[..., ToolResult]]:
        """Handlers for every catalog tool. Only the wired tool can read."""

        return {name: self._bind(name) for name in LIVE_OPS_READ_ONLY_TOOL_NAMES}

    def invoke(
        self,
        tool_name: str,
        call: LiveOpsCall,
        arguments: Mapping[str, object] | None = None,
    ) -> ToolResult:
        """Validate one native call, then let Agent C read or refuse."""

        payload = {} if arguments is None else dict(arguments)
        if type(call) is not LiveOpsCall:
            raise ContractValidationError("invalid_live_ops_call")
        classified = describe_live_ops_tool_support(tool_name)
        if classified is not None:
            code, detail = classified
            return self._refuse(call, tool_name, code, detail, payload, read=None, operations=())
        _executions, _turns, calls = server_read_budget(MasterSpecialist.LIVE_OPS)
        if self._tool_calls_used >= calls:
            return self._refuse(
                call,
                tool_name,
                "budget_exhausted",
                "server tool-call budget is exhausted for this attempt",
                payload,
                read=None,
                operations=(),
            )
        if self._spent:
            return self._refuse(
                call,
                tool_name,
                "repeated_non_idempotent_execution",
                "Agent C already consumed the one read for this attempt",
                payload,
                read=None,
                operations=(),
            )
        argument_failure = _argument_failure(tool_name, payload)
        if argument_failure is not None:
            code, detail = argument_failure
            return self._refuse(call, tool_name, code, detail, payload, read=None, operations=())
        if self._attempt.resource_scope != WIRED_RESOURCE_SCOPE:
            return self._refuse(
                call,
                tool_name,
                "scope_mismatch",
                f"consumed resource scope is {self._attempt.resource_scope}, not {WIRED_RESOURCE_SCOPE}",
                payload,
                read=None,
                operations=(),
            )
        self._spent = True
        before = _operation_count(self._client)
        try:
            read = self._read(call, payload)
        except ContractValidationError as exc:
            code = exc.errors[0] if exc.errors else "read_not_completed"
            return self._refuse(call, tool_name, code, code, payload, read=None, operations=())
        operations = _new_operations(self._client, before)
        if read.refusal is not None or read.adapter_invoked is not True:
            code = _REFUSAL_BLOCKS.get(read.refusal, "read_not_completed")
            return self._refuse(
                call,
                tool_name,
                code,
                None,
                payload,
                read=read,
                operations=operations,
            )
        try:
            converted = _tool_result_from_read(call, payload, read)
        except ContractValidationError as exc:
            code = exc.errors[0] if exc.errors else "read_not_completed"
            return self._refuse(call, tool_name, code, code, payload, read=read, operations=operations)
        if isinstance(converted, tuple):
            code, detail = converted
            return self._refuse(call, tool_name, code, detail, payload, read=read, operations=operations)
        adaptation = Stage12LiveOpsToolAdaptation(
            schema_version=STAGE12_LIVE_OPS_TOOL_ADAPTER_SCHEMA_VERSION,
            tool_name=tool_name,
            tool_call_id=call.tool_call_id,
            blocked=False,
            block_code=None,
            contract_mismatch=None,
            tool_result=converted,
            read=read,
            dynamodb_operations=operations,
        )
        self._adaptations.append(adaptation)
        return converted

    def _bind(self, tool_name: str) -> Callable[..., ToolResult]:
        def handler(call: LiveOpsCall, **arguments: object) -> ToolResult:
            return self.invoke(tool_name, call, arguments)

        return handler

    def _read(self, call: LiveOpsCall, arguments: Mapping[str, object]) -> Stage12ScopedReadResult:
        attempt = self._attempt
        request = UntrustedReadRequest(
            master_request_id=self._request_master_request_id or attempt.master_request_id,
            planning_session_id=self._request_planning_session_id or attempt.planning_session_id,
            step_id=attempt.step_id,
            invocation_id=self._request_invocation_id or attempt.invocation_id,
            specialist=attempt.specialist,
            purpose=attempt.purpose,
            capability=attempt.capability,
            tool_name=WIRED_LIVE_OPS_TOOL,
            tool_call_id=call.tool_call_id,
            resource_id=WIRED_RESOURCE_ID,
            operation=WIRED_OPERATION,
            requested_arguments=(("aircraft_id", arguments["aircraft_id"]),),
            correlation_id=attempt.correlation_id,
        )
        return self._reader.execute(
            attempt,
            request,
            self._host,
            tool_call_id=call.tool_call_id,
            action_id=f"action-{attempt.step_id}",
            expected_owner_id=attempt.owner_id,
            expected_attempt_token=attempt.attempt_token,
            expected_fence_epoch=self._expected_fence_epoch,
            expected_grant_nonce=attempt.grant_nonce,
            cancellation=_cancellation(self._cancelled),
        )

    def _refuse(
        self,
        call: LiveOpsCall,
        tool_name: str,
        code: str,
        detail: str | None,
        arguments: Mapping[str, object],
        *,
        read: Stage12ScopedReadResult | None,
        operations: tuple[str, ...],
    ) -> ToolResult:
        result = _unavailable(call, tool_name, code, arguments)
        adaptation = Stage12LiveOpsToolAdaptation(
            schema_version=STAGE12_LIVE_OPS_TOOL_ADAPTER_SCHEMA_VERSION,
            tool_name=tool_name,
            tool_call_id=call.tool_call_id,
            blocked=True,
            block_code=code,
            contract_mismatch=detail,
            tool_result=result,
            read=read,
            dynamodb_operations=operations,
        )
        self._adaptations.append(adaptation)
        return result


def _argument_failure(tool_name: str, arguments: Mapping[str, object]) -> tuple[str, str] | None:
    allowed = server_read_argument_names(MasterSpecialist.LIVE_OPS, tool_name)
    for name, value in arguments.items():
        if name not in allowed:
            return ("argument_not_allowlisted", f"{name} is not an allowlisted argument of {tool_name}")
        if isinstance(value, str) and (_selected_target(value) or name in {"sql", "statement", "query_string"}):
            code = "arbitrary_sql" if name in {"sql", "statement", "query_string"} else "wildcard_resource"
            return (code, f"{tool_name} argument {name} is not a server-owned key")
    aircraft_id = arguments.get("aircraft_id")
    if not isinstance(aircraft_id, str) or not aircraft_id.strip():
        return ("missing_required_argument", "get_aircraft_operational_context requires aircraft_id")
    return None


def _selected_target(value: str) -> bool:
    folded = value.casefold()
    return folded.startswith("arn:") or "*" in value or ":table/" in folded or folded in {"all", "any", "*"}


def _cancellation(cancelled: Callable[[], bool] | None) -> object:
    token = bind_nonproduction_cancellation()
    if cancelled is None:
        return token
    try:
        flagged = cancelled()
    except Exception:
        flagged = True
    if flagged is True:
        token.cancel()
    elif flagged is not False:
        token.cancel()
    return token


def _operation_count(client: object) -> int:
    operations = getattr(client, "operations", ())
    if isinstance(operations, list):
        return len(operations)
    return 0


def _new_operations(client: object, before: int) -> tuple[str, ...]:
    operations = getattr(client, "operations", ())
    if not isinstance(operations, list):
        return ()
    return tuple(str(item) for item in operations[before:])


def _as_of(call: LiveOpsCall) -> str:
    return live_ops_reference_utc(call.now_epoch)


def _base_data(call: LiveOpsCall, arguments: Mapping[str, object]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "as_of_epoch": call.now_epoch,
        "as_of_utc": _as_of(call),
    }
    aircraft_id = arguments.get("aircraft_id")
    if isinstance(aircraft_id, str):
        data["aircraft_id"] = aircraft_id
    return data


def _unavailable(
    call: LiveOpsCall,
    tool_name: str,
    code: str,
    arguments: Mapping[str, object],
) -> ToolResult:
    data = _base_data(call, arguments)
    if tool_name in {
        "get_aircraft_operational_context",
        "get_hazard_operational_context",
        "get_airport_operational_context",
    }:
        data["found"] = False
    if tool_name == "get_hazard_operational_context":
        data["hazard_is_lifecycle_active"] = False
        if "hazard_id" not in data and isinstance(arguments.get("hazard_id"), str):
            data["hazard_id"] = arguments["hazard_id"]
    if tool_name == "get_airport_operational_context":
        data["airport_is_current"] = False
        if isinstance(arguments.get("airport_id"), str):
            data["airport_id"] = arguments["airport_id"]
    result = ToolResult(
        tool_name=tool_name,
        tool_call_id=call.tool_call_id,
        status=ToolResultStatus.UNAVAILABLE,
        temporal_scope=TemporalScope.CURRENT,
        data=data,
        evidence=(),
        as_of_utc=_as_of(call),
        limitations=(code,),
        correlation_id=call.correlation_id,
    )
    if tool_name == WIRED_LIVE_OPS_TOOL:
        project_live_ops_tool_result(result)
    elif tool_name in _CATALOG_NAMES:
        try:
            project_live_ops_tool_result(result)
        except ContractValidationError:
            return result
    return result


def _tool_result_from_read(
    call: LiveOpsCall,
    arguments: Mapping[str, object],
    read: Stage12ScopedReadResult,
) -> ToolResult | tuple[str, str]:
    receipt = read.receipt
    if receipt.tool_call_id != call.tool_call_id:
        return ("tool_call_id_mismatch", "Agent C receipt tool_call_id does not match the native call")
    if receipt.resource_id != WIRED_RESOURCE_ID or receipt.operation is not WIRED_OPERATION:
        return ("scope_mismatch", "Agent C receipt resource does not match the wired aircraft GET_ITEM")
    data = _base_data(call, arguments)
    limitations = [_FRESHNESS_NOT_ESTABLISHED, RELATED_RESOURCE_NOT_ALLOWLISTED]
    if receipt.page_empty:
        data["found"] = False
        limitations.append(EMPTY_PAGE_NOT_VERIFIED_ZERO)
        result = ToolResult(
            tool_name=WIRED_LIVE_OPS_TOOL,
            tool_call_id=call.tool_call_id,
            status=ToolResultStatus.NOT_FOUND,
            temporal_scope=TemporalScope.CURRENT,
            data=data,
            evidence=(),
            as_of_utc=_as_of(call),
            limitations=tuple(limitations),
            correlation_id=call.correlation_id,
        )
        project_live_ops_tool_result(result)
        return result
    if len(receipt.record_ids) != 1 or not receipt.source_name:
        return (
            "read_not_completed",
            "the aircraft GET_ITEM receipt did not observe exactly one record id and a source name",
        )
    record_id = receipt.record_ids[0]
    data["found"] = True
    data["aircraft"] = {"aircraft_id": record_id}
    if receipt.truncated or receipt.has_more:
        limitations.append("pagination_incomplete")
    evidence = (
        Evidence(
            source=receipt.source_name,
            source_records=(
                SourceRecord(
                    record_id=record_id,
                    source_version=receipt.source_version,
                    event_timestamp_utc=receipt.source_reported_observed_at_utc,
                ),
            ),
            query_timestamp_utc=_as_of(call),
            freshness_status=FreshnessStatus.UNKNOWN,
            confidence=ConfidenceLevel.UNKNOWN,
            limitations=(_FRESHNESS_NOT_ESTABLISHED,),
            tool_call_id=call.tool_call_id,
            temporal_scope=TemporalScope.CURRENT,
        ),
    )
    result = ToolResult(
        tool_name=WIRED_LIVE_OPS_TOOL,
        tool_call_id=call.tool_call_id,
        status=ToolResultStatus.PARTIAL,
        temporal_scope=TemporalScope.CURRENT,
        data=data,
        evidence=evidence,
        as_of_utc=_as_of(call),
        limitations=tuple(limitations),
        correlation_id=call.correlation_id,
    )
    project_live_ops_tool_result(result)
    return result


__all__ = [
    "STAGE12_LIVE_OPS_TOOL_ADAPTER_SCHEMA_VERSION",
    "WIRED_LIVE_OPS_TOOL",
    "WIRED_OPERATION",
    "WIRED_RESOURCE_ID",
    "WIRED_RESOURCE_SCOPE",
    "Stage12LiveOpsToolAdaptation",
    "Stage12LiveOpsToolAdapter",
    "describe_live_ops_tool_support",
]
