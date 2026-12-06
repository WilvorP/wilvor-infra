"""Offline negative cases for Step 29 hazard enrichment.

These tests use in-memory tables and the authorized operator-read wrappers.
They do not call AWS or Anthropic.
"""

from __future__ import annotations

from tests.contracts.test_local_dev_copilot import (
    NOW,
    _aircraft_call,
    _assert_preview_closed,
    _bounded_encounter_page,
    _encounter_call,
    _hazard_row,
    _row,
    _run_hazards,
    _terminal,
)
from wilvor_ai.live_ops_model_contracts import (
    LiveOpsModelDecision,
    LiveOpsModelDecisionKind,
)
from wilvor_ai.model_contracts import ProposedToolCall


AIRCRAFT_ID = "adab81"
CALLSIGN = "N980DT"
QUESTION = (
    "Investigate the current weather-hazard encounter candidates for aircraft ADAB81. "
    "Retrieve the linked hazard records, show their types, severity, validity periods, "
    "and source versions, and identify any missing, mismatched, or unevaluated relationships."
)
AIRCRAFT_TABLE = "wilvor-dev-aircraft-current-state"
ENCOUNTER_TABLE = "wilvor-dev-aircraft-hazard-encounter"
HAZARD_TABLE = "wilvor-dev-active-hazards"
ENCOUNTER_INDEX = "aircraft_id-detected_at_epoch-index"

BASELINE = (
    ("enc-conv", "sigmet-convective-01", "ver-convective-a", "CONVECTIVE", "MODERATE"),
    ("enc-ice", "sigmet-icing-01", "ver-icing-a", "ICING", "SEVERE"),
    ("enc-turb", "sigmet-turbulence-01", "ver-turbulence-a", "TURBULENCE", "LIGHT"),
)


def _aircraft():
    return _row(
        aircraft_id=AIRCRAFT_ID,
        callsign=CALLSIGN,
        freshness_status="FRESH",
        expires_at_epoch=NOW + 500,
    )


def _encounter(encounter_id, hazard_id, version, *, aircraft_id=AIRCRAFT_ID, state="DETECTED", detected_at=1):
    return {
        "encounter_id": encounter_id,
        "aircraft_id": aircraft_id,
        "projection_id": "projection-adab81",
        "hazard_id": hazard_id,
        "hazard_source_version": version,
        "hazard_type": "CONVECTIVE",
        "severity": "MODERATE",
        "encounter_state": state,
        "detected_at_epoch": detected_at,
        "geometry_overlap_status": "NOT_EVALUATED",
        "time_overlap_status": "NOT_EVALUATED",
        "altitude_overlap_status": "NOT_EVALUATED",
    }


def _baseline_encounters():
    return [
        _encounter(encounter_id, hazard_id, version, detected_at=index + 1)
        for index, (encounter_id, hazard_id, version, _kind, _severity) in enumerate(BASELINE)
    ]


def _baseline_hazards(**overrides):
    stored = {}
    for _encounter_id, hazard_id, version, kind, severity in BASELINE:
        stored[hazard_id] = _hazard_row(
            hazard_id,
            source_version=version,
            product_type="SIGMET",
            hazard_type=kind,
            severity=severity,
        )
    for hazard_id, changes in overrides.items():
        if changes is None:
            stored.pop(hazard_id, None)
        else:
            stored[hazard_id].update(changes)
    return stored


def _decisions(*extra):
    return [_aircraft_call(AIRCRAFT_ID), _encounter_call(AIRCRAFT_ID), *extra, _terminal()]


def _investigate(encounters, hazards, *, decisions=None):
    return _run_hazards(
        decisions if decisions is not None else _decisions(),
        encounters,
        hazards,
        user_text=QUESTION,
        item=_aircraft(),
        encounter_page=_bounded_encounter_page,
    )


def _operations(journal):
    return [
        (
            item.get("operation"),
            item.get("table"),
            item.get("indexName"),
            item.get("limit"),
        )
        for item in journal
    ]


