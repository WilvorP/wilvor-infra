"""Stage 12 historical readiness bridge.

This module reports which Historical Analytics execution requirements the
current contracts already meet. It does not issue a grant, finalize a
specialist run, authenticate a source, or open Athena.

The server-owned historical interval is the original route step's
``historical_start_utc`` and ``historical_end_utc``. ``DurableConsumedAttempt``
does not carry those fields. ``stage12_scoped_read._binding_from_durable``
therefore builds a ``ConsumedAttemptReadBinding`` with ``historical_window``
left unset, and a Historical ``QUERY`` fails ``HISTORICAL_INTERVAL_ESCALATION``.

The interval can be preserved only when a ``MasterExecutionLedgerEnvelope``
is the consumed payload: its fingerprint equals ``payload_fingerprint`` and
its ``historical_start_utc`` / ``historical_end_utc`` equal the plan step.
``describe_consumed_attempt_read_binding`` already accepts that window. A
caller tuple, a wider request window, or the plan window alone is not copied
onto the binding.

A preserved window can be checked through the existing offline scoped-read
port. That read is not historical fact execution. ``HistoricalSpecialistRunResult``
is not a final artifact. ``SpecialistResult`` is the final artifact type, and
this module does not call ``finalize_historical_specialist_run``. MA4
``source_authenticity`` stays ``NOT_ESTABLISHED``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from wilvor_ai.contracts import (
    AgentCapability,
    ContractValidationError,
    TemporalScope,
)
from wilvor_ai.master_authorized_scope import bind_local_test_host
from wilvor_ai.master_contracts import (
    MasterProductionAuthority,
    MasterPurpose,
    MasterSpecialist,
)
from wilvor_ai.master_evidence_admission import (
    MasterEvidenceAdmissionCollection,
    MasterEvidenceAdmissionInput,
    MasterSourceAuthenticity,
    admit_master_evidence,
)
from wilvor_ai.master_execution_ledger import (
    MasterExecutionLedgerEnvelope,
    MasterExecutionLedgerState,
)
from wilvor_ai.master_historical_binding import prepare_master_historical_binding
from wilvor_ai.master_historical_execution_readiness import (
    FINAL_RESULT_TYPE,
    INTERMEDIATE_RUN_TYPE,
    QUERY_ID_OWNER,
    SOURCE_VERSION_OWNER,
    MasterHistoricalExecutionReadiness,
    assess_master_historical_execution_readiness,
)
from wilvor_ai.master_historical_native_bridge import (
    MasterHistoricalNativeBridgeEnvelope,
    correlate_master_historical_native_result,
)
from wilvor_ai.master_parallel_contracts import (
    MasterParallelContractBundle,
    MasterProvenanceRequirement,
)
from wilvor_ai.master_read_resource_guard import (
    HISTORICAL_LIST_MAX,
    HISTORICAL_LIST_MIN,
    ReadOperation,
    server_read_argument_names,
    server_read_budget,
    server_read_resources,
    server_read_tools,
)
from wilvor_ai.master_routing import (
    MAX_HISTORICAL_WINDOW,
    MasterRouteExecutionAuthority,
    MasterRouteStepPlan,
)
from wilvor_ai.master_specialist_adapters import describe_planned_adapters
from wilvor_ai.master_trusted_read_executor import HostCancellation, UntrustedReadRequest
from wilvor_ai.specialist_contracts import HistoricalSpecialistTrustedContext, SpecialistResult
from wilvor_ai.specialist_runtime_contracts import HistoricalSpecialistRunResult
from wilvor_ai.sprint3c_grant_ledger import (
    DECISION_TARGET_NOT_APPLICABLE,
    DurableConsumedAttempt,
)
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    ConsumedAttemptReadBinding,
    OfflineAwsReadClient,
    describe_consumed_attempt_read_binding,
)
from wilvor_ai.sprint4_historical_query_runtime import (
    CALLER_SQL_PERMITTED,
    PRODUCTION_HISTORICAL_ATHENA_ENABLED,
)
from wilvor_ai.stage12_scoped_read import Stage12ScopedRead, Stage12ScopedReadResult


STAGE12_HISTORICAL_READINESS_SCHEMA_VERSION = "wilvor.ai.stage12.historical_readiness.v1"
STAGE12_HISTORICAL_PRODUCTION_EXECUTION_ENABLED = False
STAGE12_HISTORICAL_ATHENA_ENABLED = False
STAGE12_HISTORICAL_FINALIZATION_ENABLED = False
STAGE12_HISTORICAL_EVIDENCE_ISSUED = False
STAGE12_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED = False
STAGE12_CALLER_SQL_PERMITTED = False

DURABLE_INTERVAL_MISSING_FIELD = (
    "DurableConsumedAttempt.historical_start_utc/"
    "historical_end_utc/historical_window"
)
DURABLE_INTERVAL_CONTRACT_TRANSITION = (
    "sprint3c_grant_ledger._attempt_from_ledger and _attempt_from_record drop "
    "MasterExecutionLedgerEnvelope.historical_start_utc and historical_end_utc; "
    "stage12_scoped_read._binding_from_durable does not pass historical_window "
    "to describe_consumed_attempt_read_binding"
)
NEXT_INTERFACE_CHANGE = (
    "Add historical_start_utc and historical_end_utc to DurableConsumedAttempt, "
    "copy them in sprint3c_grant_ledger._attempt_from_ledger and "
    "_attempt_from_record, and pass historical_window from "
    "stage12_scoped_read._binding_from_durable. Do not select "
    "execute_historical_native or execute_sprint5_historical_athena. "
    "MasterSourceAuthenticity remains NOT_ESTABLISHED, and "
    "assess_master_historical_execution_readiness keeps dispatch_permitted, "
    "finalization_performed, and evidence_issued false."
)

_HISTORICAL_CAPABILITY = AgentCapability.RETRIEVE_HISTORICAL_ANALYTICS
_SQL_ARGUMENT_NAMES = frozenset(
    {
        "sql",
        "statement",
        "query_string",
        "querystring",
        "filterexpression",
        "query",
    }
)
_FORGED_ARGUMENT_NAMES = frozenset(
    {
        "query_id",
        "workgroup",
        "database",
        "output_location",
        "catalog",
        "queryexecutionid",
    }
)
_FORGED_TOOLS = frozenset(
    {
        "scan",
        "startqueryexecution",
        "getqueryexecution",
        "getqueryresults",
        "stopqueryexecution",
        "execute_statement",
        "select",
    }
)
_LIVE_SDK_ROOTS = frozenset({"boto3", "botocore", "pyathena", "awswrangler"})
_DURABLE_INTERVAL_FIELDS = (
    "historical_window",
    "historical_start_utc",
    "historical_end_utc",
)
_APPLICATION_CLOCKS = (
    "accepted_at_utc",
    "deadline_utc",
    "application_request_time_utc",
)


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _closed_flags() -> None:
    if (
        STAGE12_HISTORICAL_PRODUCTION_EXECUTION_ENABLED is not False
        or STAGE12_HISTORICAL_ATHENA_ENABLED is not False
        or STAGE12_HISTORICAL_FINALIZATION_ENABLED is not False
        or STAGE12_HISTORICAL_EVIDENCE_ISSUED is not False
        or STAGE12_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED is not False
        or STAGE12_CALLER_SQL_PERMITTED is not False
        or CALLER_SQL_PERMITTED is not False
        or PRODUCTION_HISTORICAL_ATHENA_ENABLED is not False
    ):
        _fail("production_historical_execution_closed")


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def _window_span(window: tuple[str, str] | None) -> timedelta | None:
    if window is None:
        return None
    start = _instant(window[0])
    end = _instant(window[1])
    if start is None or end is None or start >= end:
        return None
    return end - start


def _bounded(window: tuple[str, str] | None) -> bool:
    span = _window_span(window)
    return span is not None and span <= MAX_HISTORICAL_WINDOW


def _arguments(request: UntrustedReadRequest) -> tuple[tuple[str, object], ...]:
    return tuple(request.requested_arguments)


def _argument(request: UntrustedReadRequest, name: str) -> object:
    for key, value in _arguments(request):
        if key == name:
            return value
    return None


def _request_window(request: UntrustedReadRequest) -> tuple[str, str] | None:
    start = _argument(request, "start_utc")
    end = _argument(request, "end_utc")
    if start is None and end is None:
        return None
    if not isinstance(start, str) or not isinstance(end, str):
        return ("", "")
    return (start, end)


def _sql_name(name: object) -> bool:
    return isinstance(name, str) and name.casefold() in _SQL_ARGUMENT_NAMES


def _forged_name(name: object) -> bool:
    return isinstance(name, str) and name.casefold() in _FORGED_ARGUMENT_NAMES


def _live_sdk(client: object) -> bool:
    module = getattr(type(client), "__module__", "")
    if not isinstance(module, str):
        return False
    return module.split(".", 1)[0] in _LIVE_SDK_ROOTS


def _durable_interval_supported(attempt: DurableConsumedAttempt) -> bool:
    names = getattr(type(attempt), "__dataclass_fields__", {})
    return any(name in names for name in _DURABLE_INTERVAL_FIELDS)


def _regions(attempt: DurableConsumedAttempt) -> tuple[str, ...]:
    return tuple(part.strip() for part in attempt.region_scope.split(",") if part.strip())


def _matching_step(
    bundle: MasterParallelContractBundle,
    attempt: DurableConsumedAttempt,
) -> MasterRouteStepPlan | None:
    matches = tuple(
        step
        for step in bundle.plan.steps
        if step.step_id == attempt.step_id
        and step.invocation.invocation_id == attempt.invocation_id
        and step.invocation.master_request_id == attempt.master_request_id
    )
    if len(matches) != 1:
        return None
    return matches[0]


def _planned_historical(step: MasterRouteStepPlan, attempt: DurableConsumedAttempt) -> bool:
    return (
        step.invocation.specialist is MasterSpecialist.HISTORICAL_ANALYTICS
        and step.invocation.purpose is MasterPurpose.ANSWER
        and step.capability is _HISTORICAL_CAPABILITY
        and step.temporal_scopes == (TemporalScope.HISTORICAL,)
        and attempt.specialist is MasterSpecialist.HISTORICAL_ANALYTICS
        and attempt.purpose is MasterPurpose.ANSWER
        and attempt.capability is _HISTORICAL_CAPABILITY
        and step.invocation.correlation_id == attempt.correlation_id
    )


def _plan_window(step: MasterRouteStepPlan) -> tuple[str, str] | None:
    start = step.historical_start_utc
    end = step.historical_end_utc
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    return (start, end)


def _envelope_window(envelope: MasterExecutionLedgerEnvelope) -> tuple[str, str] | None:
    if envelope.historical_start_utc is None or envelope.historical_end_utc is None:
        return None
    return (envelope.historical_start_utc, envelope.historical_end_utc)


def _envelope_matches_attempt(
    envelope: MasterExecutionLedgerEnvelope,
    attempt: DurableConsumedAttempt,
) -> bool:
    return (
        envelope.fingerprint == attempt.payload_fingerprint
        and envelope.master_request_id == attempt.master_request_id
        and envelope.planning_session_id == attempt.planning_session_id
        and envelope.step_id == attempt.step_id
        and envelope.invocation_id == attempt.invocation_id
        and envelope.specialist is attempt.specialist
        and envelope.purpose is attempt.purpose
        and envelope.capability is attempt.capability
        and envelope.principal_ref == attempt.principal_ref
        and envelope.policy_revision == attempt.policy_revision
        and envelope.resource_scope == attempt.resource_scope
        and envelope.region_scope == attempt.region_scope
        and envelope.accepted_at_utc == attempt.accepted_at_utc
        and envelope.deadline_utc == attempt.deadline_utc
        and envelope.idempotency_key == attempt.idempotency_key
        and envelope.correlation_id == attempt.correlation_id
        and envelope.decision_target_scope == DECISION_TARGET_NOT_APPLICABLE
    )


def _identity_matches(
    attempt: DurableConsumedAttempt,
    request: UntrustedReadRequest,
    step: MasterRouteStepPlan,
) -> bool:
    return (
        request.master_request_id == attempt.master_request_id
        and request.planning_session_id == attempt.planning_session_id
        and request.step_id == attempt.step_id
        and request.invocation_id == attempt.invocation_id
        and request.specialist is attempt.specialist
        and request.purpose is attempt.purpose
        and request.capability is attempt.capability
        and (request.correlation_id is None or request.correlation_id == attempt.correlation_id)
        and step.invocation.master_request_id == attempt.master_request_id
        and step.invocation.invocation_id == attempt.invocation_id
        and step.step_id == attempt.step_id
        and step.invocation.correlation_id == attempt.correlation_id
    )


def _catalog_tool(
    attempt: DurableConsumedAttempt,
    request: UntrustedReadRequest,
) -> str | None:
    if request.operation is not ReadOperation.QUERY:
        return None
    tool_name = request.tool_name
    if not isinstance(tool_name, str) or tool_name.casefold() in _FORGED_TOOLS:
        return None
    if tool_name not in server_read_tools(MasterSpecialist.HISTORICAL_ANALYTICS):
        return None
    try:
        resources = server_read_resources(MasterSpecialist.HISTORICAL_ANALYTICS, tool_name)
    except ContractValidationError:
        return None
    resource_id, operation = _parse_scope(attempt.resource_scope)
    if resource_id is None or operation is not ReadOperation.QUERY:
        return None
    if (resource_id, operation) not in resources:
        return None
    if request.resource_id != resource_id or request.operation is not operation:
        return None
    return tool_name


def _parse_scope(resource_scope: str) -> tuple[str | None, ReadOperation | None]:
    if resource_scope.count(":") != 1 or "," in resource_scope:
        return None, None
    resource_id, operation_name = resource_scope.split(":", 1)
    if operation_name not in {"GET_ITEM", "QUERY"}:
        return None, None
    if not resource_id or "*" in resource_id or resource_id.casefold().startswith("arn:"):
        return None, None
    return resource_id, ReadOperation(operation_name)


def _query_blockers(request: UntrustedReadRequest) -> tuple[HistoricalReadinessBlocker, ...]:
    found: list[HistoricalReadinessBlocker] = []
    tool_name = request.tool_name.casefold() if isinstance(request.tool_name, str) else ""
    resource_id = request.resource_id.casefold() if isinstance(request.resource_id, str) else ""
    if request.operation is ReadOperation.SCAN or tool_name in _FORGED_TOOLS:
        found.append(HistoricalReadinessBlocker.FORGED_QUERY)
    if resource_id.startswith("arn:") or "*" in request.resource_id or ":table/" in resource_id:
        found.append(HistoricalReadinessBlocker.FORGED_QUERY)
    for name, value in _arguments(request):
        if _sql_name(name):
            found.append(HistoricalReadinessBlocker.ARBITRARY_SQL)
        elif _forged_name(name):
            found.append(HistoricalReadinessBlocker.FORGED_QUERY)
        elif isinstance(value, str) and value.lstrip().casefold().startswith(
            ("select ", "with ", "insert ", "update ", "delete ", "drop ")
        ):
            found.append(HistoricalReadinessBlocker.ARBITRARY_SQL)
    limit = _argument(request, "limit")
    if limit is not None and (
        type(limit) is not int or limit < HISTORICAL_LIST_MIN or limit > HISTORICAL_LIST_MAX
    ):
        found.append(HistoricalReadinessBlocker.RESULT_LIMIT_ESCALATION)
    return tuple(dict.fromkeys(found))


def _window_blocker(
    server_window: tuple[str, str] | None,
    caller_window: tuple[str, str] | None,
) -> HistoricalReadinessBlocker | None:
    if caller_window is None:
        return HistoricalReadinessBlocker.CALLER_WINDOW_NOT_SERVER_INTERVAL
    if server_window is None:
        return HistoricalReadinessBlocker.CALLER_EXPANDED_WINDOW
    if caller_window == server_window and _bounded(server_window):
        return None
    caller_span = _window_span(caller_window)
    server_span = _window_span(server_window)
    caller_start = _instant(caller_window[0])
    caller_end = _instant(caller_window[1])
    server_start = _instant(server_window[0])
    server_end = _instant(server_window[1])
    expanded = (
        caller_span is None
        or server_span is None
        or caller_span > MAX_HISTORICAL_WINDOW
        or caller_start is None
        or caller_end is None
        or server_start is None
        or server_end is None
        or caller_start < server_start
        or caller_end > server_end
        or (caller_span is not None and server_span is not None and caller_span > server_span)
    )
    if expanded:
        return HistoricalReadinessBlocker.CALLER_EXPANDED_WINDOW
    return HistoricalReadinessBlocker.CALLER_WINDOW_NOT_SERVER_INTERVAL


def _clock_collapsed(value: str | None, *clocks: str | None) -> bool:
    if value is None:
        return False
    return any(value == clock for clock in clocks if clock is not None)


class HistoricalRequirementStatus(str, Enum):
    """Whether one existing contract requirement holds for this assessment."""

    MET = "MET"
    BLOCKED = "BLOCKED"


class HistoricalRequirementId(str, Enum):
    """Requirements this bridge reports. MET is not production execution."""

    PLANNED_HISTORICAL_IDENTITY = "planned_historical_identity"
    SERVER_OWNED_INTERVAL = "server_owned_interval"
    DURABLE_HISTORICAL_INTERVAL = "durable_historical_interval"
    READ_BINDING_PRESERVES_INTERVAL = "read_binding_preserves_interval"
    CALLER_WINDOW = "caller_window"
    CATALOG_QUERY = "catalog_query"
    FINAL_ARTIFACT = "final_artifact"
    NATIVE_RUN_DISTINCTION = "native_run_distinction"
    REQUEST_SESSION_INVOCATION = "request_session_invocation"
    SOURCE_PROVENANCE = "source_provenance"
    NOT_CANCELLED = "not_cancelled"
    NOT_EXPIRED = "not_expired"
    SOURCE_TIMESTAMPS = "source_timestamps"
    OFFLINE_SCOPED_READ = "offline_scoped_read"
    MA4_SOURCE_AUTHENTICITY = "ma4_source_authenticity"
    PRODUCTION_HISTORICAL_EXECUTION = "production_historical_execution"
    FINALIZATION = "finalization"
    SQL_AND_ATHENA_CLOSED = "sql_and_athena_closed"


class HistoricalReadinessBlocker(str, Enum):
    """A closed or missing contract this assessment will not paper over."""

    MISSING_DURABLE_HISTORICAL_INTERVAL = "missing_durable_historical_interval"
    CALLER_EXPANDED_WINDOW = "caller_expanded_window"
    CALLER_WINDOW_NOT_SERVER_INTERVAL = "caller_window_not_server_interval"
    FORGED_QUERY = "forged_query"
    ARBITRARY_SQL = "arbitrary_sql"
    MISSING_FINAL_ARTIFACT = "missing_final_artifact"
    NATIVE_RUN_NOT_FINAL = "native_run_not_final"
    IDENTITY_MISMATCH = "identity_mismatch"
    INCOMPLETE_PROVENANCE = "incomplete_provenance"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    INCORRECT_SOURCE_TIMESTAMP = "incorrect_source_timestamp"
    SOURCE_AUTHENTICITY_NOT_ESTABLISHED = "source_authenticity_not_established"
    FINALIZATION_NOT_PERFORMED = "finalization_not_performed"
    PRODUCTION_EXECUTION_CLOSED = "production_execution_closed"
    RESULT_LIMIT_ESCALATION = "result_limit_escalation"
    LEDGER_FINGERPRINT_MISMATCH = "ledger_fingerprint_mismatch"
    ATTEMPT_NOT_READABLE = "attempt_not_readable"


@dataclass(frozen=True)
class HistoricalRequirement:
    """One met or blocked requirement. A MET row is not an execution permit."""

    requirement_id: HistoricalRequirementId
    status: HistoricalRequirementStatus
    detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.requirement_id, HistoricalRequirementId):
            _fail("invalid_historical_requirement")
        if not isinstance(self.status, HistoricalRequirementStatus):
            _fail("invalid_historical_requirement")
        if not isinstance(self.detail, str) or not self.detail:
            _fail("invalid_historical_requirement")


@dataclass(frozen=True)
class HistoricalIntervalResolution:
    """Where the server interval stopped on the way to the read binding."""

    server_window: tuple[str, str] | None
    caller_window: tuple[str, str] | None
    window_preserved: bool
    durable_type_omits_interval: bool
    missing_field: str
    contract_transition: str
    blocker: HistoricalReadinessBlocker | None = None
    production_grant: bool = False
    historical_fact: bool = False

    def __post_init__(self) -> None:
        _closed_flags()
        if self.production_grant is not False or self.historical_fact is not False:
            _fail("production_historical_execution_closed")
        if self.durable_type_omits_interval is not True:
            _fail("missing_durable_historical_interval")
        if self.missing_field != DURABLE_INTERVAL_MISSING_FIELD:
            _fail("missing_durable_historical_interval")
        if self.contract_transition != DURABLE_INTERVAL_CONTRACT_TRANSITION:
            _fail("missing_durable_historical_interval")
        if self.window_preserved:
            if not _bounded(self.server_window) or self.blocker is not None:
                _fail("historical_window_not_authorized")
        elif self.blocker is not None and not isinstance(self.blocker, HistoricalReadinessBlocker):
            _fail("invalid_historical_requirement")

    def __bool__(self) -> bool:
        raise ContractValidationError("historical_interval_is_not_a_grant")


@dataclass(frozen=True)
class Stage12HistoricalReadinessReport:
    """Typed Historical readiness. Closed flags cannot be turned on."""

    requirements: tuple[HistoricalRequirement, ...]
    blockers: tuple[HistoricalReadinessBlocker, ...]
    server_window: tuple[str, str] | None
    read_binding: ConsumedAttemptReadBinding | None
    scoped_read: Stage12ScopedReadResult | None
    readiness: MasterHistoricalExecutionReadiness | None
    bridge: MasterHistoricalNativeBridgeEnvelope | None
    admission: MasterEvidenceAdmissionCollection | None
    native_run_type: str | None
    final_artifact_type: str | None
    durable_interval_field: str
    contract_transition: str
    next_interface_change: str
    receipt_source_version_present: bool
    receipt_query_id_present: bool
    offline_validation_accepted: bool
    native_run_is_final_artifact: bool = False
    finalization_performed: bool = False
    evidence_issued: bool = False
    dispatch_permitted: bool = False
    production_execution_enabled: bool = False
    athena_enabled: bool = False
    dynamodb_query_substituted: bool = False
    caller_sql_permitted: bool = False
    production_authenticated: bool = False
    historical_fact_established: bool = False
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    production_authority: MasterProductionAuthority = MasterProductionAuthority.DENIED
    schema_version: str = STAGE12_HISTORICAL_READINESS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _closed_flags()
        if self.schema_version != STAGE12_HISTORICAL_READINESS_SCHEMA_VERSION:
            _fail("invalid_schema_version")
        if self.durable_interval_field != DURABLE_INTERVAL_MISSING_FIELD:
            _fail("missing_durable_historical_interval")
        if self.contract_transition != DURABLE_INTERVAL_CONTRACT_TRANSITION:
            _fail("missing_durable_historical_interval")
        if self.next_interface_change != NEXT_INTERFACE_CHANGE:
            _fail("invalid_historical_requirement")
        if self.native_run_is_final_artifact is not False:
            _fail("historical_run_not_final_artifact")
        for flag, code in (
            (self.finalization_performed, "historical_finalization_not_performed"),
            (self.evidence_issued, "verified_evidence_not_issued"),
            (self.dispatch_permitted, "execution_not_granted"),
            (self.production_execution_enabled, "production_historical_execution_closed"),
            (self.athena_enabled, "production_historical_athena_closed"),
            (self.dynamodb_query_substituted, "historical_dynamodb_query_not_substituted"),
            (self.caller_sql_permitted, "arbitrary_sql"),
            (self.production_authenticated, "source_authenticity_not_established"),
            (self.historical_fact_established, "source_authenticity_not_established"),
        ):
            if flag is not False:
                _fail(code)
        if self.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
            _fail("source_authenticity_not_established")
        if self.execution_authority is not MasterRouteExecutionAuthority.DENIED:
            _fail("execution_authority_not_granted")
        if self.production_authority is not MasterProductionAuthority.DENIED:
            _fail("production_authority_not_issued")
        if not isinstance(self.requirements, tuple) or not isinstance(self.blockers, tuple):
            _fail("invalid_historical_requirement")
        ids = tuple(item.requirement_id for item in self.requirements)
        if ids != tuple(HistoricalRequirementId) or any(
            not isinstance(item, HistoricalRequirement) for item in self.requirements
        ):
            _fail("invalid_historical_requirement")
        if any(not isinstance(item, HistoricalReadinessBlocker) for item in self.blockers):
            _fail("invalid_historical_requirement")
        if len(self.blockers) != len(set(self.blockers)):
            _fail("invalid_historical_requirement")
        if self.readiness is not None:
            if self.readiness.dispatch_permitted is not False:
                _fail("execution_not_granted")
            if self.readiness.finalization_performed is not False:
                _fail("historical_finalization_not_performed")
            if self.readiness.evidence_issued is not False:
                _fail("verified_evidence_not_issued")
            if self.readiness.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED:
                _fail("source_authenticity_not_established")
            if self.readiness.historical_run is not None or self.readiness.specialist_result is not None:
                _fail("historical_run_not_final_artifact")
        if self.admission is not None:
            if any(
                item.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED
                or item.evidence_verified is not False
                for item in self.admission.admissions
            ):
                _fail("source_authenticity_not_established")
        if self.offline_validation_accepted:
            if (
                self.read_binding is None
                or self.read_binding.historical_window != self.server_window
                or not _bounded(self.server_window)
                or self.scoped_read is None
                or self.scoped_read.refusal is not None
                or self.scoped_read.adapter_invoked is not True
            ):
                _fail("historical_read_not_validated")
            if (
                HistoricalReadinessBlocker.SOURCE_AUTHENTICITY_NOT_ESTABLISHED not in self.blockers
                or HistoricalReadinessBlocker.FINALIZATION_NOT_PERFORMED not in self.blockers
                or HistoricalReadinessBlocker.PRODUCTION_EXECUTION_CLOSED not in self.blockers
            ):
                _fail("source_authenticity_not_established")
        if self.native_run_type == FINAL_RESULT_TYPE:
            _fail("historical_run_not_final_artifact")
        if self.final_artifact_type not in {None, FINAL_RESULT_TYPE}:
            _fail("historical_run_not_final_artifact")

    def requirement(self, requirement_id: HistoricalRequirementId) -> HistoricalRequirement:
        for item in self.requirements:
            if item.requirement_id is requirement_id:
                return item
        _fail("invalid_historical_requirement")
        raise AssertionError("unreachable")

    def __bool__(self) -> bool:
        raise ContractValidationError("historical_readiness_is_not_execution")


def resolve_server_owned_historical_interval(
    bundle: MasterParallelContractBundle,
    attempt: DurableConsumedAttempt,
    request: UntrustedReadRequest,
    ledger_envelope: MasterExecutionLedgerEnvelope | None = None,
) -> HistoricalIntervalResolution:
    """Trace the plan interval to the consumed payload without forging a scope.

    The plan window is visible here and is still not written onto a binding.
    Binding construction is ``bind_preserved_historical_read``.
    """

    _closed_flags()
    _require_inputs(bundle, attempt, request)
    step = _matching_step(bundle, attempt)
    server_window = None if step is None else _plan_window(step)
    caller_window = _request_window(request)
    omits = not _durable_interval_supported(attempt)
    blocker: HistoricalReadinessBlocker | None
    if step is None or not _planned_historical(step, attempt):
        blocker = HistoricalReadinessBlocker.IDENTITY_MISMATCH
    elif not _bounded(server_window):
        blocker = HistoricalReadinessBlocker.CALLER_EXPANDED_WINDOW
    elif ledger_envelope is None:
        blocker = HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL
    elif type(ledger_envelope) is not MasterExecutionLedgerEnvelope:
        blocker = HistoricalReadinessBlocker.LEDGER_FINGERPRINT_MISMATCH
    elif not _envelope_matches_attempt(ledger_envelope, attempt):
        blocker = HistoricalReadinessBlocker.LEDGER_FINGERPRINT_MISMATCH
    elif _envelope_window(ledger_envelope) != server_window:
        blocker = _window_blocker(server_window, _envelope_window(ledger_envelope))
        if blocker is None:
            blocker = HistoricalReadinessBlocker.CALLER_WINDOW_NOT_SERVER_INTERVAL
    else:
        blocker = None
    return HistoricalIntervalResolution(
        server_window=server_window if _bounded(server_window) else server_window,
        caller_window=caller_window,
        window_preserved=blocker is None and _bounded(server_window),
        durable_type_omits_interval=omits,
        missing_field=DURABLE_INTERVAL_MISSING_FIELD,
        contract_transition=DURABLE_INTERVAL_CONTRACT_TRANSITION,
        blocker=blocker,
    )


def bind_preserved_historical_read(
    bundle: MasterParallelContractBundle,
    attempt: DurableConsumedAttempt,
    request: UntrustedReadRequest,
    ledger_envelope: MasterExecutionLedgerEnvelope,
) -> ConsumedAttemptReadBinding | None:
    """Build a read binding only from a fingerprint-matched server interval.

    The window argument is the plan step, and only when the ledger envelope
    attests that same pair. Caller ``start_utc`` / ``end_utc`` are not read
    into the binding.
    """

    _closed_flags()
    resolution = resolve_server_owned_historical_interval(
        bundle,
        attempt,
        request,
        ledger_envelope,
    )
    if not resolution.window_preserved or resolution.server_window is None:
        return None
    step = _matching_step(bundle, attempt)
    if step is None or not _identity_matches(attempt, request, step):
        return None
    if _query_blockers(request) or _window_blocker(resolution.server_window, resolution.caller_window):
        return None
    if attempt.state is not MasterExecutionLedgerState.STARTED:
        return None
    tool_name = _catalog_tool(attempt, request)
    resource_id, operation = _parse_scope(attempt.resource_scope)
    if tool_name is None or resource_id is None or operation is None:
        return None
    allowed = server_read_argument_names(MasterSpecialist.HISTORICAL_ANALYTICS, tool_name)
    if any(name not in allowed for name, _value in _arguments(request)):
        return None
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
        region_scope=_regions(attempt),
        accepted_at_utc=attempt.accepted_at_utc,
        deadline_utc=attempt.deadline_utc,
        correlation_id=attempt.correlation_id,
        historical_window=resolution.server_window,
    )


def assess_stage12_historical_readiness(
    bundle: MasterParallelContractBundle,
    attempt: DurableConsumedAttempt,
    request: UntrustedReadRequest,
    *,
    ledger_envelope: MasterExecutionLedgerEnvelope | None = None,
    read_client: object | None = None,
    now_utc: str,
    observation_utc: str,
    evaluation_utc: str,
    population_entity_ids: frozenset[str],
    cancellation: HostCancellation | None = None,
    native_run: object | None = None,
    native_final_result: object | None = None,
    trusted_context: object | None = None,
) -> Stage12HistoricalReadinessReport:
    """Assess one Historical step and, where the current interface allows, one offline read.

    The native specialist is not called. Finalization is not called. Athena
    is not called. A completed scoped read stays a nonproduction keyed read.
    """

    _closed_flags()
    _require_inputs(bundle, attempt, request)
    if _instant(now_utc) is None:
        _fail("invalid_now_utc")
    if _instant(observation_utc) is None or _instant(evaluation_utc) is None:
        _fail("invalid_source_timestamp")
    if not isinstance(population_entity_ids, frozenset) or any(
        type(item) is not str or not item for item in population_entity_ids
    ):
        _fail("invalid_population")
    if cancellation is not None and type(cancellation) is not HostCancellation:
        _fail("cancellation_not_host_issued")
    if read_client is not None and type(read_client) is not OfflineAwsReadClient:
        if _live_sdk(read_client):
            _fail("live_aws_client_rejected")
        _fail("offline_read_client_required")

    step = _matching_step(bundle, attempt)
    planned = step is not None and _planned_historical(step, attempt)
    identity_ok = step is not None and _identity_matches(attempt, request, step)
    resolution = resolve_server_owned_historical_interval(
        bundle,
        attempt,
        request,
        ledger_envelope,
    )
    query_blockers = _query_blockers(request) if planned else ()
    caller_blocker = (
        _window_blocker(resolution.server_window, resolution.caller_window)
        if planned and resolution.server_window is not None
        else None
    )
    binding = None
    if (
        ledger_envelope is not None
        and planned
        and identity_ok
        and resolution.window_preserved
        and not query_blockers
        and caller_blocker is None
    ):
        binding = bind_preserved_historical_read(bundle, attempt, request, ledger_envelope)

    cancelled = (
        (cancellation is not None and cancellation.is_cancelled())
        or attempt.state is MasterExecutionLedgerState.CANCELLED
    )
    now = _instant(now_utc)
    deadline = _instant(attempt.deadline_utc)
    lease = _instant(attempt.lease_expires_at_utc)
    expired = (
        now is None
        or deadline is None
        or lease is None
        or now >= deadline
        or now >= lease
        or _instant(evaluation_utc) is None
        or _instant(observation_utc) is None
        or _instant(evaluation_utc) >= deadline
        or _instant(observation_utc) >= deadline
    )
    unreadable = attempt.state is not MasterExecutionLedgerState.STARTED and not cancelled
    clocks = (
        attempt.accepted_at_utc,
        attempt.deadline_utc,
        None if step is None else step.invocation.application_request_time_utc,
    )
    bad_host_clock = _clock_collapsed(observation_utc, *clocks) or _clock_collapsed(
        evaluation_utc,
        *clocks,
    ) or observation_utc == evaluation_utc

    application_time = None if step is None else step.invocation.application_request_time_utc
    run, final, run_type, final_type, artifact_blockers, trusted = _classify_artifacts(
        native_run,
        native_final_result,
        trusted_context,
        application_time,
    )
    collapsed_artifact = _artifact_clock_collapsed(run, final, application_time)
    readiness, bridge = _correlate(
        bundle,
        step,
        planned,
        None if collapsed_artifact else run,
        None if collapsed_artifact else final,
        trusted,
    )
    admission = _admit(step, planned and identity_ok, run, final)

    scoped: Stage12ScopedReadResult | None = None
    if (
        binding is not None
        and read_client is not None
        and not cancelled
        and not expired
        and not unreadable
        and not bad_host_clock
        and identity_ok
    ):
        scoped = _execute_offline(
            read_client,
            binding,
            request,
            attempt,
            population_entity_ids,
            now_utc=now_utc,
            observation_utc=observation_utc,
            evaluation_utc=evaluation_utc,
            cancellation=cancellation,
        )

    receipt = None if scoped is None else scoped.receipt
    source_time = None if receipt is None else receipt.source_reported_observed_at_utc
    version_present = bool(receipt is not None and receipt.source_version)
    query_present = bool(receipt is not None and receipt.query_id)
    bad_source_time = _clock_collapsed(source_time, *clocks) or _artifact_clock_collapsed(
        run,
        final,
        None if step is None else step.invocation.application_request_time_utc,
    )
    page_complete = (
        scoped is not None
        and scoped.refusal is None
        and scoped.adapter_invoked is True
        and receipt is not None
        and receipt.has_more is False
        and receipt.truncated is False
        and receipt.partial_pagination is False
        and receipt.page_empty is False
        and version_present
        and query_present
        and source_time is not None
        and not bad_source_time
        and not bad_host_clock
    )

    blockers: list[HistoricalReadinessBlocker] = [
        HistoricalReadinessBlocker.SOURCE_AUTHENTICITY_NOT_ESTABLISHED,
        HistoricalReadinessBlocker.FINALIZATION_NOT_PERFORMED,
        HistoricalReadinessBlocker.PRODUCTION_EXECUTION_CLOSED,
        HistoricalReadinessBlocker.INCOMPLETE_PROVENANCE,
    ]
    if not planned or not identity_ok:
        blockers.append(HistoricalReadinessBlocker.IDENTITY_MISMATCH)
    if resolution.blocker is HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL:
        blockers.append(HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL)
    elif resolution.blocker is not None and resolution.blocker not in blockers:
        blockers.append(resolution.blocker)
    if caller_blocker is not None:
        blockers.append(caller_blocker)
    blockers.extend(query_blockers)
    blockers.extend(artifact_blockers)
    if final is None:
        blockers.append(HistoricalReadinessBlocker.MISSING_FINAL_ARTIFACT)
    if run is not None:
        blockers.append(HistoricalReadinessBlocker.NATIVE_RUN_NOT_FINAL)
    if cancelled:
        blockers.append(HistoricalReadinessBlocker.CANCELLED)
    if expired:
        blockers.append(HistoricalReadinessBlocker.EXPIRED)
    if unreadable:
        blockers.append(HistoricalReadinessBlocker.ATTEMPT_NOT_READABLE)
    if bad_host_clock or bad_source_time:
        blockers.append(HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP)
    if not version_present or not query_present or readiness is None:
        blockers.append(HistoricalReadinessBlocker.INCOMPLETE_PROVENANCE)

    unique = tuple(dict.fromkeys(blockers))
    offline_accepted = page_complete and not any(
        item in unique
        for item in (
            HistoricalReadinessBlocker.IDENTITY_MISMATCH,
            HistoricalReadinessBlocker.MISSING_DURABLE_HISTORICAL_INTERVAL,
            HistoricalReadinessBlocker.CALLER_EXPANDED_WINDOW,
            HistoricalReadinessBlocker.CALLER_WINDOW_NOT_SERVER_INTERVAL,
            HistoricalReadinessBlocker.FORGED_QUERY,
            HistoricalReadinessBlocker.ARBITRARY_SQL,
            HistoricalReadinessBlocker.CANCELLED,
            HistoricalReadinessBlocker.EXPIRED,
            HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP,
            HistoricalReadinessBlocker.RESULT_LIMIT_ESCALATION,
            HistoricalReadinessBlocker.LEDGER_FINGERPRINT_MISMATCH,
            HistoricalReadinessBlocker.ATTEMPT_NOT_READABLE,
        )
    )
    requirements = _requirements(
        planned=planned,
        server_window=resolution.server_window,
        binding=binding,
        caller_blocker=caller_blocker,
        query_blocked=bool(query_blockers),
        final_present=final is not None,
        run_present=run is not None,
        identity_ok=identity_ok and planned,
        version_present=version_present,
        query_present=query_present,
        cancelled=cancelled,
        expired=expired or unreadable,
        bad_time=bad_host_clock or bad_source_time,
        offline_accepted=offline_accepted,
        read_attempted=scoped is not None,
        scoped=scoped,
    )
    return Stage12HistoricalReadinessReport(
        requirements=requirements,
        blockers=unique,
        server_window=resolution.server_window if planned else None,
        read_binding=binding,
        scoped_read=scoped,
        readiness=readiness,
        bridge=bridge,
        admission=admission,
        native_run_type=run_type,
        final_artifact_type=final_type,
        durable_interval_field=DURABLE_INTERVAL_MISSING_FIELD,
        contract_transition=DURABLE_INTERVAL_CONTRACT_TRANSITION,
        next_interface_change=NEXT_INTERFACE_CHANGE,
        receipt_source_version_present=version_present,
        receipt_query_id_present=query_present,
        offline_validation_accepted=offline_accepted,
    )


def open_production_historical_readiness(*_args: object, **_kwargs: object) -> None:
    """Production Historical readiness stays closed."""

    _fail("production_historical_execution_closed")


def execute_stage12_historical_athena(*_args: object, **_kwargs: object) -> None:
    """This bridge does not start an Athena query."""

    _fail("production_historical_athena_closed")


def finalize_stage12_historical_specialist(*_args: object, **_kwargs: object) -> None:
    """This bridge does not call ``finalize_historical_specialist_run``."""

    _fail("historical_finalization_not_performed")


def _require_inputs(
    bundle: object,
    attempt: object,
    request: object,
) -> None:
    if type(bundle) is not MasterParallelContractBundle:
        _fail("invalid_historical_plan")
    if type(attempt) is not DurableConsumedAttempt:
        _fail("invalid_consumed_attempt")
    if type(request) is not UntrustedReadRequest:
        _fail("invalid_read_request")


def _classify_artifacts(
    native_run: object | None,
    native_final_result: object | None,
    trusted_context: object | None,
    application_time: str | None,
) -> tuple[
    HistoricalSpecialistRunResult | None,
    SpecialistResult | None,
    str | None,
    str | None,
    tuple[HistoricalReadinessBlocker, ...],
    HistoricalSpecialistTrustedContext | None,
]:
    blockers: list[HistoricalReadinessBlocker] = []
    run: HistoricalSpecialistRunResult | None = None
    final: SpecialistResult | None = None
    run_type = None
    final_type = None
    if native_run is not None:
        if isinstance(native_run, HistoricalSpecialistRunResult) and not isinstance(
            native_run,
            SpecialistResult,
        ):
            run = native_run
            run_type = INTERMEDIATE_RUN_TYPE
        else:
            blockers.append(HistoricalReadinessBlocker.NATIVE_RUN_NOT_FINAL)
            blockers.append(HistoricalReadinessBlocker.FORGED_QUERY)
    if native_final_result is not None:
        if isinstance(native_final_result, SpecialistResult) and not isinstance(
            native_final_result,
            HistoricalSpecialistRunResult,
        ):
            final = native_final_result
            final_type = FINAL_RESULT_TYPE
        else:
            blockers.append(HistoricalReadinessBlocker.NATIVE_RUN_NOT_FINAL)
            blockers.append(HistoricalReadinessBlocker.MISSING_FINAL_ARTIFACT)
    trusted = None
    if trusted_context is not None:
        if not isinstance(trusted_context, HistoricalSpecialistTrustedContext):
            blockers.append(HistoricalReadinessBlocker.FORGED_QUERY)
        elif trusted_context.as_of_utc == application_time or _instant(trusted_context.as_of_utc) is None:
            blockers.append(HistoricalReadinessBlocker.INCORRECT_SOURCE_TIMESTAMP)
        else:
            trusted = trusted_context
    return run, final, run_type, final_type, tuple(dict.fromkeys(blockers)), trusted


def _artifact_clock_collapsed(
    run: HistoricalSpecialistRunResult | None,
    final: SpecialistResult | None,
    application_time: str | None,
) -> bool:
    times = []
    if run is not None:
        times.append(run.evaluated_as_of_utc)
    if final is not None:
        times.append(final.evaluated_as_of_utc)
    return any(item is not None and item == application_time for item in times)


def _correlate(
    bundle: MasterParallelContractBundle,
    step: MasterRouteStepPlan | None,
    planned: bool,
    run: HistoricalSpecialistRunResult | None,
    final: SpecialistResult | None,
    trusted: HistoricalSpecialistTrustedContext | None,
) -> tuple[MasterHistoricalExecutionReadiness | None, MasterHistoricalNativeBridgeEnvelope | None]:
    if not planned or step is None:
        return None, None
    descriptors = tuple(
        item
        for item in describe_planned_adapters(bundle).descriptors
        if item.step_id == step.step_id and item.specialist is MasterSpecialist.HISTORICAL_ANALYTICS
    )
    if len(descriptors) != 1:
        return None, None
    binding = prepare_master_historical_binding(bundle, descriptors[0])
    readiness = assess_master_historical_execution_readiness(
        binding,
        observed_run=run,
        observed_result=final,
    )
    bridge = correlate_master_historical_native_result(
        binding,
        native_run=run,
        native_final_result=final,
        trusted_context=trusted,
    )
    if bridge.finalization_performed is not False or bridge.evidence_issued is not False:
        _fail("historical_finalization_not_performed")
    if bridge.host.trusted_context_authenticates_execution is not False:
        _fail("execution_not_granted")
    return readiness, bridge


def _admit(
    step: MasterRouteStepPlan | None,
    eligible: bool,
    run: HistoricalSpecialistRunResult | None,
    final: SpecialistResult | None,
) -> MasterEvidenceAdmissionCollection | None:
    if not eligible or step is None:
        return None
    artifact: object | None = final if final is not None else run
    if artifact is None:
        return None
    admission = admit_master_evidence(
        (MasterEvidenceAdmissionInput(authorization=step.invocation, artifact=artifact),)
    )
    if any(item.source_authenticity is not MasterSourceAuthenticity.NOT_ESTABLISHED for item in admission.admissions):
        _fail("source_authenticity_not_established")
    return admission


def _execute_offline(
    client: object,
    binding: ConsumedAttemptReadBinding,
    request: UntrustedReadRequest,
    attempt: DurableConsumedAttempt,
    population_entity_ids: frozenset[str],
    *,
    now_utc: str,
    observation_utc: str,
    evaluation_utc: str,
    cancellation: HostCancellation | None,
) -> Stage12ScopedReadResult:
    _executions, turns, calls = server_read_budget(MasterSpecialist.HISTORICAL_ANALYTICS)
    if turns < 1 or calls < 1:
        _fail("invalid_budget")
    host = bind_local_test_host(
        principal_ref=attempt.principal_ref,
        policy_revision=attempt.policy_revision,
        specialist=attempt.specialist,
        purpose=attempt.purpose,
        capability=attempt.capability,
        population_entity_ids=population_entity_ids,
        region_state_codes=frozenset(_regions(attempt)),
        observation_utc=observation_utc,
        evaluation_utc=evaluation_utc,
        historical_interval_id=f"server-hist-interval-{attempt.step_id}",
        historical_start_utc=None if binding.historical_window is None else binding.historical_window[0],
        historical_end_utc=None if binding.historical_window is None else binding.historical_window[1],
    )
    reader = Stage12ScopedRead(client, now_utc=now_utc)
    return reader.execute(
        binding,
        request,
        host,
        tool_call_id=request.tool_call_id,
        action_id=f"action-{attempt.invocation_id}",
        expected_owner_id=attempt.owner_id,
        expected_attempt_token=attempt.attempt_token,
        expected_fence_epoch=attempt.fence_epoch,
        expected_grant_nonce=attempt.grant_nonce,
        cancellation=cancellation,
    )


def _requirements(
    *,
    planned: bool,
    server_window: tuple[str, str] | None,
    binding: ConsumedAttemptReadBinding | None,
    caller_blocker: HistoricalReadinessBlocker | None,
    query_blocked: bool,
    final_present: bool,
    run_present: bool,
    identity_ok: bool,
    version_present: bool,
    query_present: bool,
    cancelled: bool,
    expired: bool,
    bad_time: bool,
    offline_accepted: bool,
    read_attempted: bool,
    scoped: Stage12ScopedReadResult | None,
) -> tuple[HistoricalRequirement, ...]:
    preserved = (
        binding is not None
        and binding.historical_window == server_window
        and _bounded(server_window)
    )
    offline_detail = "offline scoped read was not attempted"
    if scoped is not None and scoped.refusal is not None:
        offline_detail = f"scoped read refused: {scoped.refusal.value}"
    elif offline_accepted:
        offline_detail = (
            "existing offline scoped read completed inside the server window; "
            "DynamoDB Query is not historical fact execution"
        )
    elif read_attempted:
        offline_detail = "scoped read completed without the receipt provenance required for validation"
    rows = (
        HistoricalRequirement(
            HistoricalRequirementId.PLANNED_HISTORICAL_IDENTITY,
            HistoricalRequirementStatus.MET if planned else HistoricalRequirementStatus.BLOCKED,
            "Historical ANSWER RETRIEVE_HISTORICAL_ANALYTICS temporal HISTORICAL"
            if planned
            else "planned step is not the Historical Analytics identity",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.SERVER_OWNED_INTERVAL,
            HistoricalRequirementStatus.MET if _bounded(server_window) else HistoricalRequirementStatus.BLOCKED,
            "plan step interval is at most seven days and was not clipped"
            if _bounded(server_window)
            else "plan step has no bounded historical interval",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.DURABLE_HISTORICAL_INTERVAL,
            HistoricalRequirementStatus.BLOCKED,
            DURABLE_INTERVAL_MISSING_FIELD + "; " + DURABLE_INTERVAL_CONTRACT_TRANSITION,
        ),
        HistoricalRequirement(
            HistoricalRequirementId.READ_BINDING_PRESERVES_INTERVAL,
            HistoricalRequirementStatus.MET if preserved else HistoricalRequirementStatus.BLOCKED,
            "describe_consumed_attempt_read_binding received the fingerprint-matched plan interval"
            if preserved
            else "read binding was not given a caller-controlled or unattested interval",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.CALLER_WINDOW,
            HistoricalRequirementStatus.MET if caller_blocker is None and preserved else HistoricalRequirementStatus.BLOCKED,
            "caller interval equals the server interval"
            if caller_blocker is None and preserved
            else "caller interval was not substituted for the server interval and was not clipped",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.CATALOG_QUERY,
            HistoricalRequirementStatus.BLOCKED if query_blocked else HistoricalRequirementStatus.MET,
            "request stayed on the server historical catalog"
            if not query_blocked
            else "forged query or arbitrary SQL was rejected before a read",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.FINAL_ARTIFACT,
            HistoricalRequirementStatus.MET if final_present else HistoricalRequirementStatus.BLOCKED,
            "a SpecialistResult was supplied and was not treated as production evidence"
            if final_present
            else "no SpecialistResult was supplied; an intermediate run is not a final artifact",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.NATIVE_RUN_DISTINCTION,
            HistoricalRequirementStatus.MET,
            (
                f"native run type {INTERMEDIATE_RUN_TYPE} is not {FINAL_RESULT_TYPE}"
                if run_present
                else f"no {INTERMEDIATE_RUN_TYPE} was supplied; it would not be a final artifact"
            ),
        ),
        HistoricalRequirement(
            HistoricalRequirementId.REQUEST_SESSION_INVOCATION,
            HistoricalRequirementStatus.MET if identity_ok else HistoricalRequirementStatus.BLOCKED,
            "request, session, and invocation match the consumed attempt and the plan step"
            if identity_ok
            else "request, session, or invocation does not match the plan step",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.SOURCE_PROVENANCE,
            HistoricalRequirementStatus.BLOCKED,
            (
                f"MasterProvenanceRequirement is unsatisfied; source_version stays on {SOURCE_VERSION_OWNER}; "
                f"query_id stays on {QUERY_ID_OWNER}; receipt source_version present={version_present}; "
                f"receipt query_id present={query_present}"
            ),
        ),
        HistoricalRequirement(
            HistoricalRequirementId.NOT_CANCELLED,
            HistoricalRequirementStatus.BLOCKED if cancelled else HistoricalRequirementStatus.MET,
            "host cancellation or a cancelled ledger state stops the read"
            if cancelled
            else "cancellation was not observed",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.NOT_EXPIRED,
            HistoricalRequirementStatus.BLOCKED if expired else HistoricalRequirementStatus.MET,
            "deadline, lease, or evaluation clock is not inside the server deadline"
            if expired
            else "deadline and lease are still ahead of the server clock",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.SOURCE_TIMESTAMPS,
            HistoricalRequirementStatus.BLOCKED if bad_time else HistoricalRequirementStatus.MET,
            "a source or evaluation timestamp repeats an application clock"
            if bad_time
            else "application clocks were not copied into the source timestamp",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.OFFLINE_SCOPED_READ,
            HistoricalRequirementStatus.MET if offline_accepted else HistoricalRequirementStatus.BLOCKED,
            offline_detail,
        ),
        HistoricalRequirement(
            HistoricalRequirementId.MA4_SOURCE_AUTHENTICITY,
            HistoricalRequirementStatus.BLOCKED,
            "MasterSourceAuthenticity stays NOT_ESTABLISHED",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.PRODUCTION_HISTORICAL_EXECUTION,
            HistoricalRequirementStatus.BLOCKED,
            "production Athena, DynamoDB fact admission, and Master execution stay closed",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.FINALIZATION,
            HistoricalRequirementStatus.BLOCKED,
            "finalize_historical_specialist_run was not called",
        ),
        HistoricalRequirement(
            HistoricalRequirementId.SQL_AND_ATHENA_CLOSED,
            HistoricalRequirementStatus.MET,
            "caller SQL and production Athena stayed closed",
        ),
    )
    if tuple(item.requirement_id for item in rows) != tuple(HistoricalRequirementId):
        _fail("invalid_historical_requirement")
    return rows


_closed_flags()


__all__ = [
    "DURABLE_INTERVAL_CONTRACT_TRANSITION",
    "DURABLE_INTERVAL_MISSING_FIELD",
    "NEXT_INTERFACE_CHANGE",
    "STAGE12_CALLER_SQL_PERMITTED",
    "STAGE12_HISTORICAL_ATHENA_ENABLED",
    "STAGE12_HISTORICAL_DYNAMODB_QUERY_SUBSTITUTED",
    "STAGE12_HISTORICAL_EVIDENCE_ISSUED",
    "STAGE12_HISTORICAL_FINALIZATION_ENABLED",
    "STAGE12_HISTORICAL_PRODUCTION_EXECUTION_ENABLED",
    "STAGE12_HISTORICAL_READINESS_SCHEMA_VERSION",
    "HistoricalIntervalResolution",
    "HistoricalReadinessBlocker",
    "HistoricalRequirement",
    "HistoricalRequirementId",
    "HistoricalRequirementStatus",
    "Stage12HistoricalReadinessReport",
    "assess_stage12_historical_readiness",
    "bind_preserved_historical_read",
    "execute_stage12_historical_athena",
    "finalize_stage12_historical_specialist",
    "open_production_historical_readiness",
    "resolve_server_owned_historical_interval",
]
