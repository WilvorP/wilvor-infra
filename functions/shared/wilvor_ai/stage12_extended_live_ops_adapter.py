"""Additional nonproduction Live Ops handlers over Agent C.

The existing ``Stage12LiveOpsToolAdapter`` remains the only handler for
``get_aircraft_operational_context``. This module does not replace it.

``get_hazard_operational_context`` is the one other Live Ops tool whose
server allowlist is a single keyed read: ``hazards`` ``GET_ITEM``. A
consumed attempt scoped to that pair may perform one offline read through
``Stage12ScopedRead``. The native ``ToolResult`` copies only receipt
fields. A hazard id is not coordinates, severity, currentness, a SIGMET
intersection, or a risk level.

``find_aircraft_by_callsign`` also maps to one resource, ``aircraft``
``QUERY``, but the authoritative selector does not authorize that query.
The typed refusal names the missing interface. No QUERY is sent.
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
from wilvor_ai.live_ops_tool_projection import LiveOpsProjectionError, project_live_ops_tool_result
from wilvor_ai.master_authorized_scope import bind_local_test_host
from wilvor_ai.master_contracts import MasterSpecialist
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_live_ops_execution_readiness import LIVE_OPS_READ_ONLY_TOOL_NAMES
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


STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION = (
    "wilvor.ai.stage12.extended_live_ops_adapter.v1"
)
PRODUCTION_EXTENDED_LIVE_OPS_ADAPTER_ENABLED = False

HAZARD_TOOL = "get_hazard_operational_context"
HAZARD_RESOURCE_ID = "hazards"
HAZARD_OPERATION = ReadOperation.GET_ITEM
HAZARD_RESOURCE_SCOPE = f"{HAZARD_RESOURCE_ID}:{HAZARD_OPERATION.value}"
CALLSIGN_TOOL = "find_aircraft_by_callsign"
CALLSIGN_RESOURCE_SCOPE = f"aircraft:{ReadOperation.QUERY.value}"
AIRCRAFT_TOOL = "get_aircraft_operational_context"

_FRESHNESS_NOT_ESTABLISHED = "FRESHNESS_NOT_ESTABLISHED"
_SOURCE_UNAUTHENTICATED = "SOURCE_AUTHENTICITY_NOT_ESTABLISHED"
_CURRENTNESS_NOT_ON_RECEIPT = "CURRENTNESS_NOT_ON_RECEIPT"
_SQL_ARGUMENT_NAMES = frozenset({"sql", "statement", "query_string", "FilterExpression"})
_WRITE_METHODS = frozenset(
    {
        "put_item",
        "delete_item",
        "update_item",
        "batch_write_item",
        "transact_write_items",
        "execute_statement",
        "scan",
    }
)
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
        PRODUCTION_EXTENDED_LIVE_OPS_ADAPTER_ENABLED,
        PRODUCTION_STAGE12_SCOPED_READ_ENABLED,
        SOURCE_AUTHENTICATION_ENABLED,
        PRODUCTION_READ_EXECUTOR_ENABLED,
        PRODUCTION_LIVE_OPS_AWS_READ_ENABLED,
        LIVE_AWS_OPERATION_PERMITTED,
    )
    if any(flag is not False for flag in flags):
        raise ContractValidationError("production_read_executor_not_enabled")


_closed()


@dataclass(frozen=True)
class Stage12CallsignSelectorRefusal:
    """Why one aircraft QUERY is not a callsign tool execution.

    ``missing_interface`` is the capability this adapter would need before
    it could run ``find_aircraft_by_callsign``. The resource mapping alone
    is not that capability.
    """

    tool_name: str
    code: str
    missing_interface: str
    detail: str

    def __post_init__(self) -> None:
        _closed()
        if self.tool_name != CALLSIGN_TOOL:
            raise ContractValidationError("invalid_callsign_selector_refusal")
        if self.code != "callsign_selector_not_validated":
            raise ContractValidationError("invalid_callsign_selector_refusal")
        if self.missing_interface != "validated_current_callsign_selector":
            raise ContractValidationError("invalid_callsign_selector_refusal")
        if not self.detail:
            raise ContractValidationError("invalid_callsign_selector_refusal")

    def __bool__(self) -> bool:
        return False


CALLSIGN_SELECTOR_REFUSAL = Stage12CallsignSelectorRefusal(
    tool_name=CALLSIGN_TOOL,
    code="callsign_selector_not_validated",
    missing_interface="validated_current_callsign_selector",
    detail=(
        f"{CALLSIGN_TOOL} maps to one {CALLSIGN_RESOURCE_SCOPE}, and that mapping is not "
        "a validated selector. Stage12ScopedRead.execute copies callsign onto "
        "EffectiveScopeRequestHints. master_authorized_scope._collect_candidates then "
        "denies the scope unless host.callsign_aircraft_ids has exactly one id: any other "
        "length is EffectiveScopeDenial.AMBIGUOUS_CALLSIGN, and a singleton without "
        "hints.aircraft_id is EffectiveScopeDenial.CANDIDATE_PROMOTION_REFUSED. The tool's "
        "allowlisted argument is only callsign, so aircraft_id cannot be added without "
        "argument_not_allowlisted. reject_unauthorized_selectors raises "
        "callsign_not_authenticated_aircraft for every callsign hint. ReadReceiptCandidate "
        "returns record ids and does not carry per-record currentness, so the native "
        "discover_aircraft_by_callsign is_current filter cannot be applied and an ambiguous "
        "callsign cannot be reported without promoting one aircraft. The missing interface "
        "is a consumed-attempt read result that returns the authoritative current-match set "
        "for one aircraft QUERY without promoting the callsign and without collapsing an "
        "ambiguous callsign. This adapter does not execute the QUERY."
    ),
)


def describe_extended_live_ops_tool(
    tool_name: str,
) -> Stage12CallsignSelectorRefusal | tuple[str, str] | None:
    """Classify one catalog tool.

    ``None`` means ``get_hazard_operational_context`` may execute when the
    consumed attempt is exactly ``hazards:GET_ITEM``. A
    ``Stage12CallsignSelectorRefusal`` is the callsign stop. Any other
    tuple is a block code and the contract mismatch.
    """

    if isinstance(tool_name, str) and _selected_target(tool_name):
        code = "arbitrary_table_arn" if tool_name.casefold().startswith("arn:") or ":table/" in tool_name.casefold() else "wildcard_resource"
        return (code, f"{tool_name} is not a server-owned Live Ops tool")
    folded = tool_name.casefold() if isinstance(tool_name, str) else ""
    if folded == "scan":
        return ("scan_not_permitted", "Scan is not a Live Ops tool and is not an allowlisted read")
    if folded in _WRITE_METHODS:
        return ("write_not_permitted", f"{tool_name} is not an allowlisted read")
    if tool_name == CALLSIGN_TOOL:
        return CALLSIGN_SELECTOR_REFUSAL
    if tool_name == HAZARD_TOOL:
        return None
    if not isinstance(tool_name, str) or tool_name not in server_read_tools(MasterSpecialist.LIVE_OPS):
        return (
            "tool_not_allowlisted",
            f"{tool_name} is not an allowlisted Live Ops read",
        )
    if tool_name == AIRCRAFT_TOOL:
        return (
            "tool_not_wired",
            f"{AIRCRAFT_TOOL} stays on Stage12LiveOpsToolAdapter; this module does not reimplement that GET_ITEM",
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
    return (
        "tool_not_wired",
        f"{tool_name} is {resource_id}:{operation.value}; "
        f"this adapter only executes {HAZARD_TOOL} as {HAZARD_RESOURCE_SCOPE}",
    )


@dataclass(frozen=True)
class Stage12ExtendedLiveOpsAdaptation:
    """One handler outcome. The tool result does not replace the receipt."""

    schema_version: str
    tool_name: str
    tool_call_id: str
    invocation_id: str
    blocked: bool
    block_code: str | None
    contract_mismatch: str | None
    tool_result: ToolResult
    read: Stage12ScopedReadResult | None
    dynamodb_operations: tuple[str, ...]
    selector_refusal: Stage12CallsignSelectorRefusal | None = None
    projection_available: bool = False
    projection_block: str | None = None
    production_read_executed: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    verified_zero: bool = False

    def __post_init__(self) -> None:
        _closed()
        if self.schema_version != STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION:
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
        if self.selector_refusal is not None and type(self.selector_refusal) is not Stage12CallsignSelectorRefusal:
            raise ContractValidationError("invalid_callsign_selector_refusal")
        if self.blocked:
            if self.block_code is None:
                raise ContractValidationError("invalid_live_ops_tool_block")
        elif self.read is None or self.read.adapter_invoked is not True or self.read.refusal is not None:
            raise ContractValidationError("scoped_read_not_an_extended_live_ops_adapter")
        if self.read is not None:
            if self.read.receipt.tool_call_id not in {None, self.tool_call_id}:
                raise ContractValidationError("tool_call_id_mismatch")
            if self.read.receipt.invocation_id != self.invocation_id:
                raise ContractValidationError("invocation_id_mismatch")
        if self.selector_refusal is not None and (
            self.block_code != self.selector_refusal.code or self.tool_name != CALLSIGN_TOOL
        ):
            raise ContractValidationError("invalid_callsign_selector_refusal")
        if self.projection_available and self.projection_block is not None:
            raise ContractValidationError("invalid_projection_block")
        if not isinstance(self.dynamodb_operations, tuple):
            raise ContractValidationError("invalid_dynamodb_operation")

    def __bool__(self) -> bool:
        return False


class Stage12ExtendedLiveOpsAdapter:
    """Dispatch one consumed attempt through Agent C for the hazard tool.

    The native handler signature is ``(LiveOpsCall, **arguments) -> ToolResult``.
    A second execution for the same attempt does not read again. An aircraft
    grant is not retargeted at the hazards table.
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
        self._adaptations: list[Stage12ExtendedLiveOpsAdaptation] = []

    @property
    def adaptations(self) -> tuple[Stage12ExtendedLiveOpsAdaptation, ...]:
        return tuple(self._adaptations)

    def handlers(self) -> dict[str, Callable[..., ToolResult]]:
        """Handlers for every catalog tool. Only the hazard tool can read."""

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
        classified = describe_extended_live_ops_tool(tool_name)
        if isinstance(classified, Stage12CallsignSelectorRefusal):
            return self._refuse(
                call,
                tool_name,
                classified.code,
                classified.detail,
                payload,
                read=None,
                operations=(),
                selector_refusal=classified,
            )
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
        if self._attempt.resource_scope != HAZARD_RESOURCE_SCOPE:
            return self._refuse(
                call,
                tool_name,
                "scope_mismatch",
                f"consumed resource scope is {self._attempt.resource_scope}, not {HAZARD_RESOURCE_SCOPE}",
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
        if isinstance(converted[0], str):
            code, detail = converted
            return self._refuse(call, tool_name, code, detail, payload, read=read, operations=operations)
        result, projection_block = converted
        adaptation = Stage12ExtendedLiveOpsAdaptation(
            schema_version=STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION,
            tool_name=tool_name,
            tool_call_id=call.tool_call_id,
            invocation_id=read.receipt.invocation_id,
            blocked=False,
            block_code=None,
            contract_mismatch=None,
            tool_result=result,
            read=read,
            dynamodb_operations=operations,
            projection_available=projection_block is None,
            projection_block=projection_block,
        )
        self._adaptations.append(adaptation)
        return result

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
            tool_name=HAZARD_TOOL,
            tool_call_id=call.tool_call_id,
            resource_id=HAZARD_RESOURCE_ID,
            operation=HAZARD_OPERATION,
            requested_arguments=(("hazard_id", arguments["hazard_id"]),),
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
        selector_refusal: Stage12CallsignSelectorRefusal | None = None,
    ) -> ToolResult:
        result = _unavailable(call, tool_name, code, arguments)
        projection_block = _projection_block(result)
        invocation_id = self._attempt.invocation_id
        if read is not None and read.receipt.invocation_id:
            invocation_id = read.receipt.invocation_id
        adaptation = Stage12ExtendedLiveOpsAdaptation(
            schema_version=STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION,
            tool_name=tool_name,
            tool_call_id=call.tool_call_id,
            invocation_id=invocation_id,
            blocked=True,
            block_code=code,
            contract_mismatch=detail,
            tool_result=result,
            read=read,
            dynamodb_operations=operations,
            selector_refusal=selector_refusal,
            projection_available=projection_block is None,
            projection_block=projection_block,
        )
        self._adaptations.append(adaptation)
        return result


