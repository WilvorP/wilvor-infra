"""Step 31 population contract and deterministic selection.

The default path applies the budget to records already in memory. A caller
may supply a read port. That port is asked for a record only after its
admission check succeeds and a budget slot has been reserved. This module
does not import readers, call query_all, or open AWS.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.step31_budget import (
    STEP31_OPERATION_LIMIT,
    Step31Operation,
    Step31OperationBudget,
)
from wilvor_ai.step31_region_selection import (
    RegionSelectionState,
    select_user_region,
)
from wilvor_operational.geometry import SpatialStatus


STEP31_POPULATION_SCHEMA = "wilvor.ai.step31.region_population.v1"
_UTC = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$"
)
_HAZARD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:#-]{0,255}$")
_ENCOUNTER_ID = _HAZARD_ID
_AIRCRAFT_ID = re.compile(r"^[a-z0-9]{4,32}$")

UNKNOWN_POPULATION_LIMITATION = (
    "The returned rows are an observed subset. Hazard pages, coordinate pages, "
    "and encounter pages can stop before the matching population is exhausted."
)
AIRCRAFT_LOCATION_LIMITATION = (
    "A SIGMET overlapping the selected state does not establish that an "
    "associated aircraft is inside that state."
)
INTERSECTION_LIMITATION = (
    "An encounter row does not establish a geometric intersection between "
    "the aircraft and the hazard."
)


class Step31Currentness(str, Enum):
    CURRENT = "CURRENT"
    NOT_CURRENT = "NOT_CURRENT"
    NOT_EVALUATED = "NOT_EVALUATED"


class Step31VersionRelationship(str, Enum):
    VERSION_MATCHED = "VERSION_MATCHED"
    VERSION_MISMATCH = "VERSION_MISMATCH"
    SOURCE_VERSION_MISSING = "SOURCE_VERSION_MISSING"
    HAZARD_MISSING = "HAZARD_MISSING"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    NOT_EVALUATED = "NOT_EVALUATED"


class CoordinateCoverage(str, Enum):
    COMPLETE = "COMPLETE"
    TRUNCATED = "TRUNCATED"
    EMPTY = "EMPTY"
    MALFORMED = "MALFORMED"
    NOT_READ = "NOT_READ"


class AircraftRetrievalState(str, Enum):
    PRESENT = "PRESENT"
    MISSING = "MISSING"


class AircraftLocationStatus(str, Enum):
    NOT_ESTABLISHED = "NOT_ESTABLISHED"


class AircraftHazardIntersection(str, Enum):
    NOT_EVALUATED = "NOT_EVALUATED"


def admit_region_overlap(
    coverage: CoordinateCoverage,
    evaluator_status: SpatialStatus | None,
) -> SpatialStatus:
    """Keep a region-overlap result only for a complete coordinate set."""

    if coverage is not CoordinateCoverage.COMPLETE:
        return SpatialStatus.UNEVALUATED
    if evaluator_status is SpatialStatus.INTERSECTS:
        return SpatialStatus.INTERSECTS
    if evaluator_status is SpatialStatus.DOES_NOT_INTERSECT:
        return SpatialStatus.DOES_NOT_INTERSECT
    return SpatialStatus.UNEVALUATED


def version_relationship(
    encounter_version: str | None,
    selected_version: str | None,
) -> Step31VersionRelationship:
    if not encounter_version or not selected_version:
        return Step31VersionRelationship.SOURCE_VERSION_MISSING
    if encounter_version == selected_version:
        return Step31VersionRelationship.VERSION_MATCHED
    return Step31VersionRelationship.VERSION_MISMATCH


def sort_hazard_ids(hazard_ids: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(sorted(dict.fromkeys(hazard_ids)))


def sort_encounter_ids(encounter_ids: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(sorted(dict.fromkeys(encounter_ids)))


def normalize_aircraft_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    token = value.strip().lower()
    if _AIRCRAFT_ID.fullmatch(token) is None:
        return None
    return token


def sort_aircraft_ids(aircraft_ids: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    normalized = [item for item in (normalize_aircraft_id(value) for value in aircraft_ids) if item]
    return tuple(sorted(dict.fromkeys(normalized)))


@dataclass(frozen=True)
class HazardPageRow:
    hazard_id: str
    product_type: str
    index_source_version: str | None


@dataclass(frozen=True)
class ParentObservation:
    hazard_id: str
    source_version: str | None
    product_type: str | None
    current: bool


@dataclass(frozen=True)
class CoordinateEvidence:
    coverage: CoordinateCoverage
    evaluator_status: SpatialStatus | None = None


@dataclass(frozen=True)
class EncounterRow:
    encounter_id: str
    hazard_id: str
    aircraft_id: str | None
    source_version: str | None


@dataclass(frozen=True)
class EncounterPage:
    rows: tuple[EncounterRow, ...]
    truncated: bool


@dataclass(frozen=True)
class AircraftObservationInput:
    found: bool
    callsign: str | None = None
    observed_at_utc: str | None = None


@dataclass(frozen=True)
class Step31HazardObservation:
    hazard_id: str
    product_type: str | None
    selected_source_version: str | None
    observed_source_version: str | None
    currentness: Step31Currentness
    overlap: SpatialStatus
    coordinate_coverage: CoordinateCoverage
    version_relationship: Step31VersionRelationship


@dataclass(frozen=True)
class Step31EncounterObservation:
    encounter_id: str
    hazard_id: str
    aircraft_id: str | None
    encounter_source_version: str | None
    version_relationship: Step31VersionRelationship
    operational_evaluation: AircraftHazardIntersection


@dataclass(frozen=True)
class Step31AircraftObservation:
    aircraft_id: str
    callsign: str | None
    observed_at_utc: str | None
    retrieval: AircraftRetrievalState
    location_in_region: AircraftLocationStatus


@dataclass(frozen=True)
class Step31PopulationResult:
    schema_version: str
    user_text: str
    region_code: str | None
    region_state: RegionSelectionState
    evaluation_time_utc: str
    hazards: tuple[Step31HazardObservation, ...]
    encounters: tuple[Step31EncounterObservation, ...]
    aircraft: tuple[Step31AircraftObservation, ...]
    hazard_page_truncated: bool
    coordinate_page_truncated: bool
    encounter_page_truncated: bool
    budget_exhausted: bool
    operations_attempted: int
    operations_remaining: int
    omitted_hazard_ids: tuple[str, ...]
    omitted_aircraft_ids: tuple[str, ...]
    unknown_population: bool
    aircraft_location_status: AircraftLocationStatus
    aircraft_hazard_intersection: AircraftHazardIntersection
    verified_zero_minted: bool
    limitations: tuple[str, ...]
    model_selectors_ignored: bool

    def __post_init__(self) -> None:
        if self.schema_version != STEP31_POPULATION_SCHEMA:
            raise ContractValidationError("invalid_step31_schema")
        if _UTC.fullmatch(self.evaluation_time_utc) is None:
            raise ContractValidationError("invalid_step31_evaluation_time")
        if self.unknown_population is not True:
            raise ContractValidationError("step31_population_is_not_complete")
        if self.verified_zero_minted is not False:
            raise ContractValidationError("step31_verified_zero_rejected")
        if self.aircraft_location_status is not AircraftLocationStatus.NOT_ESTABLISHED:
            raise ContractValidationError("aircraft_location_not_established")
        if self.aircraft_hazard_intersection is not AircraftHazardIntersection.NOT_EVALUATED:
            raise ContractValidationError("aircraft_hazard_intersection_not_evaluated")
        if self.operations_attempted < 0 or self.operations_attempted > STEP31_OPERATION_LIMIT:
            raise ContractValidationError("step31_operation_count_out_of_range")
        if self.operations_remaining != STEP31_OPERATION_LIMIT - self.operations_attempted:
            raise ContractValidationError("step31_operation_remaining_mismatch")
        for hazard in self.hazards:
            if (
                hazard.coordinate_coverage is not CoordinateCoverage.COMPLETE
                and hazard.overlap is not SpatialStatus.UNEVALUATED
            ):
                raise ContractValidationError("truncated_geometry_is_not_overlap")
            if hazard.overlap not in (
                SpatialStatus.INTERSECTS,
                SpatialStatus.DOES_NOT_INTERSECT,
                SpatialStatus.UNEVALUATED,
            ):
                raise ContractValidationError("invalid_region_overlap")
        for aircraft in self.aircraft:
            if aircraft.location_in_region is not AircraftLocationStatus.NOT_ESTABLISHED:
                raise ContractValidationError("aircraft_location_not_established")
        for encounter in self.encounters:
            if encounter.operational_evaluation is not AircraftHazardIntersection.NOT_EVALUATED:
                raise ContractValidationError("aircraft_hazard_intersection_not_evaluated")
        hazard_ids = [item.hazard_id for item in self.hazards]
        if list(hazard_ids) != sorted(hazard_ids):
            raise ContractValidationError("hazard_order_not_deterministic")
        encounter_ids = [item.encounter_id for item in self.encounters]
        if list(encounter_ids) != sorted(encounter_ids) or len(encounter_ids) != len(set(encounter_ids)):
            raise ContractValidationError("encounter_order_not_deterministic")
        aircraft_ids = [item.aircraft_id for item in self.aircraft]
        if list(aircraft_ids) != sorted(aircraft_ids) or len(aircraft_ids) != len(set(aircraft_ids)):
            raise ContractValidationError("aircraft_order_not_deterministic")


class _FixtureReads:
    """In-memory records. Admission always succeeds and no I/O occurs."""

    def __init__(
        self,
        *,
        hazard_page: tuple[HazardPageRow, ...],
        hazard_page_truncated: bool,
        parents: Mapping[str, ParentObservation | None],
        coordinates: Mapping[str, CoordinateEvidence],
        encounters: Mapping[str, EncounterPage],
        aircraft: Mapping[str, AircraftObservationInput | None],
    ) -> None:
        self._hazard_page = hazard_page
        self._truncated = hazard_page_truncated
        self._parents = parents
        self._coordinates = coordinates
        self._encounters = encounters
        self._aircraft = aircraft

    def consume_notes(self) -> tuple[str, ...]:
        return ()

    def admit_hazard_page(self, region: object) -> bool:
        del region
        return True

    def admit_parent(self, hazard_id: str) -> bool:
        del hazard_id
        return True

    def admit_coordinates(self, hazard_id: str, source_version: str) -> bool:
        del hazard_id, source_version
        return True

    def admit_encounters(self, hazard_id: str) -> bool:
        del hazard_id
        return True

    def admit_aircraft(self, aircraft_id: str) -> bool:
        del aircraft_id
        return True

    def note_trusted(self, hazard_id: str) -> None:
        del hazard_id

    def note_aircraft(self, aircraft_id: str) -> None:
        del aircraft_id

    def load_hazard_page(self) -> tuple[tuple[HazardPageRow, ...], bool]:
        return self._hazard_page, self._truncated

    def load_parent(self, hazard_id: str) -> ParentObservation | None:
        return self._parents.get(hazard_id)

    def load_coordinates(self, hazard_id: str, source_version: str) -> CoordinateEvidence:
        del source_version
        return self._coordinates.get(hazard_id) or CoordinateEvidence(CoordinateCoverage.EMPTY)

    def load_encounters(self, hazard_id: str) -> EncounterPage:
        return self._encounters.get(hazard_id) or EncounterPage((), False)

    def load_aircraft(self, aircraft_id: str) -> AircraftObservationInput | None:
        return self._aircraft.get(aircraft_id)


def investigate_population(
    user_text: str,
    *,
    evaluation_time_utc: str,
    hazard_page: tuple[HazardPageRow, ...] = (),
    hazard_page_truncated: bool = False,
    parents: Mapping[str, ParentObservation | None] | None = None,
    coordinates: Mapping[str, CoordinateEvidence] | None = None,
    encounters: Mapping[str, EncounterPage] | None = None,
    aircraft: Mapping[str, AircraftObservationInput | None] | None = None,
    model_region_hint: str | None = None,
    model_hazard_ids: tuple[str, ...] = (),
    model_aircraft_ids: tuple[str, ...] = (),
    budget: Step31OperationBudget | None = None,
    reads: object | None = None,
) -> Step31PopulationResult:
    """Apply the trusted chain. Fixture records are the default read port."""

    ledger = budget if budget is not None else Step31OperationBudget()
    region = select_user_region(user_text, model_region_hint=model_region_hint)
    if reads is None:
        reads = _FixtureReads(
            hazard_page=tuple(hazard_page),
            hazard_page_truncated=hazard_page_truncated,
            parents=parents or {},
            coordinates=coordinates or {},
            encounters=encounters or {},
            aircraft=aircraft or {},
        )
    model_ignored = bool(model_region_hint) or bool(model_hazard_ids) or bool(model_aircraft_ids)
    limitations = [UNKNOWN_POPULATION_LIMITATION, AIRCRAFT_LOCATION_LIMITATION, INTERSECTION_LIMITATION]
    if model_ignored:
        limitations.append("MODEL_SELECTOR_IGNORED")

    if region.state is not RegionSelectionState.RESOLVED:
        if region.state is RegionSelectionState.AMBIGUOUS:
            limitations.append("REGION_AMBIGUOUS")
        elif region.state is RegionSelectionState.CITY_EXPRESSION:
            limitations.append("CITY_EXPRESSION")
        else:
            limitations.append("REGION_UNRESOLVED")
        return _result(
            region_user_text=user_text,
            region_code=None,
            region_state=region.state,
            evaluation_time_utc=evaluation_time_utc,
            hazards=(),
            encounters=(),
            aircraft=(),
            hazard_page_truncated=False,
            coordinate_page_truncated=False,
            encounter_page_truncated=False,
            budget=ledger,
            omitted_hazards=(),
            omitted_aircraft=(),
            limitations=tuple(limitations),
            model_selectors_ignored=model_ignored,
        )

    if not reads.admit_hazard_page(region):
        limitations.extend(reads.consume_notes())
        return _result(
            region_user_text=user_text,
            region_code=region.region_code,
            region_state=region.state,
            evaluation_time_utc=evaluation_time_utc,
            hazards=(),
            encounters=(),
            aircraft=(),
            hazard_page_truncated=False,
            coordinate_page_truncated=False,
            encounter_page_truncated=False,
            budget=ledger,
            omitted_hazards=(),
            omitted_aircraft=(),
            limitations=tuple(limitations),
            model_selectors_ignored=model_ignored,
        )

    if not ledger.authorize(Step31Operation.QUERY):
        limitations.append("BUDGET_EXHAUSTED")
        return _result(
            region_user_text=user_text,
            region_code=region.region_code,
            region_state=region.state,
            evaluation_time_utc=evaluation_time_utc,
            hazards=(),
            encounters=(),
            aircraft=(),
            hazard_page_truncated=False,
            coordinate_page_truncated=False,
            encounter_page_truncated=False,
            budget=ledger,
            omitted_hazards=(),
            omitted_aircraft=(),
            limitations=tuple(limitations),
            model_selectors_ignored=model_ignored,
        )

    try:
        hazard_page, hazard_page_truncated = reads.load_hazard_page()
    except Exception:
        limitations.append("READ_FAILED")
        hazard_page, hazard_page_truncated = (), False

    if any(not _valid_id(row.hazard_id) for row in hazard_page):
        limitations.append("MALFORMED_IDENTIFIER")
    sigmets = [
        row
        for row in hazard_page
        if _valid_id(row.hazard_id) and row.product_type.strip().upper() == "SIGMET"
    ]
    ordered_ids = sort_hazard_ids(tuple(row.hazard_id for row in sigmets))
    by_id = {row.hazard_id: row for row in sigmets}
    hazard_observations: list[Step31HazardObservation] = []
    omitted_hazards: list[str] = []
    coordinate_truncated = False
    encounter_observations: list[Step31EncounterObservation] = []
    aircraft_observations: list[Step31AircraftObservation] = []
    omitted_aircraft: list[str] = []
    seen_aircraft: set[str] = set()
    encounter_truncated = False

    for hazard_id in ordered_ids:
        page_row = by_id[hazard_id]
        if not reads.admit_parent(hazard_id):
            limitations.extend(reads.consume_notes())
            omitted_hazards.append(hazard_id)
            continue
        if not ledger.authorize(Step31Operation.GET_ITEM):
            omitted_hazards.append(hazard_id)
            continue
        try:
            parent = reads.load_parent(hazard_id)
        except Exception:
            limitations.append("READ_FAILED")
            parent = None
        if parent is None or not _valid_id(parent.hazard_id) or parent.hazard_id != hazard_id:
            hazard_observations.append(
                _hazard(
                    hazard_id,
                    product_type=page_row.product_type,
                    selected=None,
                    observed=page_row.index_source_version,
                    currentness=Step31Currentness.NOT_EVALUATED,
                    overlap=SpatialStatus.UNEVALUATED,
                    coverage=CoordinateCoverage.NOT_READ,
                    relationship=Step31VersionRelationship.HAZARD_MISSING
                    if parent is None
                    else Step31VersionRelationship.IDENTITY_MISMATCH,
                )
            )
            continue
        selected = parent.source_version or None
        observed = page_row.index_source_version or None
        relationship = Step31VersionRelationship.NOT_EVALUATED
        if selected and observed and selected != observed:
            relationship = Step31VersionRelationship.VERSION_MISMATCH
        elif selected and observed and selected == observed:
            relationship = Step31VersionRelationship.VERSION_MATCHED
        elif not selected:
            relationship = Step31VersionRelationship.SOURCE_VERSION_MISSING
        currentness = (
            Step31Currentness.CURRENT if parent.current else Step31Currentness.NOT_CURRENT
        )
        product = parent.product_type or page_row.product_type
        if not parent.current or (product or "").strip().upper() != "SIGMET" or not selected:
            hazard_observations.append(
                _hazard(
                    hazard_id,
                    product_type=product,
                    selected=selected,
                    observed=observed,
                    currentness=currentness,
                    overlap=SpatialStatus.UNEVALUATED,
                    coverage=CoordinateCoverage.NOT_READ,
                    relationship=relationship,
                )
            )
            continue
        if not reads.admit_coordinates(hazard_id, selected):
            limitations.extend(reads.consume_notes())
            omitted_hazards.append(hazard_id)
            hazard_observations.append(
                _hazard(
                    hazard_id,
                    product_type=product,
                    selected=selected,
                    observed=observed,
                    currentness=currentness,
                    overlap=SpatialStatus.UNEVALUATED,
                    coverage=CoordinateCoverage.NOT_READ,
                    relationship=relationship,
                )
            )
            continue
        if not ledger.authorize(Step31Operation.QUERY):
            omitted_hazards.append(hazard_id)
            hazard_observations.append(
                _hazard(
                    hazard_id,
                    product_type=product,
                    selected=selected,
                    observed=observed,
                    currentness=currentness,
                    overlap=SpatialStatus.UNEVALUATED,
                    coverage=CoordinateCoverage.NOT_READ,
                    relationship=relationship,
                )
            )
            continue
        try:
            evidence = reads.load_coordinates(hazard_id, selected)
        except Exception:
            limitations.append("READ_FAILED")
            evidence = CoordinateEvidence(CoordinateCoverage.MALFORMED)
        overlap = admit_region_overlap(evidence.coverage, evidence.evaluator_status)
        if evidence.coverage is CoordinateCoverage.TRUNCATED:
            coordinate_truncated = True
        hazard_observations.append(
            _hazard(
                hazard_id,
                product_type=product,
                selected=selected,
                observed=observed,
                currentness=currentness,
                overlap=overlap,
                coverage=evidence.coverage,
                relationship=relationship,
            )
        )
        if overlap is not SpatialStatus.INTERSECTS:
            continue
        reads.note_trusted(hazard_id)
        if not reads.admit_encounters(hazard_id):
            limitations.extend(reads.consume_notes())
            omitted_hazards.append(hazard_id)
            continue
        if not ledger.authorize(Step31Operation.QUERY):
            omitted_hazards.append(hazard_id)
            continue
        try:
            page = reads.load_encounters(hazard_id)
        except Exception:
            limitations.append("READ_FAILED")
            page = EncounterPage((), False)
        if page.truncated:
            encounter_truncated = True
        kept, malformed = _dedupe_encounters(page.rows, hazard_id)
        if malformed:
            limitations.append("MALFORMED_IDENTIFIER")
        fresh_aircraft: list[str] = []
        for row in kept:
            if not _valid_id(row.encounter_id):
                limitations.append("MALFORMED_IDENTIFIER")
                continue
            aircraft_id = normalize_aircraft_id(row.aircraft_id)
            if row.aircraft_id and aircraft_id is None:
                limitations.append("MALFORMED_IDENTIFIER")
            encounter_observations.append(
                Step31EncounterObservation(
                    encounter_id=row.encounter_id,
                    hazard_id=hazard_id,
                    aircraft_id=aircraft_id,
                    encounter_source_version=row.source_version,
                    version_relationship=version_relationship(row.source_version, selected),
                    operational_evaluation=AircraftHazardIntersection.NOT_EVALUATED,
                )
            )
            if aircraft_id and aircraft_id not in seen_aircraft:
                seen_aircraft.add(aircraft_id)
                fresh_aircraft.append(aircraft_id)
                reads.note_aircraft(aircraft_id)
        for aircraft_id in sort_aircraft_ids(fresh_aircraft):
            if not reads.admit_aircraft(aircraft_id):
                limitations.extend(reads.consume_notes())
                omitted_aircraft.append(aircraft_id)
                continue
            if not ledger.authorize(Step31Operation.GET_ITEM):
                omitted_aircraft.append(aircraft_id)
                continue
            try:
                row = reads.load_aircraft(aircraft_id)
            except Exception:
                limitations.append("READ_FAILED")
                row = None
            if row is None or row.found is not True:
                aircraft_observations.append(
                    Step31AircraftObservation(
                        aircraft_id=aircraft_id,
                        callsign=None,
                        observed_at_utc=None,
                        retrieval=AircraftRetrievalState.MISSING,
                        location_in_region=AircraftLocationStatus.NOT_ESTABLISHED,
                    )
                )
                continue
            aircraft_observations.append(
                Step31AircraftObservation(
                    aircraft_id=aircraft_id,
                    callsign=row.callsign,
                    observed_at_utc=row.observed_at_utc,
                    retrieval=AircraftRetrievalState.PRESENT,
                    location_in_region=AircraftLocationStatus.NOT_ESTABLISHED,
                )
            )

    if ledger.budget_exhausted:
        limitations.append("BUDGET_EXHAUSTED")
    if hazard_page_truncated:
        limitations.append("HAZARD_PAGE_TRUNCATED")
    if coordinate_truncated:
        limitations.append("COORDINATE_PAGE_TRUNCATED")
    if encounter_truncated:
        limitations.append("ENCOUNTER_PAGE_TRUNCATED")

    return _result(
        region_user_text=user_text,
        region_code=region.region_code,
        region_state=region.state,
        evaluation_time_utc=evaluation_time_utc,
        hazards=tuple(sorted(hazard_observations, key=lambda item: item.hazard_id)),
        encounters=tuple(sorted(encounter_observations, key=lambda item: item.encounter_id)),
        aircraft=tuple(sorted(aircraft_observations, key=lambda item: item.aircraft_id)),
        hazard_page_truncated=hazard_page_truncated,
        coordinate_page_truncated=coordinate_truncated,
        encounter_page_truncated=encounter_truncated,
        budget=ledger,
        omitted_hazards=tuple(sort_hazard_ids(omitted_hazards)),
        omitted_aircraft=tuple(sort_aircraft_ids(omitted_aircraft)),
        limitations=tuple(dict.fromkeys(limitations)),
        model_selectors_ignored=model_ignored,
    )


def _result(
    *,
    region_user_text: str,
    region_code: str | None,
    region_state: RegionSelectionState,
    evaluation_time_utc: str,
    hazards: tuple[Step31HazardObservation, ...],
    encounters: tuple[Step31EncounterObservation, ...],
    aircraft: tuple[Step31AircraftObservation, ...],
    hazard_page_truncated: bool,
    coordinate_page_truncated: bool,
    encounter_page_truncated: bool,
    budget: Step31OperationBudget,
    omitted_hazards: tuple[str, ...],
    omitted_aircraft: tuple[str, ...],
    limitations: tuple[str, ...],
    model_selectors_ignored: bool,
) -> Step31PopulationResult:
    budget.assert_closed()
    return Step31PopulationResult(
        schema_version=STEP31_POPULATION_SCHEMA,
        user_text=region_user_text,
        region_code=region_code,
        region_state=region_state,
        evaluation_time_utc=evaluation_time_utc,
        hazards=hazards,
        encounters=encounters,
        aircraft=aircraft,
        hazard_page_truncated=hazard_page_truncated,
        coordinate_page_truncated=coordinate_page_truncated,
        encounter_page_truncated=encounter_page_truncated,
        budget_exhausted=budget.budget_exhausted,
        operations_attempted=budget.attempted,
        operations_remaining=budget.remaining,
        omitted_hazard_ids=omitted_hazards,
        omitted_aircraft_ids=omitted_aircraft,
        unknown_population=True,
        aircraft_location_status=AircraftLocationStatus.NOT_ESTABLISHED,
        aircraft_hazard_intersection=AircraftHazardIntersection.NOT_EVALUATED,
        verified_zero_minted=False,
        limitations=limitations,
        model_selectors_ignored=model_selectors_ignored,
    )


def _hazard(
    hazard_id: str,
    *,
    product_type: str | None,
    selected: str | None,
    observed: str | None,
    currentness: Step31Currentness,
    overlap: SpatialStatus,
    coverage: CoordinateCoverage,
    relationship: Step31VersionRelationship,
) -> Step31HazardObservation:
    return Step31HazardObservation(
        hazard_id=hazard_id,
        product_type=product_type,
        selected_source_version=selected,
        observed_source_version=observed,
        currentness=currentness,
        overlap=overlap,
        coordinate_coverage=coverage,
        version_relationship=relationship,
    )


def _valid_id(value: str | None) -> bool:
    return isinstance(value, str) and _HAZARD_ID.fullmatch(value) is not None and " " not in value


def _dedupe_encounters(
    rows: tuple[EncounterRow, ...],
    hazard_id: str,
) -> tuple[tuple[EncounterRow, ...], bool]:
    grouped: dict[str, list[EncounterRow]] = {}
    malformed = False
    for row in rows:
        if row.hazard_id != hazard_id or not _valid_id(row.encounter_id):
            malformed = True
            continue
        grouped.setdefault(row.encounter_id, []).append(row)
    kept: list[EncounterRow] = []
    for encounter_id in sort_encounter_ids(tuple(grouped)):
        items = grouped[encounter_id]
        aircraft_ids = {normalize_aircraft_id(item.aircraft_id) for item in items}
        versions = {item.source_version for item in items}
        if len(aircraft_ids) > 1 or len(versions) > 1:
            malformed = True
            continue
        kept.append(items[0])
    return tuple(kept), malformed


__all__ = [
    "AIRCRAFT_LOCATION_LIMITATION",
    "INTERSECTION_LIMITATION",
    "STEP31_POPULATION_SCHEMA",
    "UNKNOWN_POPULATION_LIMITATION",
    "AircraftHazardIntersection",
    "AircraftLocationStatus",
    "AircraftObservationInput",
    "AircraftRetrievalState",
    "CoordinateCoverage",
    "CoordinateEvidence",
    "EncounterPage",
    "EncounterRow",
    "HazardPageRow",
    "ParentObservation",
    "Step31AircraftObservation",
    "Step31Currentness",
    "Step31EncounterObservation",
    "Step31HazardObservation",
    "Step31PopulationResult",
    "Step31VersionRelationship",
    "admit_region_overlap",
    "investigate_population",
    "normalize_aircraft_id",
    "sort_aircraft_ids",
    "sort_encounter_ids",
    "sort_hazard_ids",
    "version_relationship",
]
