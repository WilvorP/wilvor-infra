import { CopilotContractError, registerRegionPopulationValidator } from '@/api/aiContracts';

/** Display contract for a Step 31 regional population. Separate from Step 29 enrichment. */
export const REGION_POPULATION_EVIDENCE_SCHEMA =
  'wilvor.ai.step31.region_population_evidence.v1';

const UTC =
  /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$/;

const REGION_STATES = ['RESOLVED', 'UNRESOLVED', 'AMBIGUOUS', 'CITY_EXPRESSION'] as const;
const OVERLAPS = ['INTERSECTS', 'DOES_NOT_INTERSECT', 'UNEVALUATED'] as const;
const COVERAGE = ['COMPLETE', 'TRUNCATED', 'EMPTY', 'MALFORMED', 'NOT_READ'] as const;
const CURRENTNESS = ['CURRENT', 'NOT_CURRENT', 'NOT_EVALUATED'] as const;
const VERSIONS = [
  'VERSION_MATCHED',
  'VERSION_MISMATCH',
  'SOURCE_VERSION_MISSING',
  'HAZARD_MISSING',
  'IDENTITY_MISMATCH',
  'NOT_EVALUATED',
] as const;
const RETRIEVAL = ['PRESENT', 'MISSING', 'NOT_RETRIEVED'] as const;
const REFUSALS = ['UNSUPPORTED', 'PLANNER_REJECTED', 'NOT_EXECUTED'] as const;

export type RegionPopulationState = (typeof REGION_STATES)[number];
export type RegionOverlap = (typeof OVERLAPS)[number];
export type CoordinateCoverage = (typeof COVERAGE)[number];
export type PopulationCurrentness = (typeof CURRENTNESS)[number];
export type PopulationVersionRelationship = (typeof VERSIONS)[number];
export type AircraftRetrieval = (typeof RETRIEVAL)[number];

export interface RegionPopulationCounts {
  readonly hazardCandidatesObserved: number;
  readonly hazardsEvaluatedForOverlap: number;
  readonly hazardsIntersecting: number;
  readonly encounterCandidates: number;
  readonly distinctAircraftIds: number;
  readonly aircraftRecordsRetrieved: number;
  readonly knownOmittedHazards: number;
  readonly knownOmittedAircraft: number;
}

export interface RegionPopulationHazard {
  readonly hazardId: string;
  readonly productType: string | null;
  readonly currentness: PopulationCurrentness;
  readonly selectedSourceVersion: string | null;
  readonly observedSourceVersion: string | null;
  readonly versionRelationship: PopulationVersionRelationship;
  readonly overlap: RegionOverlap;
  readonly overlapWording: string;
  readonly coordinateCoverage: CoordinateCoverage;
  readonly validFromUtc: string | null;
  readonly validToUtc: string | null;
  readonly observedEncounterCount: number;
  readonly limitations: readonly string[];
}

export interface RegionPopulationEncounter {
  readonly encounterId: string;
  readonly hazardId: string;
  readonly aircraftId: string | null;
  readonly encounterSourceVersion: string | null;
  readonly parentSourceVersion: string | null;
  readonly versionRelationship: PopulationVersionRelationship;
  readonly operationalEvaluation: 'NOT_EVALUATED';
  readonly relationshipKey: string;
}

export interface RegionPopulationAircraft {
  readonly aircraftId: string;
  readonly callsign: string | null;
  readonly observedAtUtc: string | null;
  readonly retrieval: AircraftRetrieval;
  readonly locationInRegion: 'NOT_ESTABLISHED';
  readonly hazardIntersection: 'NOT_EVALUATED';
  readonly hazardIds: readonly string[];
  readonly encounterIds: readonly string[];
}

export interface RegionPopulationJournalEntry {
  readonly operation: 'Query' | 'GetItem';
  readonly resource: string;
  readonly dispatched: boolean;
  readonly limit: number | null;
}