def _assert_bounded(journal):
    assert [item for item in journal if item.get("operation") == "Scan"] == []
    for item in journal:
        if item.get("operation") != "Query":
            continue
        limit = item.get("limit")
        assert type(limit) is int and not isinstance(limit, bool)
        assert 1 <= limit <= 25
        assert item.get("bounded") is True
    assert all(item.get("bounded") is True for item in journal)


def _assert_closed(result):
    _assert_preview_closed(result)
    answer = result["developerPreview"]["answer"].lower()
    assert "verified risk" not in answer
    assert "confirmed geometric" not in answer
    assert "sigmet intersection" not in answer


def _cards(result):
    return {
        card["hazardId"]: card
        for card in result["developerPreview"]["hazardEnrichment"]["hazards"]
    }


def _standard_prefix():
    return [
        ("GetItem", AIRCRAFT_TABLE, None, None),
        ("GetItem", AIRCRAFT_TABLE, None, None),
        ("Query", ENCOUNTER_TABLE, ENCOUNTER_INDEX, 25),
    ]


def _hazard_ops(hazard_ids):
    return [("GetItem", HAZARD_TABLE, None, None) for _hazard_id in hazard_ids]


def test_baseline_three_sigmets_match_versions():
    result, journal, hazards = _investigate(_baseline_encounters(), _baseline_hazards())
    enrichment = result["developerPreview"]["hazardEnrichment"]
    cards = _cards(result)

    assert enrichment["candidateCount"] == 3
    assert enrichment["distinctHazardCount"] == 3
    assert enrichment["enrichedCount"] == 3
    assert enrichment["omittedCount"] == 0
    assert enrichment["truncated"] is False
    assert enrichment["budgetExhausted"] is False
    assert enrichment["geometryStatus"] == "NOT_EVALUATED"
    assert [card["hazardId"] for card in enrichment["hazards"]] == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    for _encounter_id, hazard_id, version, kind, severity in BASELINE:
        card = cards[hazard_id]
        assert card["relationshipState"] == "VERSION_MATCHED"
        assert card["encounterSelectedSourceVersion"] == version
        assert card["observedSourceVersion"] == version
        assert card["productType"] == "SIGMET"
        assert card["hazardType"] == kind
        assert card["severity"] == severity
        assert card["currentness"] == "CURRENT"
        assert card["geometryStatus"] == "NOT_EVALUATED"
        assert card["attributesBelongToSelectedVersion"] is True
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_missing_hazard_stays_a_candidate_without_fabricated_attributes():
    stored = _baseline_hazards()
    del stored["sigmet-icing-01"]
    result, journal, hazards = _investigate(_baseline_encounters(), stored)
    cards = _cards(result)
    missing = cards["sigmet-icing-01"]

    assert result["developerPreview"]["hazardEnrichment"]["candidateCount"] == 3
    assert missing["encounterId"] == "enc-ice"
    assert missing["relationshipState"] == "HAZARD_MISSING"
    assert missing["hazardType"] is None
    assert missing["severity"] is None
    assert missing["productType"] is None
    assert missing["observedSourceVersion"] is None
    assert missing["attributesBelongToSelectedVersion"] is False
    assert cards["sigmet-convective-01"]["relationshipState"] == "VERSION_MATCHED"
    assert cards["sigmet-turbulence-01"]["relationshipState"] == "VERSION_MATCHED"
    assert "was not replaced" in result["developerPreview"]["answer"]
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_source_version_mismatch_leaves_the_other_hazards_reportable():
    stored = _baseline_hazards(**{"sigmet-icing-01": {"source_version": "ver-icing-b"}})
    result, journal, hazards = _investigate(_baseline_encounters(), stored)
    cards = _cards(result)
    mismatched = cards["sigmet-icing-01"]

    assert mismatched["relationshipState"] == "VERSION_MISMATCH"
    assert mismatched["encounterSelectedSourceVersion"] == "ver-icing-a"
    assert mismatched["observedSourceVersion"] == "ver-icing-b"
    assert mismatched["hazardType"] is None
    assert mismatched["severity"] is None
    assert mismatched["currentness"] == "NOT_EVALUATED"
    assert mismatched["attributesBelongToSelectedVersion"] is False
    assert "VERSION_MISMATCH" in mismatched["limitations"]
    assert cards["sigmet-convective-01"]["relationshipState"] == "VERSION_MATCHED"
    assert cards["sigmet-convective-01"]["hazardType"] == "CONVECTIVE"
    assert cards["sigmet-turbulence-01"]["relationshipState"] == "VERSION_MATCHED"
    assert cards["sigmet-turbulence-01"]["severity"] == "LIGHT"
    assert "was not replaced" in result["developerPreview"]["answer"]
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_expired_active_hazard_is_not_current():
    stored = _baseline_hazards(**{
        "sigmet-turbulence-01": {
            "status": "ACTIVE",
            "materialization_status": "READY",
            "valid_to_epoch": NOW - 5,
            "valid_to_utc": "2026-11-07T17:00:00Z",
        }
    })
    result, journal, hazards = _investigate(_baseline_encounters(), stored)
    cards = _cards(result)
    expired = cards["sigmet-turbulence-01"]

    assert expired["relationshipState"] == "VERSION_MATCHED"
    assert expired["lifecycleStatus"] == "ACTIVE"
    assert expired["currentness"] == "NOT_CURRENT"
    assert expired["hazardType"] == "TURBULENCE"
    assert "HAZARD_NOT_CURRENT" in expired["limitations"]
    assert cards["sigmet-convective-01"]["currentness"] == "CURRENT"
    assert cards["sigmet-icing-01"]["currentness"] == "CURRENT"
    assert "Active status alone was not treated as currentness" in result["developerPreview"]["answer"]
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_duplicate_encounters_read_one_hazard():
    encounters = [
        _encounter("enc-3", "sigmet-convective-01", "ver-convective-a", detected_at=3),
        _encounter("enc-1", "sigmet-convective-01", "ver-convective-a", detected_at=1),
        _encounter("enc-2", "sigmet-convective-01", "ver-convective-a", detected_at=2),
    ]
    stored = {
        "sigmet-convective-01": _hazard_row(
            "sigmet-convective-01",
            source_version="ver-convective-a",
            product_type="SIGMET",
            hazard_type="CONVECTIVE",
            severity="MODERATE",
        )
    }
    result, journal, hazards = _investigate(encounters, stored)
    enrichment = result["developerPreview"]["hazardEnrichment"]
    card = enrichment["hazards"][0]

    assert enrichment["candidateCount"] == 3
    assert enrichment["distinctHazardCount"] == 1
    assert enrichment["enrichedCount"] == 1
    assert card["encounterIds"] == ["enc-1", "enc-2", "enc-3"]
    assert card["relationshipState"] == "VERSION_MATCHED"
    assert hazards.gets == ["sigmet-convective-01"]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(["sigmet-convective-01"])
    _assert_bounded(journal)
    _assert_closed(result)