def _argument_failure(tool_name: str, arguments: Mapping[str, object]) -> tuple[str, str] | None:
    allowed = server_read_argument_names(MasterSpecialist.LIVE_OPS, tool_name)
    for name, value in arguments.items():
        if name in _SQL_ARGUMENT_NAMES or name.casefold() in _SQL_ARGUMENT_NAMES:
            return ("arbitrary_sql", f"{tool_name} argument {name} is not a server-owned key")
        if name.casefold() in _WRITE_METHODS:
            code = "scan_not_permitted" if name.casefold() == "scan" else "write_not_permitted"
            return (code, f"{tool_name} argument {name} is not a server-owned key")
        if name not in allowed:
            return ("argument_not_allowlisted", f"{name} is not an allowlisted argument of {tool_name}")
        if isinstance(value, str) and _selected_target(value):
            code = (
                "arbitrary_table_arn"
                if value.casefold().startswith("arn:") or ":table/" in value.casefold()
                else "wildcard_resource"
            )
            return (code, f"{tool_name} argument {name} is not a server-owned key")
    hazard_id = arguments.get("hazard_id")
    if not isinstance(hazard_id, str) or not hazard_id.strip() or hazard_id != hazard_id.strip():
        return ("missing_required_argument", "get_hazard_operational_context requires hazard_id")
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
    if flagged is not False:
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
    hazard_id = arguments.get("hazard_id")
    if isinstance(hazard_id, str):
        data["hazard_id"] = hazard_id
    callsign = arguments.get("callsign")
    if isinstance(callsign, str):
        data["callsign"] = callsign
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
    if tool_name == HAZARD_TOOL:
        data["hazard_is_lifecycle_active"] = False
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
    _projection_block(result)
    return result


