"""Offline Step 31 contracts. No AWS, no planner activation, no live readers."""

from __future__ import annotations

import pytest
from shapely.geometry import Polygon

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.live_ops_public_contracts import LIVE_OPS_MAX_TOOL_CALLS
from wilvor_ai.sprint5_copilot_host import SPRINT5_AI_QUERY_ROUTE_ENABLED
from wilvor_ai.step31_budget import (
    STEP31_OPERATION_LIMIT,
    Step31Operation,
    Step31OperationBudget,
)
from wilvor_ai.step31_population import (
    STEP31_POPULATION_SCHEMA,
    AircraftHazardIntersection,
    AircraftLocationStatus,
    AircraftObservationInput,
    AircraftRetrievalState,
    CoordinateCoverage,
    CoordinateEvidence,
    EncounterPage,
    EncounterRow,
    Step31Currentness,
    Step31HazardObservation,
    Step31PopulationResult,
    Step31VersionRelationship,
    admit_region_overlap,
    investigate_population,
    normalize_aircraft_id,
    sort_aircraft_ids,
    sort_encounter_ids,
    sort_hazard_ids,
)
from wilvor_ai.step31_region_selection import RegionSelectionState, select_user_region
from wilvor_operational.geometry import SpatialStatus, region_to_shapely, spatial_intersects
from wilvor_operational.regions import resolve_region

from tests.fixtures.step31_population_fixtures import (
    EVALUATED_AT,
    KANSAS_QUESTION,
    complete,
    intersecting,
    page_row,
    parent,
)


def _run(question: str = KANSAS_QUESTION, **overrides: object):
    payload = intersecting()
    payload.update(overrides)
    return investigate_population(question, evaluation_time_utc=EVALUATED_AT, **payload)


def test_operation_budget_counts_dispatch_and_refuses_the_seventh():
    budget = Step31OperationBudget()
    assert budget.limit == 6
    assert LIVE_OPS_MAX_TOOL_CALLS == 6
    assert budget.authorize(Step31Operation.QUERY) is True
    assert budget.authorize(Step31Operation.GET_ITEM) is True
    for _ in range(4):
        assert budget.authorize(Step31Operation.QUERY) is True
    assert budget.attempted == 6
    assert budget.remaining == 0
    assert budget.authorize(Step31Operation.GET_ITEM) is False
    assert budget.attempted == 6
    assert budget.budget_refusals == 1
    assert budget.budget_exhausted is True
    assert budget.authorize("Scan") is False
    assert budget.attempted == 6
    assert budget.illegal_refusals == 1
    budget.assert_closed()


def test_kansas_question_selects_kansas_and_ignores_the_model_hint():
    selected = select_user_region(KANSAS_QUESTION, model_region_hint="Missouri")
    assert selected.state is RegionSelectionState.RESOLVED
    assert selected.region_code == "KS"
    assert selected.region_name == "Kansas"
    assert selected.matched_text == "Kansas"
    assert selected.model_hint_used is False
    assert resolve_region("Kansas").region.code == "KS"
    assert resolve_region("Kansas region").resolved is False


def test_region_matching_rejects_arkansas_embedding_and_two_states():
    arkansas = select_user_region("Which SIGMETs overlap Arkansas?")
    assert arkansas.region_code == "AR"
    assert "KS" not in arkansas.distinct_codes
    both = select_user_region("Compare Kansas and Missouri SIGMETs.")
    assert both.state is RegionSelectionState.AMBIGUOUS
    assert both.distinct_codes == ("KS", "MO")
    assert both.region_code is None
    west = select_user_region("SIGMETs over West Virginia")
    assert west.region_code == "WV"
    missing = select_user_region("SIGMETs over the Midwest")
    assert missing.state is RegionSelectionState.UNRESOLVED
    assert select_user_region("SIGMETs for KS").region_code == "KS"
    assert select_user_region("SIGMETs for ks").state is RegionSelectionState.UNRESOLVED