export interface RegionPopulationEvidence {
  readonly schemaVersion: typeof REGION_POPULATION_EVIDENCE_SCHEMA;
  readonly presentation: 'REGION_POPULATION';
  readonly regionCode: string | null;
  readonly regionName: string | null;
  readonly regionState: RegionPopulationState;
  readonly geographicScope: string;
  readonly evaluationTimeUtc: string;
  readonly applicationRequestTimeUtc: string | null;
  readonly claimsAdmitted: false;
  readonly sourceAuthenticity: 'NOT_ESTABLISHED';
  readonly productionAuthority: 'DENIED';
  readonly productionAiActive: false;
  readonly verifiedZeroMinted: false;
  readonly unknownPopulation: true;
  readonly authoritativeZero: false;
  readonly countsAreBoundedSubset: true;
  readonly observedEmptyHazardPage: boolean;
  readonly aircraftLocationStatus: 'NOT_ESTABLISHED';
  readonly aircraftHazardIntersection: 'NOT_EVALUATED';
  readonly operationsAttempted: number;
  readonly operationsRemaining: number;
  readonly operationLimit: 6;
  readonly budgetExhausted: boolean;
  readonly seventhReadRefused: boolean;
  readonly specialistToolCalls: 0;
  readonly hazardPageTruncated: boolean;
  readonly coordinatePageTruncated: boolean;
  readonly encounterPageTruncated: boolean;
  readonly omittedHazardIds: readonly string[];
  readonly omittedAircraftIds: readonly string[];
  readonly limitations: readonly string[];
  readonly modelSelectorsIgnored: boolean;
  readonly counts: RegionPopulationCounts;
  readonly hazards: readonly RegionPopulationHazard[];
  readonly encounters: readonly RegionPopulationEncounter[];
  readonly aircraft: readonly RegionPopulationAircraft[];
  readonly journal: readonly RegionPopulationJournalEntry[];
  readonly coverageStatements: readonly string[];
}

export interface RegionPopulationRefusal {
  readonly schemaVersion: typeof REGION_POPULATION_EVIDENCE_SCHEMA;
  readonly presentation: 'REGION_POPULATION_REFUSAL';
  readonly refusal: (typeof REFUSALS)[number];
  readonly claimsAdmitted: false;
  readonly sourceAuthenticity: 'NOT_ESTABLISHED';
  readonly productionAuthority: 'DENIED';
  readonly productionAiActive: false;
  readonly verifiedZeroMinted: false;
  readonly unknownPopulation: true;
  readonly authoritativeZero: false;
}

export type RegionPopulationView = RegionPopulationEvidence | RegionPopulationRefusal;

const EVIDENCE_KEYS = [
  'schemaVersion',
  'presentation',
  'regionCode',
  'regionName',
  'regionState',
  'geographicScope',
  'evaluationTimeUtc',
  'applicationRequestTimeUtc',
  'claimsAdmitted',
  'sourceAuthenticity',
  'productionAuthority',
  'productionAiActive',
  'verifiedZeroMinted',
  'unknownPopulation',
  'authoritativeZero',
  'countsAreBoundedSubset',
  'observedEmptyHazardPage',
  'aircraftLocationStatus',
  'aircraftHazardIntersection',
  'operationsAttempted',
  'operationsRemaining',
  'operationLimit',
  'budgetExhausted',
  'seventhReadRefused',
  'specialistToolCalls',
  'hazardPageTruncated',
  'coordinatePageTruncated',
  'encounterPageTruncated',
  'omittedHazardIds',
  'omittedAircraftIds',
  'limitations',
  'modelSelectorsIgnored',
  'counts',
  'hazards',
  'encounters',
  'aircraft',
  'journal',
  'coverageStatements',
] as const;

const COUNT_KEYS = [
  'hazardCandidatesObserved',
  'hazardsEvaluatedForOverlap',
  'hazardsIntersecting',
  'encounterCandidates',
  'distinctAircraftIds',
  'aircraftRecordsRetrieved',
  'knownOmittedHazards',
  'knownOmittedAircraft',
] as const;

function fail(code: string): never {
  throw new CopilotContractError(code);
}

function record(value: object): Record<string, unknown> {
  return value as Record<string, unknown>;
}

function exactKeys(value: object, keys: readonly string[], code: string): void {
  const present = Object.keys(value);
  if (present.length !== keys.length || keys.some((key) => !Object.prototype.hasOwnProperty.call(value, key))) {
    fail(code);
  }
}

function count(value: unknown, code: string): number {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
    fail(code);
  }
  return value;
}

function text(value: unknown, code: string): string {
  if (typeof value !== 'string' || value.trim() === '') {
    fail(code);
  }
  return value;
}

function nullableText(value: unknown, code: string): string | null {
  if (value === null) {
    return null;
  }
  return text(value, code);
}

function clock(value: unknown, code: string): string {
  const stamp = text(value, code);
  if (!UTC.test(stamp)) {
    fail(code);
  }
  return stamp;
}

