"""Pure projection of a Step 31 population result into display evidence.

This module does not read AWS, parse model prose, or change the Step 29
enrichment contract. Counts are sizes of the bounded records already on the
result. An empty page stays an observed empty page.
"""

from __future__ import annotations

import json
import re
from typing import Mapping

from wilvor_ai.contracts import ContractValidationError
from wilvor_ai.step31_budget import STEP31_OPERATION_LIMIT
from wilvor_ai.step31_population import (
    STEP31_POPULATION_SCHEMA,
    AircraftRetrievalState,
    CoordinateCoverage,
    Step31PopulationResult,
)
from wilvor_ai.step31_preview import Step31PreviewOutcome
from wilvor_ai.step31_region_selection import RegionSelectionState
from wilvor_operational.geometry import SpatialStatus
from wilvor_operational.regions import resolve_region


STEP31_EVIDENCE_SCHEMA = "wilvor.ai.step31.region_population_evidence.v1"
_UTC = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$"
)
_OVERLAP = {
    SpatialStatus.INTERSECTS: (
        "Validated SIGMET geometry intersects the selected state polygon. "
        "This does not place a linked aircraft inside the state or inside the SIGMET."
    ),
    SpatialStatus.DOES_NOT_INTERSECT: (
        "Validated SIGMET geometry does not intersect the selected state polygon."
    ),
    SpatialStatus.UNEVALUATED: (
        "Hazard-region overlap was not evaluated. Truncated, missing, or invalid "
        "coordinates stay unevaluated."
    ),
}
_REFUSALS = {
    "UNSUPPORTED": "UNSUPPORTED",
    "PLANNER_UNSUPPORTED": "UNSUPPORTED",
    "PLANNER_REJECTED": "PLANNER_REJECTED",
    "CAPABILITY_NOT_DECLARED": "PLANNER_REJECTED",
}


def project_population_evidence(
    result: Step31PopulationResult,
    *,
    application_request_time_utc: str | None = None,
    budget_refusals: int = 0,
    specialist_tool_calls: int = 0,
    journal: tuple[Mapping[str, object], ...] = (),
) -> dict[str, object]:
    """Copy one validated population result into the presentation contract."""

    if not isinstance(result, Step31PopulationResult):
        raise ContractValidationError("invalid_step31_population")
    if result.schema_version != STEP31_POPULATION_SCHEMA:
        raise ContractValidationError("invalid_step31_schema")
    if type(budget_refusals) is not int or isinstance(budget_refusals, bool) or budget_refusals < 0:
        raise ContractValidationError("invalid_budget_refusals")
    if result.budget_exhausted is not (budget_refusals > 0):
        raise ContractValidationError("budget_exhaustion_mismatch")
    if specialist_tool_calls != 0:
        raise ContractValidationError("population_preview_uses_no_specialist_tool_call")
    if application_request_time_utc is not None and _UTC.fullmatch(application_request_time_utc) is None:
        raise ContractValidationError("invalid_application_request_time")

    region_name = None
    geographic_scope = "No statewide polygon was selected."
    if result.region_state is RegionSelectionState.RESOLVED and result.region_code:
        resolved = resolve_region(result.region_code)
        if resolved.resolved and resolved.region is not None:
            region_name = resolved.region.name
            geographic_scope = f"{region_name} state polygon"

    hazards = tuple(_hazard(item, result) for item in result.hazards)
    encounters = tuple(_encounter(item, result) for item in result.encounters)
    aircraft = _aircraft_rows(result)
    counts = _counts(result, aircraft)
    seventh = budget_refusals > 0
    return {
        "schemaVersion": STEP31_EVIDENCE_SCHEMA,
        "presentation": "REGION_POPULATION",
        "regionCode": result.region_code,
        "regionName": region_name,
        "regionState": result.region_state.value,
        "geographicScope": geographic_scope,
        "evaluationTimeUtc": result.evaluation_time_utc,
        "applicationRequestTimeUtc": application_request_time_utc,
        "claimsAdmitted": False,
        "sourceAuthenticity": "NOT_ESTABLISHED",
        "productionAuthority": "DENIED",
        "productionAiActive": False,
        "verifiedZeroMinted": False,
        "unknownPopulation": True,
        "authoritativeZero": False,
        "countsAreBoundedSubset": True,
        "observedEmptyHazardPage": (
            result.region_state is RegionSelectionState.RESOLVED and len(result.hazards) == 0
        ),
        "aircraftLocationStatus": "NOT_ESTABLISHED",
        "aircraftHazardIntersection": "NOT_EVALUATED",
        "operationsAttempted": result.operations_attempted,
        "operationsRemaining": result.operations_remaining,
        "operationLimit": STEP31_OPERATION_LIMIT,
        "budgetExhausted": result.budget_exhausted,
        "seventhReadRefused": seventh,
        "specialistToolCalls": 0,
        "hazardPageTruncated": result.hazard_page_truncated,
        "coordinatePageTruncated": result.coordinate_page_truncated,
        "encounterPageTruncated": result.encounter_page_truncated,
        "omittedHazardIds": list(result.omitted_hazard_ids),
        "omittedAircraftIds": list(result.omitted_aircraft_ids),
        "limitations": list(result.limitations),
        "modelSelectorsIgnored": result.model_selectors_ignored,
        "counts": counts,
        "hazards": list(hazards),
        "encounters": list(encounters),
        "aircraft": aircraft,
        "journal": [_journal_row(item) for item in journal],
        "coverageStatements": list(_coverage_statements(result, budget_refusals)),
    }