def test_complete_intersection_orders_records_and_does_not_place_the_aircraft():
    result = _run(model_region_hint="Missouri", model_hazard_ids=("sigmet-evil",), model_aircraft_ids=("c0ffee",))
    assert result.schema_version == STEP31_POPULATION_SCHEMA
    assert result.region_code == "KS"
    assert result.operations_attempted == 5
    assert result.operations_remaining == 1
    assert result.budget_exhausted is False
    assert result.verified_zero_minted is False
    assert result.unknown_population is True
    assert result.aircraft_location_status is AircraftLocationStatus.NOT_ESTABLISHED
    assert result.aircraft_hazard_intersection is AircraftHazardIntersection.NOT_EVALUATED
    assert [item.hazard_id for item in result.hazards] == ["sigmet-a"]
    hazard = result.hazards[0]
    assert hazard.overlap is SpatialStatus.INTERSECTS
    assert hazard.coordinate_coverage is CoordinateCoverage.COMPLETE
    assert hazard.currentness is Step31Currentness.CURRENT
    assert hazard.version_relationship is Step31VersionRelationship.VERSION_MATCHED
    assert result.encounters[0].aircraft_id == "adab81"
    assert result.encounters[0].operational_evaluation is AircraftHazardIntersection.NOT_EVALUATED
    assert result.aircraft[0].callsign == "N980DT"
    assert result.aircraft[0].location_in_region is AircraftLocationStatus.NOT_ESTABLISHED
    assert "sigmet-evil" not in [item.hazard_id for item in result.hazards]
    assert "c0ffee" not in [item.aircraft_id for item in result.aircraft]
    assert result.model_selectors_ignored is True
    assert SPRINT5_AI_QUERY_ROUTE_ENABLED is False


def test_non_intersection_does_not_read_encounters():
    result = _run(
        coordinates={"sigmet-a": complete(SpatialStatus.DOES_NOT_INTERSECT)},
        encounters={
            "sigmet-a": EncounterPage(
                (EncounterRow("enc-hidden", "sigmet-a", "adab81", "ver-parent"),),
                False,
            )
        },
    )
    assert result.hazards[0].overlap is SpatialStatus.DOES_NOT_INTERSECT
    assert result.encounters == ()
    assert result.aircraft == ()
    assert result.operations_attempted == 3


def test_truncated_coordinates_cannot_become_an_overlap():
    admitted = admit_region_overlap(
        CoordinateCoverage.TRUNCATED,
        SpatialStatus.INTERSECTS,
    )
    assert admitted is SpatialStatus.UNEVALUATED
    assert admit_region_overlap(CoordinateCoverage.EMPTY, SpatialStatus.DOES_NOT_INTERSECT) is (
        SpatialStatus.UNEVALUATED
    )
    assert admit_region_overlap(CoordinateCoverage.MALFORMED, None) is SpatialStatus.UNEVALUATED
    result = _run(
        coordinates={
            "sigmet-a": CoordinateEvidence(CoordinateCoverage.TRUNCATED, SpatialStatus.INTERSECTS)
        }
    )
    assert result.hazards[0].overlap is SpatialStatus.UNEVALUATED
    assert result.coordinate_page_truncated is True
    assert result.encounters == ()
    assert "COORDINATE_PAGE_TRUNCATED" in result.limitations


def test_existing_evaluator_agrees_with_the_admission_rule():
    region = region_to_shapely(resolve_region("Kansas").region)
    inside = Polygon([(-98.2, 38.2), (-98.0, 38.2), (-98.0, 38.4), (-98.2, 38.4), (-98.2, 38.2)])
    outside = Polygon([(-40.0, 30.0), (-39.8, 30.0), (-39.8, 30.2), (-40.0, 30.2), (-40.0, 30.0)])
    assert region.ok is True
    assert spatial_intersects(inside, region.geometry) is SpatialStatus.INTERSECTS
    assert spatial_intersects(outside, region.geometry) is SpatialStatus.DOES_NOT_INTERSECT
    assert admit_region_overlap(
        CoordinateCoverage.COMPLETE,
        spatial_intersects(inside, region.geometry),
    ) is SpatialStatus.INTERSECTS
    assert admit_region_overlap(
        CoordinateCoverage.TRUNCATED,
        spatial_intersects(inside, region.geometry),
    ) is SpatialStatus.UNEVALUATED