function nullableClock(value: unknown, code: string): string | null {
  if (value === null) {
    return null;
  }
  return clock(value, code);
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[], code: string): T {
  if (typeof value !== 'string' || !allowed.includes(value as T)) {
    fail(code);
  }
  return value as T;
}

function strings(value: unknown, code: string): readonly string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) {
    fail(code);
  }
  return value;
}

function flag(value: unknown, code: string): boolean {
  if (typeof value !== 'boolean') {
    fail(code);
  }
  return value;
}

export function assertRegionPopulationView(value: object): RegionPopulationView {
  const presentation = record(value).presentation;
  if (presentation === 'REGION_POPULATION_REFUSAL') {
    return assertRefusal(value);
  }
  if (presentation === 'REGION_POPULATION') {
    return assertEvidence(value);
  }
  fail('invalid_region_population_presentation');
}

function assertRefusal(value: object): RegionPopulationRefusal {
  exactKeys(
    value,
    [
      'schemaVersion',
      'presentation',
      'refusal',
      'claimsAdmitted',
      'sourceAuthenticity',
      'productionAuthority',
      'productionAiActive',
      'verifiedZeroMinted',
      'unknownPopulation',
      'authoritativeZero',
    ],
    'unknown_region_population_field',
  );
  const body = record(value);
  if (body.schemaVersion !== REGION_POPULATION_EVIDENCE_SCHEMA) {
    fail('invalid_region_population_schema');
  }
  closedFlags(body);
  return {
    schemaVersion: REGION_POPULATION_EVIDENCE_SCHEMA,
    presentation: 'REGION_POPULATION_REFUSAL',
    refusal: oneOf(body.refusal, REFUSALS, 'invalid_region_population_refusal'),
    claimsAdmitted: false,
    sourceAuthenticity: 'NOT_ESTABLISHED',
    productionAuthority: 'DENIED',
    productionAiActive: false,
    verifiedZeroMinted: false,
    unknownPopulation: true,
    authoritativeZero: false,
  };
}

function assertEvidence(value: object): RegionPopulationEvidence {
  exactKeys(value, EVIDENCE_KEYS, 'unknown_region_population_field');
  const body = record(value);
  if (body.schemaVersion !== REGION_POPULATION_EVIDENCE_SCHEMA) {
    fail('invalid_region_population_schema');
  }
  closedFlags(body);
  if (body.aircraftLocationStatus !== 'NOT_ESTABLISHED') {
    fail('aircraft_location_not_established');
  }
  if (body.aircraftHazardIntersection !== 'NOT_EVALUATED') {
    fail('aircraft_hazard_intersection_not_evaluated');
  }
  if (body.specialistToolCalls !== 0 || body.operationLimit !== 6) {
    fail('population_budget_changed');
  }
  if (body.countsAreBoundedSubset !== true || body.unknownPopulation !== true) {
    fail('population_is_not_a_bounded_subset');
  }
  const attempted = count(body.operationsAttempted, 'invalid_operation_count');
  const remaining = count(body.operationsRemaining, 'invalid_operation_count');
  if (attempted > 6 || remaining !== 6 - attempted) {
    fail('invalid_operation_count');
  }
  const seventh = flag(body.seventhReadRefused, 'invalid_seventh_read');
  const exhausted = flag(body.budgetExhausted, 'invalid_budget_exhausted');
  if (exhausted !== seventh) {
    fail('budget_exhaustion_mismatch');
  }
  const statements = strings(body.coverageStatements, 'invalid_coverage_statement');
  if (!seventh && statements.some((line) => line.includes('refused a further'))) {
    fail('seventh_read_not_refused');
  }
  const hazards = assertHazards(body.hazards);
  const encounters = assertEncounters(body.encounters);
  const aircraft = assertAircraft(body.aircraft);
  return {
    schemaVersion: REGION_POPULATION_EVIDENCE_SCHEMA,
    presentation: 'REGION_POPULATION',
    regionCode: nullableText(body.regionCode, 'invalid_region_code'),
    regionName: nullableText(body.regionName, 'invalid_region_name'),
    regionState: oneOf(body.regionState, REGION_STATES, 'invalid_region_state'),
    geographicScope: text(body.geographicScope, 'invalid_geographic_scope'),
    evaluationTimeUtc: clock(body.evaluationTimeUtc, 'invalid_evaluation_time'),
    applicationRequestTimeUtc: nullableClock(
      body.applicationRequestTimeUtc,
      'invalid_application_request_time',
    ),
    claimsAdmitted: false,
    sourceAuthenticity: 'NOT_ESTABLISHED',
    productionAuthority: 'DENIED',
    productionAiActive: false,
    verifiedZeroMinted: false,
    unknownPopulation: true,
    authoritativeZero: false,
    countsAreBoundedSubset: true,
    observedEmptyHazardPage: flag(body.observedEmptyHazardPage, 'invalid_empty_page'),
    aircraftLocationStatus: 'NOT_ESTABLISHED',
    aircraftHazardIntersection: 'NOT_EVALUATED',
    operationsAttempted: attempted,
    operationsRemaining: remaining,
    operationLimit: 6,
    budgetExhausted: exhausted,
    seventhReadRefused: seventh,
    specialistToolCalls: 0,
    hazardPageTruncated: flag(body.hazardPageTruncated, 'invalid_truncation'),
    coordinatePageTruncated: flag(body.coordinatePageTruncated, 'invalid_truncation'),
    encounterPageTruncated: flag(body.encounterPageTruncated, 'invalid_truncation'),
    omittedHazardIds: strings(body.omittedHazardIds, 'invalid_omitted_hazard'),
    omittedAircraftIds: strings(body.omittedAircraftIds, 'invalid_omitted_aircraft'),
    limitations: strings(body.limitations, 'invalid_limitation'),
    modelSelectorsIgnored: flag(body.modelSelectorsIgnored, 'invalid_model_selector'),
    counts: assertCounts(body.counts),
    hazards,
    encounters,
    aircraft,
    journal: assertJournal(body.journal),
    coverageStatements: statements,
  };
}