def project_preview_outcome(
    outcome: Step31PreviewOutcome,
    *,
    application_request_time_utc: str | None = None,
) -> dict[str, object]:
    """Project a preview outcome. A refusal carries no population rows."""

    if not isinstance(outcome, Step31PreviewOutcome):
        raise ContractValidationError("invalid_step31_preview")
    if outcome.refusal is not None or outcome.population is None:
        code = _REFUSALS.get(outcome.refusal or "", "NOT_EXECUTED")
        return _refusal(code)
    refusals = 0 if outcome.operation_budget is None else outcome.operation_budget.budget_refusals
    return project_population_evidence(
        outcome.population,
        application_request_time_utc=application_request_time_utc,
        budget_refusals=refusals,
        specialist_tool_calls=outcome.specialist_tool_calls,
        journal=outcome.step31_journal,
    )


def describe_population_evidence(view: Mapping[str, object]) -> str:
    """Operator summary from a projected view. It does not read or infer facts."""

    if view.get("presentation") == "REGION_POPULATION_REFUSAL":
        return (
            "The regional population investigation did not run. "
            "No hazard, encounter, or aircraft rows are shown."
        )
    if view.get("presentation") != "REGION_POPULATION":
        raise ContractValidationError("invalid_population_presentation")
    counts = view.get("counts")
    if not isinstance(counts, Mapping):
        raise ContractValidationError("invalid_population_counts")
    name = view.get("regionName") if isinstance(view.get("regionName"), str) else "the selected state"
    code = view.get("regionCode") if isinstance(view.get("regionCode"), str) else ""
    scope = view.get("geographicScope") if isinstance(view.get("geographicScope"), str) else ""
    if not scope:
        scope = "No statewide polygon was selected."
    title = f"Regional investigation for {name}"
    if code:
        title += f" ({code})"
    sentences = [f"{title}. Geographic scope: {scope}."]
    observed = counts.get("hazardCandidatesObserved")
    evaluated = counts.get("hazardsEvaluatedForOverlap")
    intersecting = counts.get("hazardsIntersecting")
    encounter_count = counts.get("encounterCandidates")
    if view.get("observedEmptyHazardPage") is True:
        sentences.append(
            "The bounded hazard page returned no candidate rows. "
            "That is not a finding that the state has no SIGMETs or no aircraft."
        )
    else:
        sentences.append(
            f"The bounded investigation observed {observed} hazard candidates. "
            f"{evaluated} were evaluated for overlap with the selected state polygon. "
            f"{intersecting} had complete geometry intersecting that polygon."
        )
    encounters = view.get("encounters") if isinstance(view.get("encounters"), list) else []
    aircraft = view.get("aircraft") if isinstance(view.get("aircraft"), list) else []
    if not encounters:
        sentences.append(
            "No encounter candidates were in the observed subset. "
            "That is not a finding that no aircraft exist."
        )
    else:
        links = []
        for item in encounters:
            if not isinstance(item, Mapping):
                continue
            aircraft_id = item.get("aircraftId") or "no aircraft id"
            links.append(
                f"encounter {item.get('encounterId')} for hazard {item.get('hazardId')} "
                f"referenced aircraft {aircraft_id}"
            )
        joined = "; ".join(links)
        sentences.append(
            f"The bounded investigation retrieved {encounter_count} encounter candidate"
            f"{'' if encounter_count == 1 else 's'}"
            f"{': ' + joined + '.' if joined else '.'} "
            "An encounter candidate is not a verified aircraft impact. "
            "It does not establish that an aircraft was inside the state, intersected the SIGMET, "
            "or experienced an operational impact."
        )
    for item in aircraft:
        if not isinstance(item, Mapping):
            continue
        aircraft_id = item.get("aircraftId")
        retrieval = item.get("retrieval")
        if retrieval == "PRESENT":
            callsign = item.get("callsign")
            label = f"{aircraft_id} ({callsign})" if isinstance(callsign, str) and callsign else str(aircraft_id)
            observed_at = item.get("observedAtUtc")
            clock = f" Stored observation time: {observed_at}." if isinstance(observed_at, str) and observed_at else ""
            sentences.append(f"Aircraft {label} was retrieved.{clock}")
        elif retrieval == "MISSING":
            sentences.append(f"Aircraft {aircraft_id} was read and the stored record was missing.")
        elif retrieval == "NOT_RETRIEVED":
            sentences.append(
                f"Aircraft {aircraft_id} is known from the observed subset and was not retrieved."
            )
    sentences.append(
        "Aircraft location in the selected state is NOT_ESTABLISHED. "
        "Aircraft-hazard geometry is NOT_EVALUATED."
    )
    if view.get("coordinatePageTruncated") is True:
        sentences.append(
            "At least one coordinate page was truncated. Overlap for that hazard stays unevaluated."
        )
    if view.get("hazardPageTruncated") is True:
        sentences.append("The active-hazard page stopped before the index was exhausted.")
    if view.get("encounterPageTruncated") is True:
        sentences.append("At least one encounter page stopped before the index was exhausted.")
    omitted_hazards = counts.get("knownOmittedHazards")
    omitted_aircraft = counts.get("knownOmittedAircraft")
    if isinstance(omitted_hazards, int) and omitted_hazards > 0:
        sentences.append(f"Known hazards not fully inspected: {omitted_hazards}.")
    if isinstance(omitted_aircraft, int) and omitted_aircraft > 0:
        sentences.append(f"Known aircraft not retrieved: {omitted_aircraft}.")
    if any(
        isinstance(item, Mapping) and item.get("versionRelationship") == "VERSION_MISMATCH"
        for item in (*encounters, *(view.get("hazards") if isinstance(view.get("hazards"), list) else []))
    ):
        sentences.append(
            "A source-version mismatch remains visible. The versions were not replaced. "
            "A version match is not a geographic intersection."
        )
    if view.get("modelSelectorsIgnored") is True:
        sentences.append("A model-supplied region or identifier was not used as a read selector.")
    sentences.append(_operation_sentence(view))
    sentences.append(
        "The investigation covers only the bounded observed subset. "
        "Additional records may exist outside the inspected pages. "
        "The population outside the observed pages is unknown. "
        "An empty or partial page is not an authoritative zero."
    )
    return " ".join(sentences)


