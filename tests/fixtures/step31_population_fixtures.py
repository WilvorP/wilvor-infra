"""In-memory Step 31 records. These fixtures do not read AWS."""

from __future__ import annotations

from wilvor_ai.step31_population import (
    AircraftObservationInput,
    CoordinateCoverage,
    CoordinateEvidence,
    EncounterPage,
    EncounterRow,
    HazardPageRow,
    ParentObservation,
)
from wilvor_operational.geometry import SpatialStatus


KANSAS_QUESTION = (
    "Which aircraft have recorded encounter candidates associated with the "
    "currently active SIGMETs in the Kansas region?"
)
EVALUATED_AT = "2026-12-06T04:00:00Z"


def parent(
    hazard_id: str,
    version: str = "ver-parent",
    *,
    current: bool = True,
    product: str = "SIGMET",
) -> ParentObservation:
    return ParentObservation(
        hazard_id=hazard_id,
        source_version=version,
        product_type=product,
        current=current,
    )


def page_row(
    hazard_id: str,
    version: str = "ver-parent",
    product: str = "SIGMET",
) -> HazardPageRow:
    return HazardPageRow(
        hazard_id=hazard_id,
        product_type=product,
        index_source_version=version,
    )


def complete(status: SpatialStatus) -> CoordinateEvidence:
    return CoordinateEvidence(CoordinateCoverage.COMPLETE, status)


def intersecting(hazard_id: str = "sigmet-a") -> dict[str, object]:
    return {
        "hazard_page": (page_row(hazard_id),),
        "parents": {hazard_id: parent(hazard_id)},
        "coordinates": {hazard_id: complete(SpatialStatus.INTERSECTS)},
        "encounters": {
            hazard_id: EncounterPage(
                (
                    EncounterRow("enc-1", hazard_id, "adab81", "ver-parent"),
                ),
                False,
            )
        },
        "aircraft": {
            "adab81": AircraftObservationInput(
                True,
                callsign="N980DT",
                observed_at_utc="2026-12-06T03:50:00Z",
            )
        },
    }