function closedFlags(body: Record<string, unknown>): void {
  if (
    body.claimsAdmitted !== false ||
    body.sourceAuthenticity !== 'NOT_ESTABLISHED' ||
    body.productionAuthority !== 'DENIED' ||
    body.productionAiActive !== false ||
    body.verifiedZeroMinted !== false ||
    body.unknownPopulation !== true ||
    body.authoritativeZero !== false
  ) {
    fail('population_authenticity_closed');
  }
}

function assertCounts(value: unknown): RegionPopulationCounts {
  if (value === null || typeof value !== 'object') {
    fail('invalid_population_counts');
  }
  exactKeys(value, COUNT_KEYS, 'unknown_population_count');
  const body = record(value);
  const counts = {} as Record<string, number>;
  for (const key of COUNT_KEYS) {
    counts[key] = count(body[key], 'invalid_population_count');
  }
  return counts as unknown as RegionPopulationCounts;
}

function assertHazards(value: unknown): readonly RegionPopulationHazard[] {
  if (!Array.isArray(value)) {
    fail('invalid_population_hazard');
  }
  return value.map((item) => {
    if (item === null || typeof item !== 'object') {
      fail('invalid_population_hazard');
    }
    exactKeys(
      item,
      [
        'hazardId',
        'productType',
        'currentness',
        'selectedSourceVersion',
        'observedSourceVersion',
        'versionRelationship',
        'overlap',
        'overlapWording',
        'coordinateCoverage',
        'validFromUtc',
        'validToUtc',
        'observedEncounterCount',
        'limitations',
      ],
      'unknown_hazard_field',
    );
    const body = record(item);
    const coverage = oneOf(body.coordinateCoverage, COVERAGE, 'invalid_coordinate_coverage');
    const overlap = oneOf(body.overlap, OVERLAPS, 'invalid_region_overlap');
    if (coverage !== 'COMPLETE' && overlap !== 'UNEVALUATED') {
      fail('truncated_geometry_is_not_overlap');
    }
    return {
      hazardId: text(body.hazardId, 'invalid_hazard_id'),
      productType: nullableText(body.productType, 'invalid_product_type'),
      currentness: oneOf(body.currentness, CURRENTNESS, 'invalid_currentness'),
      selectedSourceVersion: nullableText(body.selectedSourceVersion, 'invalid_source_version'),
      observedSourceVersion: nullableText(body.observedSourceVersion, 'invalid_source_version'),
      versionRelationship: oneOf(body.versionRelationship, VERSIONS, 'invalid_version_relationship'),
      overlap,
      overlapWording: text(body.overlapWording, 'invalid_overlap_wording'),
      coordinateCoverage: coverage,
      validFromUtc: nullableClock(body.validFromUtc, 'invalid_validity'),
      validToUtc: nullableClock(body.validToUtc, 'invalid_validity'),
      observedEncounterCount: count(body.observedEncounterCount, 'invalid_encounter_count'),
      limitations: strings(body.limitations, 'invalid_limitation'),
    };
  });
}