def test_multiple_hazards_encounters_and_shared_aircraft_stay_ordered():
    assert sort_hazard_ids(["sigmet-b", "sigmet-a", "sigmet-a"]) == ("sigmet-a", "sigmet-b")
    assert sort_encounter_ids(["enc-2", "enc-1"]) == ("enc-1", "enc-2")
    assert sort_aircraft_ids(["ADAB81", "aa0001", "ADAB81"]) == ("aa0001", "adab81")
    assert normalize_aircraft_id("not an id") is None
    hazards = (
        page_row("sigmet-b"),
        page_row("sigmet-a"),
        page_row("metar-1", product="METAR"),
    )
    result = _run(
        hazard_page=hazards,
        parents={
            "sigmet-a": parent("sigmet-a"),
            "sigmet-b": parent("sigmet-b"),
        },
        coordinates={
            "sigmet-a": complete(SpatialStatus.INTERSECTS),
            "sigmet-b": complete(SpatialStatus.DOES_NOT_INTERSECT),
        },
        encounters={
            "sigmet-a": EncounterPage(
                (
                    EncounterRow("enc-2", "sigmet-a", "ADAB81", "ver-parent"),
                    EncounterRow("enc-1", "sigmet-a", "aa0001", "ver-parent"),
                    EncounterRow("enc-2", "sigmet-a", "ADAB81", "ver-parent"),
                ),
                False,
            )
        },
        aircraft={
            "adab81": AircraftObservationInput(True, callsign="N980DT", observed_at_utc=None),
            "aa0001": AircraftObservationInput(True, callsign="UAL9", observed_at_utc=None),
        },
    )
    assert [item.hazard_id for item in result.hazards] == ["sigmet-a"]
    assert "metar-1" not in [item.hazard_id for item in result.hazards]
    assert [item.encounter_id for item in result.encounters] == ["enc-1", "enc-2"]
    assert [item.aircraft_id for item in result.aircraft] == ["aa0001", "adab81"]
    assert result.omitted_hazard_ids == ("sigmet-b",)
    assert result.omitted_aircraft_ids == ()
    assert result.operations_attempted == 6
    assert result.budget_exhausted is True


def test_one_aircraft_on_two_hazards_stops_when_the_budget_is_spent():
    result = _run(
        hazard_page=(page_row("sigmet-a"), page_row("sigmet-b")),
        parents={"sigmet-a": parent("sigmet-a"), "sigmet-b": parent("sigmet-b")},
        coordinates={
            "sigmet-a": complete(SpatialStatus.INTERSECTS),
            "sigmet-b": complete(SpatialStatus.INTERSECTS),
        },
        encounters={
            "sigmet-a": EncounterPage(
                (EncounterRow("enc-a", "sigmet-a", "adab81", "ver-parent"),),
                False,
            ),
            "sigmet-b": EncounterPage(
                (EncounterRow("enc-b", "sigmet-b", "adab81", "ver-parent"),),
                False,
            ),
        },
        aircraft={"adab81": AircraftObservationInput(True, callsign="N980DT")},
    )
    assert [item.encounter_id for item in result.encounters] == ["enc-a"]
    assert result.omitted_hazard_ids == ("sigmet-b",)
    assert [item.aircraft_id for item in result.aircraft] == ["adab81"]
    assert result.omitted_aircraft_ids == ()
    assert result.hazards[0].hazard_id == "sigmet-a"
    assert result.hazards[1].coordinate_coverage is CoordinateCoverage.NOT_READ
    assert result.operations_attempted == 6
    assert result.budget_exhausted is True
    assert "BUDGET_EXHAUSTED" in result.limitations


def test_expired_divergence_mismatch_and_missing_records_stay_distinct():
    result = _run(
        hazard_page=(
            page_row("sigmet-expired", "ver-index"),
            page_row("sigmet-drift", "ver-index"),
        ),
        parents={
            "sigmet-expired": parent("sigmet-expired", current=False),
            "sigmet-drift": parent("sigmet-drift", "ver-parent"),
        },
        coordinates={"sigmet-drift": complete(SpatialStatus.INTERSECTS)},
        encounters={
            "sigmet-drift": EncounterPage(
                (
                    EncounterRow("enc-drift", "sigmet-drift", "missing1", "ver-other"),
                    EncounterRow("enc-blank", "sigmet-drift", None, "ver-parent"),
                    EncounterRow("bad id", "sigmet-drift", "adab81", "ver-parent"),
                ),
                True,
            )
        },
        aircraft={"missing1": AircraftObservationInput(False)},
        hazard_page_truncated=True,
    )
    by_id = {item.hazard_id: item for item in result.hazards}
    assert by_id["sigmet-expired"].currentness is Step31Currentness.NOT_CURRENT
    assert by_id["sigmet-expired"].overlap is SpatialStatus.UNEVALUATED
    assert by_id["sigmet-drift"].version_relationship is Step31VersionRelationship.VERSION_MISMATCH
    assert by_id["sigmet-drift"].selected_source_version == "ver-parent"
    assert by_id["sigmet-drift"].observed_source_version == "ver-index"
    missing_parent = _run(
        hazard_page=(page_row("sigmet-gap"),),
        parents={"sigmet-gap": None},
        coordinates={},
        encounters={},
        aircraft={},
    )
    assert missing_parent.hazards[0].version_relationship is Step31VersionRelationship.HAZARD_MISSING
    drift = next(item for item in result.encounters if item.encounter_id == "enc-drift")
    assert drift.version_relationship is Step31VersionRelationship.VERSION_MISMATCH
    blank = next(item for item in result.encounters if item.encounter_id == "enc-blank")
    assert blank.aircraft_id is None
    assert "bad id" not in [item.encounter_id for item in result.encounters]
    assert result.aircraft[0].aircraft_id == "missing1"
    assert result.aircraft[0].retrieval is AircraftRetrievalState.MISSING
    assert result.hazard_page_truncated is True
    assert result.encounter_page_truncated is True
    assert "HAZARD_PAGE_TRUNCATED" in result.limitations
    assert "ENCOUNTER_PAGE_TRUNCATED" in result.limitations
    assert "MALFORMED_IDENTIFIER" in result.limitations


