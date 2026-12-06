"""Projection of Step 31 population results. No AWS and no planner changes."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.step31_evidence import (
    STEP31_EVIDENCE_SCHEMA,
    describe_population_evidence,
    project_population_evidence,
    project_preview_outcome,
)
from wilvor_ai.step31_population import (
    AircraftObservationInput,
    CoordinateCoverage,
    CoordinateEvidence,
    EncounterPage,
    EncounterRow,
    investigate_population,
)
from wilvor_ai.step31_preview import Step31PreviewOutcome
from wilvor_operational.geometry import SpatialStatus

from tests.fixtures.step31_population_fixtures import (
    EVALUATED_AT,
    KANSAS_QUESTION,
    intersecting,
    page_row,
    parent,
)


def _project(**overrides: object):
    payload = intersecting()
    payload.update(overrides)
    result = investigate_population(KANSAS_QUESTION, evaluation_time_utc=EVALUATED_AT, **payload)
    refusals = 1 if result.budget_exhausted else 0
    return project_population_evidence(
        result,
        application_request_time_utc="2026-11-07T21:00:00Z",
        budget_refusals=refusals,
    ), result


def test_complete_chain_projects_observed_subset_counts_and_closed_flags():
    view, result = _project()
    assert view["schemaVersion"] == STEP31_EVIDENCE_SCHEMA
    assert view["presentation"] == "REGION_POPULATION"
    assert view["regionCode"] == "KS"
    assert view["regionName"] == "Kansas"
    assert view["geographicScope"] == "Kansas state polygon"
    assert view["evaluationTimeUtc"] == EVALUATED_AT
    assert view["applicationRequestTimeUtc"] == "2026-11-07T21:00:00Z"
    assert view["claimsAdmitted"] is False
    assert view["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert view["productionAuthority"] == "DENIED"
    assert view["productionAiActive"] is False
    assert view["verifiedZeroMinted"] is False
    assert view["authoritativeZero"] is False
    assert view["unknownPopulation"] is True
    assert view["aircraftLocationStatus"] == "NOT_ESTABLISHED"
    assert view["aircraftHazardIntersection"] == "NOT_EVALUATED"
    assert view["operationsAttempted"] == 5
    assert view["operationsRemaining"] == 1
    assert view["seventhReadRefused"] is False
    assert view["specialistToolCalls"] == 0
    assert view["counts"] == {
        "hazardCandidatesObserved": 1,
        "hazardsEvaluatedForOverlap": 1,
        "hazardsIntersecting": 1,
        "encounterCandidates": 1,
        "distinctAircraftIds": 1,
        "aircraftRecordsRetrieved": 1,
        "knownOmittedHazards": 0,
        "knownOmittedAircraft": 0,
    }
    hazard = view["hazards"][0]
    assert hazard["overlap"] == "INTERSECTS"
    assert "does not place a linked aircraft" in hazard["overlapWording"]
    assert hazard["validFromUtc"] is None
    assert view["aircraft"][0]["callsign"] == "N980DT"
    assert view["aircraft"][0]["observedAtUtc"] == "2026-12-06T03:50:00Z"
    assert view["aircraft"][0]["locationInRegion"] == "NOT_ESTABLISHED"
    assert view["encounters"][0]["operationalEvaluation"] == "NOT_EVALUATED"
    assert "Five of six permitted DynamoDB operations were used." in view["coverageStatements"][0]
    assert "refused a further" not in " ".join(view["coverageStatements"])
    assert result.verified_zero_minted is False


def test_multiple_encounters_version_mismatch_and_expired_parent_stay_distinct():
    view, _result = _project(
        hazard_page=(page_row("sigmet-a", "ver-index"), page_row("sigmet-old")),
        parents={
            "sigmet-a": parent("sigmet-a"),
            "sigmet-old": parent("sigmet-old", current=False),
        },
        coordinates={"sigmet-a": CoordinateEvidence(CoordinateCoverage.COMPLETE, SpatialStatus.INTERSECTS)},
        encounters={
            "sigmet-a": EncounterPage(
                (
                    EncounterRow("enc-2", "sigmet-a", "adab81", "ver-other"),
                    EncounterRow("enc-1", "sigmet-a", "adab81", "ver-parent"),
                    EncounterRow("enc-blank", "sigmet-a", None, "ver-parent"),
                ),
                False,
            )
        },
    )
    assert [item["encounterId"] for item in view["encounters"]] == ["enc-1", "enc-2", "enc-blank"]
    assert len(view["aircraft"]) == 1
    mismatch = next(item for item in view["encounters"] if item["encounterId"] == "enc-2")
    assert mismatch["encounterSourceVersion"] == "ver-other"
    assert mismatch["parentSourceVersion"] == "ver-parent"
    assert mismatch["versionRelationship"] == "VERSION_MISMATCH"
    hazard = next(item for item in view["hazards"] if item["hazardId"] == "sigmet-a")
    assert hazard["selectedSourceVersion"] == "ver-parent"
    assert hazard["observedSourceVersion"] == "ver-index"
    expired = next(item for item in view["hazards"] if item["hazardId"] == "sigmet-old")
    assert expired["currentness"] == "NOT_CURRENT"
    assert expired["overlap"] == "UNEVALUATED"
    blank = next(item for item in view["encounters"] if item["encounterId"] == "enc-blank")
    assert blank["aircraftId"] is None


def test_truncated_coordinates_omissions_missing_aircraft_and_budget_boundaries():
    truncated, _result = _project(
        coordinates={"sigmet-a": CoordinateEvidence(CoordinateCoverage.TRUNCATED, SpatialStatus.INTERSECTS)},
    )
    assert truncated["hazards"][0]["overlap"] == "UNEVALUATED"
    assert truncated["hazards"][0]["coordinateCoverage"] == "TRUNCATED"
    assert truncated["encounters"] == []
    assert truncated["coordinatePageTruncated"] is True
    truncated_text = describe_population_evidence(truncated)
    assert "Overlap for that hazard stays unevaluated." in truncated_text
    assert "1 had complete geometry intersecting" not in truncated_text

    omitted, _result = _project(
        hazard_page=(page_row("sigmet-a"), page_row("sigmet-b")),
        parents={"sigmet-a": parent("sigmet-a"), "sigmet-b": parent("sigmet-b")},
        coordinates={
            "sigmet-a": CoordinateEvidence(CoordinateCoverage.COMPLETE, SpatialStatus.INTERSECTS),
            "sigmet-b": CoordinateEvidence(CoordinateCoverage.COMPLETE, SpatialStatus.INTERSECTS),
        },
        encounters={
            "sigmet-a": EncounterPage((EncounterRow("enc-a", "sigmet-a", "adab81", "ver-parent"),), False),
            "sigmet-b": EncounterPage((EncounterRow("enc-b", "sigmet-b", "aa0001", "ver-parent"),), False),
        },
    )
    assert omitted["omittedHazardIds"] == ["sigmet-b"]
    assert omitted["seventhReadRefused"] is True
    assert "refused a further" in " ".join(omitted["coverageStatements"])
    assert any(item["aircraftId"] == "adab81" and item["retrieval"] == "PRESENT" for item in omitted["aircraft"])

    missing, _result = _project(
        aircraft={"adab81": AircraftObservationInput(False)},
    )
    assert missing["aircraft"][0]["retrieval"] == "MISSING"
    assert missing["aircraft"][0]["callsign"] is None

    full = investigate_population(
        KANSAS_QUESTION,
        evaluation_time_utc=EVALUATED_AT,
        hazard_page=(page_row("sigmet-a"),),
        parents={"sigmet-a": parent("sigmet-a")},
        coordinates={"sigmet-a": CoordinateEvidence(CoordinateCoverage.COMPLETE, SpatialStatus.INTERSECTS)},
        encounters={
            "sigmet-a": EncounterPage(
                (
                    EncounterRow("enc-1", "sigmet-a", "aa0001", "ver-parent"),
                    EncounterRow("enc-2", "sigmet-a", "adab81", "ver-parent"),
                ),
                False,
            )
        },
        aircraft={
            "aa0001": AircraftObservationInput(True, callsign="UAL9"),
            "adab81": AircraftObservationInput(True, callsign="N980DT"),
        },
    )
    six = project_population_evidence(full, budget_refusals=0)
    assert six["operationsAttempted"] == 6
    assert six["seventhReadRefused"] is False
    assert "No further read was refused." in " ".join(six["coverageStatements"])
    assert "refused a further" not in " ".join(six["coverageStatements"])


def test_empty_page_city_expression_and_refusals_do_not_mint_a_zero():
    empty, _result = _project(hazard_page=(), parents={}, coordinates={}, encounters={}, aircraft={})
    assert empty["observedEmptyHazardPage"] is True
    assert empty["counts"]["hazardCandidatesObserved"] == 0
    assert empty["authoritativeZero"] is False
    assert "not an authoritative zero" in " ".join(empty["coverageStatements"])
    empty_text = describe_population_evidence(empty)
    assert "not a finding that the state has no SIGMETs" in empty_text
    assert "not an authoritative zero" in empty_text

    city = investigate_population(
        "Which aircraft are associated with SIGMETs in Kansas City?",
        evaluation_time_utc=EVALUATED_AT,
        hazard_page=(page_row("sigmet-a"),),
        parents={"sigmet-a": parent("sigmet-a")},
    )
    projected = project_population_evidence(city)
    assert projected["regionState"] == "CITY_EXPRESSION"
    assert projected["regionCode"] is None
    assert projected["hazards"] == []
    assert projected["observedEmptyHazardPage"] is False

    refused = project_preview_outcome(
        Step31PreviewOutcome(
            refusal="UNSUPPORTED",
            population=None,
            operation_budget=None,
            step31_journal=(),
            operator_journal=(),
        )
    )
    assert refused["presentation"] == "REGION_POPULATION_REFUSAL"
    assert refused["refusal"] == "UNSUPPORTED"
    assert "hazards" not in refused
    rejected = project_preview_outcome(
        Step31PreviewOutcome(
            refusal="PLANNER_REJECTED",
            population=None,
            operation_budget=None,
            step31_journal=(),
            operator_journal=(),
        )
    )
    assert rejected["refusal"] == "PLANNER_REJECTED"
    refusal_text = describe_population_evidence(refused)
    assert "did not run" in refusal_text
    assert "Kansas" not in refusal_text


def test_narrative_reports_observed_findings_without_a_specialist_call():
    view, _result = _project()
    text = describe_population_evidence(view)
    assert "Regional investigation for Kansas (KS)" in text
    assert "observed 1 hazard candidates" in text
    assert "1 had complete geometry intersecting that polygon" in text
    assert "referenced aircraft adab81" in text
    assert "Aircraft adab81 (N980DT) was retrieved" in text
    assert "NOT_ESTABLISHED" in text
    assert "NOT_EVALUATED" in text
    assert "not a verified aircraft impact" in text
    assert "Five of six permitted DynamoDB operations were used." in text
    assert "No specialist tool observations" not in text
    assert "all aircraft" not in text.lower()

    partial = dict(view)
    partial["operationsAttempted"] = 6
    partial["operationsRemaining"] = 0
    partial["seventhReadRefused"] = True
    partial["budgetExhausted"] = True
    partial["aircraft"] = [
        {
            **view["aircraft"][0],
            "aircraftId": "a84e3f",
            "callsign": None,
            "observedAtUtc": None,
            "retrieval": "NOT_RETRIEVED",
        }
    ]
    partial["encounters"] = [{**view["encounters"][0], "aircraftId": "a84e3f"}]
    partial["counts"] = {**view["counts"], "aircraftRecordsRetrieved": 0}
    limited = describe_population_evidence(partial)
    assert "a84e3f" in limited
    assert "was not retrieved" in limited
    assert "refused a further DynamoDB operation after 6 of 6" in limited
    assert "No further read was refused" not in limited
    assert "inside the state" in limited


def test_projection_rejects_a_false_overlap_and_does_not_read():
    result = investigate_population(KANSAS_QUESTION, evaluation_time_utc=EVALUATED_AT, **intersecting())
    with pytest.raises(ContractValidationError, match="budget_exhaustion_mismatch"):
        project_population_evidence(result, budget_refusals=1)
    source = Path(__file__).resolve().parents[2] / "functions" / "shared" / "wilvor_ai" / "step31_evidence.py"
    names = [node.id for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))) if isinstance(node, ast.Name)]
    assert "query_all" not in names
    assert "boto3" not in names
    copilot = (
        Path(__file__).resolve().parents[2] / "functions" / "shared" / "wilvor_ai" / "local_dev_copilot.py"
    ).read_text(encoding="utf-8")
    assert "describe_population_evidence" in copilot
    assert "read_region_population" not in copilot