function assertEncounters(value: unknown): readonly RegionPopulationEncounter[] {
  if (!Array.isArray(value)) {
    fail('invalid_population_encounter');
  }
  const keys = new Set<string>();
  return value.map((item) => {
    if (item === null || typeof item !== 'object') {
      fail('invalid_population_encounter');
    }
    exactKeys(
      item,
      [
        'encounterId',
        'hazardId',
        'aircraftId',
        'encounterSourceVersion',
        'parentSourceVersion',
        'versionRelationship',
        'operationalEvaluation',
        'relationshipKey',
      ],
      'unknown_encounter_field',
    );
    const body = record(item);
    if (body.operationalEvaluation !== 'NOT_EVALUATED') {
      fail('aircraft_hazard_intersection_not_evaluated');
    }
    const relationshipKey = text(body.relationshipKey, 'invalid_relationship_key');
    if (keys.has(relationshipKey)) {
      fail('duplicate_relationship_key');
    }
    keys.add(relationshipKey);
    return {
      encounterId: text(body.encounterId, 'invalid_encounter_id'),
      hazardId: text(body.hazardId, 'invalid_hazard_id'),
      aircraftId: nullableText(body.aircraftId, 'invalid_aircraft_id'),
      encounterSourceVersion: nullableText(body.encounterSourceVersion, 'invalid_source_version'),
      parentSourceVersion: nullableText(body.parentSourceVersion, 'invalid_source_version'),
      versionRelationship: oneOf(body.versionRelationship, VERSIONS, 'invalid_version_relationship'),
      operationalEvaluation: 'NOT_EVALUATED' as const,
      relationshipKey,
    };
  });
}

function assertAircraft(value: unknown): readonly RegionPopulationAircraft[] {
  if (!Array.isArray(value)) {
    fail('invalid_population_aircraft');
  }
  return value.map((item) => {
    if (item === null || typeof item !== 'object') {
      fail('invalid_population_aircraft');
    }
    exactKeys(
      item,
      [
        'aircraftId',
        'callsign',
        'observedAtUtc',
        'retrieval',
        'locationInRegion',
        'hazardIntersection',
        'hazardIds',
        'encounterIds',
      ],
      'unknown_aircraft_field',
    );
    const body = record(item);
    if (body.locationInRegion !== 'NOT_ESTABLISHED') {
      fail('aircraft_location_not_established');
    }
    if (body.hazardIntersection !== 'NOT_EVALUATED') {
      fail('aircraft_hazard_intersection_not_evaluated');
    }
    const retrieval = oneOf(body.retrieval, RETRIEVAL, 'invalid_aircraft_retrieval');
    const callsign = nullableText(body.callsign, 'invalid_callsign');
    if (retrieval !== 'PRESENT' && callsign !== null) {
      fail('invented_callsign');
    }
    return {
      aircraftId: text(body.aircraftId, 'invalid_aircraft_id'),
      callsign,
      observedAtUtc: nullableClock(body.observedAtUtc, 'invalid_observation_time'),
      retrieval,
      locationInRegion: 'NOT_ESTABLISHED' as const,
      hazardIntersection: 'NOT_EVALUATED' as const,
      hazardIds: strings(body.hazardIds, 'invalid_hazard_id'),
      encounterIds: strings(body.encounterIds, 'invalid_encounter_id'),
    };
  });
}

function assertJournal(value: unknown): readonly RegionPopulationJournalEntry[] {
  if (!Array.isArray(value)) {
    fail('invalid_population_journal');
  }
  return value.map((item) => {
    if (item === null || typeof item !== 'object') {
      fail('invalid_population_journal');
    }
    exactKeys(item, ['operation', 'resource', 'dispatched', 'limit'], 'unknown_journal_field');
    const body = record(item);
    const operation = oneOf(body.operation, ['Query', 'GetItem'] as const, 'invalid_journal_operation');
    const limit = body.limit === null ? null : count(body.limit, 'invalid_journal_limit');
    if (operation === 'Query' && (limit === null || limit < 1 || limit > 25)) {
      fail('invalid_journal_limit');
    }
    if (operation === 'GetItem' && limit !== null) {
      fail('invalid_journal_limit');
    }
    return {
      operation,
      resource: text(body.resource, 'invalid_journal_resource'),
      dispatched: flag(body.dispatched, 'invalid_journal_dispatched'),
      limit,
    };
  });
}

registerRegionPopulationValidator(assertRegionPopulationView);
