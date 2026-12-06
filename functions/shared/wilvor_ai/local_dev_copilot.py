"""Local developer preview for the existing Copilot, Master Agent, and Live Ops tools.

This is not ``POST /ai/query``. It does not admit claims, establish source
authenticity, or treat operator SSO reads as Lambda-role provenance.
Production route flags stay closed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from secrets import token_hex
from typing import Any

from wilvor_ai.contracts import AgentCapability, ContractValidationError, ToolResult
from wilvor_ai.live_ops import LIVE_OPS_TOOLS, LiveOpsCall
from wilvor_ai.live_ops_adapter import canonical_tool_call_key
from wilvor_ai.local_dev_anthropic_transport import LocalDevModelError
from wilvor_ai.live_ops_public_contracts import (
    LIVE_OPS_MAX_MODEL_TURNS,
    LIVE_OPS_MAX_TOOL_CALLS,
    LiveOpsRunRequest,
    LiveOpsTrustedContext,
)
from wilvor_ai.live_ops_model_contracts import (
    LIVE_OPS_PROJECTED_STRING_MAX,
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
    LiveOpsUnsupportedReason,
)
from wilvor_ai.live_ops_specialist import LiveOpsSpecialist
from wilvor_ai.master_contracts import MasterPurpose, MasterSpecialist
from wilvor_ai.master_routing import route_kind_for
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    describe_consumed_attempt_read_binding,
)
from wilvor_ai.sprint4_copilot_contract_map import map_copilot_session_query
from wilvor_ai.sprint4_live_ops_tools import run_authorized_live_ops_tool
from wilvor_ai.sprint4_master_planning import Sprint4PlanningStatus, plan_master_request
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED
from wilvor_operational.observed import epoch_to_utc_z


LOCAL_DEV_PATH = "/local-dev/copilot/query"
PRODUCTION_QUERY_PATH = "/ai/query"
LOCAL_DEV_PREVIEW = "LOCAL_DEV_PREVIEW"
NOT_PRODUCTION_NOTICE = (
    "NOT PRODUCTION. This is a loopback developer preview. "
    "POST /ai/query stays disabled. Claims are not admitted and source "
    "authenticity is not established."
)
_MAX_BODY_BYTES = 65_536
_HEX_AIRCRAFT_ID = r"[0-9A-Fa-f]{6}"
# Immediate labels: "aircraft AC3B78", "aircraft id: AC3B78", "ICAO24 ac3b78".
_LABELED_AIRCRAFT_ID = re.compile(
    rf"\b(?:aircraft(?:\s*[-:]?\s*id)?|icao\s*-?\s*24)\s*[:#-]?\s*({_HEX_AIRCRAFT_ID})\b",
    re.IGNORECASE,
)
# "aircraft record for AC3B78" keeps the hex id and does not treat "record" as one.
# An intervening all-letter token such as "decade" is not an id.
_AIRCRAFT_PHRASE_ID = re.compile(
    rf"\baircraft\b(?:\s+[A-Za-z]{{3,32}}){{1,6}}\s+({_HEX_AIRCRAFT_ID})\b",
    re.IGNORECASE,
)
_CALLSIGN_LABELED_ICAO24 = re.compile(
    rf"\bcallsign\s+({_HEX_AIRCRAFT_ID})\b",
    re.IGNORECASE,
)
_ICAO24_EXACT = re.compile(rf"^{_HEX_AIRCRAFT_ID}$", re.IGNORECASE)
_ENCOUNTER_INVESTIGATION = re.compile(r"\b(?:encounters?|hazards?)\b", re.IGNORECASE)
_CLOSED_REFUSALS = frozenset({
    "model_selector_rejected",
    "unbounded_population_refused",
    "duplicate_tool_call",
})
_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
# Aircraft rows store datetime.isoformat(), which uses +00:00 rather than Z.
_STORED_UTC = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?)(?:Z|\+00:00|\+0000)$"
)
_REQUIRED_LIMITATIONS = (
    "SOURCE_AUTHENTICITY_NOT_ESTABLISHED",
    "PRODUCTION_AUTHORITY_DENIED",
    "NO_OPERATIONAL_CLAIM",
    "EXECUTION_DENIED",
)
_STATUS_TEXT = {
    "NOT_EVALUATED": "Response policy has not been evaluated.",
    "UNSUPPORTED": "The request is unsupported. No operational conclusion is available.",
    "UNAVAILABLE": "Required evidence is unavailable. No count or zero is inferred.",
    "INSUFFICIENT_EVIDENCE": "Supplied evidence is not sufficient for an operational claim.",
}
_COMPLETENESS = (
    "ALL_VERIFIED means every submitted claim verified. It does not mean every "
    "operational fact was investigated or that the source data is fresh, complete, or atomic."
)
_ROUTE_NOTICE = (
    "POST /ai/query remains disabled. This console does not call that route, "
    "and production AI is not active."
)
_TOOL_BINDING = {
    "search_current_hazards": ("hazards", ReadOperation.QUERY),
    "search_current_impacts": ("hazards", ReadOperation.QUERY),
    "search_current_encounters": ("encounters", ReadOperation.QUERY),
    "get_observed_network_state": ("network", ReadOperation.GET_ITEM),
    "get_aircraft_operational_context": ("aircraft", ReadOperation.GET_ITEM),
    "get_hazard_operational_context": ("hazards", ReadOperation.GET_ITEM),
    "get_airport_operational_context": ("airports", ReadOperation.GET_ITEM),
    "find_aircraft_by_callsign": ("aircraft", ReadOperation.QUERY),
}
_TOOL_TABLE = {
    "get_aircraft_operational_context": "wilvor-dev-aircraft-current-state",
    "find_aircraft_by_callsign": "wilvor-dev-aircraft-current-state",
    "search_current_encounters": "wilvor-dev-aircraft-hazard-encounter",
    "get_hazard_operational_context": "wilvor-dev-active-hazards",
    "search_current_hazards": "wilvor-dev-active-hazards",
    "get_airport_operational_context": "wilvor-dev-airport-status",
}
_OBSERVED_AIRCRAFT_FIELDS = (
    ("latitude", "Latitude"),
    ("longitude", "Longitude"),
    ("baro_altitude_ft", "Baro altitude ft"),
    ("geo_altitude_ft", "Geo altitude ft"),
    ("ground_speed_kt", "Ground speed kt"),
    ("track_deg", "Heading deg"),
    ("on_ground", "On ground"),
    ("freshness_status", "Stored freshness status"),
)
_FRESHNESS_BANDS = frozenset({"FRESH", "ACCEPTABLE", "STALE", "UNAVAILABLE", "UNKNOWN"})
# LiveOpsTrustedContext rejects anything above LIVE_OPS_MAX_MODEL_TURNS (4).
# Four turns cover an aircraft lookup, one encounter query, a terminal
# specialist response, and one spare turn. This does not raise the
# production model-turn ceiling.
# The specialist may spend at most three tool slots (callsign resolution,
# aircraft context, and the encounter query). A later model tool request
# still returns BUDGET_EXHAUSTED / TOOL_CALLS. Host hazard GetItem calls
# are not extra model turns.
# Every authorized read shares LIVE_OPS_MAX_TOOL_CALLS. Refusals and
# duplicate suppressions do not consume that budget, so the five reads
# (aircraft, encounter, and up to three hazards) fit inside it and cannot
# be charged again on a separate counter.
_LOCAL_PREVIEW_MAX_MODEL_TURNS = LIVE_OPS_MAX_MODEL_TURNS
_LOCAL_PREVIEW_MAX_TOOL_CALLS = 3
_MAX_RELATED_HAZARD_READS = 3
_LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS = LIVE_OPS_MAX_TOOL_CALLS
_HAZARD_TOKEN = re.compile(
    r"\bhazard\s+([A-Za-z0-9][A-Za-z0-9_.:-]*[0-9_.:-][A-Za-z0-9_.:-]*)\b",
    re.IGNORECASE,
)
_ONE_HAZARD = re.compile(r"\bthe hazard\b", re.IGNORECASE)
_MANY_HAZARDS = re.compile(r"\bhazards\b", re.IGNORECASE)
_HAZARD_SOURCE_TABLE = "wilvor-dev-active-hazards"
_HAZARD_LIMITATIONS = (
    "NOT_AN_ATOMIC_SNAPSHOT",
    "GEOMETRY_NOT_EVALUATED",
    "NOT_A_CONFIRMED_OPERATIONAL_IMPACT",
)
_BLOCKED = {
    MasterSpecialist.DECISION: (
        "Decision specialist was not executed. Host proofs required for "
        "production MA4 admission are missing, so this preview does not admit Decision evidence."
    ),
    MasterSpecialist.HISTORICAL_ANALYTICS: (
        "Historical specialist was not executed. No Athena query was issued."
    ),
}


class LocalDevClosedError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def admit_local_request(*, peer_host: str, host_header: str, path: str, method: str) -> None:
    """Accept one loopback preview request. Production ``/ai/query`` is refused."""

    if SPRINT5_AI_QUERY_ROUTE_ENABLED is not False:
        raise LocalDevClosedError("ai_query_route_must_remain_disabled")
    if method != "POST":
        raise LocalDevClosedError("method_not_allowed")
    if peer_host not in {"127.0.0.1", "::1"}:
        raise LocalDevClosedError("nonlocal_peer_rejected")
    hostname = host_header.split(",")[0].strip().lower().split(":", 1)[0]
    if hostname not in {"127.0.0.1", "localhost"}:
        raise LocalDevClosedError("nonlocal_host_rejected")
    normalized = path.split("?", 1)[0].rstrip("/") or "/"
    if normalized == PRODUCTION_QUERY_PATH or normalized.endswith("/ai/query"):
        raise LocalDevClosedError("production_ai_query_not_served")
    if normalized != LOCAL_DEV_PATH:
        raise LocalDevClosedError("unknown_path")


def named_aircraft_ids(user_text: str) -> tuple[str, ...]:
    """Explicit ICAO24 aircraft ids, lowercase and de-duplicated.

    A selector is six hexadecimal characters supplied as an aircraft or
    ICAO24 id. Ordinary words such as "record" and "observations" are not ids.
    More than one distinct id is ambiguous for a single-aircraft read.
    """

    found = [match.group(1).lower() for match in _LABELED_AIRCRAFT_ID.finditer(user_text)]
    found.extend(
        match.group(1).lower()
        for match in _CALLSIGN_LABELED_ICAO24.finditer(user_text)
    )
    for match in _AIRCRAFT_PHRASE_ID.finditer(user_text):
        token = match.group(1).lower()
        if any(character.isdigit() for character in token):
            found.append(token)
    return tuple(dict.fromkeys(found))


def named_aircraft_id(user_text: str) -> str | None:
    found = named_aircraft_ids(user_text)
    if len(found) == 1:
        return found[0]
    return None


def run_local_dev_copilot(
    payload: Mapping[str, Any],
    *,
    planner: object,
    specialist_provider: object,
    open_tables: Callable[[], tuple[object, list[dict[str, object]], Mapping[str, str]]],
    now_epoch: int,
    model_calls: list[dict[str, object]] | None = None,
) -> dict[str, Any]:
    """Plan, run Live Ops tools when authorized, and return a closed preview."""

    if SPRINT5_AI_QUERY_ROUTE_ENABLED is not False:
        raise LocalDevClosedError("ai_query_route_must_remain_disabled")
    if type(now_epoch) is not int:
        raise LocalDevClosedError("invalid_now_epoch")
    calls = model_calls if model_calls is not None else []
    try:
        mapped = map_copilot_session_query(payload)
    except ContractValidationError as exc:
        return _closed_result(
            payload,
            state="UNAVAILABLE",
            answer="The question was not accepted. No model or AWS call was made.",
            model_errors=[exc.errors[0] if exc.errors else "invalid_copilot_request"],
            model_calls=calls,
        )
    try:
        planning = plan_master_request(mapped.planning, planner)
    except ContractValidationError as exc:
        return _closed_result(
            payload,
            state="UNAVAILABLE",
            answer="The Master planner was rejected before any specialist or AWS read.",
            model_errors=_planner_error_tokens(exc),
            model_calls=calls,
            route_status="PLANNER_REJECTED",
        )
    except Exception as exc:
        return _closed_result(
            payload,
            state="UNAVAILABLE",
            answer="Anthropic planning did not return a usable route. No AWS read was made.",
            model_errors=_failure_tokens(exc),
            model_calls=calls,
            route_status="PLANNER_FAILED",
        )

    route_status = planning.status.value
    blocked = _blocked_steps(planning)
    specialists = _specialist_names(planning)
    route_kinds = _route_kinds(planning)
    terminal_decision = planning.terminal_reason
    if planning.status is not Sprint4PlanningStatus.AUTHORIZED_PLAN or not _has_live_ops(planning):
        return _closed_result(
            payload,
            state="UNSUPPORTED" if planning.status is not Sprint4PlanningStatus.AUTHORIZED_PLAN else "UNAVAILABLE",
            answer=_planning_answer(planning.status, blocked),
            model_calls=calls,
            route_status=route_status,
            specialists=specialists,
            blocked=blocked,
            route_kinds=route_kinds,
            terminal_decision=terminal_decision,
        )

    user_text = mapped.planning.canonical_user_text
    population_mode = _population_selection(planning, user_text)
    if population_mode is not None:
        return _execute_region_population(
            payload,
            mapped,
            planning,
            open_tables=open_tables,
            now_epoch=now_epoch,
            model_calls=calls,
            route_status=route_status,
            specialists=specialists,
            blocked=blocked,
            route_kinds=route_kinds,
            terminal_decision=terminal_decision,
            mode=population_mode,
        )

    try:
        tables, journal, principal = open_tables()
    except Exception as exc:
        code = getattr(exc, "code", None) or type(exc).__name__
        return _closed_result(
            payload,
            state="UNAVAILABLE",
            answer="Operator AWS credentials were not available for a bounded read. No aircraft status is inferred.",
            tool_errors=[str(code)],
            model_calls=calls,
            route_status=route_status,
            specialists=specialists,
            blocked=blocked,
        )

    named_ids = named_aircraft_ids(user_text)
    selector_ambiguous = len(named_ids) > 1
    named = named_ids[0] if len(named_ids) == 1 else None
    executed: list[ToolResult] = []
    specialist_error: list[str] = []
    transport_notes: list[str] = []
    scope_notes: list[str] = []
    try:
        result = LiveOpsSpecialist(
            provider=_ScopeClosingProvider(
                _TransportClassifyingProvider(specialist_provider, transport_notes),
                executed,
                scope_notes,
            ),
            handlers=_authorized_handlers(
                tables,
                executed,
                named_aircraft=named,
                selector_ambiguous=selector_ambiguous,
                user_text=user_text,
            ),
        ).run(
            LiveOpsRunRequest(
                user_text=mapped.planning.canonical_user_text,
                request_id=mapped.planning.master_request_id,
                conversation_id=mapped.conversation_id,
                prior_turns=mapped.prior_turns,
            ),
            LiveOpsTrustedContext(
                tables=tables,
                now_epoch=now_epoch,
                correlation_id=mapped.planning.correlation_id,
                # Four model turns stay inside the production ceiling.
                # Three of them may dispatch tools. Host hazard reads use
                # the shared request budget after this loop.
                max_model_turns=_LOCAL_PREVIEW_MAX_MODEL_TURNS,
                max_tool_calls=_LOCAL_PREVIEW_MAX_TOOL_CALLS,
            ),
        )
    except Exception as exc:
        specialist_error.extend(_failure_tokens(exc))
        result = None
    specialist_error.extend(transport_notes)

    if result is not None and _host_may_bind_aircraft(result, executed):
        try:
            _read_user_bound_aircraft(
                tables=tables,
                executed=executed,
                named_aircraft=named,
                selector_ambiguous=selector_ambiguous,
                now_epoch=now_epoch,
                correlation_id=mapped.planning.correlation_id,
            )
        except Exception:
            specialist_error.append("named_aircraft_read_failed")
        try:
            _read_user_bound_encounters(
                tables=tables,
                executed=executed,
                named_aircraft=named,
                selector_ambiguous=selector_ambiguous,
                user_text=user_text,
                now_epoch=now_epoch,
                correlation_id=mapped.planning.correlation_id,
            )
        except Exception:
            specialist_error.append("named_encounter_read_failed")

    hazard_enrichment = None
    try:
        hazard_enrichment = _enrich_related_hazards(
            tables=tables,
            executed=executed,
            user_text=mapped.planning.canonical_user_text,
            prior_texts=_prior_texts(payload),
            named_aircraft=named,
            selector_ambiguous=selector_ambiguous,
            now_epoch=now_epoch,
            correlation_id=mapped.planning.correlation_id,
        )
    except Exception:
        specialist_error.append("hazard_enrichment_failed")

    return _from_tools(
        payload,
        executed=executed,
        journal=journal,
        principal=dict(principal),
        result=result,
        model_calls=calls,
        route_status=route_status,
        specialists=specialists,
        blocked=blocked,
        specialist_error=specialist_error,
        scope_closed="scoped_retrieval_closed" in scope_notes,
        now_epoch=now_epoch,
        route_kinds=route_kinds,
        terminal_decision=terminal_decision,
        hazard_enrichment=hazard_enrichment,
    )


def _authorized_handlers(
    tables: object,
    executed: list[ToolResult],
    *,
    named_aircraft: str | None,
    selector_ambiguous: bool,
    user_text: str,
) -> dict[str, Callable[..., ToolResult]]:
    handlers: dict[str, Callable[..., ToolResult]] = {}
    completed: set[str] = set()
    for spec in LIVE_OPS_TOOLS:
        handlers[spec.name] = _handler(
            spec.name,
            tables,
            executed,
            named_aircraft=named_aircraft,
            selector_ambiguous=selector_ambiguous,
            user_text=user_text,
            completed=completed,
        )
    return handlers


def _handler(
    tool_name: str,
    tables: object,
    executed: list[ToolResult],
    *,
    named_aircraft: str | None,
    selector_ambiguous: bool,
    user_text: str,
    completed: set[str],
) -> Callable[..., ToolResult]:
    def handle(call: object, **arguments: object) -> ToolResult:
        from wilvor_ai.live_ops import LiveOpsCall

        if not isinstance(call, LiveOpsCall):
            raise LocalDevClosedError("invalid_live_ops_call")
        key = _request_tool_key(tool_name, arguments)
        if key is not None and key in completed:
            refused = _refused_tool(call, tool_name, "duplicate_tool_call")
            executed.append(refused)
            return refused
        rejection = _reject_arguments(
            tool_name,
            arguments,
            named_aircraft,
            selector_ambiguous,
            user_text,
        )
        if key is not None:
            completed.add(key)
        if rejection is not None:
            refused = _refused_tool(call, tool_name, rejection)
            executed.append(refused)
            return refused
        resource, operation = _TOOL_BINDING[tool_name]
        outcome = run_authorized_live_ops_tool(
            _binding(tool_name, resource, operation),
            tables=tables,
            call=call,
            tool_name=tool_name,
            arguments=arguments,
        )
        executed.append(outcome.tool_result)
        return outcome.tool_result

    return handle


def _reject_arguments(
    tool_name: str,
    arguments: Mapping[str, object],
    named_aircraft: str | None,
    selector_ambiguous: bool,
    user_text: str,
) -> str | None:
    if tool_name == "get_observed_network_state":
        return "unbounded_population_refused"
    # A model-proposed hazard id is not an authorization to read it.
    # Host enrichment reads a hazard only after an encounter candidate for
    # the resolved aircraft, or an explicit user selection that matches one.
    if tool_name == "get_hazard_operational_context":
        return "model_selector_rejected"
    if tool_name in {"search_current_encounters", "search_current_hazards", "search_current_impacts"}:
        if arguments.get("hazard_id") or arguments.get("hazard_ids"):
            return "model_selector_rejected"
    aircraft = arguments.get("aircraft_id")
    if isinstance(aircraft, str):
        normalized = aircraft.strip().lower()
        if selector_ambiguous:
            return "model_selector_rejected"
        if named_aircraft is not None and normalized != named_aircraft:
            return "model_selector_rejected"
        if named_aircraft is None and not re.fullmatch(r"[a-z0-9]{4,32}", normalized):
            return "model_selector_rejected"
    callsign = arguments.get("callsign")
    if tool_name == "find_aircraft_by_callsign":
        # An explicit ICAO24 is an aircraft id. Its presence in the question
        # does not authorize a callsign-index query.
        if selector_ambiguous or named_aircraft is not None:
            return "model_selector_rejected"
        if isinstance(callsign, str) and _ICAO24_EXACT.fullmatch(callsign.strip()):
            return "model_selector_rejected"
    if isinstance(callsign, str) and callsign.upper() not in user_text.upper():
        return "model_selector_rejected"
    return None


def _binding(tool_name: str, resource: str, operation: ReadOperation):
    nonce = token_hex(8)
    accepted = epoch_to_utc_z(1_700_000_000)
    deadline = epoch_to_utc_z(1_700_003_600)
    return describe_consumed_attempt_read_binding(
        owner_id=f"localdev-{nonce}",
        attempt_token=f"attempt-{nonce}",
        fence_epoch=1,
        grant_nonce=f"grant-{nonce}",
        idempotency_key=f"idem-{nonce}",
        payload_fingerprint=f"finger-{nonce}",
        ledger_state=LEDGER_EXECUTION_STATE_STARTED,
        grant_consumption_lifecycle=GRANT_CONSUMPTION_LIFECYCLE,
        master_request_id=f"mreq-{nonce}",
        planning_session_id=f"plan-{nonce}",
        step_id=f"step-{nonce}",
        invocation_id=f"inv-{nonce}",
        specialist=MasterSpecialist.LIVE_OPS,
        purpose=MasterPurpose.ANSWER,
        capability=AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT,
        principal_ref=f"principal-{nonce}",
        policy_revision="local-dev-preview",
        tool_name=tool_name,
        resource_id=resource,
        operation=operation,
        region_scope=("DEV",),
        accepted_at_utc=accepted,
        deadline_utc=deadline,
        correlation_id=f"corr-{nonce}",
    )


def _refused_tool(call: Any, tool_name: str, code: str) -> ToolResult:
    from wilvor_ai.contracts import TemporalScope, ToolResultStatus

    as_of = epoch_to_utc_z(call.now_epoch)
    return ToolResult(
        tool_name=tool_name,
        tool_call_id=call.tool_call_id,
        status=ToolResultStatus.UNAVAILABLE,
        temporal_scope=TemporalScope.CURRENT,
        data={"found": False, "reason": code, "as_of_utc": as_of},
        evidence=(),
        as_of_utc=as_of,
        limitations=(code,),
        correlation_id=call.correlation_id,
    )


def _specialist_can_bind_aircraft(result: object) -> bool:
    status = getattr(getattr(result, "execution_status", None), "value", None)
    if status in {
        None,
        "PROVIDER_FAILED",
        "PROVIDER_TIMEOUT",
        "RUNTIME_TIMEOUT",
        "CANCELLED",
        "UNAVAILABLE",
    }:
        return False
    failure = getattr(result, "failure", None)
    code = getattr(getattr(failure, "validation_code", None), "value", None)
    # An unknown field such as a table name is not an aircraft selector.
    # It does not authorize a read and it is not replaced by one.
    return code not in {"UNKNOWN_ARGUMENT", "TRUSTED_ARGUMENT_FORBIDDEN", "UNKNOWN_TOOL"}


def _host_may_bind_aircraft(result: object, executed: list[ToolResult]) -> bool:
    if _specialist_can_bind_aircraft(result):
        return True
    # A provider failure on the first model call performs no read.
    # A later failure, after the model already selected tools, still allows
    # the user-bound aircraft lookup.
    status = getattr(getattr(result, "execution_status", None), "value", None)
    return status == "PROVIDER_FAILED" and any(
        result_item.tool_name == "get_aircraft_operational_context"
        or result_item.tool_name == "find_aircraft_by_callsign"
        or result_item.tool_name == "search_current_encounters"
        for result_item in executed
    )


class _TransportClassifyingProvider:
    """Record a local call-budget stop before the specialist classifies it."""

    def __init__(self, inner: object, notes: list[str]) -> None:
        self._inner = inner
        self._notes = notes

    def complete(self, turn: object) -> object:
        try:
            return self._inner.complete(turn)  # type: ignore[attr-defined]
        except LocalDevModelError as exc:
            if exc.code == "anthropic_call_budget_exceeded" and exc.code not in self._notes:
                self._notes.append(exc.code)
            raise


class _ScopeClosingProvider:
    """Stop irrelevant model tool requests after the bounded encounter query.

    The specialist allows three tool calls. A later proposal is rejected as
    TOOL_CALLS before it runs. Once an encounter query has already returned,
    another model tool is not a required read. This local wrapper turns that
    proposal into a claim-free terminal decision. It does not raise the
    production tool or model ceilings, and it does not execute the proposal.
    """

    def __init__(self, inner: object, executed: list[ToolResult], notes: list[str]) -> None:
        self._inner = inner
        self._executed = executed
        self._notes = notes

    def complete(self, turn: object) -> object:
        decision = self._inner.complete(turn)  # type: ignore[attr-defined]
        kind = getattr(decision, "kind", None)
        if kind is not LiveOpsModelDecisionKind.TOOL_CALLS:
            return decision
        if not _completed_encounter_search(self._executed):
            return decision
        if "scoped_retrieval_closed" not in self._notes:
            self._notes.append("scoped_retrieval_closed")
        return LiveOpsModelDecision(
            kind=LiveOpsModelDecisionKind.UNSUPPORTED,
            unsupported_reason=LiveOpsUnsupportedReason.INSUFFICIENT_EVIDENCE,
        )


def _request_tool_key(tool_name: str, arguments: Mapping[str, object]) -> str | None:
    try:
        return canonical_tool_call_key(tool_name, arguments)
    except (TypeError, ValueError):
        return None


def _aircraft_context_read(executed: list[ToolResult], named_aircraft: str) -> bool:
    for result in executed:
        if result.tool_name != "get_aircraft_operational_context" or _refused(result):
            continue
        identifier = _plain_id(_result_data(result).get("aircraft_id"))
        if identifier and identifier.lower() == named_aircraft:
            return True
    return False


def _read_user_bound_aircraft(
    *,
    tables: object,
    executed: list[ToolResult],
    named_aircraft: str | None,
    selector_ambiguous: bool,
    now_epoch: int,
    correlation_id: str | None,
) -> None:
    """Read the one user-supplied ICAO24 when the model did not.

    A rejected or placeholder aircraft_id is not copied into this call.
    Authorization stays on the existing aircraft GetItem tool, and an
    ambiguous request reads none.
    """

    if selector_ambiguous or named_aircraft is None:
        return
    if _aircraft_context_read(executed, named_aircraft):
        return
    if len(executed) >= _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS:
        return
    call = LiveOpsCall(
        tables=tables,
        now_epoch=now_epoch,
        tool_call_id=f"localdev-aircraft-{token_hex(4)}",
        correlation_id=correlation_id,
    )
    outcome = run_authorized_live_ops_tool(
        _binding("get_aircraft_operational_context", "aircraft", ReadOperation.GET_ITEM),
        tables=tables,
        call=call,
        tool_name="get_aircraft_operational_context",
        arguments={"aircraft_id": named_aircraft},
    )
    executed.append(outcome.tool_result)


def _aircraft_record_found(executed: list[ToolResult], named_aircraft: str) -> bool:
    for result in executed:
        if result.tool_name != "get_aircraft_operational_context" or _refused(result):
            continue
        data = _result_data(result)
        identifier = _plain_id(data.get("aircraft_id"))
        if identifier and identifier.lower() == named_aircraft and data.get("found") is True:
            return True
    return False


def _completed_encounter_search(executed: list[ToolResult]) -> bool:
    return any(
        result.tool_name == "search_current_encounters" and not _refused(result)
        for result in executed
    )


def _encounter_search_done(executed: list[ToolResult], named_aircraft: str) -> bool:
    for result in executed:
        if result.tool_name != "search_current_encounters" or _refused(result):
            continue
        identifier = _plain_id(_result_data(result).get("aircraft_id"))
        if identifier and identifier.lower() == named_aircraft:
            return True
    return False


def _read_user_bound_encounters(
    *,
    tables: object,
    executed: list[ToolResult],
    named_aircraft: str | None,
    selector_ambiguous: bool,
    user_text: str,
    now_epoch: int,
    correlation_id: str | None,
) -> None:
    """Query encounter candidates for the one user-supplied ICAO24.

    A missing aircraft record stops here. An empty candidate page is one
    bounded query, not another aircraft search.
    """

    if selector_ambiguous or named_aircraft is None:
        return
    if _ENCOUNTER_INVESTIGATION.search(user_text) is None:
        return
    if not _aircraft_record_found(executed, named_aircraft):
        return
    if _encounter_search_done(executed, named_aircraft):
        return
    if len(executed) >= _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS:
        return
    call = LiveOpsCall(
        tables=tables,
        now_epoch=now_epoch,
        tool_call_id=f"localdev-encounter-{token_hex(4)}",
        correlation_id=correlation_id,
    )
    outcome = run_authorized_live_ops_tool(
        _binding("search_current_encounters", "encounters", ReadOperation.QUERY),
        tables=tables,
        call=call,
        tool_name="search_current_encounters",
        arguments={"aircraft_id": named_aircraft},
    )
    executed.append(outcome.tool_result)


def _has_live_ops(planning: object) -> bool:
    decision = getattr(planning, "decision", None)
    plan = getattr(decision, "plan", None)
    steps = getattr(plan, "steps", ()) or ()
    return any(getattr(getattr(step, "invocation", None), "specialist", None) is MasterSpecialist.LIVE_OPS for step in steps)


def _route_kinds(planning: object) -> list[str]:
    decision = getattr(planning, "decision", None)
    plan = getattr(decision, "plan", None)
    steps = getattr(plan, "steps", ()) or ()
    tokens: list[str] = []
    for step in steps:
        invocation = getattr(step, "invocation", None)
        specialist = getattr(invocation, "specialist", None)
        purpose = getattr(invocation, "purpose", None)
        capability = getattr(step, "capability", None)
        if (
            isinstance(specialist, MasterSpecialist)
            and isinstance(purpose, MasterPurpose)
            and isinstance(capability, AgentCapability)
        ):
            token = route_kind_for(specialist, purpose, capability)
            if token is not None:
                tokens.append(token)
    return tokens


def _specialist_names(planning: object) -> list[str]:
    decision = getattr(planning, "decision", None)
    plan = getattr(decision, "plan", None)
    steps = getattr(plan, "steps", ()) or ()
    names: list[str] = []
    for step in steps:
        specialist = getattr(getattr(step, "invocation", None), "specialist", None)
        if isinstance(specialist, MasterSpecialist):
            names.append(specialist.value)
    return names


def _blocked_steps(planning: object) -> list[dict[str, str]]:
    decision = getattr(planning, "decision", None)
    plan = getattr(decision, "plan", None)
    steps = getattr(plan, "steps", ()) or ()
    blocked: list[dict[str, str]] = []
    for step in steps:
        specialist = getattr(getattr(step, "invocation", None), "specialist", None)
        if specialist is MasterSpecialist.LIVE_OPS or not isinstance(specialist, MasterSpecialist):
            continue
        blocked.append(
            {
                "specialist": specialist.value,
                "reason": _BLOCKED.get(specialist, "Specialist was not executed in the local preview."),
            }
        )
    return blocked


def _prior_texts(payload: Mapping[str, Any]) -> list[str]:
    turns = payload.get("priorTurns")
    texts: list[str] = []
    if not isinstance(turns, list):
        return texts
    for turn in turns:
        if isinstance(turn, dict) and isinstance(turn.get("text"), str):
            texts.append(turn["text"])
    return texts


def _plain_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > LIVE_OPS_PROJECTED_STRING_MAX or any(character.isspace() for character in text):
        return None
    return text


def _stored_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 80 or any(character in text for character in "\r\n\t"):
        return None
    return text


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _result_data(result: ToolResult) -> dict[str, Any]:
    data = result.data
    return data if isinstance(data, dict) else {}


def _refused(result: ToolResult) -> bool:
    return any(code in tuple(result.limitations or ()) for code in _CLOSED_REFUSALS)


def _chargeable_reads(executed: list[ToolResult]) -> int:
    """Authorized reads only. Refusals and duplicate suppressions are not reads."""

    return sum(1 for result in executed if not _refused(result))


def _callsign_resolution(executed: list[ToolResult]) -> tuple[list[str], bool]:
    identifiers: list[str] = []
    counts: list[int] = []
    for result in executed:
        if result.tool_name != "find_aircraft_by_callsign" or _refused(result):
            continue
        data = _result_data(result)
        count = data.get("match_count")
        if type(count) is int and not isinstance(count, bool):
            counts.append(count)
        matches = data.get("matches")
        if not isinstance(matches, list):
            continue
        for match in matches:
            if not isinstance(match, dict):
                continue
            aircraft = match.get("aircraft")
            if not isinstance(aircraft, dict):
                continue
            identifier = _plain_id(aircraft.get("aircraft_id"))
            if identifier:
                identifiers.append(identifier.lower())
    unique = _unique(identifiers)
    return unique, any(count > 1 for count in counts) or len(unique) > 1


def _context_aircraft_ids(executed: list[ToolResult]) -> list[str]:
    identifiers: list[str] = []
    for result in executed:
        if result.tool_name != "get_aircraft_operational_context" or _refused(result):
            continue
        data = _result_data(result)
        if data.get("found") is not True:
            continue
        identifier = _plain_id(data.get("aircraft_id"))
        if identifier:
            identifiers.append(identifier.lower())
    return _unique(identifiers)


def _resolve_aircraft(
    executed: list[ToolResult],
    named_aircraft: str | None,
    *,
    selector_ambiguous: bool = False,
) -> tuple[set[str] | None, bool]:
    """Return the one aircraft that may ground hazard reads.

    ``None`` means the request did not resolve a single aircraft. Hazard
    reads stay closed in that case.
    """

    if selector_ambiguous:
        return None, True
    callsign_ids, ambiguous = _callsign_resolution(executed)
    if ambiguous or (named_aircraft and callsign_ids and named_aircraft not in callsign_ids):
        return None, True
    if len(callsign_ids) == 1:
        return {callsign_ids[0]}, False
    if named_aircraft:
        return {named_aircraft}, False
    context_ids = _context_aircraft_ids(executed)
    if len(context_ids) == 1:
        return set(context_ids), False
    if len(context_ids) > 1:
        return None, True
    return set(), False


def _identity_text(identity: object, name: str) -> str | None:
    if not isinstance(identity, list):
        return None
    for pair in identity:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and pair[0] == name:
            return _plain_id(pair[1])
    return None


def _selected_version(row: Mapping[str, Any]) -> str:
    for key in ("selected_source_version", "source_version", "hazard_source_version"):
        found = _plain_id(row.get(key))
        if found:
            return found
    link = row.get("hazard_link")
    if isinstance(link, dict):
        found = _identity_text(link.get("selected_identity"), "source_version")
        if found:
            return found
    context = row.get("encounter_context")
    if isinstance(context, dict):
        hazard = context.get("hazard")
        if isinstance(hazard, dict):
            found = _plain_id(hazard.get("source_version"))
            if found:
                return found
    return ""


def _candidate_row(row: object, search_aircraft: str | None) -> dict[str, str] | None:
    if not isinstance(row, dict):
        return None
    hazard_id = _plain_id(row.get("hazard_id"))
    encounter_id = _plain_id(row.get("encounter_id"))
    aircraft_id = _plain_id(row.get("aircraft_id"))
    hazard_link = row.get("hazard_link")
    encounter_link = row.get("encounter_link")
    if isinstance(hazard_link, dict):
        hazard_id = hazard_id or _identity_text(hazard_link.get("selected_identity"), "hazard_id")
    if isinstance(encounter_link, dict):
        identity = encounter_link.get("selected_identity")
        encounter_id = encounter_id or _identity_text(identity, "encounter_id")
        aircraft_id = aircraft_id or _identity_text(identity, "aircraft_id")
    context = row.get("encounter_context")
    if isinstance(context, dict):
        encounter = context.get("encounter") if isinstance(context.get("encounter"), dict) else {}
        hazard = context.get("hazard") if isinstance(context.get("hazard"), dict) else {}
        hazard_id = hazard_id or _plain_id(hazard.get("hazard_id")) or _plain_id(encounter.get("hazard_id"))
        encounter_id = encounter_id or _plain_id(encounter.get("encounter_id"))
        aircraft_id = aircraft_id or _plain_id(encounter.get("aircraft_id"))
    if aircraft_id is None:
        aircraft_id = search_aircraft
    if hazard_id is None or encounter_id is None or aircraft_id is None:
        return None
    return {
        "encounter_id": encounter_id,
        "aircraft_id": aircraft_id.lower(),
        "hazard_id": hazard_id,
        "selected_source_version": _selected_version(row),
    }


def _search_candidate_rows(data: Mapping[str, Any]) -> tuple[list[dict[str, str]], int, int]:
    """Read confirmed encounters and operationally unevaluated candidates.

    A row in both collections is one candidate. Confirmed rows use
    ``source_version``. Unevaluated rows use ``selected_source_version``.
    An empty confirmed list is not an empty candidate list.
    """

    search_aircraft = _plain_id(data.get("aircraft_id"))
    if search_aircraft:
        search_aircraft = search_aircraft.lower()
    unevaluated = data.get("operationally_unevaluated")
    confirmed = data.get("encounters")
    unevaluated_rows = unevaluated if isinstance(unevaluated, list) else []
    confirmed_rows = confirmed if isinstance(confirmed, list) else []
    candidates: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    evaluated = 0
    unevaluated_count = 0
    for kind, rows in (("unevaluated", unevaluated_rows), ("evaluated", confirmed_rows)):
        for row in rows:
            candidate = _candidate_row(row, search_aircraft)
            if candidate is None:
                continue
            key = (candidate["encounter_id"], candidate["hazard_id"])
            if key in seen:
                continue
            seen.add(key)
            candidates.append(candidate)
            if kind == "evaluated":
                evaluated += 1
            else:
                unevaluated_count += 1
    return candidates, evaluated, unevaluated_count


def _encounter_candidates(
    executed: list[ToolResult],
    allowed: set[str] | None,
) -> tuple[list[dict[str, str]], int, int, list[str]]:
    grounded: list[dict[str, str]] = []
    observed_hazard_ids: list[str] = []
    returned = 0
    foreign = 0
    seen: set[tuple[str, str]] = set()
    for result in executed:
        if result.tool_name != "search_current_encounters" or _refused(result):
            continue
        candidates, _evaluated, _unevaluated = _search_candidate_rows(_result_data(result))
        for candidate in candidates:
            key = (candidate["encounter_id"], candidate["hazard_id"])
            if key in seen:
                continue
            seen.add(key)
            returned += 1
            observed_hazard_ids.append(candidate["hazard_id"])
            if allowed is None or candidate["aircraft_id"] not in allowed:
                foreign += 1
                continue
            grounded.append(candidate)
    return grounded, returned, foreign, sorted(_unique(observed_hazard_ids))


def _group_candidates(candidates: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    ordered = sorted(candidates, key=lambda item: (item["hazard_id"], item["encounter_id"]))
    for item in ordered:
        grouped.setdefault(item["hazard_id"], []).append(item)
    return grouped


def _matching_hazard(token: str, ordered: list[str]) -> list[str]:
    exact = [item for item in ordered if item == token]
    if exact:
        return exact
    folded = token.casefold()
    return [item for item in ordered if item.casefold() == folded]


def _select_hazard_ids(
    ordered: list[str],
    user_text: str,
    prior_texts: list[str],
) -> tuple[list[str], str | None]:
    explicit = _HAZARD_TOKEN.findall(user_text)
    singular = _ONE_HAZARD.search(user_text) is not None and _MANY_HAZARDS.search(user_text) is None
    if explicit:
        chosen: list[str] = []
        for token in explicit:
            matches = _matching_hazard(token, ordered)
            if len(matches) != 1:
                return [], "ungrounded" if not matches else "ambiguous"
            if matches[0] not in chosen:
                chosen.append(matches[0])
        if singular and len(chosen) != 1:
            return [], "ambiguous"
        return chosen, None
    if not singular:
        return list(ordered), None
    prior: list[str] = []
    for text in prior_texts:
        for token in _HAZARD_TOKEN.findall(text):
            matches = _matching_hazard(token, ordered)
            if len(matches) == 1 and matches[0] not in prior:
                prior.append(matches[0])
    if len(prior) == 1:
        return prior, None
    if len(prior) > 1 or len(ordered) != 1:
        return [], "ambiguous" if ordered else None
    return list(ordered), None


def _hazard_card(
    group: list[dict[str, str]],
    *,
    relationship: str,
    currentness: str,
    observed_version: str | None,
    evaluation_time: str | None,
    observation_time: str | None,
    attributes: dict[str, str | None],
    extra_limitations: tuple[str, ...] = (),
) -> dict[str, Any]:
    encounter_ids = _unique([item["encounter_id"] for item in group])
    selected_values = _unique([item["selected_source_version"] for item in group if item["selected_source_version"]])
    selected = selected_values[0] if len(selected_values) == 1 else None
    limitations = list(_HAZARD_LIMITATIONS)
    for item in extra_limitations:
        if item not in limitations:
            limitations.append(item)
    matched = relationship == "VERSION_MATCHED"
    return {
        "encounterId": encounter_ids[0],
        "encounterIds": encounter_ids,
        "aircraftId": group[0]["aircraft_id"],
        "hazardId": group[0]["hazard_id"],
        "encounterSelectedSourceVersion": selected,
        "observedSourceVersion": observed_version,
        "productType": attributes.get("productType") if matched else None,
        "hazardType": attributes.get("hazardType") if matched else None,
        "severity": attributes.get("severity") if matched else None,
        "lifecycleStatus": attributes.get("lifecycleStatus") if matched else None,
        "materializationStatus": attributes.get("materializationStatus") if matched else None,
        "validFromUtc": attributes.get("validFromUtc") if matched else None,
        "validToUtc": attributes.get("validToUtc") if matched else None,
        "relationshipState": relationship,
        "currentness": currentness if matched else "NOT_EVALUATED",
        "geometryStatus": "NOT_EVALUATED",
        "limitations": limitations,
        "sourceTable": _HAZARD_SOURCE_TABLE,
        "observationTimeUtc": observation_time if matched else None,
        "evaluationTimeUtc": evaluation_time,
        "attributesBelongToSelectedVersion": matched,
    }


def _attributes_from_hazard(hazard: Mapping[str, Any]) -> dict[str, str | None]:
    return {
        "productType": _stored_text(hazard.get("product_type")),
        "hazardType": _stored_text(hazard.get("hazard_type")),
        "severity": _stored_text(hazard.get("severity")),
        "lifecycleStatus": _stored_text(hazard.get("status")),
        "materializationStatus": _stored_text(hazard.get("materialization_status")),
        "validFromUtc": _utc_text(hazard.get("valid_from_utc")),
        "validToUtc": _utc_text(hazard.get("valid_to_utc")),
    }


def _empty_attributes() -> dict[str, str | None]:
    return {
        "productType": None,
        "hazardType": None,
        "severity": None,
        "lifecycleStatus": None,
        "materializationStatus": None,
        "validFromUtc": None,
        "validToUtc": None,
    }


def _read_grounded_hazard(
    tables: object,
    group: list[dict[str, str]],
    *,
    now_epoch: int,
    correlation_id: str | None,
) -> dict[str, Any]:
    hazard_id = group[0]["hazard_id"]
    selected_values = _unique(
        [item["selected_source_version"] for item in group if item["selected_source_version"]]
    )
    conflict = len(selected_values) > 1
    selected = selected_values[0] if len(selected_values) == 1 else None
    call = LiveOpsCall(
        tables=tables,
        now_epoch=now_epoch,
        tool_call_id=f"localdev-hazard-{token_hex(4)}",
        correlation_id=correlation_id,
    )
    try:
        outcome = run_authorized_live_ops_tool(
            _binding("get_hazard_operational_context", "hazards", ReadOperation.GET_ITEM),
            tables=tables,
            call=call,
            tool_name="get_hazard_operational_context",
            arguments={"hazard_id": hazard_id},
        )
    except Exception:
        return _hazard_card(
            group,
            relationship="READ_UNAVAILABLE",
            currentness="NOT_EVALUATED",
            observed_version=None,
            evaluation_time=None,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=("READ_UNAVAILABLE",),
        )
    data = _result_data(outcome.tool_result)
    evaluation = _utc_text(data.get("as_of_utc")) or outcome.tool_result.as_of_utc
    if outcome.refusal_code:
        return _hazard_card(
            group,
            relationship="READ_REFUSED",
            currentness="NOT_EVALUATED",
            observed_version=None,
            evaluation_time=evaluation,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=("READ_REFUSED",),
        ), outcome.tool_result
    hazard = data.get("hazard") if isinstance(data.get("hazard"), dict) else None
    row_id = _plain_id(hazard.get("hazard_id")) if hazard else None
    if data.get("found") is not True or hazard is None:
        return _hazard_card(
            group,
            relationship="HAZARD_MISSING",
            currentness="NOT_EVALUATED",
            observed_version=None,
            evaluation_time=evaluation,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=("HAZARD_RECORD_MISSING",),
        ), outcome.tool_result
    if row_id != hazard_id:
        return _hazard_card(
            group,
            relationship="IDENTITY_MISMATCH",
            currentness="NOT_EVALUATED",
            observed_version=None,
            evaluation_time=evaluation,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=("IDENTITY_MISMATCH",),
        ), outcome.tool_result
    observed = _stored_text(hazard.get("source_version")) or _stored_text(data.get("source_version"))
    observation = _utc_text(hazard.get("receipt_time_utc")) or _utc_text(hazard.get("created_at_utc"))
    if conflict or selected is None or observed is None:
        if conflict:
            relationship = "NOT_EVALUATED"
            extra = ("SELECTED_VERSION_CONFLICT",)
        elif selected is None:
            relationship = "SOURCE_VERSION_MISSING"
            extra = ("SOURCE_VERSION_MISSING",)
        else:
            relationship = "NOT_EVALUATED"
            extra = ("OBSERVED_VERSION_MISSING",)
        return _hazard_card(
            group,
            relationship=relationship,
            currentness="NOT_EVALUATED",
            observed_version=observed,
            evaluation_time=evaluation,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=extra,
        ), outcome.tool_result
    if observed != selected:
        return _hazard_card(
            group,
            relationship="VERSION_MISMATCH",
            currentness="NOT_EVALUATED",
            observed_version=observed,
            evaluation_time=evaluation,
            observation_time=None,
            attributes=_empty_attributes(),
            extra_limitations=("VERSION_MISMATCH",),
        ), outcome.tool_result
    currentness = "CURRENT" if data.get("hazard_is_current") is True else "NOT_CURRENT"
    extra = () if currentness == "CURRENT" else ("HAZARD_NOT_CURRENT",)
    return _hazard_card(
        group,
        relationship="VERSION_MATCHED",
        currentness=currentness,
        observed_version=observed,
        evaluation_time=evaluation,
        observation_time=observation,
        attributes=_attributes_from_hazard(hazard),
        extra_limitations=extra,
    ), outcome.tool_result


def _enrich_related_hazards(
    *,
    tables: object,
    executed: list[ToolResult],
    user_text: str,
    prior_texts: list[str],
    named_aircraft: str | None,
    selector_ambiguous: bool,
    now_epoch: int,
    correlation_id: str | None,
) -> dict[str, Any] | None:
    """Read hazards grounded by encounter candidates already returned.

    The model cannot add a hazard id to this set. At most three distinct
    hazards are read, and only while the shared tool budget remains.
    """

    searched = any(
        result.tool_name == "search_current_encounters" and not _refused(result)
        for result in executed
    )
    allowed, ambiguous_callsign = _resolve_aircraft(
        executed,
        named_aircraft,
        selector_ambiguous=selector_ambiguous,
    )
    if not searched and not ambiguous_callsign:
        return None
    candidates, returned, foreign, observed_hazard_ids = _encounter_candidates(
        executed,
        None if ambiguous_callsign else allowed,
    )
    grouped = _group_candidates(candidates)
    ordered = list(grouped)
    unresolved = (
        not ambiguous_callsign
        and allowed is not None
        and len(allowed) == 0
        and searched
    )
    selected, selection = _select_hazard_ids(ordered, user_text, prior_texts)
    if ambiguous_callsign or unresolved or selection in {"ambiguous", "ungrounded"}:
        selected = []
    remaining = max(0, _LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS - _chargeable_reads(executed))
    capacity = min(_MAX_RELATED_HAZARD_READS, remaining)
    chosen = selected[:capacity]
    omitted = selected[capacity:]
    budget_exhausted = bool(selected) and remaining < min(len(selected), _MAX_RELATED_HAZARD_READS)
    cards: list[dict[str, Any]] = []
    if not ambiguous_callsign and not unresolved and selection not in {"ambiguous", "ungrounded"}:
        for hazard_id in chosen:
            card = _read_grounded_hazard(
                tables,
                grouped[hazard_id],
                now_epoch=now_epoch,
                correlation_id=correlation_id,
            )
            if isinstance(card, tuple):
                record, tool_result = card
                executed.append(tool_result)
            else:
                record = card
            cards.append(record)
    if ambiguous_callsign or unresolved:
        omitted_ids = observed_hazard_ids
    elif selection == "ambiguous":
        omitted_ids = ordered
    else:
        omitted_ids = omitted
    return {
        "candidateCount": 0 if ambiguous_callsign or unresolved else len(candidates),
        "returnedCandidateCount": returned,
        "distinctHazardCount": 0 if ambiguous_callsign or unresolved else len(ordered),
        "enrichedCount": len(cards),
        "omittedCount": len(omitted_ids),
        "omittedHazardIds": omitted_ids,
        "truncated": bool(omitted_ids),
        "ambiguousCallsign": ambiguous_callsign,
        "ambiguousHazard": selection == "ambiguous" and not ambiguous_callsign and not unresolved,
        "ungroundedHazard": selection == "ungrounded" and not ambiguous_callsign and not unresolved,
        "aircraftUnresolved": unresolved,
        "budgetExhausted": budget_exhausted and not ambiguous_callsign and not unresolved and selection is None,
        "geometryStatus": "NOT_EVALUATED",
        "crossAircraftCandidateCount": 0 if ambiguous_callsign or unresolved else foreign,
        "aircraftId": next(iter(allowed)) if allowed and not ambiguous_callsign else None,
        "hazards": cards,
    }


def _count_label(value: int) -> str:
    words = ("Zero", "One", "Two", "Three")
    if 0 <= value < len(words):
        return words[value]
    return str(value)


def _not_evaluated_sentence(count: int) -> str:
    if count == 1:
        return (
            "One encounter candidate was retrieved, but its related hazard record was not evaluated."
        )
    return (
        f"{_count_label(count)} encounter candidates were retrieved, "
        "but their related hazard records were not evaluated."
    )


def _search_is_partial(tools: list[dict[str, Any]]) -> bool:
    return any(
        item.get("toolName") == "search_current_encounters" and item.get("status") == "PARTIAL"
        for item in tools
    )


def _reported_candidate_count(tools: list[dict[str, Any]]) -> int:
    total = 0
    for item in tools:
        if item.get("toolName") != "search_current_encounters":
            continue
        count = item.get("encounterCandidateCount")
        if type(count) is int and not isinstance(count, bool):
            total += count
    return total


def _collection_counts(tools: list[dict[str, Any]]) -> tuple[int, int]:
    evaluated = 0
    unevaluated = 0
    for item in tools:
        if item.get("toolName") != "search_current_encounters":
            continue
        evaluated_count = item.get("evaluatedEncounterCount")
        unevaluated_count = item.get("unevaluatedEncounterCount")
        if type(evaluated_count) is int and not isinstance(evaluated_count, bool):
            evaluated += evaluated_count
        if type(unevaluated_count) is int and not isinstance(unevaluated_count, bool):
            unevaluated += unevaluated_count
    return evaluated, unevaluated


def _relationship_counts(summary: Mapping[str, Any]) -> tuple[int, int]:
    hazards = summary.get("hazards")
    completed = 0
    problems = 0
    incomplete = {"READ_REFUSED", "READ_UNAVAILABLE"}
    problems_states = {
        "HAZARD_MISSING",
        "VERSION_MISMATCH",
        "IDENTITY_MISMATCH",
        "SOURCE_VERSION_MISSING",
    }
    if isinstance(hazards, list):
        for item in hazards:
            if not isinstance(item, dict):
                continue
            state = item.get("relationshipState")
            if state not in incomplete:
                completed += 1
            if state in problems_states:
                problems += 1
    return completed, problems


def _accounting_sentence(
    *,
    retrieved: int,
    evaluated: int,
    unevaluated: int,
    attempted: int,
    completed: int,
    problems: int,
    omitted: int,
) -> str:
    return (
        f"Encounter candidates retrieved: {retrieved}. "
        f"Operationally evaluated encounters: {evaluated}. "
        f"Operationally unevaluated candidates: {unevaluated}. "
        f"Hazard enrichment attempted: {attempted}. "
        f"Hazard enrichment completed: {completed}. "
        f"Missing or mismatched hazards: {problems}. "
        f"Hazards not enriched due to limits: {omitted}."
    )


def _enrichment_narrative(summary: Mapping[str, Any], tools: list[dict[str, Any]]) -> str:
    if summary.get("ambiguousCallsign") is True:
        return (
            "Callsign resolution matched more than one aircraft. "
            "No aircraft was selected and no related hazard was read."
        )
    if summary.get("aircraftUnresolved") is True:
        return "No single aircraft identity was resolved, so no related hazard was read."
    if summary.get("ungroundedHazard") is True:
        return (
            "The requested hazard was not among the encounter candidates for the resolved aircraft. "
            "No additional hazard was read."
        )
    if summary.get("ambiguousHazard") is True:
        return (
            "More than one related hazard was returned. "
            "No single hazard was selected and no related hazard was read."
        )
    retrieved = summary.get("candidateCount")
    retrieved_count = retrieved if type(retrieved) is int and not isinstance(retrieved, bool) else 0
    reported = _reported_candidate_count(tools)
    count = max(retrieved_count, reported)
    enriched = summary.get("enrichedCount")
    enriched_count = enriched if type(enriched) is int and not isinstance(enriched, bool) else 0
    evaluated, unevaluated = _collection_counts(tools)
    completed, problems = _relationship_counts(summary)
    omitted = summary.get("omittedCount")
    omitted_count = omitted if type(omitted) is int and not isinstance(omitted, bool) else 0
    limited = omitted_count if summary.get("budgetExhausted") is True or summary.get("truncated") is True else 0
    if count == 0:
        if _search_is_partial(tools):
            return (
                "The encounter query is partial and did not include an eligible linked hazard identity. "
                "No related hazard was read. Partial coverage remains. "
                "That is not an authoritative empty result and it does not mean the aircraft is free from hazards."
            )
        return (
            "No encounter candidates were returned within the bounded query. "
            "No related hazard was read. That does not mean the aircraft is free from hazards."
        )
    if enriched_count == 0:
        sentences = [
            _not_evaluated_sentence(count),
            _accounting_sentence(
                retrieved=count,
                evaluated=evaluated,
                unevaluated=unevaluated,
                attempted=0,
                completed=0,
                problems=0,
                omitted=limited,
            ),
        ]
        if summary.get("budgetExhausted") is True:
            omitted_ids = summary.get("omittedHazardIds")
            listed = ", ".join(omitted_ids) if isinstance(omitted_ids, list) and omitted_ids else "the linked hazard records"
            sentences.append(
                "Hazard enrichment was skipped because the developer-preview read budget was exhausted. "
                f"Hazards not read: {listed}."
            )
        return " ".join(sentences)
    sentences = [
        _accounting_sentence(
            retrieved=count,
            evaluated=evaluated,
            unevaluated=unevaluated,
            attempted=enriched_count,
            completed=completed,
            problems=problems,
            omitted=limited,
        ),
        (
            f"{enriched_count} related hazard records were read from stored encounter candidates. "
            "Geometry intersection was not evaluated. "
            "These relationships are not a confirmed operational impact."
        ),
    ]
    if summary.get("budgetExhausted") is True:
        omitted_ids = summary.get("omittedHazardIds")
        listed = ", ".join(omitted_ids) if isinstance(omitted_ids, list) and omitted_ids else "the remaining hazards"
        sentences.append(
            f"{omitted_count} related hazards were not read because the developer-preview read budget was exhausted. "
            f"Hazards not read: {listed}."
        )
    elif summary.get("truncated") is True:
        sentences.append(
            f"{omitted_count} related hazards were not enriched. The investigation is incomplete."
        )
    hazards = summary.get("hazards")
    if isinstance(hazards, list):
        states = {item.get("relationshipState") for item in hazards if isinstance(item, dict)}
        currentness = {item.get("currentness") for item in hazards if isinstance(item, dict)}
        if "VERSION_MISMATCH" in states:
            sentences.append(
                "A hazard source version did not match the encounter-selected version. The selected version was not replaced."
            )
        if "HAZARD_MISSING" in states:
            sentences.append("A related hazard record was missing and was not replaced.")
        if "SOURCE_VERSION_MISSING" in states:
            sentences.append("An encounter candidate did not include a selected hazard source version.")
        if "NOT_CURRENT" in currentness:
            sentences.append(
                "A related hazard record is not current. Active status alone was not treated as currentness."
            )
        if "READ_REFUSED" in states or "READ_UNAVAILABLE" in states:
            sentences.append("A related hazard read was refused or unavailable.")
    return " ".join(sentences)


def _planning_answer(status: Sprint4PlanningStatus, blocked: list[dict[str, str]]) -> str:
    if blocked:
        return " ".join(item["reason"] for item in blocked)
    if status is Sprint4PlanningStatus.AUTHORIZED_PLAN:
        return "The authorized route did not include Live Operations. No AWS read was made."
    return (
        "The Master route was not authorized for a Live Operations read. "
        f"Planning status: {status.value}. No AWS read was made."
    )


def _from_tools(
    payload: Mapping[str, Any],
    *,
    executed: list[ToolResult],
    journal: list[dict[str, object]],
    principal: Mapping[str, str],
    result: object,
    model_calls: list[dict[str, object]],
    route_status: str,
    specialists: list[str],
    blocked: list[dict[str, str]],
    specialist_error: list[str],
    now_epoch: int,
    scope_closed: bool = False,
    route_kinds: list[str] | None = None,
    terminal_decision: str | None = None,
    hazard_enrichment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tool_views = [_tool_view(item) for item in executed]
    missing = [item["aircraftId"] for item in tool_views if item["recordState"] == "MISSING" and item["aircraftId"]]
    stale = [item["aircraftId"] for item in tool_views if item["recordState"] == "STALE" and item["aircraftId"]]
    partial = [
        item["toolName"]
        for item in tool_views
        if "RELATED_RESOURCE_NOT_ALLOWLISTED" in item["limitations"] or item["recordState"] == "PARTIAL"
    ]
    tool_errors = [item["refusal"] for item in tool_views if item["refusal"]] + specialist_error
    state = "INSUFFICIENT_EVIDENCE" if any(item["recordState"] == "PRESENT" or item["recordState"] == "STALE" for item in tool_views) else "UNAVAILABLE"
    if not tool_views and not specialist_error:
        state = "UNAVAILABLE"
    answer = _qualify(
        tool_views,
        result,
        blocked,
        specialist_error,
        scope_closed=scope_closed,
        hazard_enrichment=hazard_enrichment,
    )
    if hazard_enrichment is not None:
        answer = f"{answer} {_enrichment_narrative(hazard_enrichment, tool_views)}"
    evidence = [_evidence_item(item, now_epoch) for item in tool_views if item["recordState"] in {"PRESENT", "STALE"}]
    evidence = [item for item in evidence if item is not None]
    evidence.extend(_encounter_evidence(executed))
    evidence.extend(_hazard_evidence(executed, hazard_enrichment))
    truncated = _evidence_truncated(tool_views, hazard_enrichment)
    limitations = list(_REQUIRED_LIMITATIONS)
    if evidence:
        limitations.append("SUPPLIED_EVIDENCE_NOT_AUTHENTICATED")
    return _envelope(
        payload,
        state=state,
        answer=answer,
        limitations=limitations,
        evidence=evidence,
        model_calls=model_calls,
        route_status=route_status,
        specialists=specialists,
        blocked=blocked,
        tool_views=tool_views,
        journal=journal,
        principal=principal,
        missing=missing,
        stale=stale,
        partial=partial,
        tool_errors=tool_errors,
        model_errors=specialist_error,
        specialist_status=(
            "Scoped retrieval is complete. Further model tool requests were not executed. "
            "Model claims are not admitted."
            if scope_closed
            else _specialist_status(result)
        ),
        route_kinds=route_kinds,
        terminal_decision=terminal_decision,
        hazard_enrichment=hazard_enrichment,
        truncated=truncated,
        has_more=truncated,
    )


def _tool_view(result: ToolResult) -> dict[str, Any]:
    data = result.data if isinstance(result.data, dict) else {}
    aircraft = data.get("aircraft") if isinstance(data.get("aircraft"), dict) else {}
    found = data.get("found")
    current = data.get("aircraft_is_current")
    limitations = [str(item) for item in result.limitations]
    refusal = next((item for item in limitations if item in _CLOSED_REFUSALS), None)
    if refusal:
        record_state = "REJECTED"
    elif found is False:
        record_state = "MISSING"
    elif found is True and current is False:
        record_state = "STALE"
    elif found is True and current is True:
        record_state = "PRESENT"
    elif found is True:
        record_state = "PARTIAL"
    else:
        record_state = "UNKNOWN"
    aircraft_id = data.get("aircraft_id") or aircraft.get("aircraft_id")
    freshness = aircraft.get("freshness_status")
    return {
        "toolName": result.tool_name,
        "toolCallId": result.tool_call_id,
        "status": result.status.value,
        "recordState": record_state,
        "aircraftId": aircraft_id if isinstance(aircraft_id, str) else None,
        "callsign": aircraft.get("callsign") if isinstance(aircraft.get("callsign"), str) else None,
        "positionTimeUtc": _stored_clock(aircraft, "position_time_utc", "position_time_epoch"),
        "lastContactUtc": _stored_clock(aircraft, "last_contact_utc", "last_contact_epoch"),
        "storedPositionAgeSeconds": _nonnegative_int(aircraft.get("position_age_seconds")),
        "freshnessStatus": freshness if isinstance(freshness, str) and freshness in _FRESHNESS_BANDS else None,
        "observations": _aircraft_observations(aircraft),
        "encounterCandidateCount": _encounter_candidate_count(result.tool_name, data),
        "evaluatedEncounterCount": _evaluated_encounter_count(result.tool_name, data),
        "unevaluatedEncounterCount": _unevaluated_encounter_count(result.tool_name, data),
        "asOfUtc": result.as_of_utc,
        "limitations": limitations,
        "refusal": refusal,
        "sourceName": _TOOL_TABLE.get(result.tool_name, "operator-dev-read"),
    }


def _utc_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = _STORED_UTC.match(value.strip())
    if match is None:
        return None
    return f"{match.group(1)}Z"


def _epoch_utc(value: object) -> str | None:
    if type(value) is bool or type(value) is not int or value < 0:
        return None
    return epoch_to_utc_z(value)


def _stored_clock(record: Mapping[str, Any], utc_key: str, epoch_key: str) -> str | None:
    """Project a stored clock. Age against the request clock is not source freshness."""

    text = _utc_text(record.get(utc_key))
    if text:
        return text
    return _epoch_utc(record.get(epoch_key))


def _nonnegative_int(value: object) -> int | None:
    if type(value) is bool or type(value) is not int:
        return None
    if value < 0:
        return None
    return value


def _format_observed(value: object) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            return None
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _aircraft_observations(aircraft: Mapping[str, Any]) -> list[dict[str, str]]:
    """Allowlisted scalars that are actually present. Missing keys stay omitted."""

    observations: list[dict[str, str]] = []
    for key, label in _OBSERVED_AIRCRAFT_FIELDS:
        if key not in aircraft:
            continue
        rendered = _format_observed(aircraft.get(key))
        if rendered is None:
            continue
        observations.append({"field": key, "label": label, "value": rendered})
    return observations


def _search_counts(tool_name: str, data: Mapping[str, Any]) -> tuple[int, int, int] | None:
    if tool_name != "search_current_encounters":
        return None
    candidates, evaluated, unevaluated = _search_candidate_rows(data)
    return len(candidates), evaluated, unevaluated


def _encounter_candidate_count(tool_name: str, data: Mapping[str, Any]) -> int | None:
    counts = _search_counts(tool_name, data)
    if counts is None:
        return None
    return counts[0]


def _evaluated_encounter_count(tool_name: str, data: Mapping[str, Any]) -> int | None:
    counts = _search_counts(tool_name, data)
    if counts is None:
        return None
    return counts[1]


def _unevaluated_encounter_count(tool_name: str, data: Mapping[str, Any]) -> int | None:
    counts = _search_counts(tool_name, data)
    if counts is None:
        return None
    return counts[2]


def _completed_encounter_search_view(tools: list[dict[str, Any]]) -> bool:
    return any(
        item.get("toolName") == "search_current_encounters" and not item.get("refusal")
        for item in tools
    )


def _hazard_reads_finished(enrichment: Mapping[str, Any] | None) -> bool:
    return isinstance(enrichment, Mapping) and enrichment.get("budgetExhausted") is not True


def _qualify(
    tools: list[dict[str, Any]],
    result: object,
    blocked: list[dict[str, str]],
    specialist_error: list[str],
    *,
    scope_closed: bool = False,
    hazard_enrichment: Mapping[str, Any] | None = None,
) -> str:
    sentences: list[str] = [NOT_PRODUCTION_NOTICE]
    if not tools:
        sentences.append("No specialist tool returned a row. No aircraft, hazard, weather, or recommendation is inferred.")
    for item in tools:
        if item["recordState"] == "MISSING" and item["toolName"] == "get_aircraft_operational_context":
            sentences.append(
                f"GetItem for aircraft {item['aircraftId'] or 'the requested id'} returned no item "
                "from wilvor-dev-aircraft-current-state. The record is missing. "
                "That is not a verified zero and it is not a statement that the aircraft is inactive or clear of hazards."
            )
        elif item["recordState"] == "MISSING":
            sentences.append(
                f"Tool {item['toolName']} returned no record. No aircraft, hazard, weather, or recommendation is inferred."
            )
        elif item["recordState"] == "STALE" and item["toolName"] != "get_aircraft_operational_context":
            sentences.append(
                f"Tool {item['toolName']} returned a row that is not current. It is not treated as operational status."
            )
        elif item["recordState"] == "STALE":
            sentences.append(
                f"A stored aircraft row for {item['aircraftId']} was returned, and expires_at_epoch is not after the evaluation clock. "
                "The row is stale. It is not current operational status."
            )
            if item["callsign"]:
                sentences.append(f"Stored callsign: {item['callsign']}.")
            if item["positionTimeUtc"]:
                sentences.append(f"Stored position time: {item['positionTimeUtc']}.")
            _append_observations(sentences, item)
        elif item["recordState"] == "PRESENT":
            sentences.append(
                f"A stored aircraft row for {item['aircraftId']} was returned and expires_at_epoch is after the evaluation clock. "
                "This is operator-authenticated DEV evidence, not Lambda-role provenance and not an admitted operational claim."
            )
            if item["callsign"]:
                sentences.append(f"Stored callsign: {item['callsign']}.")
            if item["positionTimeUtc"]:
                sentences.append(f"Stored position time: {item['positionTimeUtc']}.")
            _append_observations(sentences, item)
        elif item["toolName"] == "search_current_encounters":
            count = item.get("encounterCandidateCount")
            if count:
                evaluated = item.get("evaluatedEncounterCount")
                unevaluated = item.get("unevaluatedEncounterCount")
                evaluated_count = evaluated if type(evaluated) is int and not isinstance(evaluated, bool) else 0
                unevaluated_count = unevaluated if type(unevaluated) is int and not isinstance(unevaluated, bool) else 0
                sentences.append(
                    f"A bounded encounter query returned {count} encounter candidates. "
                    f"Operationally evaluated encounters: {evaluated_count}. "
                    f"Operationally unevaluated candidates: {unevaluated_count}. "
                    "They are not verified impacts, and they are not a safety conclusion."
                )
            elif item.get("status") == "PARTIAL":
                sentences.append(
                    "A bounded encounter query returned a partial result and no eligible linked hazard candidates. "
                    f"Operationally evaluated encounters: {item.get('evaluatedEncounterCount') or 0}. "
                    f"Operationally unevaluated candidates: {item.get('unevaluatedEncounterCount') or 0}. "
                    "Partial coverage remains. That is not an authoritative empty result and it does not mean the aircraft is clear of hazards."
                )
            else:
                sentences.append(
                    "A bounded encounter query returned no encounter rows. "
                    "That does not mean the aircraft is clear of hazards."
                )
            if any(
                "LastEvaluatedKey" in str(code)
                for code in (item.get("limitations") or [])
            ):
                sentences.append(
                    "The bounded encounter page stopped with LastEvaluatedKey before the query was exhausted. "
                    "Rows beyond that page were not read. This is not an authoritative empty result."
                )
        elif item["refusal"] == "duplicate_tool_call":
            sentences.append(
                f"Repeated {item['toolName']} used the same normalized arguments. "
                "No additional DynamoDB query was issued."
            )
        elif item["refusal"] == "model_selector_rejected":
            sentences.append(
                f"Selector validation rejected {item['toolName']} before a read. "
                "The proposed selector was not the explicitly supplied aircraft identifier. "
                "No DynamoDB record was queried, and this is not a missing aircraft record."
            )
        elif item["refusal"]:
            sentences.append(f"Tool {item['toolName']} was refused before a read: {item['refusal']}.")
        else:
            sentences.append(f"Tool {item['toolName']} finished with status {item['status']}. No additional facts are inferred.")
        if (
            "RELATED_RESOURCE_NOT_ALLOWLISTED" in item["limitations"]
            and item["toolName"] not in {"search_current_encounters", "get_hazard_operational_context"}
        ):
            sentences.append(
                "Projection, hazard, weather, and recommendation resources were not read for this tool."
            )
    if specialist_error:
        sentences.append("The specialist or model failed closed: " + ", ".join(specialist_error) + ".")
    if "anthropic_call_budget_exceeded" in specialist_error:
        sentences.append(
            "The local model-call budget stopped another provider request. "
            "This is not a provider transport failure, a malformed model response, or a tool execution failure."
        )
    if result is not None:
        status = getattr(getattr(result, "execution_status", None), "value", None)
        reason = getattr(getattr(getattr(result, "failure", None), "reason", None), "value", None)
        retrieval_done = _completed_encounter_search_view(tools) and _hazard_reads_finished(hazard_enrichment)
        if scope_closed or (reason == "TOOL_CALLS" and retrieval_done):
            sentences.append(
                "Further model tool requests were not executed after the bounded encounter query. "
                "Model claims are not admitted."
            )
            if hazard_enrichment is not None and hazard_enrichment.get("budgetExhausted") is True:
                sentences.append(
                    "Hazard enrichment stopped because the shared developer-preview read budget was exhausted."
                )
            else:
                sentences.append("Scoped retrieval is complete.")
        else:
            if status:
                sentences.append(f"Live Ops execution status: {status}. Model claims are not admitted.")
            if isinstance(reason, str):
                sentences.append(f"Live Ops failure reason: {reason}.")
                if reason == "TOOL_CALLS":
                    sentences.append(
                        "The specialist tool-call budget stopped a later model tool request. "
                        "Observations already retrieved stay in this answer."
                    )
    for item in blocked:
        sentences.append(item["reason"])
    return " ".join(sentences)


def _freshness_band(item: dict[str, Any]) -> str:
    stored = item.get("freshnessStatus")
    if isinstance(stored, str) and stored in _FRESHNESS_BANDS:
        return stored
    if item["recordState"] == "STALE":
        return "STALE"
    return "UNKNOWN"


def _append_observations(sentences: list[str], item: dict[str, Any]) -> None:
    observations = item.get("observations") or []
    if observations:
        rendered = ", ".join(f"{entry['label']} {entry['value']}" for entry in observations)
        sentences.append(
            "Observed fields present on the stored row: "
            + rendered
            + ". Absent fields are omitted. These are operator-authenticated developer observations, not admitted operational claims."
        )
    stored = item.get("freshnessStatus")
    if stored:
        sentences.append(
            f"Stored freshness status is {stored}. It does not establish source authenticity."
        )
    elif item["recordState"] == "PRESENT":
        sentences.append(
            "No stored freshness status was on the row. Source freshness is not established."
        )


def _specialist_status(result: object) -> str | None:
    if result is None:
        return None
    answer = getattr(result, "answer", None)
    return answer if isinstance(answer, str) and answer.strip() else None


def _evidence_item(item: dict[str, Any], now_epoch: int) -> dict[str, Any] | None:
    if not item["aircraftId"]:
        return None
    observation = item["positionTimeUtc"] if isinstance(item["positionTimeUtc"], str) and _UTC.match(item["positionTimeUtc"]) else None
    evaluation = epoch_to_utc_z(now_epoch)
    if observation == evaluation:
        evaluation = None
    return {
        "entityKind": "AIRCRAFT",
        "entityId": item["aircraftId"],
        "callsign": item["callsign"],
        "aircraftId": item["aircraftId"],
        "hazardId": None,
        "encounterId": None,
        "toolName": item["toolName"],
        "toolCallId": item["toolCallId"],
        "sourceName": item["sourceName"],
        "sourceVersion": None,
        "observationTimeUtc": observation,
        "evaluationTimeUtc": evaluation,
        "freshnessBand": _freshness_band(item),
        "limitationCodes": ["OPERATOR_AUTHENTICATED_DEV", *item["limitations"]],
        "truncated": False,
        "hasMore": False,
        "pageEmpty": False,
        "verifiedZeroMinted": False,
    }


def _distinct_clocks(observation: str | None, evaluation: str | None) -> tuple[str | None, str | None]:
    if observation and evaluation and observation == evaluation:
        return observation, None
    return observation, evaluation


def _page_truncated(limitations: object) -> bool:
    if not isinstance(limitations, (list, tuple)):
        return False
    return any("LastEvaluatedKey" in str(code) for code in limitations)


def _evidence_truncated(
    tool_views: list[dict[str, Any]],
    hazard_enrichment: Mapping[str, Any] | None,
) -> bool:
    if any(_page_truncated(item.get("limitations")) for item in tool_views):
        return True
    if not isinstance(hazard_enrichment, Mapping):
        return False
    return hazard_enrichment.get("truncated") is True or hazard_enrichment.get("budgetExhausted") is True


def _encounter_evidence(executed: list[ToolResult]) -> list[dict[str, Any]]:
    """Project encounter identities already present on the bounded query result."""

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for result in executed:
        if result.tool_name != "search_current_encounters" or _refused(result):
            continue
        data = _result_data(result)
        truncated = _page_truncated(result.limitations)
        evaluation = _utc_text(data.get("as_of_utc")) or _utc_text(result.as_of_utc)
        search_aircraft = _plain_id(data.get("aircraft_id"))
        for collection in ("operationally_unevaluated", "encounters"):
            rows = data.get(collection)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                encounter_id = _plain_id(row.get("encounter_id"))
                if encounter_id is None or encounter_id in seen:
                    continue
                seen.add(encounter_id)
                aircraft_id = _plain_id(row.get("aircraft_id")) or search_aircraft
                hazard_id = _plain_id(row.get("hazard_id"))
                selected = _selected_version(row) or None
                observation, evaluation_clock = _distinct_clocks(
                    _utc_text(row.get("detected_at_utc")),
                    evaluation,
                )
                limitations = [
                    "OPERATOR_AUTHENTICATED_DEV",
                    "NOT_A_CONFIRMED_OPERATIONAL_IMPACT",
                ]
                if collection == "operationally_unevaluated":
                    limitations.append("OPERATIONALLY_UNEVALUATED_PRESENT")
                if truncated:
                    limitations.append("QUERY_PAGE_TRUNCATED")
                items.append(
                    {
                        "entityKind": "ENCOUNTER",
                        "entityId": encounter_id,
                        "callsign": None,
                        "aircraftId": aircraft_id,
                        "hazardId": hazard_id,
                        "encounterId": encounter_id,
                        "toolName": result.tool_name,
                        "toolCallId": result.tool_call_id,
                        "sourceName": _TOOL_TABLE.get(result.tool_name, "operator-dev-read"),
                        "sourceVersion": selected,
                        "observationTimeUtc": observation,
                        "evaluationTimeUtc": evaluation_clock,
                        "freshnessBand": None,
                        "limitationCodes": limitations,
                        "truncated": truncated,
                        "hasMore": truncated,
                        "pageEmpty": False,
                        "verifiedZeroMinted": False,
                    }
                )
    return items


def _hazard_tool_call(executed: list[ToolResult], hazard_id: str) -> str | None:
    for result in executed:
        if result.tool_name != "get_hazard_operational_context" or _refused(result):
            continue
        data = _result_data(result)
        row = data.get("hazard") if isinstance(data.get("hazard"), dict) else {}
        found = _plain_id(data.get("hazard_id")) or _plain_id(row.get("hazard_id"))
        if found == hazard_id:
            return result.tool_call_id
    return None


def _relationship_view(card: Mapping[str, Any]) -> dict[str, Any]:
    encounter_ids = [
        item for item in card.get("encounterIds") or [] if _plain_id(item)
    ]
    return {
        "encounterIds": encounter_ids,
        "productType": _stored_text(card.get("productType")),
        "hazardType": _stored_text(card.get("hazardType")),
        "severity": _stored_text(card.get("severity")),
        "lifecycleStatus": _stored_text(card.get("lifecycleStatus")),
        "validFromUtc": _utc_text(card.get("validFromUtc")),
        "validToUtc": _utc_text(card.get("validToUtc")),
        "encounterSelectedSourceVersion": _stored_text(card.get("encounterSelectedSourceVersion")),
        "observedSourceVersion": _stored_text(card.get("observedSourceVersion")),
        "relationshipState": card.get("relationshipState"),
        "currentness": card.get("currentness"),
        "geometryStatus": "NOT_EVALUATED",
        "attributesBelongToSelectedVersion": card.get("attributesBelongToSelectedVersion") is True,
    }


def _hazard_evidence(
    executed: list[ToolResult],
    hazard_enrichment: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Project enriched hazard cards. This does not perform another read."""

    if not isinstance(hazard_enrichment, Mapping):
        return []
    cards = hazard_enrichment.get("hazards")
    if not isinstance(cards, list):
        return []
    items: list[dict[str, Any]] = []
    for card in cards:
        if not isinstance(card, Mapping):
            continue
        hazard_id = _plain_id(card.get("hazardId"))
        aircraft_id = _plain_id(card.get("aircraftId"))
        if hazard_id is None or aircraft_id is None:
            continue
        relationship = _relationship_view(card)
        encounter_id = relationship["encounterIds"][0] if relationship["encounterIds"] else _plain_id(card.get("encounterId"))
        observation, evaluation = _distinct_clocks(
            _utc_text(card.get("observationTimeUtc")),
            _utc_text(card.get("evaluationTimeUtc")),
        )
        limitations = ["OPERATOR_AUTHENTICATED_DEV"]
        for code in card.get("limitations") or []:
            text = str(code).strip()
            if text and text not in limitations:
                limitations.append(text)
        items.append(
            {
                "entityKind": "HAZARD",
                "entityId": hazard_id,
                "callsign": None,
                "aircraftId": aircraft_id,
                "hazardId": hazard_id,
                "encounterId": encounter_id,
                "toolName": "get_hazard_operational_context",
                "toolCallId": _hazard_tool_call(executed, hazard_id) or f"preview-hazard-{hazard_id}",
                "sourceName": _HAZARD_SOURCE_TABLE,
                "sourceVersion": relationship["observedSourceVersion"],
                "observationTimeUtc": observation,
                "evaluationTimeUtc": evaluation,
                "freshnessBand": None,
                "limitationCodes": limitations,
                "truncated": False,
                "hasMore": False,
                "pageEmpty": False,
                "verifiedZeroMinted": False,
                "relationship": relationship,
            }
        )
    return items