def test_five_distinct_hazards_enrich_three_in_sorted_order():
    names = (
        "sigmet-wind-01",
        "sigmet-convective-01",
        "sigmet-dust-01",
        "sigmet-turbulence-01",
        "sigmet-icing-01",
    )
    encounters = [
        _encounter(f"enc-{index}", hazard_id, f"ver-{index}", detected_at=index)
        for index, hazard_id in enumerate(names, start=1)
    ]
    stored = {
        hazard_id: _hazard_row(hazard_id, source_version=f"ver-{index}", product_type="SIGMET")
        for index, hazard_id in enumerate(names, start=1)
    }
    result, journal, hazards = _investigate(encounters, stored)
    enrichment = result["developerPreview"]["hazardEnrichment"]

    assert enrichment["candidateCount"] == 5
    assert enrichment["distinctHazardCount"] == 5
    assert enrichment["enrichedCount"] == 3
    assert enrichment["truncated"] is True
    assert enrichment["budgetExhausted"] is False
    assert [card["hazardId"] for card in enrichment["hazards"]] == [
        "sigmet-convective-01",
        "sigmet-dust-01",
        "sigmet-icing-01",
    ]
    assert enrichment["omittedHazardIds"] == ["sigmet-turbulence-01", "sigmet-wind-01"]
    assert "investigation is incomplete" in result["developerPreview"]["answer"]
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-dust-01",
        "sigmet-icing-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_no_encounter_candidates_do_not_read_hazards():
    result, journal, hazards = _investigate([], {})
    enrichment = result["developerPreview"]["hazardEnrichment"]

    assert enrichment["candidateCount"] == 0
    assert enrichment["enrichedCount"] == 0
    assert enrichment["hazards"] == []
    assert "does not mean the aircraft is free from hazards" in result["developerPreview"]["answer"]
    assert hazards.gets == []
    assert _operations(journal) == _standard_prefix()
    _assert_bounded(journal)
    _assert_closed(result)