def _operation_sentence(view: Mapping[str, object]) -> str:
    attempted = view.get("operationsAttempted")
    remaining = view.get("operationsRemaining")
    limit = view.get("operationLimit")
    refused = view.get("seventhReadRefused") is True
    if refused:
        return (
            "The read budget refused a further DynamoDB operation after "
            f"{attempted} of {limit}."
        )
    if attempted == 5 and remaining == 1:
        return (
            "Five of six permitted DynamoDB operations were used. Results cover a bounded "
            "observed subset; additional SIGMETs and aircraft may exist outside the inspected pages."
        )
    if attempted == limit:
        return (
            "Six of six permitted DynamoDB operations were used. No further read was refused. "
            "Results cover a bounded observed subset; additional SIGMETs and aircraft may exist "
            "outside the inspected pages."
        )
    return (
        f"{attempted} of {limit} permitted DynamoDB operations were used. Results cover a bounded "
        "observed subset; additional SIGMETs and aircraft may exist outside the inspected pages."
    )


def _refusal(code: str) -> dict[str, object]:
    return {
        "schemaVersion": STEP31_EVIDENCE_SCHEMA,
        "presentation": "REGION_POPULATION_REFUSAL",
        "refusal": code,
        "claimsAdmitted": False,
        "sourceAuthenticity": "NOT_ESTABLISHED",
        "productionAuthority": "DENIED",
        "productionAiActive": False,
        "verifiedZeroMinted": False,
        "unknownPopulation": True,
        "authoritativeZero": False,
    }