def _population_selection(planning: object, user_text: str) -> str | None:
    """Choose the Step 31 path only for an authorized one-state discovery.

    Named-aircraft plans stay on the existing path. A discovery plan whose
    text does not resolve to one state is a scope refusal, not a read.
    """

    from wilvor_ai.step31_region_selection import RegionSelectionState, select_user_region

    decision = getattr(planning, "decision", None)
    plan = getattr(decision, "plan", None)
    steps = tuple(getattr(plan, "steps", ()) or ())
    proposal = getattr(planning, "proposal", None)
    if len(steps) != 1 or proposal is None:
        return None
    step = steps[0]
    capability = getattr(step, "capability", None)
    proposed = {
        item.capability
        for item in getattr(proposal, "capabilities", ())
        if getattr(item, "capability", None) is not None
    }
    if capability is not AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT:
        return None
    if capability not in proposed:
        return None
    if _route_kinds(planning) != ["LIVE_OPS_DISCOVERY"]:
        return None
    if named_aircraft_ids(user_text):
        return None
    selection = select_user_region(user_text)
    if selection.state is RegionSelectionState.RESOLVED:
        return "run"
    return f"scope:{selection.state.value}"


def _execute_region_population(
    payload: Mapping[str, Any],
    mapped: Any,
    planning: object,
    *,
    open_tables: Callable[[], tuple[object, list[dict[str, object]], Mapping[str, str]]],
    now_epoch: int,
    model_calls: list[dict[str, object]],
    route_status: str,
    specialists: list[str],
    blocked: list[dict[str, str]],
    route_kinds: list[str],
    terminal_decision: str | None,
    mode: str,
) -> dict[str, Any]:
    """Run Step 31, or refuse the scope before any table is opened."""

    from wilvor_ai.local_dev_operator_reads import LOCAL_DEV_TABLE_NAMES, OperatorDevTable
    from wilvor_ai.step31_evidence import describe_population_evidence, project_preview_outcome
    from wilvor_ai.step31_preview import Step31PreviewOutcome, run_step31_developer_preview

    if mode.startswith("scope:"):
        outcome = Step31PreviewOutcome(
            refusal="NOT_EXECUTED",
            population=None,
            operation_budget=None,
            step31_journal=(),
            operator_journal=(),
        )
        view = project_preview_outcome(outcome)
        reason = mode.split(":", 1)[1]
        answer = _scope_answer(reason)
        return _envelope(
            payload,
            state="UNSUPPORTED",
            answer=f"{answer} {describe_population_evidence(view)}",
            limitations=list(_REQUIRED_LIMITATIONS),
            evidence=[],
            model_calls=model_calls,
            route_status=route_status,
            specialists=specialists,
            blocked=blocked,
            tool_views=[],
            journal=[],
            principal={"evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV", "sourceAuthenticity": "NOT_ESTABLISHED"},
            missing=[],
            stale=[],
            partial=[],
            tool_errors=["region_scope_not_resolved"],
            model_errors=[],
            specialist_status=None,
            route_kinds=route_kinds,
            terminal_decision=terminal_decision,
            region_population=view,
        )

    try:
        tables, _opened_journal, principal = open_tables()
    except Exception as exc:
        code = getattr(exc, "code", None) or type(exc).__name__
        return _closed_result(
            payload,
            state="UNAVAILABLE",
            answer="Operator AWS credentials were not available for a bounded read. No aircraft status is inferred.",
            tool_errors=[str(code)],
            model_calls=model_calls,
            route_status=route_status,
            specialists=specialists,
            blocked=blocked,
            route_kinds=route_kinds,
            terminal_decision=terminal_decision,
        )

    raw: dict[str, object] = {}
    for name in LOCAL_DEV_TABLE_NAMES:
        table = getattr(tables, name)
        inner = table._inner if isinstance(table, OperatorDevTable) else table
        raw[name] = inner
    outcome = run_step31_developer_preview(
        planning,
        raw,
        now_epoch=now_epoch,
        evaluation_time_utc=epoch_to_utc_z(now_epoch),
        planning_session_id=mapped.planning_session_id,
    )
    view = project_preview_outcome(
        outcome,
        application_request_time_utc=mapped.planning.application_request_time_utc,
    )
    executed = view.get("presentation") == "REGION_POPULATION"
    limitations = list(_REQUIRED_LIMITATIONS)
    if executed:
        limitations.append("SUPPLIED_EVIDENCE_NOT_AUTHENTICATED")
    truncated = bool(
        view.get("hazardPageTruncated")
        or view.get("coordinatePageTruncated")
        or view.get("encounterPageTruncated")
    )
    return _envelope(
        payload,
        state="INSUFFICIENT_EVIDENCE" if executed else "UNAVAILABLE",
        answer=describe_population_evidence(view),
        limitations=limitations,
        evidence=[],
        model_calls=model_calls,
        route_status=route_status,
        specialists=specialists,
        blocked=blocked,
        tool_views=[],
        journal=list(outcome.operator_journal),
        principal=principal,
        missing=[],
        stale=[],
        partial=[],
        tool_errors=[outcome.refusal] if outcome.refusal else [],
        model_errors=[],
        specialist_status=(
            "The host population reader ran. No specialist model tool call was issued."
            if executed
            else None
        ),
        route_kinds=route_kinds,
        terminal_decision=terminal_decision,
        truncated=truncated,
        has_more=truncated,
        region_population=view,
    )