def _projection_block(result: ToolResult) -> str | None:
    try:
        project_live_ops_tool_result(result)
    except (LiveOpsProjectionError, ContractValidationError) as exc:
        return exc.errors[0] if exc.errors else "projection_rejected"
    return None


def _tool_result_from_read(
    call: LiveOpsCall,
    arguments: Mapping[str, object],
    read: Stage12ScopedReadResult,
) -> tuple[ToolResult, str | None] | tuple[str, str]:
    receipt = read.receipt
    if receipt.tool_call_id != call.tool_call_id:
        return ("tool_call_id_mismatch", "Agent C receipt tool_call_id does not match the native call")
    if read.binding is None or receipt.invocation_id != read.binding.invocation_id:
        return ("invocation_id_mismatch", "Agent C receipt invocation_id does not match the consumed attempt")
    if receipt.resource_id != HAZARD_RESOURCE_ID or receipt.operation is not HAZARD_OPERATION:
        return ("scope_mismatch", "Agent C receipt resource does not match the hazard GET_ITEM")
    data = _base_data(call, arguments)
    limitations = [_FRESHNESS_NOT_ESTABLISHED, RELATED_RESOURCE_NOT_ALLOWLISTED, _SOURCE_UNAUTHENTICATED]
    if receipt.page_empty:
        data["found"] = False
        data["hazard_is_lifecycle_active"] = False
        limitations.append(EMPTY_PAGE_NOT_VERIFIED_ZERO)
        result = ToolResult(
            tool_name=HAZARD_TOOL,
            tool_call_id=call.tool_call_id,
            status=ToolResultStatus.NOT_FOUND,
            temporal_scope=TemporalScope.CURRENT,
            data=data,
            evidence=(),
            as_of_utc=_as_of(call),
            limitations=tuple(limitations),
            correlation_id=call.correlation_id,
        )
        return result, _projection_block(result)
    if len(receipt.record_ids) != 1 or not receipt.source_name:
        return (
            "read_not_completed",
            "the hazards GET_ITEM receipt did not observe exactly one record id and a source name",
        )
    record_id = receipt.record_ids[0]
    data["found"] = True
    data["hazard"] = {"hazard_id": record_id}
    limitations.append(_CURRENTNESS_NOT_ON_RECEIPT)
    stale = bool(receipt.truncated and not receipt.has_more)
    if receipt.truncated or receipt.has_more:
        limitations.append("pagination_incomplete" if receipt.has_more else "stale_source_record")
    freshness = FreshnessStatus.STALE if stale else FreshnessStatus.UNKNOWN
    evidence_limitations = (_FRESHNESS_NOT_ESTABLISHED, _SOURCE_UNAUTHENTICATED)
    if stale:
        evidence_limitations = evidence_limitations + ("stale_source_record",)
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
            freshness_status=freshness,
            confidence=ConfidenceLevel.UNKNOWN,
            limitations=evidence_limitations,
            tool_call_id=call.tool_call_id,
            temporal_scope=TemporalScope.CURRENT,
        ),
    )
    result = ToolResult(
        tool_name=HAZARD_TOOL,
        tool_call_id=call.tool_call_id,
        status=ToolResultStatus.STALE if stale else ToolResultStatus.PARTIAL,
        temporal_scope=TemporalScope.CURRENT,
        data=data,
        evidence=evidence,
        as_of_utc=_as_of(call),
        limitations=tuple(limitations),
        correlation_id=call.correlation_id,
    )
    return result, _projection_block(result)


__all__ = [
    "AIRCRAFT_TOOL",
    "CALLSIGN_RESOURCE_SCOPE",
    "CALLSIGN_SELECTOR_REFUSAL",
    "CALLSIGN_TOOL",
    "HAZARD_OPERATION",
    "HAZARD_RESOURCE_ID",
    "HAZARD_RESOURCE_SCOPE",
    "HAZARD_TOOL",
    "PRODUCTION_EXTENDED_LIVE_OPS_ADAPTER_ENABLED",
    "STAGE12_EXTENDED_LIVE_OPS_ADAPTER_SCHEMA_VERSION",
    "Stage12CallsignSelectorRefusal",
    "Stage12ExtendedLiveOpsAdaptation",
    "Stage12ExtendedLiveOpsAdapter",
    "describe_extended_live_ops_tool",
]
