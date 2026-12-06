"""Host-controlled Step 31 population read.

Each GetItem or Query is admitted by the existing Live Ops authorization
function, then charged to one Step 31 operation budget, then dispatched
through a Limit-bearing reader. This module does not mint consumed-attempt
bindings, call query_all, Scan, or open a production route.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.sprint3c_scoped_read import ConsumedAttemptReadBinding
from wilvor_ai.sprint4_live_ops_authorization import (
    LIVE_OPS_QUERY_PAGE_LIMIT,
    authorize_live_ops_tool,
)
from wilvor_ai.step31_budget import Step31OperationBudget
from wilvor_ai.step31_population import (
    AircraftObservationInput,
    CoordinateCoverage,
    CoordinateEvidence,
    EncounterPage,
    EncounterRow,
    HazardPageRow,
    ParentObservation,
    Step31PopulationResult,
    investigate_population,
)
from wilvor_operational import readers
from wilvor_operational.current_set import is_current_hazard
from wilvor_operational.geometry import (
    PinnedHazardIdentity,
    reconstruct_hazard_geometry,
    region_to_shapely,
    spatial_intersects,
)
from wilvor_operational.readers import CURRENT_ENCOUNTER_STATES
from wilvor_operational.regions import resolve_region


@dataclass(frozen=True)
class Step31ReadBindings:
    """Caller-supplied consumed-attempt bindings, one per read stage.

    The population reader does not construct these.
    """

    hazard_page: ConsumedAttemptReadBinding
    hazard_parent: ConsumedAttemptReadBinding
    coordinates: ConsumedAttemptReadBinding
    encounters: ConsumedAttemptReadBinding
    aircraft: ConsumedAttemptReadBinding


@dataclass
class _Stage:
    name: str
    tool_name: str
    resource: str
    operation: ReadOperation
    binding_name: str


_HAZARD_PAGE = _Stage(
    "hazard_page",
    "search_current_hazards",
    "hazards",
    ReadOperation.QUERY,
    "hazard_page",
)
_HAZARD_PARENT = _Stage(
    "hazard_parent",
    "get_hazard_operational_context",
    "hazards",
    ReadOperation.GET_ITEM,
    "hazard_parent",
)
_COORDINATES = _Stage(
    "coordinates",
    "search_current_hazards",
    "hazard_coordinates",
    ReadOperation.QUERY,
    "coordinates",
)
_ENCOUNTERS = _Stage(
    "encounters",
    "search_current_encounters",
    "encounters",
    ReadOperation.QUERY,
    "encounters",
)
_AIRCRAFT = _Stage(
    "aircraft",
    "get_aircraft_operational_context",
    "aircraft",
    ReadOperation.GET_ITEM,
    "aircraft",
)


class _DispatchedTable:
    """One operation on one table. Scan and the other method stay closed."""

    def __init__(self, inner: object, *, method: str) -> None:
        self._inner = inner
        self._method = method

    def get_item(self, **kwargs: object) -> object:
        if self._method != "get_item":
            raise ContractValidationError("resource_not_allowlisted")
        return self._inner.get_item(**kwargs)

    def query(self, **kwargs: object) -> object:
        if self._method != "query":
            raise ContractValidationError("resource_not_allowlisted")
        limit = kwargs.get("Limit")
        if type(limit) is not int or isinstance(limit, bool) or limit < 1 or limit > 25:
            raise ContractValidationError("query_limit_exceeded")
        return self._inner.query(**kwargs)

    def scan(self, **kwargs: object) -> object:
        raise ContractValidationError("scan_not_permitted")


@dataclass
class DynamoPopulationReads:
    """Bounded page readers behind the existing Live Ops authorization."""

    tables: object
    bindings: Step31ReadBindings | None
    now_epoch: int
    page_limit: int
    journal: list[dict[str, object]]
    model_hazard_ids: frozenset[str] = field(default_factory=frozenset)
    model_aircraft_ids: frozenset[str] = field(default_factory=frozenset)
    region_geometry: object | None = None
    page_ids: set[str] = field(default_factory=set)
    trusted_ids: set[str] = field(default_factory=set)
    host_aircraft_ids: set[str] = field(default_factory=set)
    parent_items: dict[str, dict] = field(default_factory=dict)
    _notes: list[str] = field(default_factory=list)

    def consume_notes(self) -> tuple[str, ...]:
        notes = tuple(self._notes)
        self._notes.clear()
        return notes

    def admit_hazard_page(self, region: object) -> bool:
        code = getattr(region, "region_code", None)
        name = getattr(region, "region_name", None)
        if not isinstance(code, str) or not isinstance(name, str):
            return self._refuse(_HAZARD_PAGE, {}, "AUTHORIZATION_REFUSED")
        resolved = resolve_region(name)
        built = None
        if resolved.resolved and resolved.region is not None:
            built = region_to_shapely(resolved.region)
        self.region_geometry = built.geometry if built is not None and built.ok else None
        return self._admit(
            _HAZARD_PAGE,
            arguments={"region": code},
            key={"status": "ACTIVE", "valid_to_epoch_gte": self.now_epoch},
        )

    def admit_parent(self, hazard_id: str) -> bool:
        if hazard_id not in self.page_ids or hazard_id in self.model_hazard_ids and hazard_id not in self.page_ids:
            return self._refuse(
                _HAZARD_PARENT,
                {"hazard_id": hazard_id},
                "MODEL_SELECTOR_REJECTED",
            )
        return self._admit(
            _HAZARD_PARENT,
            arguments={"hazard_id": hazard_id},
            key={"hazard_id": hazard_id},
        )

    def admit_coordinates(self, hazard_id: str, source_version: str) -> bool:
        if hazard_id not in self.page_ids or not source_version:
            return self._refuse(
                _COORDINATES,
                {"hazard_id": hazard_id},
                "MODEL_SELECTOR_REJECTED",
            )
        return self._admit(
            _COORDINATES,
            arguments={"hazard_ids": (hazard_id,)},
            key={"hazard_version_key": f"{hazard_id}#{source_version}"},
        )

    def admit_encounters(self, hazard_id: str) -> bool:
        if hazard_id not in self.trusted_ids:
            return self._refuse(
                _ENCOUNTERS,
                {"hazard_id": hazard_id},
                "MODEL_SELECTOR_REJECTED",
            )
        return self._admit(
            _ENCOUNTERS,
            arguments={"hazard_id": hazard_id},
            key={"hazard_id": hazard_id},
        )

    def admit_aircraft(self, aircraft_id: str) -> bool:
        if aircraft_id not in self.host_aircraft_ids:
            return self._refuse(
                _AIRCRAFT,
                {"aircraft_id": aircraft_id},
                "MODEL_SELECTOR_REJECTED",
            )
        return self._admit(
            _AIRCRAFT,
            arguments={"aircraft_id": aircraft_id},
            key={"aircraft_id": aircraft_id},
        )

    def note_trusted(self, hazard_id: str) -> None:
        if hazard_id in self.page_ids:
            self.trusted_ids.add(hazard_id)

    def note_aircraft(self, aircraft_id: str) -> None:
        self.host_aircraft_ids.add(aircraft_id)

    def load_hazard_page(self) -> tuple[tuple[HazardPageRow, ...], bool]:
        table = _DispatchedTable(self.tables.hazards, method="query")
        try:
            page = readers.query_active_hazard_candidates_page(
                table,
                now_epoch=self.now_epoch,
                limit=self.page_limit,
            )
        except Exception:
            self._dispatched(
                _HAZARD_PAGE,
                {"status": "ACTIVE", "valid_to_epoch_gte": self.now_epoch},
                "error",
            )
            raise
        items = list(page.get("items") or [])
        rows: list[HazardPageRow] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            hazard_id = str(item.get("hazard_id") or "")
            self.page_ids.add(hazard_id)
            version = item.get("source_version")
            rows.append(
                HazardPageRow(
                    hazard_id=hazard_id,
                    product_type=str(item.get("product_type") or ""),
                    index_source_version=version if isinstance(version, str) and version else None,
                )
            )
        self._dispatched(
            _HAZARD_PAGE,
            {"status": "ACTIVE", "valid_to_epoch_gte": self.now_epoch},
            "empty" if not rows else "ok",
        )
        return tuple(rows), page.get("last_evaluated_key") is not None

    def load_parent(self, hazard_id: str) -> ParentObservation | None:
        table = _DispatchedTable(self.tables.hazards, method="get_item")
        try:
            item = readers.get_hazard_record(table, hazard_id)
        except Exception:
            self._dispatched(_HAZARD_PARENT, {"hazard_id": hazard_id}, "error")
            raise
        if not isinstance(item, dict):
            self._dispatched(_HAZARD_PARENT, {"hazard_id": hazard_id}, "empty")
            return None
        self.parent_items[hazard_id] = item
        version = item.get("source_version")
        product = item.get("product_type")
        self._dispatched(_HAZARD_PARENT, {"hazard_id": hazard_id}, "ok")
        return ParentObservation(
            hazard_id=str(item.get("hazard_id") or ""),
            source_version=version if isinstance(version, str) and version else None,
            product_type=product if isinstance(product, str) else None,
            current=is_current_hazard(item, self.now_epoch),
        )

    def load_coordinates(self, hazard_id: str, source_version: str) -> CoordinateEvidence:
        version_key = f"{hazard_id}#{source_version}"
        table = _DispatchedTable(self.tables.hazard_coordinates, method="query")
        try:
            page = readers.query_hazard_coordinate_rows_page(
                table,
                version_key,
                limit=self.page_limit,
            )
        except Exception:
            self._dispatched(_COORDINATES, {"hazard_version_key": version_key}, "error")
            raise
        items = [item for item in list(page.get("items") or []) if isinstance(item, dict)]
        truncated = page.get("last_evaluated_key") is not None
        self._dispatched(
            _COORDINATES,
            {"hazard_version_key": version_key},
            "empty" if not items else "ok",
        )
        if truncated:
            return CoordinateEvidence(CoordinateCoverage.TRUNCATED)
        if not items:
            return CoordinateEvidence(CoordinateCoverage.EMPTY)
        parent = self.parent_items.get(hazard_id) or {}
        identity = PinnedHazardIdentity(
            hazard_id=hazard_id,
            source_version=source_version,
            geometry_type=str(parent.get("geometry_type") or ""),
            geometry_hash=str(parent.get("geometry_hash") or ""),
            materialization_id=str(parent.get("materialization_id") or ""),
        )
        reconstructed = reconstruct_hazard_geometry(items, identity=identity)
        if not reconstructed.ok or self.region_geometry is None:
            coverage = (
                CoordinateCoverage.MALFORMED
                if not reconstructed.ok
                else CoordinateCoverage.COMPLETE
            )
            return CoordinateEvidence(coverage)
        return CoordinateEvidence(
            CoordinateCoverage.COMPLETE,
            spatial_intersects(reconstructed.geometry, self.region_geometry),
        )

    def load_encounters(self, hazard_id: str) -> EncounterPage:
        table = _DispatchedTable(self.tables.encounters, method="query")
        try:
            page = readers.query_encounter_candidates_by_hazard_page(
                table,
                hazard_id,
                limit=self.page_limit,
            )
        except Exception:
            self._dispatched(_ENCOUNTERS, {"hazard_id": hazard_id}, "error")
            raise
        rows: list[EncounterRow] = []
        for item in list(page.get("items") or []):
            if not isinstance(item, dict):
                continue
            state = str(item.get("encounter_state") or "").upper()
            if state not in CURRENT_ENCOUNTER_STATES:
                continue
            version = item.get("hazard_source_version")
            aircraft_id = item.get("aircraft_id")
            rows.append(
                EncounterRow(
                    encounter_id=str(item.get("encounter_id") or ""),
                    hazard_id=hazard_id,
                    aircraft_id=aircraft_id if isinstance(aircraft_id, str) else None,
                    source_version=version if isinstance(version, str) and version else None,
                )
            )
        self._dispatched(
            _ENCOUNTERS,
            {"hazard_id": hazard_id},
            "empty" if not rows else "ok",
        )
        return EncounterPage(tuple(rows), page.get("last_evaluated_key") is not None)

    def load_aircraft(self, aircraft_id: str) -> AircraftObservationInput | None:
        table = _DispatchedTable(self.tables.aircraft, method="get_item")
        try:
            item = readers.get_aircraft_record(table, aircraft_id)
        except Exception:
            self._dispatched(_AIRCRAFT, {"aircraft_id": aircraft_id}, "error")
            raise
        if not isinstance(item, dict):
            self._dispatched(_AIRCRAFT, {"aircraft_id": aircraft_id}, "empty")
            return AircraftObservationInput(False)
        found_id = str(item.get("aircraft_id") or "").strip().lower()
        if found_id != aircraft_id:
            self._dispatched(_AIRCRAFT, {"aircraft_id": aircraft_id}, "empty")
            return AircraftObservationInput(False)
        callsign = item.get("callsign")
        observed = item.get("observed_at_utc")
        self._dispatched(_AIRCRAFT, {"aircraft_id": aircraft_id}, "ok")
        return AircraftObservationInput(
            True,
            callsign=callsign if isinstance(callsign, str) else None,
            observed_at_utc=observed if isinstance(observed, str) else None,
        )

    def _admit(self, stage: _Stage, *, arguments: dict[str, object], key: dict[str, object]) -> bool:
        if (
            type(self.page_limit) is not int
            or isinstance(self.page_limit, bool)
            or self.page_limit < 1
            or self.page_limit > LIVE_OPS_QUERY_PAGE_LIMIT
        ):
            return self._refuse(stage, key, "QUERY_LIMIT_REFUSED")
        binding = None if self.bindings is None else getattr(self.bindings, stage.binding_name, None)
        if type(binding) is not ConsumedAttemptReadBinding:
            return self._refuse(stage, key, "AUTHORIZATION_REFUSED")
        try:
            authorization = authorize_live_ops_tool(
                binding,
                tool_name=stage.tool_name,
                arguments=arguments,
                requested_resource_id=stage.resource,
                requested_operation=stage.operation,
                query_limit=self.page_limit,
            )
        except ContractValidationError:
            return self._refuse(stage, key, "AUTHORIZATION_REFUSED")
        if not authorization.allows(stage.resource, stage.operation):
            return self._refuse(stage, key, "AUTHORIZATION_REFUSED")
        if authorization.production_grant is not False or authorization.live_aws_permitted is not False:
            return self._refuse(stage, key, "AUTHORIZATION_REFUSED")
        return True

    def _refuse(self, stage: _Stage, key: dict[str, object], note: str) -> bool:
        self._notes.append(note)
        self.journal.append(
            {
                "stage": stage.name,
                "operation": "Query" if stage.operation is ReadOperation.QUERY else "GetItem",
                "resource": stage.resource,
                "dispatched": False,
                "limit": self.page_limit if stage.operation is ReadOperation.QUERY else None,
                "key": dict(key),
                "outcome": "refused",
                "refusal": note,
            }
        )
        return False

    def _dispatched(self, stage: _Stage, key: dict[str, object], outcome: str) -> None:
        self.journal.append(
            {
                "stage": stage.name,
                "operation": "Query" if stage.operation is ReadOperation.QUERY else "GetItem",
                "resource": stage.resource,
                "dispatched": True,
                "limit": self.page_limit if stage.operation is ReadOperation.QUERY else None,
                "key": dict(key),
                "outcome": outcome,
                "refusal": None,
            }
        )


def read_region_population(
    user_text: str,
    tables: object,
    *,
    evaluation_time_utc: str,
    now_epoch: int,
    bindings: Step31ReadBindings | None,
    page_limit: int = LIVE_OPS_QUERY_PAGE_LIMIT,
    budget: Step31OperationBudget | None = None,
    model_region_hint: str | None = None,
    model_hazard_ids: tuple[str, ...] = (),
    model_aircraft_ids: tuple[str, ...] = (),
    journal: list[dict[str, object]] | None = None,
) -> Step31PopulationResult:
    """Run one bounded region investigation. Bindings are not created here."""

    record = journal if journal is not None else []
    reads = DynamoPopulationReads(
        tables=tables,
        bindings=bindings,
        now_epoch=now_epoch,
        page_limit=page_limit,
        journal=record,
        model_hazard_ids=frozenset(model_hazard_ids),
        model_aircraft_ids=frozenset(model_aircraft_ids),
    )
    return investigate_population(
        user_text,
        evaluation_time_utc=evaluation_time_utc,
        model_region_hint=model_region_hint,
        model_hazard_ids=model_hazard_ids,
        model_aircraft_ids=model_aircraft_ids,
        budget=budget,
        reads=reads,
    )
