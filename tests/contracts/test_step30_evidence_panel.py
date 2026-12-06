"""Evidence projection for encounter and hazard rows already retrieved.

These tests do not add DynamoDB reads. They assert the evidence envelope
built from the existing authorized tool results.
"""

from __future__ import annotations

from tests.contracts.test_local_dev_copilot import (
    NOW,
    TEXT,
    _aircraft_call,
    _assert_preview_closed,
    _hazard_row,
    _run_specialist,
    _terminal,
)
from tests.contracts.test_step29_negative_cases import (
    BASELINE,
    _assert_bounded,
    _assert_closed,
    _baseline_encounters,
    _baseline_hazards,
    _encounter,
    _hazard_ops,
    _investigate,
    _operations,
    _standard_prefix,
)


def _kinds(result):
    return [item["entityKind"] for item in result["evidence"]]


def _by_kind(result, kind):
    return [item for item in result["evidence"] if item["entityKind"] == kind]


def _relationship(result, hazard_id):
    return next(item for item in _by_kind(result, "HAZARD") if item["hazardId"] == hazard_id)


def _assert_admission(result):
    _assert_preview_closed(result)
    assert result["assistantText"] == result["statusText"]
    assert result["pageEmpty"] is (len(result["evidence"]) == 0)
    for item in result["evidence"]:
        assert item["verifiedZeroMinted"] is False
        assert item["pageEmpty"] is False
        if item["entityKind"] == "HAZARD":
            assert item["relationship"]["geometryStatus"] == "NOT_EVALUATED"
            assert "GEOMETRY_NOT_EVALUATED" in item["limitationCodes"]


def test_aircraft_only_evidence_has_no_hazard_rows():
    result, journal, _aircraft = _run_specialist([_aircraft_call(), _terminal()], user_text=TEXT)

    assert _kinds(result) == ["AIRCRAFT"]
    aircraft = result["evidence"][0]
    assert aircraft["entityId"] == "adb65b"
    assert aircraft["hazardId"] is None
    assert aircraft["encounterId"] is None
    assert "relationship" not in aircraft
    assert result["pageEmpty"] is False
    assert result["truncated"] is False
    assert result["hasMore"] is False
    assert result["developerPreview"].get("hazardEnrichment") is None
    _assert_bounded(journal)
    _assert_admission(result)


def test_three_linked_hazards_are_projected_without_extra_reads():
    result, journal, hazards = _investigate(_baseline_encounters(), _baseline_hazards())

    assert _kinds(result)[:1] == ["AIRCRAFT"]
    assert len(_by_kind(result, "ENCOUNTER")) == 3
    assert [item["hazardId"] for item in _by_kind(result, "HAZARD")] == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert result["pageEmpty"] is False
    assert result["truncated"] is False
    for encounter_id, hazard_id, version, kind, severity in BASELINE:
        card = _relationship(result, hazard_id)
        relationship = card["relationship"]
        assert encounter_id in relationship["encounterIds"]
        assert card["aircraftId"] == "adab81"
        assert relationship["productType"] == "SIGMET"
        assert relationship["hazardType"] == kind
        assert relationship["severity"] == severity
        assert relationship["relationshipState"] == "VERSION_MATCHED"
        assert relationship["currentness"] == "CURRENT"
        assert relationship["encounterSelectedSourceVersion"] == version
        assert relationship["observedSourceVersion"] == version
        assert card["sourceVersion"] == version
        assert relationship["attributesBelongToSelectedVersion"] is True
        assert relationship["validFromUtc"] == "2026-11-07T18:00:00Z"
        assert relationship["validToUtc"] == "2026-11-07T22:00:00Z"
        assert card["sourceName"] == "wilvor-dev-active-hazards"
        assert card["toolName"] == "get_hazard_operational_context"
    encounter_ids = [item["encounterId"] for item in _by_kind(result, "ENCOUNTER")]
    assert encounter_ids == ["enc-conv", "enc-ice", "enc-turb"]
    assert all("NOT_A_CONFIRMED_OPERATIONAL_IMPACT" in item["limitationCodes"] for item in _by_kind(result, "ENCOUNTER"))
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_bounded(journal)
    _assert_closed(result)
    _assert_admission(result)


def test_missing_hazard_is_projected_without_fabricated_attributes():
    stored = _baseline_hazards()
    del stored["sigmet-icing-01"]
    result, journal, hazards = _investigate(_baseline_encounters(), stored)
    missing = _relationship(result, "sigmet-icing-01")

    assert "enc-ice" in [item["encounterId"] for item in _by_kind(result, "ENCOUNTER")]
    assert missing["relationship"]["relationshipState"] == "HAZARD_MISSING"
    assert missing["relationship"]["hazardType"] is None
    assert missing["relationship"]["severity"] is None
    assert missing["relationship"]["productType"] is None
    assert missing["relationship"]["observedSourceVersion"] is None
    assert missing["sourceVersion"] is None
    assert missing["relationship"]["attributesBelongToSelectedVersion"] is False
    assert missing["relationship"]["encounterSelectedSourceVersion"] == "ver-icing-a"
    assert _relationship(result, "sigmet-convective-01")["relationship"]["relationshipState"] == "VERSION_MATCHED"
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-icing-01",
        "sigmet-turbulence-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_admission(result)


def test_version_mismatch_keeps_both_versions():
    stored = _baseline_hazards(**{"sigmet-icing-01": {"source_version": "ver-icing-b"}})
    result, _journal, _hazards = _investigate(_baseline_encounters(), stored)
    mismatched = _relationship(result, "sigmet-icing-01")["relationship"]

    assert mismatched["relationshipState"] == "VERSION_MISMATCH"
    assert mismatched["encounterSelectedSourceVersion"] == "ver-icing-a"
    assert mismatched["observedSourceVersion"] == "ver-icing-b"
    assert mismatched["hazardType"] is None
    assert mismatched["severity"] is None
    assert mismatched["currentness"] == "NOT_EVALUATED"
    assert mismatched["attributesBelongToSelectedVersion"] is False
    assert _relationship(result, "sigmet-convective-01")["relationship"]["hazardType"] == "CONVECTIVE"
    _assert_admission(result)