def _scope_answer(reason: str) -> str:
    if reason == "CITY_EXPRESSION":
        return (
            "The request names a city expression. That is not a statewide SIGMET investigation. "
            "No DynamoDB read was made."
        )
    if reason == "AMBIGUOUS":
        return "The request names more than one state. No statewide population was read."
    return "No single supported U.S. state was resolved from the request. No DynamoDB read was made."


def _closed_result(
    payload: Mapping[str, Any],
    *,
    state: str,
    answer: str,
    model_errors: list[str] | None = None,
    tool_errors: list[str] | None = None,
    model_calls: list[dict[str, object]] | None = None,
    route_status: str = "NOT_RUN",
    specialists: list[str] | None = None,
    blocked: list[dict[str, str]] | None = None,
    route_kinds: list[str] | None = None,
    terminal_decision: str | None = None,
) -> dict[str, Any]:
    return _envelope(
        payload,
        state=state,
        answer=answer,
        limitations=list(_REQUIRED_LIMITATIONS),
        evidence=[],
        model_calls=model_calls or [],
        route_status=route_status,
        specialists=specialists or [],
        blocked=blocked or [],
        tool_views=[],
        journal=[],
        principal={"evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV", "sourceAuthenticity": "NOT_ESTABLISHED"},
        missing=[],
        stale=[],
        partial=[],
        tool_errors=tool_errors or [],
        model_errors=model_errors or [],
        specialist_status=None,
        route_kinds=route_kinds or [],
        terminal_decision=terminal_decision,
    )


