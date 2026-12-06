"""Offline host population reads. Fake tables only. No planner or Copilot wiring."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from wilvor_ai.contracts import AgentCapability, ContractValidationError
from wilvor_ai.master_contracts import MasterPurpose, MasterSpecialist
from wilvor_ai.master_read_resource_guard import ReadOperation
from wilvor_ai.sprint3c_scoped_read import (
    GRANT_CONSUMPTION_LIFECYCLE,
    LEDGER_EXECUTION_STATE_STARTED,
    describe_consumed_attempt_read_binding,
)
from wilvor_ai.step31_budget import Step31Operation, Step31OperationBudget
from wilvor_ai.step31_population import (
    AircraftHazardIntersection,
    AircraftLocationStatus,
    AircraftRetrievalState,
    CoordinateCoverage,
    Step31Currentness,
    Step31VersionRelationship,
)
from wilvor_ai.step31_population_read import Step31ReadBindings, read_region_population
from wilvor_ai.step31_region_selection import RegionSelectionState
from wilvor_operational.geometry import SpatialStatus

from tests.fixtures.step31_population_fixtures import EVALUATED_AT, KANSAS_QUESTION


NOW = 1_700_000_100
REPO = Path(__file__).resolve().parents[2]
READER = REPO / "functions" / "shared" / "wilvor_ai" / "step31_population_read.py"
INSIDE = ((-98.2, 38.2), (-98.0, 38.2), (-98.0, 38.4), (-98.2, 38.4))
OUTSIDE = ((-40.0, 30.0), (-39.8, 30.0), (-39.8, 30.2), (-40.0, 30.2))


class _Table:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.scans: list[dict] = []
        self.gets: dict[tuple, object] = {}
        self.queries: list[dict] = []

    def get_item(self, **kwargs: object) -> dict:
        self.calls.append(dict(kwargs))
        key = tuple(sorted(kwargs["Key"].items()))
        item = self.gets.get(key)
        if item is None:
            return {}
        if item == "RAISE":
            raise RuntimeError("read failed")
        return {"Item": item}

    def query(self, **kwargs: object) -> dict:
        self.calls.append(dict(kwargs))
        if not self.queries:
            raise AssertionError("unexpected query")
        return self.queries.pop(0)

    def scan(self, **kwargs: object) -> dict:
        self.scans.append(dict(kwargs))
        raise AssertionError("scan")


class _Tables:
    def __init__(self) -> None:
        self.hazards = _Table()
        self.hazard_coordinates = _Table()
        self.encounters = _Table()
        self.aircraft = _Table()


def _binding(**overrides: object):
    payload: dict[str, object] = {
        "owner_id": "owner-1",
        "attempt_token": "attempt-step31",
        "fence_epoch": 1,
        "grant_nonce": "grant-step31",
        "idempotency_key": "idem-step31",
        "payload_fingerprint": "fingerprint-step31",
        "ledger_state": LEDGER_EXECUTION_STATE_STARTED,
        "grant_consumption_lifecycle": GRANT_CONSUMPTION_LIFECYCLE,
        "master_request_id": "req-step31",
        "planning_session_id": "plan-step31",
        "step_id": "step-step31",
        "invocation_id": "inv-step31",
        "specialist": MasterSpecialist.LIVE_OPS,
        "purpose": MasterPurpose.DISCOVERY,
        "capability": AgentCapability.RETRIEVE_DETERMINISTIC_OPERATIONAL_CONTEXT,
        "principal_ref": "principal-1",
        "policy_revision": "policy-1",
        "tool_name": "search_current_hazards",
        "resource_id": "hazards",
        "operation": ReadOperation.QUERY,
        "region_scope": ("KS",),
        "accepted_at_utc": "2026-12-06T00:00:00Z",
        "deadline_utc": "2026-12-06T08:00:00Z",
        "correlation_id": "corr-step31",
    }
    payload.update(overrides)
    return describe_consumed_attempt_read_binding(**payload)


def _bindings() -> Step31ReadBindings:
    return Step31ReadBindings(
        hazard_page=_binding(
            invocation_id="inv-page",
            tool_name="search_current_hazards",
            resource_id="hazards",
            operation=ReadOperation.QUERY,
        ),
        hazard_parent=_binding(
            invocation_id="inv-parent",
            tool_name="get_hazard_operational_context",
            resource_id="hazards",
            operation=ReadOperation.GET_ITEM,
        ),
        coordinates=_binding(
            invocation_id="inv-coordinates",
            tool_name="search_current_hazards",
            resource_id="hazard_coordinates",
            operation=ReadOperation.QUERY,
        ),
        encounters=_binding(
            invocation_id="inv-encounters",
            tool_name="search_current_encounters",
            resource_id="encounters",
            operation=ReadOperation.QUERY,
        ),
        aircraft=_binding(
            invocation_id="inv-aircraft",
            tool_name="get_aircraft_operational_context",
            resource_id="aircraft",
            operation=ReadOperation.GET_ITEM,
        ),
    )


def _parent(hazard_id: str, *, version: str = "ver-parent", status: str = "ACTIVE", valid_to: int = NOW + 1000) -> dict:
    return {
        "hazard_id": hazard_id,
        "source_version": version,
        "product_type": "SIGMET",
        "status": status,
        "materialization_status": "READY",
        "valid_to_epoch": valid_to,
        "geometry_type": "POLYGON",
    }


def _page(hazard_id: str, *, version: str = "ver-parent", product: str = "SIGMET") -> dict:
    return {
        "hazard_id": hazard_id,
        "source_version": version,
        "product_type": product,
        "status": "ACTIVE",
        "materialization_status": "READY",
        "valid_to_epoch": NOW + 1000,
    }


def _ring(hazard_id: str, points: tuple[tuple[float, float], ...], version: str = "ver-parent") -> list[dict]:
    rows = []
    for index, (longitude, latitude) in enumerate(points):
        rows.append(
            {
                "hazard_version_key": f"{hazard_id}#{version}",
                "hazard_id": hazard_id,
                "source_version": version,
                "geometry_type": "POLYGON",
                "polygon_index": 0,
                "ring_index": 0,
                "sequence_number": index,
                "longitude": longitude,
                "latitude": latitude,
            }
        )
    return rows


def _encounter(encounter_id: str, hazard_id: str, aircraft_id: str | None, version: str = "ver-parent") -> dict:
    return {
        "encounter_id": encounter_id,
        "hazard_id": hazard_id,
        "aircraft_id": aircraft_id,
        "hazard_source_version": version,
        "encounter_state": "DETECTED",
        "exact_intersection_confirmed": True,
    }


def _aircraft(aircraft_id: str, callsign: str = "N980DT") -> dict:
    return {"aircraft_id": aircraft_id, "callsign": callsign}


def _store_parent(tables: _Tables, item: dict) -> None:
    tables.hazards.gets[(("hazard_id", item["hazard_id"]),)] = item


def _store_aircraft(tables: _Tables, item: dict) -> None:
    tables.aircraft.gets[(("aircraft_id", item["aircraft_id"]),)] = item


_UNSET = object()


def _run(
    tables: _Tables,
    question: str = KANSAS_QUESTION,
    *,
    bindings: object = _UNSET,
    budget: Step31OperationBudget | None = None,
    journal: list | None = None,
    **overrides: object,
):
    record = journal if journal is not None else []
    payload = {
        "evaluation_time_utc": EVALUATED_AT,
        "now_epoch": NOW,
        "bindings": _bindings() if bindings is _UNSET else bindings,
        "page_limit": 25,
        "budget": budget,
        "journal": record,
    }
    payload.update(overrides)
    result = read_region_population(question, tables, **payload)
    return result, record


def _dispatched(journal: list[dict]) -> list[dict]:
    return [item for item in journal if item["dispatched"] is True]


def _assert_query_discipline(tables: _Tables) -> None:
    assert tables.hazards.scans == []
    assert tables.hazard_coordinates.scans == []
    assert tables.encounters.scans == []
    assert tables.aircraft.scans == []
    for table in (tables.hazards, tables.hazard_coordinates, tables.encounters, tables.aircraft):
        for call in table.calls:
            if "Limit" in call or "IndexName" in call or "KeyConditionExpression" in call:
                assert type(call["Limit"]) is int
                assert 1 <= call["Limit"] <= 25


def test_reader_does_not_scan_follow_pages_or_mint_a_binding():
    source = READER.read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = [node.id for node in ast.walk(tree) if isinstance(node, ast.Name)]
    assert "query_all" not in names
    assert "scan" not in names
    assert "describe_consumed_attempt_read_binding" not in names
    copilot = (REPO / "functions" / "shared" / "wilvor_ai" / "local_dev_copilot.py").read_text(encoding="utf-8")
    planner = (REPO / "functions" / "shared" / "wilvor_ai" / "providers" / "master_instructions.py").read_text(
        encoding="utf-8"
    )
    assert "read_region_population" not in copilot
    assert "step31_population_read" not in copilot
    assert "Return UNSUPPORTED rather than a Live Ops route for those." in planner


def test_one_complete_kansas_chain_journals_five_limited_reads():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, journal = _run(tables)

    assert [item["stage"] for item in journal] == [
        "hazard_page",
        "hazard_parent",
        "coordinates",
        "encounters",
        "aircraft",
    ]
    assert [item["operation"] for item in journal] == ["Query", "GetItem", "Query", "Query", "GetItem"]
    assert [item["resource"] for item in journal] == [
        "hazards",
        "hazards",
        "hazard_coordinates",
        "encounters",
        "aircraft",
    ]
    assert all(item["dispatched"] is True and item["outcome"] == "ok" for item in journal)
    assert journal[0]["key"] == {"status": "ACTIVE", "valid_to_epoch_gte": NOW}
    assert journal[0]["limit"] == 25
    assert journal[2]["key"] == {"hazard_version_key": "sigmet-a#ver-parent"}
    assert journal[3]["key"] == {"hazard_id": "sigmet-a"}
    assert journal[4]["key"] == {"aircraft_id": "adab81"}
    assert tables.hazards.queries == []
    assert tables.hazards.calls[0]["IndexName"] == "status-valid_to_epoch-index"
    assert tables.hazards.calls[0]["Limit"] == 25
    assert "ExclusiveStartKey" not in tables.hazards.calls[0]
    assert tables.hazard_coordinates.calls[0]["ConsistentRead"] is True
    assert tables.hazard_coordinates.calls[0]["Limit"] == 25
    assert tables.encounters.calls[0]["IndexName"] == "hazard_id-detected_at_epoch-index"
    assert tables.encounters.calls[0]["Limit"] == 25
    _assert_query_discipline(tables)
    assert result.region_code == "KS"
    assert result.operations_attempted == 5
    assert result.operations_remaining == 1
    assert result.budget_exhausted is False
    assert result.unknown_population is True
    assert result.verified_zero_minted is False
    assert result.aircraft_location_status is AircraftLocationStatus.NOT_ESTABLISHED
    assert result.aircraft_hazard_intersection is AircraftHazardIntersection.NOT_EVALUATED
    assert result.hazards[0].overlap is SpatialStatus.INTERSECTS
    assert result.hazards[0].coordinate_coverage is CoordinateCoverage.COMPLETE
    assert result.encounters[0].operational_evaluation is AircraftHazardIntersection.NOT_EVALUATED
    assert result.aircraft[0].callsign == "N980DT"
    assert result.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED


def test_no_intersection_does_not_query_encounters():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", OUTSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-hidden", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    result, journal = _run(tables)
    assert result.hazards[0].overlap is SpatialStatus.DOES_NOT_INTERSECT
    assert result.encounters == ()
    assert [item["stage"] for item in journal] == ["hazard_page", "hazard_parent", "coordinates"]
    assert tables.encounters.calls == []
    assert result.operations_attempted == 3


def test_truncated_coordinates_skip_spatial_intersection(monkeypatch: pytest.MonkeyPatch):
    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("spatial_intersects")

    monkeypatch.setattr(
        "wilvor_ai.step31_population_read.spatial_intersects",
        _forbidden,
    )
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append(
        {"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": {"hazard_version_key": "more"}}
    )
    result, journal = _run(tables)
    assert result.hazards[0].coordinate_coverage is CoordinateCoverage.TRUNCATED
    assert result.hazards[0].overlap is SpatialStatus.UNEVALUATED
    assert result.coordinate_page_truncated is True
    assert result.encounters == ()
    assert "COORDINATE_PAGE_TRUNCATED" in result.limitations
    assert [item["stage"] for item in journal] == ["hazard_page", "hazard_parent", "coordinates"]
    assert tables.encounters.calls == []


def test_two_sigmets_finish_the_first_chain_before_the_second_parent():
    tables = _Tables()
    tables.hazards.queries.append(
        {"Items": [_page("sigmet-b"), _page("sigmet-a")], "LastEvaluatedKey": None}
    )
    _store_parent(tables, _parent("sigmet-a"))
    _store_parent(tables, _parent("sigmet-b"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-a", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    budget = Step31OperationBudget()
    result, journal = _run(tables, budget=budget)
    assert [item["stage"] for item in _dispatched(journal)] == [
        "hazard_page",
        "hazard_parent",
        "coordinates",
        "encounters",
        "aircraft",
        "hazard_parent",
    ]
    assert journal[4]["key"] == {"aircraft_id": "adab81"}
    assert journal[5]["key"] == {"hazard_id": "sigmet-b"}
    assert tables.hazard_coordinates.queries == []
    assert len(tables.hazard_coordinates.calls) == 1
    assert result.aircraft[0].aircraft_id == "adab81"
    assert result.omitted_hazard_ids == ("sigmet-b",)
    assert result.operations_attempted == 6
    assert budget.authorize(Step31Operation.QUERY) is False
    assert budget.attempted == 6
    assert result.budget_exhausted is True


def test_multiple_aircraft_for_one_hazard_keep_distinct_encounters():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {
            "Items": [
                _encounter("enc-2", "sigmet-a", "ADAB81"),
                _encounter("enc-1", "sigmet-a", "aa0001"),
            ],
            "LastEvaluatedKey": None,
        }
    )
    _store_aircraft(tables, _aircraft("adab81", "N980DT"))
    _store_aircraft(tables, _aircraft("aa0001", "UAL9"))
    result, journal = _run(tables)
    assert [item.encounter_id for item in result.encounters] == ["enc-1", "enc-2"]
    assert [item.aircraft_id for item in result.aircraft] == ["aa0001", "adab81"]
    assert [item["key"]["aircraft_id"] for item in journal if item["stage"] == "aircraft"] == [
        "aa0001",
        "adab81",
    ]
    assert result.operations_attempted == 6


def test_one_aircraft_on_two_hazards_is_read_once():
    tables = _Tables()
    tables.hazards.queries.append(
        {"Items": [_page("sigmet-a"), _page("sigmet-b")], "LastEvaluatedKey": None}
    )
    _store_parent(tables, _parent("sigmet-a"))
    _store_parent(tables, _parent("sigmet-b"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-b", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-a", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-b", "sigmet-b", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, journal = _run(tables)
    aircraft_gets = [item for item in journal if item["stage"] == "aircraft" and item["dispatched"] is True]
    assert aircraft_gets == [
        {
            "stage": "aircraft",
            "operation": "GetItem",
            "resource": "aircraft",
            "dispatched": True,
            "limit": None,
            "key": {"aircraft_id": "adab81"},
            "outcome": "ok",
            "refusal": None,
        }
    ]
    assert [item.encounter_id for item in result.encounters] == ["enc-a"]
    assert len(tables.aircraft.calls) == 1
    assert result.operations_attempted == 6


def test_expired_parent_is_not_a_coordinate_or_encounter_selector():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-old")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-old", status="EXPIRED", valid_to=NOW - 1))
    result, journal = _run(tables)
    assert result.hazards[0].currentness is Step31Currentness.NOT_CURRENT
    assert result.hazards[0].overlap is SpatialStatus.UNEVALUATED
    assert result.hazards[0].coordinate_coverage is CoordinateCoverage.NOT_READ
    assert result.encounters == ()
    assert [item["stage"] for item in journal] == ["hazard_page", "hazard_parent"]
    assert tables.hazard_coordinates.calls == []
    assert tables.encounters.calls == []


def test_parent_and_index_source_versions_stay_distinct():
    tables = _Tables()
    tables.hazards.queries.append(
        {"Items": [_page("sigmet-a", version="ver-index")], "LastEvaluatedKey": None}
    )
    _store_parent(tables, _parent("sigmet-a", version="ver-parent"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", OUTSIDE), "LastEvaluatedKey": None})
    result, journal = _run(tables)
    hazard = result.hazards[0]
    assert hazard.observed_source_version == "ver-index"
    assert hazard.selected_source_version == "ver-parent"
    assert hazard.version_relationship is Step31VersionRelationship.VERSION_MISMATCH
    assert journal[2]["key"] == {"hazard_version_key": "sigmet-a#ver-parent"}


def test_encounter_source_version_mismatch_is_not_an_intersection():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81", "ver-other")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, _journal = _run(tables)
    assert result.encounters[0].version_relationship is Step31VersionRelationship.VERSION_MISMATCH
    assert result.encounters[0].encounter_source_version == "ver-other"
    assert result.encounters[0].operational_evaluation is AircraftHazardIntersection.NOT_EVALUATED
    assert result.aircraft_hazard_intersection is AircraftHazardIntersection.NOT_EVALUATED
    assert result.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED


def test_missing_aircraft_record_stays_missing():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    result, journal = _run(tables)
    assert result.aircraft[0].retrieval is AircraftRetrievalState.MISSING
    assert result.aircraft[0].callsign is None
    assert result.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED
    assert journal[-1]["outcome"] == "empty"
    assert journal[-1]["dispatched"] is True
    assert result.operations_attempted == 5


def test_malformed_encounter_aircraft_id_is_not_replaced():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {
            "Items": [
                _encounter("enc-blank", "sigmet-a", None),
                _encounter("enc-bad", "sigmet-a", "not an id"),
            ],
            "LastEvaluatedKey": None,
        }
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, journal = _run(tables)
    assert [item.encounter_id for item in result.encounters] == ["enc-bad", "enc-blank"]
    assert all(item.aircraft_id is None for item in result.encounters)
    assert result.aircraft == ()
    assert "MALFORMED_IDENTIFIER" in result.limitations
    assert tables.aircraft.calls == []
    assert all(item["stage"] != "aircraft" for item in journal)


def test_hazard_page_last_evaluated_key_is_partial_coverage():
    tables = _Tables()
    tables.hazards.queries.append(
        {"Items": [_page("sigmet-a")], "LastEvaluatedKey": {"hazard_id": "later"}}
    )
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, _journal = _run(tables)
    assert result.hazard_page_truncated is True
    assert "HAZARD_PAGE_TRUNCATED" in result.limitations
    assert result.unknown_population is True
    assert result.verified_zero_minted is False
    assert result.hazards[0].hazard_id == "sigmet-a"
    assert len(tables.hazards.calls) == 2


def test_encounter_page_last_evaluated_key_is_recorded():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {
            "Items": [_encounter("enc-1", "sigmet-a", "adab81")],
            "LastEvaluatedKey": {"hazard_id": "sigmet-a", "detected_at_epoch": 2},
        }
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, _journal = _run(tables)
    assert result.encounter_page_truncated is True
    assert "ENCOUNTER_PAGE_TRUNCATED" in result.limitations
    assert [item.encounter_id for item in result.encounters] == ["enc-1"]
    assert len(tables.encounters.calls) == 1
    assert result.unknown_population is True


def test_budget_exhaustion_at_every_stage_names_known_omissions():
    def prepared(spent: int) -> tuple[object, list, _Tables]:
        tables = _Tables()
        tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
        _store_parent(tables, _parent("sigmet-a"))
        tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
        tables.encounters.queries.append(
            {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
        )
        _store_aircraft(tables, _aircraft("adab81"))
        budget = Step31OperationBudget()
        for _ in range(spent):
            assert budget.authorize(Step31Operation.QUERY) is True
        result, journal = _run(tables, budget=budget)
        return result, journal, tables

    before_page, journal, tables = prepared(6)
    assert before_page.operations_attempted == 6
    assert before_page.omitted_hazard_ids == ()
    assert before_page.hazards == ()
    assert _dispatched(journal) == []
    assert tables.hazards.calls == []

    after_page, journal, tables = prepared(5)
    assert [item["stage"] for item in _dispatched(journal)] == ["hazard_page"]
    assert after_page.omitted_hazard_ids == ("sigmet-a",)
    assert after_page.hazards == ()
    assert tables.hazards.calls[0]["Limit"] == 25

    parent_only, journal, tables = prepared(4)
    assert [item["stage"] for item in _dispatched(journal)] == ["hazard_page", "hazard_parent"]
    assert parent_only.hazards[0].coordinate_coverage is CoordinateCoverage.NOT_READ
    assert parent_only.omitted_hazard_ids == ("sigmet-a",)
    assert tables.hazard_coordinates.calls == []

    geometry_only, journal, tables = prepared(3)
    assert [item["stage"] for item in _dispatched(journal)] == [
        "hazard_page",
        "hazard_parent",
        "coordinates",
    ]
    assert geometry_only.hazards[0].overlap is SpatialStatus.INTERSECTS
    assert geometry_only.encounters == ()
    assert geometry_only.omitted_hazard_ids == ("sigmet-a",)
    assert tables.encounters.calls == []

    encounter_only, journal, _tables = prepared(2)
    assert [item["stage"] for item in _dispatched(journal)] == [
        "hazard_page",
        "hazard_parent",
        "coordinates",
        "encounters",
    ]
    assert [item.encounter_id for item in encounter_only.encounters] == ["enc-1"]
    assert encounter_only.omitted_aircraft_ids == ("adab81",)
    assert encounter_only.aircraft == ()

    complete, journal, tables = prepared(1)
    assert len(_dispatched(journal)) == 5
    assert complete.aircraft[0].retrieval is AircraftRetrievalState.PRESENT
    assert complete.budget_exhausted is False
    assert complete.operations_attempted == 6


def test_seventh_operation_is_refused_without_a_dispatch():
    tables = _Tables()
    tables.hazards.queries.append(
        {"Items": [_page("sigmet-a"), _page("sigmet-b")], "LastEvaluatedKey": None}
    )
    _store_parent(tables, _parent("sigmet-a"))
    _store_parent(tables, _parent("sigmet-b"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-b", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-a", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    budget = Step31OperationBudget()
    result, journal = _run(tables, budget=budget)
    assert len(_dispatched(journal)) == 6
    assert len(tables.hazard_coordinates.calls) == 1
    assert budget.authorize(Step31Operation.GET_ITEM) is False
    assert budget.attempted == 6
    assert result.budget_exhausted is True
    assert "BUDGET_EXHAUSTED" in result.limitations


def test_model_hazard_id_is_not_a_read_authority():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    _store_parent(tables, _parent("sigmet-foreign"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    result, journal = _run(tables, model_hazard_ids=("sigmet-foreign",))
    assert result.model_selectors_ignored is True
    assert "sigmet-foreign" not in [item.hazard_id for item in result.hazards]
    assert all(item["key"].get("hazard_id") != "sigmet-foreign" for item in journal)
    assert all("sigmet-foreign" not in str(item["key"]) for item in journal)
    assert (("hazard_id", "sigmet-foreign"),) not in [tuple(sorted(call["Key"].items())) for call in tables.hazards.calls if "Key" in call]


def test_model_aircraft_id_is_not_a_read_authority():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    _store_parent(tables, _parent("sigmet-a"))
    tables.hazard_coordinates.queries.append({"Items": _ring("sigmet-a", INSIDE), "LastEvaluatedKey": None})
    tables.encounters.queries.append(
        {"Items": [_encounter("enc-1", "sigmet-a", "adab81")], "LastEvaluatedKey": None}
    )
    _store_aircraft(tables, _aircraft("adab81"))
    _store_aircraft(tables, _aircraft("c0ffee", "FOREIGN"))
    result, journal = _run(tables, model_aircraft_ids=("c0ffee",))
    assert result.model_selectors_ignored is True
    assert [item.aircraft_id for item in result.aircraft] == ["adab81"]
    assert all(item["key"].get("aircraft_id") != "c0ffee" for item in journal)
    assert len(tables.aircraft.calls) == 1


def test_kansas_city_is_rejected_before_any_read():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    result, journal = _run(tables, "Which aircraft are associated with SIGMETs in Kansas City?")
    assert result.region_state is RegionSelectionState.CITY_EXPRESSION
    assert result.region_code is None
    assert result.operations_attempted == 0
    assert journal == []
    assert tables.hazards.calls == []
    assert "CITY_EXPRESSION" in result.limitations


def test_ambiguous_states_are_rejected_before_any_read():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    result, journal = _run(tables, "Compare Kansas and Missouri SIGMETs.")
    assert result.region_state is RegionSelectionState.AMBIGUOUS
    assert result.operations_attempted == 0
    assert result.region_code is None
    assert journal == []
    assert tables.hazards.calls == []
    assert "REGION_AMBIGUOUS" in result.limitations


def test_authorization_refusal_and_failed_read_do_not_open_a_second_path():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    refused, journal = _run(tables, bindings=None)
    assert refused.operations_attempted == 0
    assert journal[0]["dispatched"] is False
    assert journal[0]["refusal"] == "AUTHORIZATION_REFUSED"
    assert tables.hazards.calls == []
    assert "AUTHORIZATION_REFUSED" in refused.limitations

    failed = _Tables()
    failed.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    failed.hazards.gets[(("hazard_id", "sigmet-a"),)] = "RAISE"
    result, journal = _run(failed)
    assert result.operations_attempted == 2
    assert journal[1]["dispatched"] is True
    assert journal[1]["outcome"] == "error"
    assert "READ_FAILED" in result.limitations
    assert failed.hazard_coordinates.calls == []
    assert failed.encounters.calls == []


def test_illegal_query_limit_is_refused_before_dispatch():
    tables = _Tables()
    tables.hazards.queries.append({"Items": [_page("sigmet-a")], "LastEvaluatedKey": None})
    result, journal = _run(tables, page_limit=26)
    assert result.operations_attempted == 0
    assert journal[0]["dispatched"] is False
    assert journal[0]["refusal"] == "QUERY_LIMIT_REFUSED"
    assert tables.hazards.calls == []