def test_expired_hazard_stays_version_matched_and_not_current():
    stored = _baseline_hazards(**{
        "sigmet-turbulence-01": {
            "status": "ACTIVE",
            "materialization_status": "READY",
            "valid_to_epoch": NOW - 5,
            "valid_to_utc": "2026-11-07T17:00:00Z",
        }
    })
    result, _journal, _hazards = _investigate(_baseline_encounters(), stored)
    expired = _relationship(result, "sigmet-turbulence-01")

    assert expired["relationship"]["relationshipState"] == "VERSION_MATCHED"
    assert expired["relationship"]["currentness"] == "NOT_CURRENT"
    assert expired["relationship"]["lifecycleStatus"] == "ACTIVE"
    assert expired["relationship"]["hazardType"] == "TURBULENCE"
    assert "HAZARD_NOT_CURRENT" in expired["limitationCodes"]
    assert expired["relationship"]["geometryStatus"] == "NOT_EVALUATED"
    _assert_admission(result)


def test_shared_hazard_keeps_every_encounter_identity():
    encounters = [
        _encounter("enc-3", "sigmet-convective-01", "ver-convective-a", detected_at=3),
        _encounter("enc-1", "sigmet-convective-01", "ver-convective-a", detected_at=1),
        _encounter("enc-2", "sigmet-convective-01", "ver-convective-a", detected_at=2),
    ]
    stored = _baseline_hazards()
    stored.pop("sigmet-icing-01")
    stored.pop("sigmet-turbulence-01")
    result, journal, hazards = _investigate(encounters, stored)
    hazard_rows = _by_kind(result, "HAZARD")

    assert {item["encounterId"] for item in _by_kind(result, "ENCOUNTER")} == {"enc-1", "enc-2", "enc-3"}
    assert len(hazard_rows) == 1
    assert hazard_rows[0]["relationship"]["encounterIds"] == ["enc-1", "enc-2", "enc-3"]
    assert hazard_rows[0]["encounterId"] == "enc-1"
    assert hazards.gets == ["sigmet-convective-01"]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_admission(result)


def test_enrichment_cap_projects_only_retrieved_hazards():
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

    assert len(_by_kind(result, "ENCOUNTER")) == 5
    assert [item["hazardId"] for item in _by_kind(result, "HAZARD")] == [
        "sigmet-convective-01",
        "sigmet-dust-01",
        "sigmet-icing-01",
    ]
    projected = {item["hazardId"] for item in _by_kind(result, "HAZARD")}
    assert "sigmet-turbulence-01" not in projected
    assert "sigmet-wind-01" not in projected
    assert result["truncated"] is True
    assert result["hasMore"] is True
    assert result["pageEmpty"] is False
    assert hazards.gets == [
        "sigmet-convective-01",
        "sigmet-dust-01",
        "sigmet-icing-01",
    ]
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_admission(result)


def test_partial_encounter_page_is_not_complete_coverage():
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
    result, journal, hazards = _investigate(
        [*older, hidden],
        {"sigmet-convective-01": _baseline_hazards()["sigmet-convective-01"]},
    )

    assert _kinds(result) == ["AIRCRAFT"]
    assert result["truncated"] is True
    assert result["hasMore"] is True
    assert result["pageEmpty"] is False
    assert hazards.gets == []
    assert _operations(journal) == _standard_prefix()
    _assert_admission(result)


def test_zero_candidates_do_not_become_an_empty_page():
    result, journal, hazards = _investigate([], {})

    assert _kinds(result) == ["AIRCRAFT"]
    assert result["pageEmpty"] is False
    assert result["truncated"] is False
    assert result["hasMore"] is False
    assert result["developerPreview"]["hazardEnrichment"]["candidateCount"] == 0
    assert result["developerPreview"]["hazardEnrichment"]["hazards"] == []
    assert hazards.gets == []
    assert _operations(journal) == _standard_prefix()
    _assert_admission(result)


def test_missing_timestamps_and_attributes_stay_absent():
    stored = _baseline_hazards(**{
        "sigmet-icing-01": {
            "receipt_time_utc": None,
            "product_type": None,
            "severity": None,
        }
    })
    result, _journal, _hazards = _investigate(_baseline_encounters(), stored)
    card = _relationship(result, "sigmet-icing-01")

    assert card["relationship"]["relationshipState"] == "VERSION_MATCHED"
    assert card["observationTimeUtc"] is None
    assert card["evaluationTimeUtc"] is not None
    assert card["relationship"]["productType"] is None
    assert card["relationship"]["severity"] is None
    assert card["relationship"]["hazardType"] == "ICING"
    assert card["freshnessBand"] is None
    _assert_admission(result)


def test_evidence_admission_stays_closed_on_a_full_projection():
    result, journal, hazards = _investigate(_baseline_encounters(), _baseline_hazards())

    assert result["claimsAdmitted"] is False
    assert result["productionAuthority"] == "DENIED"
    assert result["sourceAuthenticity"] == "NOT_ESTABLISHED"
    assert result["standing"]["routeEnabled"] is False
    assert result["verifiedZeroMinted"] is False
    assert result["assistantText"] == result["statusText"]
    assert "geographic intersection" not in result["assistantText"].lower()
    assert len(hazards.gets) == 3
    assert _operations(journal) == _standard_prefix() + _hazard_ops(hazards.gets)
    _assert_closed(result)