def test_budget_exhaustion_at_each_stage_names_only_known_omissions():
    full = Step31OperationBudget()
    for _ in range(6):
        full.authorize(Step31Operation.QUERY)
    before_page = _run(budget=full)
    assert before_page.operations_attempted == 6
    assert before_page.hazards == ()
    assert before_page.omitted_hazard_ids == ()
    assert before_page.budget_exhausted is True

    five = Step31OperationBudget()
    for _ in range(5):
        five.authorize(Step31Operation.GET_ITEM)
    after_page = _run(
        budget=five,
        hazard_page=(page_row("sigmet-a"), page_row("sigmet-b")),
    )
    assert after_page.hazards == ()
    assert after_page.omitted_hazard_ids == ("sigmet-a", "sigmet-b")
    assert after_page.operations_attempted == 6

    four = Step31OperationBudget()
    for _ in range(4):
        four.authorize(Step31Operation.QUERY)
    parent_only = _run(budget=four)
    assert parent_only.hazards[0].coordinate_coverage is CoordinateCoverage.NOT_READ
    assert parent_only.hazards[0].overlap is SpatialStatus.UNEVALUATED
    assert parent_only.omitted_hazard_ids == ("sigmet-a",)
    assert parent_only.encounters == ()


def test_kansas_city_is_rejected_before_any_read():
    selected = select_user_region("Which SIGMETs overlap Kansas City?")
    assert selected.state is RegionSelectionState.CITY_EXPRESSION
    assert selected.region_code is None
    region = select_user_region(KANSAS_QUESTION)
    assert region.region_code == "KS"
    result = investigate_population(
        "Which SIGMETs overlap Kansas City?",
        evaluation_time_utc=EVALUATED_AT,
        hazard_page=(page_row("sigmet-a"),),
        parents={"sigmet-a": parent("sigmet-a")},
    )
    assert result.region_state is RegionSelectionState.CITY_EXPRESSION
    assert result.operations_attempted == 0
    assert result.hazards == ()
    assert "CITY_EXPRESSION" in result.limitations


def test_ambiguous_region_and_illegal_overlap_fail_closed():
    result = investigate_population(
        "Compare Kansas and Missouri SIGMETs.",
        evaluation_time_utc=EVALUATED_AT,
        hazard_page=(page_row("sigmet-a"),),
        parents={"sigmet-a": parent("sigmet-a")},
    )
    assert result.region_state is RegionSelectionState.AMBIGUOUS
    assert result.operations_attempted == 0
    assert result.hazards == ()
    assert "REGION_AMBIGUOUS" in result.limitations
    illegal = Step31HazardObservation(
        hazard_id="sigmet-a",
        product_type="SIGMET",
        selected_source_version="ver-parent",
        observed_source_version="ver-parent",
        currentness=Step31Currentness.CURRENT,
        overlap=SpatialStatus.INTERSECTS,
        coordinate_coverage=CoordinateCoverage.TRUNCATED,
        version_relationship=Step31VersionRelationship.VERSION_MATCHED,
    )
    with pytest.raises(ContractValidationError, match="truncated_geometry_is_not_overlap"):
        Step31PopulationResult(
            schema_version=STEP31_POPULATION_SCHEMA,
            user_text=KANSAS_QUESTION,
            region_code="KS",
            region_state=RegionSelectionState.RESOLVED,
            evaluation_time_utc=EVALUATED_AT,
            hazards=(illegal,),
            encounters=(),
            aircraft=(),
            hazard_page_truncated=False,
            coordinate_page_truncated=False,
            encounter_page_truncated=False,
            budget_exhausted=False,
            operations_attempted=0,
            operations_remaining=6,
            omitted_hazard_ids=(),
            omitted_aircraft_ids=(),
            unknown_population=True,
            aircraft_location_status=AircraftLocationStatus.NOT_ESTABLISHED,
            aircraft_hazard_intersection=AircraftHazardIntersection.NOT_EVALUATED,
            verified_zero_minted=False,
            limitations=(),
            model_selectors_ignored=False,
        )