def test_candidate_without_a_hazard_id_is_not_enriched():
    encounters = [
        _encounter("enc-blank", "", "", detected_at=1),
        *_baseline_encounters(),
    ]
    encounters[0]["hazard_id"] = ""
    result, journal, hazards = _investigate(encounters, _baseline_hazards())
    enrichment = result["developerPreview"]["hazardEnrichment"]
    encounter = next(
        item for item in result["developerPreview"]["toolResults"]
        if item["toolName"] == "search_current_encounters"
    )

    assert encounter["status"] == "PARTIAL"
    assert encounter["encounterCandidateCount"] == 3
    assert enrichment["candidateCount"] == 3
    assert "" not in hazards.gets
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_candidate_for_another_aircraft_is_not_read():
    encounters = [
        *_baseline_encounters(),
        _encounter("enc-foreign", "sigmet-foreign-01", "ver-foreign", aircraft_id="ffffff", detected_at=9),
    ]
    stored = _baseline_hazards()
    stored["sigmet-foreign-01"] = _hazard_row("sigmet-foreign-01", source_version="ver-foreign")
    result, journal, hazards = _investigate(encounters, stored)
    enrichment = result["developerPreview"]["hazardEnrichment"]

    assert enrichment["candidateCount"] == 3
    assert enrichment["crossAircraftCandidateCount"] == 1
    assert enrichment["returnedCandidateCount"] == 4
    assert "sigmet-foreign-01" not in hazards.gets
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_missing_selected_source_version_does_not_adopt_the_stored_version():
    encounters = _baseline_encounters()
    encounters[1]["hazard_source_version"] = ""
    result, journal, hazards = _investigate(encounters, _baseline_hazards())
    card = _cards(result)["sigmet-icing-01"]

    assert card["relationshipState"] == "SOURCE_VERSION_MISSING"
    assert card["encounterSelectedSourceVersion"] is None
    assert card["observedSourceVersion"] == "ver-icing-a"
    assert card["hazardType"] is None
    assert card["attributesBelongToSelectedVersion"] is False
    assert _cards(result)["sigmet-convective-01"]["relationshipState"] == "VERSION_MATCHED"
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_conflicting_source_versions_for_one_hazard_are_not_chosen():
    encounters = [
        _encounter("enc-a", "sigmet-convective-01", "ver-convective-a", detected_at=1),
        _encounter("enc-b", "sigmet-convective-01", "ver-convective-b", detected_at=2),
        _encounter("enc-ice", "sigmet-icing-01", "ver-icing-a", detected_at=3),
    ]
    stored = {
        "sigmet-convective-01": _hazard_row(
            "sigmet-convective-01",
            source_version="ver-convective-a",
            product_type="SIGMET",
            hazard_type="CONVECTIVE",
        ),
        "sigmet-icing-01": _hazard_row(
            "sigmet-icing-01",
            source_version="ver-icing-a",
            product_type="SIGMET",
            hazard_type="ICING",
        ),
    }
    result, journal, hazards = _investigate(encounters, stored)
    conflict = _cards(result)["sigmet-convective-01"]
    other = _cards(result)["sigmet-icing-01"]

    assert result["developerPreview"]["hazardEnrichment"]["candidateCount"] == 3
    assert result["developerPreview"]["hazardEnrichment"]["distinctHazardCount"] == 2
    assert conflict["encounterIds"] == ["enc-a", "enc-b"]
    assert conflict["relationshipState"] == "NOT_EVALUATED"
    assert conflict["encounterSelectedSourceVersion"] is None
    assert conflict["hazardType"] is None
    assert conflict["attributesBelongToSelectedVersion"] is False
    assert "SELECTED_VERSION_CONFLICT" in conflict["limitations"]
    assert other["relationshipState"] == "VERSION_MATCHED"
    assert other["hazardType"] == "ICING"
    assert hazards.gets == ["sigmet-convective-01", "sigmet-icing-01"]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_truncated_encounter_page_does_not_read_a_later_hazard():
    older = [
        _encounter(
            f"enc-old-{index}",
            f"sigmet-old-{index}",
            f"ver-old-{index}",
            state="SUPERSEDED",
            detected_at=index,
        )
        for index in range(1, 26)
    ]
    hidden = _encounter("enc-hidden", "sigmet-convective-01", "ver-convective-a", detected_at=30)
    stored = {
        "sigmet-convective-01": _hazard_row(
            "sigmet-convective-01",
            source_version="ver-convective-a",
            product_type="SIGMET",
        )
    }
    result, journal, hazards = _investigate([*older, hidden], stored)
    encounter = next(
        item for item in result["developerPreview"]["toolResults"]
        if item["toolName"] == "search_current_encounters"
    )

    assert encounter["encounterCandidateCount"] == 0
    assert result["developerPreview"]["hazardEnrichment"]["enrichedCount"] == 0
    assert any("LastEvaluatedKey" in code for code in encounter["limitations"])
    assert "not an authoritative empty result" in result["developerPreview"]["answer"]
    assert hazards.gets == []
    assert _operations(journal) == _standard_prefix()
    _assert_bounded(journal)
    _assert_closed(result)