def _hazard(item: object, result: Step31PopulationResult) -> dict[str, object]:
    coverage = item.coordinate_coverage
    overlap = item.overlap
    if coverage is not CoordinateCoverage.COMPLETE and overlap is not SpatialStatus.UNEVALUATED:
        raise ContractValidationError("truncated_geometry_is_not_overlap")
    limitations: list[str] = []
    if coverage is CoordinateCoverage.TRUNCATED:
        limitations.append("COORDINATE_PAGE_TRUNCATED")
    if item.hazard_id in result.omitted_hazard_ids:
        limitations.append("KNOWN_HAZARD_OMISSION")
    return {
        "hazardId": item.hazard_id,
        "productType": item.product_type,
        "currentness": item.currentness.value,
        "selectedSourceVersion": item.selected_source_version,
        "observedSourceVersion": item.observed_source_version,
        "versionRelationship": item.version_relationship.value,
        "overlap": overlap.value,
        "overlapWording": _OVERLAP[overlap],
        "coordinateCoverage": coverage.value,
        "validFromUtc": None,
        "validToUtc": None,
        "observedEncounterCount": sum(
            1 for encounter in result.encounters if encounter.hazard_id == item.hazard_id
        ),
        "limitations": limitations,
    }


def _encounter(item: object, result: Step31PopulationResult) -> dict[str, object]:
    parent = next(
        (hazard.selected_source_version for hazard in result.hazards if hazard.hazard_id == item.hazard_id),
        None,
    )
    aircraft_id = item.aircraft_id
    return {
        "encounterId": item.encounter_id,
        "hazardId": item.hazard_id,
        "aircraftId": aircraft_id,
        "encounterSourceVersion": item.encounter_source_version,
        "parentSourceVersion": parent,
        "versionRelationship": item.version_relationship.value,
        "operationalEvaluation": "NOT_EVALUATED",
        "relationshipKey": json.dumps(
            [item.hazard_id, item.encounter_id, aircraft_id],
            separators=(",", ":"),
        ),
    }


def _aircraft_rows(result: Step31PopulationResult) -> list[dict[str, object]]:
    by_id = {item.aircraft_id: item for item in result.aircraft}
    ids = sorted(
        set(by_id)
        | set(result.omitted_aircraft_ids)
        | {item.aircraft_id for item in result.encounters if item.aircraft_id}
    )
    rows: list[dict[str, object]] = []
    for aircraft_id in ids:
        observed = by_id.get(aircraft_id)
        if observed is None:
            retrieval = "NOT_RETRIEVED"
            callsign = None
            observed_at = None
        elif observed.retrieval is AircraftRetrievalState.MISSING:
            retrieval = "MISSING"
            callsign = None
            observed_at = None
        else:
            retrieval = "PRESENT"
            callsign = observed.callsign
            observed_at = observed.observed_at_utc
        hazard_ids = sorted(
            {item.hazard_id for item in result.encounters if item.aircraft_id == aircraft_id}
        )
        encounter_ids = sorted(
            item.encounter_id for item in result.encounters if item.aircraft_id == aircraft_id
        )
        rows.append(
            {
                "aircraftId": aircraft_id,
                "callsign": callsign,
                "observedAtUtc": observed_at,
                "retrieval": retrieval,
                "locationInRegion": "NOT_ESTABLISHED",
                "hazardIntersection": "NOT_EVALUATED",
                "hazardIds": hazard_ids,
                "encounterIds": encounter_ids,
            }
        )
    return rows


