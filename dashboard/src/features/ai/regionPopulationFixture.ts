import {
  assertRegionPopulationView,
  type RegionPopulationEvidence,
  type RegionPopulationRefusal,
} from './regionPopulationContract';

const INTERSECTS =
  'Validated SIGMET geometry intersects the selected state polygon. This does not place a linked aircraft inside the state or inside the SIGMET.';
const UNEVALUATED =
  'Hazard-region overlap was not evaluated. Truncated, missing, or invalid coordinates stay unevaluated.';
const FIVE =
  'Five of six permitted DynamoDB operations were used. Results cover a bounded observed subset; additional SIGMETs and aircraft may exist outside the inspected pages.';
const UNKNOWN =
  'The population outside the observed pages is unknown. An empty or partial page is not an authoritative zero.';

const JOURNAL = [
  { operation: 'Query', resource: 'hazards', dispatched: true, limit: 25 },
  { operation: 'GetItem', resource: 'hazards', dispatched: true, limit: null },
  { operation: 'Query', resource: 'hazard_coordinates', dispatched: true, limit: 25 },
  { operation: 'Query', resource: 'encounters', dispatched: true, limit: 25 },
  { operation: 'GetItem', resource: 'aircraft', dispatched: true, limit: null },
] as const;

function evidence(value: object): RegionPopulationEvidence {
  const view = assertRegionPopulationView(value);
  if (view.presentation !== 'REGION_POPULATION') {
    throw new Error('expected population evidence');
  }
  return view;
}

function refusal(code: RegionPopulationRefusal['refusal']): RegionPopulationRefusal {
  const view = assertRegionPopulationView({
    schemaVersion: 'wilvor.ai.step31.region_population_evidence.v1',
    presentation: 'REGION_POPULATION_REFUSAL',
    refusal: code,
    claimsAdmitted: false,
    sourceAuthenticity: 'NOT_ESTABLISHED',
    productionAuthority: 'DENIED',
    productionAiActive: false,
    verifiedZeroMinted: false,
    unknownPopulation: true,
    authoritativeZero: false,
  });
  if (view.presentation !== 'REGION_POPULATION_REFUSAL') {
    throw new Error('expected refusal');
  }
  return view;
}

export function kansasRegionPopulationFixture(): RegionPopulationEvidence {
  return evidence({
    schemaVersion: 'wilvor.ai.step31.region_population_evidence.v1',
    presentation: 'REGION_POPULATION',
    regionCode: 'KS',
    regionName: 'Kansas',
    regionState: 'RESOLVED',
    geographicScope: 'Kansas state polygon',
    evaluationTimeUtc: '2026-12-06T04:00:00Z',
    applicationRequestTimeUtc: '2026-11-07T21:00:00Z',
    claimsAdmitted: false,
    sourceAuthenticity: 'NOT_ESTABLISHED',
    productionAuthority: 'DENIED',
    productionAiActive: false,
    verifiedZeroMinted: false,
    unknownPopulation: true,
    authoritativeZero: false,
    countsAreBoundedSubset: true,
    observedEmptyHazardPage: false,
    aircraftLocationStatus: 'NOT_ESTABLISHED',
    aircraftHazardIntersection: 'NOT_EVALUATED',
    operationsAttempted: 5,
    operationsRemaining: 1,
    operationLimit: 6,
    budgetExhausted: false,
    seventhReadRefused: false,
    specialistToolCalls: 0,
    hazardPageTruncated: false,
    coordinatePageTruncated: false,
    encounterPageTruncated: false,
    omittedHazardIds: [],
    omittedAircraftIds: [],
    limitations: [],
    modelSelectorsIgnored: false,
    counts: {
      hazardCandidatesObserved: 1,
      hazardsEvaluatedForOverlap: 1,
      hazardsIntersecting: 1,
      encounterCandidates: 1,
      distinctAircraftIds: 1,
      aircraftRecordsRetrieved: 1,
      knownOmittedHazards: 0,
      knownOmittedAircraft: 0,
    },
    hazards: [
      {
        hazardId: 'sigmet-a',
        productType: 'SIGMET',
        currentness: 'CURRENT',
        selectedSourceVersion: 'ver-parent',
        observedSourceVersion: 'ver-parent',
        versionRelationship: 'VERSION_MATCHED',
        overlap: 'INTERSECTS',
        overlapWording: INTERSECTS,
        coordinateCoverage: 'COMPLETE',
        validFromUtc: null,
        validToUtc: null,
        observedEncounterCount: 1,
        limitations: [],
      },
    ],
    encounters: [
      {
        encounterId: 'enc-1',
        hazardId: 'sigmet-a',
        aircraftId: 'adab81',
        encounterSourceVersion: 'ver-parent',
        parentSourceVersion: 'ver-parent',
        versionRelationship: 'VERSION_MATCHED',
        operationalEvaluation: 'NOT_EVALUATED',
        relationshipKey: '["sigmet-a","enc-1","adab81"]',
      },
    ],
    aircraft: [
      {
        aircraftId: 'adab81',
        callsign: 'N980DT',
        observedAtUtc: '2026-12-06T03:50:00Z',
        retrieval: 'PRESENT',
        locationInRegion: 'NOT_ESTABLISHED',
        hazardIntersection: 'NOT_EVALUATED',
        hazardIds: ['sigmet-a'],
        encounterIds: ['enc-1'],
      },
    ],
    journal: JOURNAL,
    coverageStatements: [FIVE, UNKNOWN],
  });
}

export function unsupportedPopulationRefusal(): RegionPopulationRefusal {
  return refusal('UNSUPPORTED');
}

export function rejectedPopulationRefusal(): RegionPopulationRefusal {
  return refusal('PLANNER_REJECTED');
}

export { INTERSECTS, UNEVALUATED };