def test_model_unrelated_hazard_id_is_not_read():
    unrelated = LiveOpsModelDecision(
        kind=LiveOpsModelDecisionKind.TOOL_CALLS,
        tool_calls=(
            ProposedToolCall(
                name="get_hazard_operational_context",
                arguments={"hazard_id": "sigmet-unrelated-01"},
            ),
        ),
    )
    stored = _baseline_hazards()
    stored["sigmet-unrelated-01"] = _hazard_row(
        "sigmet-unrelated-01",
        source_version="ver-unrelated",
        product_type="SIGMET",
    )
    result, journal, hazards = _investigate(
        _baseline_encounters(),
        stored,
        decisions=_decisions(unrelated),
    )

    assert "sigmet-unrelated-01" not in hazards.gets
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)


def test_budget_exhaustion_stops_before_the_last_eligible_hazard(monkeypatch):
    monkeypatch.setattr(
        "wilvor_ai.local_dev_copilot._LOCAL_PREVIEW_TOTAL_TOOL_EXECUTIONS",
        4,
    )
    result, journal, hazards = _investigate(_baseline_encounters(), _baseline_hazards())
    enrichment = result["developerPreview"]["hazardEnrichment"]

    assert enrichment["candidateCount"] == 3
    assert enrichment["enrichedCount"] == 2
    assert enrichment["budgetExhausted"] is True
    assert enrichment["omittedHazardIds"] == ["sigmet-turbulence-01"]
    assert [card["hazardId"] for card in enrichment["hazards"]] == [
        "sigmet-convective-01",
        "sigmet-icing-01",
    ]
    assert "read budget was exhausted" in result["developerPreview"]["answer"]
    assert "sigmet-turbulence-01" in result["developerPreview"]["answer"]
    assert hazards.gets == ["sigmet-convective-01", "sigmet-icing-01"]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)