def _counts(result: Step31PopulationResult, aircraft: list[dict[str, object]]) -> dict[str, int]:
    distinct = {
        item.aircraft_id for item in result.encounters if item.aircraft_id
    } | set(result.omitted_aircraft_ids) | {item.aircraft_id for item in result.aircraft}
    return {
        "hazardCandidatesObserved": len(result.hazards),
        "hazardsEvaluatedForOverlap": sum(
            1
            for item in result.hazards
            if item.overlap in {SpatialStatus.INTERSECTS, SpatialStatus.DOES_NOT_INTERSECT}
        ),
        "hazardsIntersecting": sum(
            1 for item in result.hazards if item.overlap is SpatialStatus.INTERSECTS
        ),
        "encounterCandidates": len(result.encounters),
        "distinctAircraftIds": len(distinct),
        "aircraftRecordsRetrieved": sum(
            1 for item in aircraft if item["retrieval"] == "PRESENT"
        ),
        "knownOmittedHazards": len(result.omitted_hazard_ids),
        "knownOmittedAircraft": len(result.omitted_aircraft_ids),
    }


def _coverage_statements(result: Step31PopulationResult, refusals: int) -> tuple[str, ...]:
    lines: list[str] = []
    if result.hazard_page_truncated:
        lines.append("The active-hazard page stopped before the index was exhausted.")
    if result.coordinate_page_truncated:
        lines.append(
            "At least one coordinate page was truncated. Overlap for that hazard stays unevaluated."
        )
    if result.encounter_page_truncated:
        lines.append("At least one encounter page stopped before the index was exhausted.")
    if result.omitted_hazard_ids:
        lines.append(
            "Known hazards were not fully inspected: " + ", ".join(result.omitted_hazard_ids) + "."
        )
    if result.omitted_aircraft_ids:
        lines.append(
            "Known aircraft were not retrieved: " + ", ".join(result.omitted_aircraft_ids) + "."
        )
    if refusals > 0:
        lines.append(
            "The read budget refused a further DynamoDB operation after "
            f"{result.operations_attempted} of {STEP31_OPERATION_LIMIT}."
        )
    elif result.operations_attempted == 5 and result.operations_remaining == 1:
        lines.append(
            "Five of six permitted DynamoDB operations were used. Results cover a bounded "
            "observed subset; additional SIGMETs and aircraft may exist outside the inspected pages."
        )
    elif result.operations_attempted == STEP31_OPERATION_LIMIT:
        lines.append(
            "Six of six permitted DynamoDB operations were used. No further read was refused. "
            "Results cover a bounded observed subset; additional SIGMETs and aircraft may exist "
            "outside the inspected pages."
        )
    else:
        lines.append(
            f"{result.operations_attempted} of {STEP31_OPERATION_LIMIT} permitted DynamoDB "
            "operations were used. Results cover a bounded observed subset; additional SIGMETs "
            "and aircraft may exist outside the inspected pages."
        )
    lines.append(
        "The population outside the observed pages is unknown. An empty or partial page is not an authoritative zero."
    )
    return tuple(dict.fromkeys(lines))


def _journal_row(item: Mapping[str, object]) -> dict[str, object]:
    operation = item.get("operation")
    if operation not in {"Query", "GetItem"}:
        raise ContractValidationError("invalid_journal_operation")
    dispatched = item.get("dispatched")
    if dispatched is not True and dispatched is not False:
        raise ContractValidationError("invalid_journal_dispatched")
    limit = item.get("limit", None)
    if limit is not None and (
        type(limit) is not int or isinstance(limit, bool) or limit < 1 or limit > 25
    ):
        raise ContractValidationError("invalid_journal_limit")
    resource = item.get("resource")
    if not isinstance(resource, str) or not resource.strip():
        raise ContractValidationError("invalid_journal_resource")
    return {
        "operation": operation,
        "resource": resource,
        "dispatched": dispatched,
        "limit": limit,
    }