def _envelope(
    payload: Mapping[str, Any],
    *,
    state: str,
    answer: str,
    limitations: list[str],
    evidence: list[dict[str, Any]],
    model_calls: list[dict[str, object]],
    route_status: str,
    specialists: list[str],
    blocked: list[dict[str, str]],
    tool_views: list[dict[str, Any]],
    journal: list[dict[str, object]],
    principal: Mapping[str, str],
    missing: list[str],
    stale: list[str],
    partial: list[str],
    tool_errors: list[str],
    model_errors: list[str],
    specialist_status: str | None,
    route_kinds: list[str] | None = None,
    terminal_decision: str | None = None,
    hazard_enrichment: dict[str, Any] | None = None,
    truncated: bool = False,
    has_more: bool = False,
    region_population: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status = _STATUS_TEXT[state]
    envelope = {
        "schemaVersion": "wilvor.ai.copilot.session_query.v1",
        "standing": {
            "routeKey": "POST /ai/query",
            "routeEnabled": False,
            "productionAiActive": False,
            "transport": LOCAL_DEV_PREVIEW,
            "backendRouteOwner": "integration_owner",
        },
        "masterRequestId": payload.get("masterRequestId"),
        "planningSessionId": payload.get("planningSessionId"),
        "conversationId": payload.get("conversationId"),
        "correlationId": payload.get("correlationId"),
        "applicationRequestTimeUtc": payload.get("applicationRequestTimeUtc"),
        "state": state,
        "statusText": status,
        "assistantText": status,
        "limitationCodes": limitations,
        "claimsAdmitted": False,
        "productionAuthority": "DENIED",
        "sourceAuthenticity": "NOT_ESTABLISHED",
        "requestCoverage": "NOT_ESTABLISHED",
        "completenessNotice": _COMPLETENESS,
        "routeDisabledNotice": _ROUTE_NOTICE,
        "productionAiActive": False,
        "evidence": evidence,
        "pageEmpty": len(evidence) == 0,
        "truncated": truncated is True,
        "hasMore": has_more is True,
        "verifiedZeroMinted": False,
        "developerPreview": {
            "notProduction": True,
            "evidenceProvenance": "OPERATOR_AUTHENTICATED_DEV",
            "sourceAuthenticity": "NOT_ESTABLISHED",
            "claimsAdmitted": False,
            "notice": NOT_PRODUCTION_NOTICE,
            "answer": answer,
            "specialistStatusText": specialist_status,
            "routeStatus": route_status,
            "routeKinds": list(route_kinds or []),
            "terminalDecision": terminal_decision,
            "specialists": specialists,
            "blockedSpecialists": blocked,
            "toolResults": [
                {
                    "toolName": item["toolName"],
                    "toolCallId": item["toolCallId"],
                    "status": item["status"],
                    "recordState": item["recordState"],
                    "aircraftId": item["aircraftId"],
                    "callsign": item["callsign"],
                    "positionTimeUtc": item["positionTimeUtc"],
                    "lastContactUtc": item.get("lastContactUtc"),
                    "storedPositionAgeSeconds": item.get("storedPositionAgeSeconds"),
                    "freshnessStatus": item.get("freshnessStatus"),
                    "observations": list(item.get("observations") or []),
                    "encounterCandidateCount": item.get("encounterCandidateCount"),
                    "evaluatedEncounterCount": item.get("evaluatedEncounterCount"),
                    "unevaluatedEncounterCount": item.get("unevaluatedEncounterCount"),
                    "asOfUtc": item["asOfUtc"],
                    "sourceName": item["sourceName"],
                    "limitations": item["limitations"],
                }
                for item in tool_views
            ],
            "awsOperations": [_public_operation(item) for item in journal],
            "modelOperations": list(model_calls),
            "principalLabel": principal.get("principalLabel"),
            "missingEvidence": missing,
            "staleEvidence": stale,
            "partialEvidence": partial,
            "toolErrors": tool_errors,
            "modelErrors": model_errors,
        },
    }
    if hazard_enrichment is not None:
        envelope["developerPreview"]["hazardEnrichment"] = hazard_enrichment
    if region_population is not None:
        envelope["regionPopulation"] = region_population
    return envelope


def _public_operation(item: Mapping[str, object]) -> dict[str, object]:
    return {
        "operation": item.get("operation"),
        "table": item.get("table"),
        "indexName": item.get("indexName"),
        "limit": item.get("limit"),
        "consistentRead": item.get("consistentRead"),
        "keyAttributes": list(item.get("keyAttributes") or ()),
        "bounded": item.get("bounded") is True,
        "provenance": "OPERATOR_AUTHENTICATED_DEV",
    }


_DIAGNOSTIC_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


def _planner_error_tokens(exc: ContractValidationError) -> list[str]:
    """Stable planner codes. Routing diagnostics are specialist, purpose, and capability only."""

    tokens: list[str] = []
    for item in exc.errors:
        if not isinstance(item, str) or _DIAGNOSTIC_TOKEN.fullmatch(item) is None:
            continue
        if ":" in item and not item.startswith(("specialist:", "purpose:", "capability:")):
            continue
        tokens.append(item)
    return tokens or ["planner_rejected"]


def _failure_tokens(exc: Exception) -> list[str]:
    """Stable codes and sanitized transport diagnostics. Never exception text."""

    public = getattr(exc, "public_tokens", None)
    if callable(public):
        tokens = [
            token
            for token in public()
            if isinstance(token, str) and _DIAGNOSTIC_TOKEN.fullmatch(token)
        ]
        if tokens:
            return tokens
    code = getattr(exc, "code", None)
    if isinstance(code, str) and _DIAGNOSTIC_TOKEN.fullmatch(code):
        return [code]
    name = type(exc).__name__
    if _DIAGNOSTIC_TOKEN.fullmatch(name):
        return [name]
    return ["model_failure"]


def assert_loopback_bind(host: str) -> None:
    if host != "127.0.0.1":
        raise LocalDevClosedError("nonlocal_bind_rejected")


__all__ = [
    "LOCAL_DEV_PATH",
    "NOT_PRODUCTION_NOTICE",
    "PRODUCTION_QUERY_PATH",
    "LocalDevClosedError",
    "admit_local_request",
    "assert_loopback_bind",
    "named_aircraft_id",
    "named_aircraft_ids",
    "run_local_dev_copilot",
]
