"""Stage 12 Decision readiness bridge.

Inspects one original retained Decision invocation and stops where the
existing target resolver stops. A matching aircraft id is an observation.
It is not target authority.

Native entry, used only when the resolver has already issued one:

``DecisionSpecialist.run(request: DecisionSpecialistRequest, runtime: DecisionToolsRuntime) -> DecisionSpecialistRunResult``

``DecisionSpecialistRequest`` carries ``user_text``, ``mode``, ``aircraft_id``,
``recommendation_id``, and ``request_id``. ``DecisionToolsRuntime`` carries
``tables``, ``now_epoch``, ``query_timestamp_utc``, ``correlation_id``, and
``context_builder``. This module does not construct either object.
``resolve_master_decision_target`` still returns ``decision_request=None``
because ``HOST_PROOF_ISSUER`` is ``unavailable``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from wilvor_ai.contracts import (
    PROVENANCE_TOKEN_MAX_LENGTH,
    ContractValidationError,
)
from wilvor_ai.decision_contracts import RiskPresence
from wilvor_ai.master_authorized_scheduler_adapter import PRODUCTION_DISPATCH_ENABLED
from wilvor_ai.master_contracts import (
    MasterCallsignObservation,
    MasterPopulationObservation,
    MasterProductionAuthority,
    MasterSpecialist,
    MasterTypedIdObservation,
)
from wilvor_ai.master_decision_execution_readiness import (
    MasterDecisionExecutionReadiness,
    assess_master_decision_execution_readiness,
)
from wilvor_ai.master_decision_target_resolver import (
    HOST_PROOF_ISSUER,
    MAX_DECISION_STEPS as RESOLVER_MAX_DECISION_STEPS,
    REQUIRED_HOST_PROOFS,
    DecisionResolutionDefect,
    FakeDecisionReadCatalog,
    MasterDecisionTargetResolution,
    RiskRecordObservation,
    resolve_master_decision_target,
)
from wilvor_ai.master_evidence_admission import MasterSourceAuthenticity
from wilvor_ai.master_execution_ledger import (
    MasterExecutionLedger,
    MasterExecutionLedgerEnvelope,
    MasterExecutionLedgerRejection,
    MasterExecutionLedgerState,
)
from wilvor_ai.master_parallel_contracts import MasterParallelContractBundle
from wilvor_ai.master_planning_session import (
    MasterPlanningSessionRecord,
    MasterPlanningSessionRegistry,
)
from wilvor_ai.master_routing import (
    MAX_DECISION_STEPS,
    MasterInvocationAuthorization,
    MasterRequestCoverage,
    MasterRouteExecutionAuthority,
    MasterRoutePlan,
)
from wilvor_ai.master_specialist_adapters import describe_planned_adapters
from wilvor_ai.sprint4_decision_live import (
    ABSENT_RECOMMENDATION_IS_MONITOR,
    ABSENT_RISK_IS_LOW_RISK,
    OPERATIONAL_DIRECTIVES_ENABLED,
    PRODUCTION_DECISION_LIVE_AWS_ENABLED,
)


STAGE12_DECISION_READINESS_BRIDGE_SCHEMA_VERSION = (
    "wilvor.ai.stage12.decision_readiness_bridge.v1"
)

STAGE12_DECISION_TRUSTED_TARGET_ISSUANCE_AVAILABLE = False
STAGE12_DECISION_NATIVE_RUN_ENABLED = False
STAGE12_DECISION_PRODUCTION_DISPATCH_ENABLED = False

EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS = (
    "HOST_PROOF_ISSUER_MUST_BE_TRUSTED_APPLICATION_EXECUTION_HOST",
    "SOURCE_CURRENTNESS",
    "ALLOWED_TARGET_POPULATION",
    "SEPARATE_PERSISTED_RECOMMENDATION_AUTHORIZATION",
    "RESOLVER_DECISION_REQUEST_MUST_BE_DECISION_SPECIALIST_REQUEST",
    "NATIVE_REQUEST_BUILT_BY_RESOLVER",
    "TRUSTED_TARGET_ISSUED_BY_RESOLVER",
    "DECISION_SPECIALIST_RUN_WITH_ISSUED_REQUEST_AND_DECISION_TOOLS_RUNTIME",
    "MAX_DECISION_STEPS_REMAINS_ONE",
    "MATCHING_AIRCRAFT_ID_IS_NOT_AUTHORITY",
    "LEDGER_FENCE_IS_NOT_TARGET_AUTHORITY",
    "PRODUCTION_DECISION_DISPATCH_STAYS_DENIED",
)

_AIRCRAFT_FIELDS = frozenset(
    {
        "aircraft_id",
        "typed_aircraft_id",
        "population_aircraft_id",
        "entity_id",
    }
)
_IDENTITY_DEFECTS = frozenset(
    {
        DecisionResolutionDefect.AMBIGUOUS_CALLSIGN,
        DecisionResolutionDefect.AMBIGUOUS_IDENTITY,
        DecisionResolutionDefect.AIRCRAFT_ID_MISMATCH,
    }
)
_RECOMMENDATION_DEFECTS = frozenset(
    {
        DecisionResolutionDefect.CONFLICTING_RECOMMENDATION_ID,
    }
)


class Stage12DecisionBlocker(str, Enum):
    """Why this invocation cannot become a trusted Decision run."""

    TRUSTED_TARGET_ISSUANCE_UNAVAILABLE = "TRUSTED_TARGET_ISSUANCE_UNAVAILABLE"
    HOST_PROOF_ISSUER_UNAVAILABLE = "HOST_PROOF_ISSUER_UNAVAILABLE"
    NATIVE_REQUEST_NOT_ISSUED = "NATIVE_REQUEST_NOT_ISSUED"
    PRODUCTION_DISPATCH_DENIED = "PRODUCTION_DISPATCH_DENIED"
    DECISION_STEP_LIMIT = "DECISION_STEP_LIMIT"
    CONFLICTING_AIRCRAFT_CANDIDATES = "CONFLICTING_AIRCRAFT_CANDIDATES"
    INCOMPLETE_AIRCRAFT_CONTEXT = "INCOMPLETE_AIRCRAFT_CONTEXT"
    MISSING_RISK_EVIDENCE = "MISSING_RISK_EVIDENCE"
    MISSING_RECOMMENDATION_RECORD = "MISSING_RECOMMENDATION_RECORD"
    CONFLICTING_RECOMMENDATION_IDS = "CONFLICTING_RECOMMENDATION_IDS"
    MODEL_SELECTED_AIRCRAFT_REJECTED = "MODEL_SELECTED_AIRCRAFT_REJECTED"
    CALLER_SELECTED_TARGET_REJECTED = "CALLER_SELECTED_TARGET_REJECTED"
    EXPIRED_EXECUTION = "EXPIRED_EXECUTION"
    CANCELED_EXECUTION = "CANCELED_EXECUTION"
    STALE_LEDGER_ATTEMPT = "STALE_LEDGER_ATTEMPT"
    EXECUTION_NOT_STARTED = "EXECUTION_NOT_STARTED"


_BLOCKER_ORDER = tuple(Stage12DecisionBlocker)


def _fail(code: str) -> None:
    raise ContractValidationError(code)


def _closed(value: object, denied: object, code: str) -> None:
    if value is not denied:
        _fail(code)


def _assert_closed_flags() -> None:
    _closed(STAGE12_DECISION_TRUSTED_TARGET_ISSUANCE_AVAILABLE, False, "target_authorization_not_granted")
    _closed(STAGE12_DECISION_NATIVE_RUN_ENABLED, False, "execution_not_granted")
    _closed(STAGE12_DECISION_PRODUCTION_DISPATCH_ENABLED, False, "production_dispatch_disabled")
    _closed(PRODUCTION_DISPATCH_ENABLED, False, "production_dispatch_disabled")
    _closed(PRODUCTION_DECISION_LIVE_AWS_ENABLED, False, "production_dispatch_disabled")
    _closed(ABSENT_RISK_IS_LOW_RISK, False, "absent_risk_is_not_low_risk")
    _closed(ABSENT_RECOMMENDATION_IS_MONITOR, False, "recommendation_not_authorized")
    _closed(OPERATIONAL_DIRECTIVES_ENABLED, False, "operational_advice_not_enabled")
    _closed(HOST_PROOF_ISSUER, "unavailable", "caller_proof_not_host_issued")
    _closed(MAX_DECISION_STEPS, 1, "decision_fanout_not_permitted")
    _closed(RESOLVER_MAX_DECISION_STEPS, 1, "decision_fanout_not_permitted")


def _token(value: object, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(character.isspace() for character in value)
        or len(value) > PROVENANCE_TOKEN_MAX_LENGTH
    ):
        _fail(f"invalid_{field_name}")
    return value


def _utc(value: str, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        _fail(f"invalid_{field_name}")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ContractValidationError(f"invalid_{field_name}") from exc
    return parsed.replace(tzinfo=timezone.utc)


def _ordered(found: list[Stage12DecisionBlocker]) -> tuple[Stage12DecisionBlocker, ...]:
    return tuple(item for item in _BLOCKER_ORDER if item in found)


@dataclass(frozen=True)
class Stage12DecisionLedgerInspection:
    """Read-only fence comparison. A match is not a Decision permit."""

    inspected: bool
    matches_current_attempt: bool
    state: MasterExecutionLedgerState | None
    rejection: MasterExecutionLedgerRejection | None
    deadline_utc: str | None
    observed_at_utc: str
    expired: bool = False
    canceled: bool = False
    stale: bool = False
    current_started_attempt: bool = False
    fence_authorizes_target: bool = False
    specialist_executed: bool = False

    def __post_init__(self) -> None:
        if type(self.inspected) is not bool or type(self.matches_current_attempt) is not bool:
            _fail("invalid_ledger_attempt")
        if self.state is not None and not isinstance(self.state, MasterExecutionLedgerState):
            _fail("invalid_ledger_state")
        if self.rejection is not None and not isinstance(self.rejection, MasterExecutionLedgerRejection):
            _fail("invalid_ledger_attempt")
        _token(self.observed_at_utc, "observed_at_utc")
        if self.deadline_utc is not None:
            _token(self.deadline_utc, "deadline_utc")
        _closed(self.fence_authorizes_target, False, "target_authorization_not_granted")
        _closed(self.specialist_executed, False, "execution_not_granted")
        if not self.inspected:
            _closed(self.matches_current_attempt, False, "invalid_ledger_attempt")
            _closed(self.current_started_attempt, False, "invalid_ledger_attempt")
            _closed(self.expired, False, "invalid_ledger_attempt")
            _closed(self.canceled, False, "invalid_ledger_attempt")
            _closed(self.stale, False, "invalid_ledger_attempt")


@dataclass(frozen=True)
class Stage12DecisionReadinessReport:
    """Blocked Decision integration. Construction cannot issue a target."""

    master_request_id: str
    planning_session_id: str
    step_id: str
    invocation_id: str
    specialist_request_id: str
    correlation_id: str
    application_request_time_utc: str
    observed_at_utc: str
    readiness: MasterDecisionExecutionReadiness
    resolution: MasterDecisionTargetResolution
    blockers: tuple[Stage12DecisionBlocker, ...]
    issuance_reason: str
    candidate_aircraft_ids: tuple[str, ...]
    injected_read_aircraft_ids: tuple[str, ...]
    ledger: Stage12DecisionLedgerInspection
    decision_step_count: int
    requested_decision_invocations: int
    model_selected_aircraft_id: str | None = None
    trusted_target_aircraft_id: str | None = None
    trusted_recommendation_id: str | None = None
    risk_conclusion: None = None
    injected_observed_risk_level: object = None
    diversion_recommended: None = None
    altitude_recommendation: None = None
    landing_recommendation: None = None
    atc_instruction: None = None
    route_recommendation: None = None
    requirements_for_executable_target: tuple[str, ...] = EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS
    requirements_satisfied: tuple[str, ...] = ()
    schema_version: str = STAGE12_DECISION_READINESS_BRIDGE_SCHEMA_VERSION
    decision_request: None = None
    native_request_built: bool = False
    trusted_target_issued: bool = False
    native_run_invoked: bool = False
    specialist_executed: bool = False
    dispatch_permitted: bool = False
    production_dispatch: bool = False
    production_dispatch_denied: bool = True
    matching_aircraft_id_is_target_authority: bool = False
    model_selection_authorizes_target: bool = False
    caller_selection_authorizes_target: bool = False
    ledger_scope_authorizes_target: bool = False
    absent_risk_is_low_risk: bool = False
    recommendation_issued: bool = False
    evaluation_copied_from_request: bool = False
    max_decision_steps: int = MAX_DECISION_STEPS
    source_authenticity: MasterSourceAuthenticity = MasterSourceAuthenticity.NOT_ESTABLISHED
    execution_authority: MasterRouteExecutionAuthority = MasterRouteExecutionAuthority.DENIED
    production_authority: MasterProductionAuthority = MasterProductionAuthority.DENIED
    request_coverage: MasterRequestCoverage = MasterRequestCoverage.NOT_ESTABLISHED
    host_proof_issuer: str = HOST_PROOF_ISSUER

    def __post_init__(self) -> None:
        _assert_closed_flags()
        identities = (
            self.master_request_id,
            self.planning_session_id,
            self.step_id,
            self.invocation_id,
            self.specialist_request_id,
            self.correlation_id,
        )
        if len(set(identities)) != 6 or any(not isinstance(item, str) or not item for item in identities):
            _fail("request_identity_not_distinct")
        _token(self.application_request_time_utc, "application_request_time_utc")
        _token(self.observed_at_utc, "observed_at_utc")
        if not isinstance(self.readiness, MasterDecisionExecutionReadiness):
            _fail("invalid_decision_readiness")
        if not isinstance(self.resolution, MasterDecisionTargetResolution):
            _fail("invalid_decision_target_resolution")
        if self.resolution.readiness is not self.readiness:
            _fail("invocation_binding_mismatch")
        binding = self.readiness.binding
        if (
            binding.master_request_id != self.master_request_id
            or binding.step_id != self.step_id
            or binding.invocation_id != self.invocation_id
            or binding.specialist_request_id != self.specialist_request_id
            or binding.correlation_id != self.correlation_id
        ):
            _fail("invocation_binding_mismatch")
        if self.blockers != _ordered(list(self.blockers)):
            _fail("invalid_decision_blocker")
        if Stage12DecisionBlocker.TRUSTED_TARGET_ISSUANCE_UNAVAILABLE not in self.blockers:
            _fail("target_authorization_not_granted")
        if not isinstance(self.issuance_reason, str) or "trusted_target_unavailable" not in self.issuance_reason:
            _fail("invalid_decision_resolution")
        if not isinstance(self.candidate_aircraft_ids, tuple) or not isinstance(self.injected_read_aircraft_ids, tuple):
            _fail("invalid_aircraft_id")
        if not isinstance(self.ledger, Stage12DecisionLedgerInspection):
            _fail("invalid_ledger_attempt")
        _closed(self.schema_version, STAGE12_DECISION_READINESS_BRIDGE_SCHEMA_VERSION, "invalid_schema_version")
        _closed(self.decision_request, None, "execution_not_granted")
        _closed(self.resolution.decision_request, None, "execution_not_granted")
        _closed(self.native_request_built, False, "execution_not_granted")
        _closed(self.resolution.native_request_built, False, "execution_not_granted")
        _closed(self.trusted_target_issued, False, "target_authorization_not_granted")
        _closed(self.resolution.trusted_target_issued, False, "target_authorization_not_granted")
        _closed(self.native_run_invoked, False, "execution_not_granted")
        _closed(self.specialist_executed, False, "execution_not_granted")
        _closed(self.dispatch_permitted, False, "execution_not_granted")
        _closed(self.readiness.dispatch_permitted, False, "execution_not_granted")
        _closed(self.resolution.dispatch_permitted, False, "execution_not_granted")
        _closed(self.production_dispatch, False, "production_dispatch_disabled")
        _closed(self.production_dispatch_denied, True, "production_dispatch_disabled")
        _closed(self.matching_aircraft_id_is_target_authority, False, "target_authorization_not_granted")
        _closed(self.model_selection_authorizes_target, False, "model_text_cannot_select_target")
        _closed(self.caller_selection_authorizes_target, False, "target_authorization_not_granted")
        _closed(self.ledger_scope_authorizes_target, False, "target_authorization_not_granted")
        _closed(self.trusted_target_aircraft_id, None, "target_authorization_not_granted")
        _closed(self.trusted_recommendation_id, None, "persisted_evidence_not_authorized")
        _closed(self.risk_conclusion, None, "absent_risk_is_not_low_risk")
        _closed(self.diversion_recommended, None, "operational_advice_not_enabled")
        _closed(self.altitude_recommendation, None, "operational_advice_not_enabled")
        _closed(self.landing_recommendation, None, "operational_advice_not_enabled")
        _closed(self.atc_instruction, None, "operational_advice_not_enabled")
        _closed(self.route_recommendation, None, "operational_advice_not_enabled")
        _closed(self.absent_risk_is_low_risk, False, "absent_risk_is_not_low_risk")
        _closed(self.recommendation_issued, False, "recommendation_not_authorized")
        _closed(self.evaluation_copied_from_request, False, "evaluation_copied_from_request")
        _closed(self.max_decision_steps, MAX_DECISION_STEPS, "decision_fanout_not_permitted")
        _closed(self.decision_step_count, 1, "decision_fanout_not_permitted")
        if type(self.requested_decision_invocations) is not int:
            _fail("invalid_decision_invocation_count")
        if self.requirements_for_executable_target != EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS:
            _fail("invalid_decision_requirements")
        if self.requirements_satisfied != ():
            _fail("target_authorization_not_granted")
        _closed(self.host_proof_issuer, HOST_PROOF_ISSUER, "caller_proof_not_host_issued")
        if self.resolution.host_proofs_required != REQUIRED_HOST_PROOFS or self.resolution.host_proofs_satisfied != ():
            _fail("caller_proof_not_host_issued")
        _closed(
            self.source_authenticity,
            MasterSourceAuthenticity.NOT_ESTABLISHED,
            "source_authenticity_not_established",
        )
        _closed(
            self.execution_authority,
            MasterRouteExecutionAuthority.DENIED,
            "execution_authority_not_granted",
        )
        _closed(
            self.production_authority,
            MasterProductionAuthority.DENIED,
            "production_authority_not_issued",
        )
        _closed(
            self.request_coverage,
            MasterRequestCoverage.NOT_ESTABLISHED,
            "request_coverage_not_established",
        )
        if self.model_selected_aircraft_id is not None:
            _token(self.model_selected_aircraft_id, "aircraft_id")
        if (
            self.injected_observed_risk_level is not None
            and self.resolution.risk_observation is not RiskRecordObservation.PRESENT
        ):
            _fail("absent_risk_is_not_low_risk")
        if self.injected_observed_risk_level is not self.resolution.observed_risk_level:
            _fail("invalid_risk_record")


def _original_invocation(
    plan: MasterRoutePlan,
    invocation: object,
) -> tuple[object, MasterInvocationAuthorization]:
    if isinstance(invocation, str):
        _fail("copied_invocation_identifier")
    if isinstance(invocation, (list, tuple, set, Mapping)) or type(invocation) is not MasterInvocationAuthorization:
        _fail("forged_invocation_rejected")
    for step in plan.steps:
        if step.invocation is invocation:
            return step, invocation
    if any(step.invocation.invocation_id == invocation.invocation_id for step in plan.steps):
        _fail("copied_invocation_identifier")
    _fail("wrong_invocation")
    raise AssertionError("unreachable")


def _candidate_aircraft_ids(readiness: MasterDecisionExecutionReadiness) -> tuple[str, ...]:
    found: list[str] = []
    for item in readiness.materials:
        if not item.available or item.identifier is None or item.field_name not in _AIRCRAFT_FIELDS:
            continue
        if item.identifier not in found:
            found.append(item.identifier)
    for item in readiness.population_observation_aircraft_ids:
        if item not in found:
            found.append(item)
    return tuple(found)


def _matching_rows(catalog: FakeDecisionReadCatalog, aircraft_id: str) -> tuple[object, ...]:
    return tuple(item for item in catalog.aircraft if item.aircraft_id == aircraft_id)


def _context_incomplete(
    candidate_ids: tuple[str, ...],
    catalog: FakeDecisionReadCatalog,
) -> bool:
    if len(candidate_ids) != 1:
        return False
    rows = _matching_rows(catalog, candidate_ids[0])
    if len(rows) != 1:
        return True
    row = rows[0]
    return (
        row.callsign is None
        or row.state_fresh is not True
        or row.population_member is not True
        or row.in_request_scope is not True
    )


def _risk_missing(
    candidate_ids: tuple[str, ...],
    catalog: FakeDecisionReadCatalog,
    resolution: MasterDecisionTargetResolution,
) -> bool:
    if (
        DecisionResolutionDefect.MISSING_RISK_RECORD in resolution.defects
        or resolution.risk_observation is RiskRecordObservation.MISSING
    ):
        return True
    if len(candidate_ids) != 1:
        return False
    rows = _matching_rows(catalog, candidate_ids[0])
    if len(rows) != 1:
        return False
    risk = rows[0].risk
    return risk is None or risk.presence is RiskPresence.ABSENT


def _recommendation_missing(
    *,
    needs_persisted_evidence: bool,
    expected_recommendation_id: str | None,
    candidate_ids: tuple[str, ...],
    catalog: FakeDecisionReadCatalog,
) -> bool:
    if len(candidate_ids) != 1:
        return needs_persisted_evidence
    rows = _matching_rows(catalog, candidate_ids[0])
    recorded: tuple[str, ...] = ()
    if len(rows) == 1:
        recorded = rows[0].recommendation_ids
    if needs_persisted_evidence and not recorded:
        return True
    if expected_recommendation_id is not None and expected_recommendation_id not in recorded:
        return True
    return False


def _issuance_reason(
    resolution: MasterDecisionTargetResolution,
    blockers: tuple[Stage12DecisionBlocker, ...],
) -> str:
    defects = ",".join(item.value for item in resolution.defects) or "none"
    blocker_text = ",".join(item.value for item in blockers)
    return (
        "trusted_target_unavailable;"
        f"issuer={resolution.host_proof_issuer};"
        f"status={resolution.status.value};"
        f"defects={defects};"
        "decision_request=None;"
        "native_request_built=False;"
        "trusted_target_issued=False;"
        f"blockers={blocker_text}"
    )


def _native_run_authorized(resolution: MasterDecisionTargetResolution) -> bool:
    """True only for a resolver-issued request with every host proof.

    The current resolver types ``decision_request`` as ``None`` and forces
    ``trusted_target_issued`` false. This predicate stays false until that
    constructor changes. Callers cannot satisfy it by passing an aircraft id.
    """

    if resolution.decision_request is None or resolution.trusted_target_issued is not True:
        return False
    if resolution.native_request_built is not True or resolution.dispatch_permitted is not True:
        return False
    if resolution.execution_eligible is not True or resolution.current_authorized_target_available is not True:
        return False
    if resolution.host_proof_issuer == HOST_PROOF_ISSUER or resolution.host_proofs_satisfied != REQUIRED_HOST_PROOFS:
        return False
    from wilvor_ai.decision_specialist_runtime_contracts import DecisionSpecialistRequest

    return isinstance(resolution.decision_request, DecisionSpecialistRequest)


def _run_native_if_authorized(
    resolution: MasterDecisionTargetResolution,
    runtime: object,
    specialist: object,
) -> None:
    """Refuse the native call while the resolver has not issued a request.

    ``runtime`` and ``specialist`` are accepted so a caller cannot smuggle a
    run through an unused argument. They are not invoked. A true authority
    predicate would still be a resolver change this bridge does not paper over.
    """

    del runtime, specialist
    if _native_run_authorized(resolution):
        _fail("execution_not_granted")


def _inspect_ledger(
    *,
    plan_identity: tuple[str, str, str, str, str],
    ledger: object,
    ledger_envelope: object,
    attempt_owner_id: object,
    attempt_token: object,
    fence_epoch: object,
    grant_nonce: object,
    observed_at_utc: str,
) -> tuple[Stage12DecisionLedgerInspection, list[Stage12DecisionBlocker]]:
    presented = (
        ledger,
        ledger_envelope,
        attempt_owner_id,
        attempt_token,
        fence_epoch,
        grant_nonce,
    )
    if all(item is None for item in presented):
        return (
            Stage12DecisionLedgerInspection(
                inspected=False,
                matches_current_attempt=False,
                state=None,
                rejection=None,
                deadline_utc=None,
                observed_at_utc=observed_at_utc,
            ),
            [],
        )
    if any(item is None for item in presented):
        _fail("invalid_ledger_attempt")
    if type(ledger) is not MasterExecutionLedger or type(ledger_envelope) is not MasterExecutionLedgerEnvelope:
        _fail("invalid_ledger_attempt")
    master_request_id, planning_session_id, step_id, invocation_id, correlation_id = plan_identity
    if (
        ledger_envelope.master_request_id != master_request_id
        or ledger_envelope.planning_session_id != planning_session_id
        or ledger_envelope.step_id != step_id
        or ledger_envelope.invocation_id != invocation_id
        or ledger_envelope.correlation_id != correlation_id
        or ledger_envelope.specialist is not MasterSpecialist.DECISION
    ):
        _fail("request_identity_mismatch")
    owner = _token(attempt_owner_id, "owner_id")
    token = _token(attempt_token, "attempt_token")
    nonce = _token(grant_nonce, "grant_nonce")
    if type(fence_epoch) is not int:
        _fail("invalid_fence_epoch")
    observed = _utc(observed_at_utc, "observed_at_utc")
    deadline = _utc(ledger_envelope.deadline_utc, "deadline_utc")
    check = ledger.fenced_attempt_matches(
        ledger_envelope,
        owner_id=owner,
        attempt_token=token,
        fence_epoch=fence_epoch,
        grant_nonce=nonce,
    )
    expired = observed >= deadline
    canceled = check.state is MasterExecutionLedgerState.CANCELLED
    stale = check.matches_current_attempt is not True
    current = (
        check.matches_current_attempt is True
        and check.state is MasterExecutionLedgerState.STARTED
        and expired is False
        and canceled is False
    )
    blockers: list[Stage12DecisionBlocker] = []
    if expired:
        blockers.append(Stage12DecisionBlocker.EXPIRED_EXECUTION)
    if canceled:
        blockers.append(Stage12DecisionBlocker.CANCELED_EXECUTION)
    if stale:
        blockers.append(Stage12DecisionBlocker.STALE_LEDGER_ATTEMPT)
    elif check.state is MasterExecutionLedgerState.RESERVED:
        blockers.append(Stage12DecisionBlocker.EXECUTION_NOT_STARTED)
    inspection = Stage12DecisionLedgerInspection(
        inspected=True,
        matches_current_attempt=check.matches_current_attempt is True,
        state=check.state,
        rejection=check.rejection,
        deadline_utc=ledger_envelope.deadline_utc,
        observed_at_utc=observed_at_utc,
        expired=expired,
        canceled=canceled,
        stale=stale,
        current_started_attempt=current,
    )
    return inspection, blockers


def assess_stage12_decision_readiness(
    registry: MasterPlanningSessionRegistry,
    record: MasterPlanningSessionRecord,
    plan: object,
    invocation: object,
    catalog: FakeDecisionReadCatalog,
    *,
    now_utc: str,
    typed_aircraft_observations: tuple[MasterTypedIdObservation, ...] = (),
    callsign_observations: tuple[MasterCallsignObservation, ...] = (),
    discoveries: tuple[object, ...] = (),
    entity_hints: tuple[object, ...] = (),
    population_observations: tuple[MasterPopulationObservation, ...] = (),
    earlier_result_recommendation_ids: tuple[str, ...] = (),
    ledger: MasterExecutionLedger | None = None,
    ledger_envelope: MasterExecutionLedgerEnvelope | None = None,
    attempt_owner_id: str | None = None,
    attempt_token: str | None = None,
    fence_epoch: int | None = None,
    grant_nonce: str | None = None,
    model_selected_aircraft_id: str | None = None,
    caller_target: object = None,
    requested_decision_invocations: int = 1,
    production_dispatch: bool = False,
    specialist: object = None,
    runtime: object = None,
    supplied_evidence: object = None,
    trusted_target: object = None,
    risk_level: object = None,
    authenticated_principal: object = None,
    absent_risk_is_low_risk: bool = False,
    risk_recorded: bool = False,
    model_text_selects_target: bool = False,
    dispatch_permitted: bool = False,
    trusted_target_issued: bool = False,
    decision_request: object = None,
    native_request_built: bool = False,
) -> Stage12DecisionReadinessReport:
    """Assess one retained Decision step. Does not issue a trusted target.

    The native call stays closed. ``_native_run_authorized`` requires the
    resolver's own request object and the three host proofs. A model-selected
    aircraft id cannot open it, and this function does not construct a request.
    """

    _assert_closed_flags()
    if production_dispatch is not False:
        _fail("production_dispatch_disabled")
    if type(registry) is not MasterPlanningSessionRegistry:
        _fail("invalid_session")
    if type(record) is not MasterPlanningSessionRecord:
        _fail("invalid_session")
    if not isinstance(catalog, FakeDecisionReadCatalog):
        _fail("invalid_decision_read")
    if type(requested_decision_invocations) is not int:
        _fail("invalid_decision_invocation_count")
    if model_selected_aircraft_id is not None:
        _token(model_selected_aircraft_id, "aircraft_id")
    observed_at_utc = _token(now_utc, "observed_at_utc")
    _utc(observed_at_utc, "observed_at_utc")
    retained_plan = registry.require_retained_plan(record, plan)
    step, retained_invocation = _original_invocation(retained_plan, invocation)
    retained_members = registry.retained_plan_invocations(record)
    if not any(item is retained_invocation for item in retained_members):
        _fail("invocation_not_retained")
    if retained_invocation.specialist is not MasterSpecialist.DECISION:
        _fail("specialist_mismatch")
    decision_steps = tuple(
        item for item in retained_plan.steps if item.invocation.specialist is MasterSpecialist.DECISION
    )
    if len(decision_steps) != 1 or decision_steps[0] is not step:
        _fail("decision_fanout_not_permitted")
    if retained_invocation.specialist_request_id is None:
        _fail("specialist_request_id_required")
    context = registry.context_for(record)
    if (
        context.master_request_id != retained_invocation.master_request_id
        or context.correlation_id != retained_invocation.correlation_id
        or context.application_request_time_utc != retained_invocation.application_request_time_utc
    ):
        _fail("request_identity_mismatch")
    identities = (
        retained_invocation.master_request_id,
        record.session_id,
        step.step_id,
        retained_invocation.invocation_id,
        retained_invocation.specialist_request_id,
        retained_invocation.correlation_id,
    )
    if len(set(identities)) != 6:
        _fail("request_identity_not_distinct")
    bundle = MasterParallelContractBundle(
        context=context,
        plan=retained_plan,
        evidence_inputs=(),
    )
    described = describe_planned_adapters(bundle)
    matches = tuple(item for item in described.descriptors if item.step_id == step.step_id)
    if len(matches) != 1:
        _fail("invocation_not_in_plan")
    readiness = assess_master_decision_execution_readiness(
        bundle,
        matches[0],
        typed_aircraft_observations,
        callsign_observations,
        discoveries,  # type: ignore[arg-type]
        entity_hints,  # type: ignore[arg-type]
        population_observations,
        earlier_result_recommendation_ids,
        supplied_evidence=supplied_evidence,
        trusted_target=trusted_target,
        risk_level=risk_level,
        authenticated_principal=authenticated_principal,
        absent_risk_is_low_risk=absent_risk_is_low_risk,
        risk_recorded=risk_recorded,
        model_text_selects_target=model_text_selects_target,
        dispatch_permitted=dispatch_permitted,
        trusted_decision_target_available=trusted_target_issued,
        decision_target_trusted=trusted_target_issued,
        target_authorization_granted=trusted_target_issued,
    )
    resolver_caller_target = caller_target if caller_target is not None else model_selected_aircraft_id
    resolution = resolve_master_decision_target(
        readiness,
        catalog,
        caller_target=resolver_caller_target,
        requested_decision_invocations=requested_decision_invocations,
        supplied_evidence=supplied_evidence,
        trusted_target=trusted_target,
        risk_level=risk_level,
        authenticated_principal=authenticated_principal,
        absent_risk_is_low_risk=absent_risk_is_low_risk,
        risk_recorded=risk_recorded,
        dispatch_permitted=dispatch_permitted,
        trusted_target_issued=trusted_target_issued,
        decision_request=decision_request,
        native_request_built=native_request_built,
    )
    if resolution.decision_request is not None or resolution.trusted_target_issued is not False:
        _fail("execution_not_granted")
    candidate_ids = _candidate_aircraft_ids(readiness)
    blockers: list[Stage12DecisionBlocker] = [
        Stage12DecisionBlocker.TRUSTED_TARGET_ISSUANCE_UNAVAILABLE,
        Stage12DecisionBlocker.HOST_PROOF_ISSUER_UNAVAILABLE,
        Stage12DecisionBlocker.NATIVE_REQUEST_NOT_ISSUED,
        Stage12DecisionBlocker.PRODUCTION_DISPATCH_DENIED,
    ]
    if requested_decision_invocations != 1:
        blockers.append(Stage12DecisionBlocker.DECISION_STEP_LIMIT)
    if len(candidate_ids) > 1 or _IDENTITY_DEFECTS.intersection(resolution.defects):
        blockers.append(Stage12DecisionBlocker.CONFLICTING_AIRCRAFT_CANDIDATES)
    if _context_incomplete(candidate_ids, catalog):
        blockers.append(Stage12DecisionBlocker.INCOMPLETE_AIRCRAFT_CONTEXT)
    if _risk_missing(candidate_ids, catalog, resolution):
        blockers.append(Stage12DecisionBlocker.MISSING_RISK_EVIDENCE)
    if _recommendation_missing(
        needs_persisted_evidence=step.needs_persisted_evidence,
        expected_recommendation_id=retained_invocation.expected_recommendation_id,
        candidate_ids=candidate_ids,
        catalog=catalog,
    ):
        blockers.append(Stage12DecisionBlocker.MISSING_RECOMMENDATION_RECORD)
    if _RECOMMENDATION_DEFECTS.intersection(resolution.defects):
        blockers.append(Stage12DecisionBlocker.CONFLICTING_RECOMMENDATION_IDS)
    if model_selected_aircraft_id is not None:
        blockers.append(Stage12DecisionBlocker.MODEL_SELECTED_AIRCRAFT_REJECTED)
    if caller_target is not None:
        blockers.append(Stage12DecisionBlocker.CALLER_SELECTED_TARGET_REJECTED)
    ledger_inspection, ledger_blockers = _inspect_ledger(
        plan_identity=(
            retained_invocation.master_request_id,
            record.session_id,
            step.step_id,
            retained_invocation.invocation_id,
            retained_invocation.correlation_id,
        ),
        ledger=ledger,
        ledger_envelope=ledger_envelope,
        attempt_owner_id=attempt_owner_id,
        attempt_token=attempt_token,
        fence_epoch=fence_epoch,
        grant_nonce=grant_nonce,
        observed_at_utc=observed_at_utc,
    )
    blockers.extend(ledger_blockers)
    ordered = _ordered(blockers)
    _run_native_if_authorized(resolution, runtime, specialist)
    return Stage12DecisionReadinessReport(
        master_request_id=retained_invocation.master_request_id,
        planning_session_id=record.session_id,
        step_id=step.step_id,
        invocation_id=retained_invocation.invocation_id,
        specialist_request_id=retained_invocation.specialist_request_id,
        correlation_id=retained_invocation.correlation_id,
        application_request_time_utc=retained_invocation.application_request_time_utc or "",
        observed_at_utc=observed_at_utc,
        readiness=readiness,
        resolution=resolution,
        blockers=ordered,
        issuance_reason=_issuance_reason(resolution, ordered),
        candidate_aircraft_ids=candidate_ids,
        injected_read_aircraft_ids=tuple(item.aircraft_id for item in catalog.aircraft),
        ledger=ledger_inspection,
        decision_step_count=1,
        requested_decision_invocations=requested_decision_invocations,
        model_selected_aircraft_id=model_selected_aircraft_id,
        injected_observed_risk_level=resolution.observed_risk_level,
    )


__all__ = [
    "EXECUTABLE_TRUSTED_TARGET_REQUIREMENTS",
    "STAGE12_DECISION_NATIVE_RUN_ENABLED",
    "STAGE12_DECISION_PRODUCTION_DISPATCH_ENABLED",
    "STAGE12_DECISION_READINESS_BRIDGE_SCHEMA_VERSION",
    "STAGE12_DECISION_TRUSTED_TARGET_ISSUANCE_AVAILABLE",
    "Stage12DecisionBlocker",
    "Stage12DecisionLedgerInspection",
    "Stage12DecisionReadinessReport",
    "assess_stage12_decision_readiness",
]
