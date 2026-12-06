/**
 * Reviewed Copilot session-query interface.
 *
 * This module copies existing Sprint 3C / 3D Master and Live Ops contracts
 * into a dashboard-owned client shape. It does not invent a backend route,
 * enable `POST /ai/query`, or claim production AI is active.
 *
 * Mapping onto a live HTTP handler is reserved for the integration owner.
 * Until that owner enables the route, the only legal transports are the
 * local disabled client and an injected test double.
 *
 * Authoritative Python mapping: `wilvor_ai.sprint4_copilot_contract_map`.
 * This TypeScript module is a client projection. It does not redefine
 * Master, MA5, or Live Ops backend contracts.
 */

import type { RegionPopulationView } from '@/features/ai/regionPopulationContract';

export const COPILOT_SESSION_QUERY_SCHEMA =
  'wilvor.ai.copilot.session_query.v1' as const;

/** Existing Live Ops public schema. Copied, not redefined. */
export const LIVE_OPS_PUBLIC_SCHEMA_VERSION =
  'wilvor.ai.live_ops_public.v1' as const;

/** Existing Master parallel-contracts schema. Copied, not redefined. */
export const MASTER_PARALLEL_CONTRACTS_SCHEMA_VERSION =
  'wilvor.ai.master_parallel_contracts.v1' as const;

export const AI_QUERY_ROUTE_KEY = 'POST /ai/query' as const;

export const USER_TEXT_MAX_LENGTH = 8192;
export const PRIOR_TURN_MAX = 4;
export const PRIOR_TURN_TEXT_MAX_LENGTH = 2048;
export const PRIOR_TURNS_TOTAL_MAX_LENGTH = 8192;
export const TOKEN_MAX_LENGTH = 256;

export const MASTER_RESPONSE_POLICY_STATES = [
  'NOT_EVALUATED',
  'UNSUPPORTED',
  'UNAVAILABLE',
  'INSUFFICIENT_EVIDENCE',
] as const;

export type MasterResponsePolicyState =
  (typeof MASTER_RESPONSE_POLICY_STATES)[number];

/**
 * Fixed status sentences from `master_response_renderer.py`.
 * The Copilot UI must not replace these with model prose.
 */
export const MASTER_RESPONSE_STATUS_TEXT = {
  NOT_EVALUATED: 'Response policy has not been evaluated.',
  UNSUPPORTED:
    'The request is unsupported. No operational conclusion is available.',
  UNAVAILABLE:
    'Required evidence is unavailable. No count or zero is inferred.',
  INSUFFICIENT_EVIDENCE:
    'Supplied evidence is not sufficient for an operational claim.',
} as const satisfies Record<MasterResponsePolicyState, string>;

export const REQUIRED_LIMITATION_CODES = [
  'SOURCE_AUTHENTICITY_NOT_ESTABLISHED',
  'PRODUCTION_AUTHORITY_DENIED',
  'NO_OPERATIONAL_CLAIM',
  'EXECUTION_DENIED',
] as const;

export const ALLOWED_LIMITATION_CODES = [
  ...REQUIRED_LIMITATION_CODES,
  'REQUEST_COVERAGE_NOT_ESTABLISHED',
  'SUPPLIED_EVIDENCE_NOT_AUTHENTICATED',
  'COMPARABILITY_NOT_OPERATIONAL_AGREEMENT',
  'LIVE_OPS_REFS_NOT_TOOL_RESULTS',
  'HISTORICAL_RUN_NOT_FABRICATED',
] as const;

export type CopilotLimitationCode = (typeof ALLOWED_LIMITATION_CODES)[number];

export const LIVE_OPS_COMPLETENESS_NOTICE =
  'ALL_VERIFIED means every submitted claim verified. It does not mean every operational fact was investigated or that the source data is fresh, complete, or atomic.';

export const ROUTE_DISABLED_NOTICE =
  'POST /ai/query remains disabled. This console does not call that route, and production AI is not active.';

export type CopilotTransport =
  | 'LOCAL_DISABLED'
  | 'INJECTED_TEST'
  | 'HOST_CONTRACT'
  | 'LOCAL_DEV_PREVIEW';

export type CopilotEvidenceEntityKind = 'AIRCRAFT' | 'HAZARD' | 'ENCOUNTER';

export interface CopilotRouteStanding {
  readonly routeKey: typeof AI_QUERY_ROUTE_KEY;
  readonly routeEnabled: false;
  readonly productionAiActive: false;
  readonly transport: CopilotTransport;
  readonly backendRouteOwner: 'integration_owner';
}

export const DISABLED_COPILOT_STANDING: CopilotRouteStanding = {
  routeKey: AI_QUERY_ROUTE_KEY,
  routeEnabled: false,
  productionAiActive: false,
  transport: 'LOCAL_DISABLED',
  backendRouteOwner: 'integration_owner',
};

export const INJECTED_COPILOT_STANDING: CopilotRouteStanding = {
  routeKey: AI_QUERY_ROUTE_KEY,
  routeEnabled: false,
  productionAiActive: false,
  transport: 'INJECTED_TEST',
  backendRouteOwner: 'integration_owner',
};

export const HOST_CONTRACT_COPILOT_STANDING: CopilotRouteStanding = {
  routeKey: AI_QUERY_ROUTE_KEY,
  routeEnabled: false,
  productionAiActive: false,
  transport: 'HOST_CONTRACT',
  backendRouteOwner: 'integration_owner',
};

/**
 * Loopback developer preview. The production route stays disabled.
 * Evidence from this transport is operator-authenticated development
 * evidence, not an established production source.
 */
export const LOCAL_DEV_PREVIEW_STANDING: CopilotRouteStanding = {
  routeKey: AI_QUERY_ROUTE_KEY,
  routeEnabled: false,
  productionAiActive: false,
  transport: 'LOCAL_DEV_PREVIEW',
  backendRouteOwner: 'integration_owner',
};

export const LOCAL_DEV_COPILOT_PATH = '/local-dev/copilot/query' as const;

export const OPERATOR_AUTHENTICATED_DEV = 'OPERATOR_AUTHENTICATED_DEV' as const;

export interface CopilotPriorTurn {
  readonly role: 'user' | 'assistant';
  readonly text: string;
}

/**
 * Untrusted selector text copied from `LiveOpsSelectorHints`.
 * Presence is not authorization and does not execute a tool.
 */
export interface CopilotSelectorHints {
  readonly aircraftId?: string;
  readonly callsign?: string;
  readonly hazardId?: string;
  readonly airportId?: string;
}

export interface CopilotQueryRequest {
  readonly schemaVersion: typeof COPILOT_SESSION_QUERY_SCHEMA;
  readonly liveOpsSchemaVersion: typeof LIVE_OPS_PUBLIC_SCHEMA_VERSION;
  readonly masterRequestId: string;
  readonly planningSessionId: string;
  readonly conversationId: string;
  readonly correlationId: string;
  readonly applicationRequestTimeUtc: string;
  readonly userText: string;
  readonly priorTurns: readonly CopilotPriorTurn[];
  readonly selectorHints?: CopilotSelectorHints | null;
}

/**
 * Developer-preview relationship copied from an enriched hazard card.
 * It is not production evidence and it does not establish geometry.
 */
export interface CopilotEvidenceRelationship {
  readonly encounterIds: readonly string[];
  readonly productType: string | null;
  readonly hazardType: string | null;
  readonly severity: string | null;
  readonly lifecycleStatus: string | null;
  readonly validFromUtc: string | null;
  readonly validToUtc: string | null;
  readonly encounterSelectedSourceVersion: string | null;
  readonly observedSourceVersion: string | null;
  readonly relationshipState:
    | 'VERSION_MATCHED'
    | 'VERSION_MISMATCH'
    | 'SOURCE_VERSION_MISSING'
    | 'HAZARD_MISSING'
    | 'IDENTITY_MISMATCH'
    | 'READ_REFUSED'
    | 'READ_UNAVAILABLE'
    | 'NOT_EVALUATED';
  readonly currentness: 'CURRENT' | 'NOT_CURRENT' | 'NOT_EVALUATED';
  readonly geometryStatus: 'NOT_EVALUATED';
  readonly attributesBelongToSelectedVersion: boolean;
}

export interface CopilotEvidenceItem {
  readonly entityKind: CopilotEvidenceEntityKind;
  readonly entityId: string;
  readonly callsign?: string | null;
  readonly aircraftId?: string | null;
  readonly hazardId?: string | null;
  readonly encounterId?: string | null;
  readonly toolName: string;
  readonly toolCallId: string;
  readonly sourceName: string;
  /** Absence stays absence. Never invented. */
  readonly sourceVersion: string | null;
  /** Source observation clock. Distinct from application and evaluation clocks. */
  readonly observationTimeUtc: string | null;
  /** Evaluation clock. Must not be copied from the request clock. */
  readonly evaluationTimeUtc: string | null;
  /** Freshness band from the source, or null when unknown. Never inferred. */
  readonly freshnessBand: string | null;
  readonly limitationCodes: readonly string[];
  readonly truncated: boolean;
  readonly hasMore: boolean;
  readonly pageEmpty: boolean;
  readonly verifiedZeroMinted: false;
  /** Present only when a retrieved hazard card was projected. Not production evidence. */
  readonly relationship?: CopilotEvidenceRelationship;
}

export interface CopilotQueryResult {
  readonly schemaVersion: typeof COPILOT_SESSION_QUERY_SCHEMA;
  readonly standing: CopilotRouteStanding;
  readonly masterRequestId: string;
  readonly planningSessionId: string;
  readonly conversationId: string;
  readonly correlationId: string;
  readonly applicationRequestTimeUtc: string;
  readonly state: MasterResponsePolicyState;
  readonly statusText: string;
  /** Display text. Must equal `statusText`; not model-generated prose. */
  readonly assistantText: string;
  readonly limitationCodes: readonly CopilotLimitationCode[];
  readonly claimsAdmitted: false;
  readonly productionAuthority: 'DENIED';
  readonly sourceAuthenticity: 'NOT_ESTABLISHED';
  readonly requestCoverage: 'NOT_ESTABLISHED';
  readonly completenessNotice: typeof LIVE_OPS_COMPLETENESS_NOTICE;
  readonly routeDisabledNotice: typeof ROUTE_DISABLED_NOTICE;
  readonly productionAiActive: false;
  readonly evidence: readonly CopilotEvidenceItem[];
  readonly pageEmpty: boolean;
  readonly truncated: boolean;
  readonly hasMore: boolean;
  readonly verifiedZeroMinted: false;
  /** Present only for the loopback developer preview. */
  readonly developerPreview?: CopilotDeveloperPreview;
  /**
   * Step 31 regional presentation. Absent means this was not a population
   * investigation. A malformed value is rejected rather than dropped.
   */
  readonly regionPopulation?: RegionPopulationView;
}

export interface CopilotDeveloperPreview {
  readonly notProduction: true;
  readonly evidenceProvenance: typeof OPERATOR_AUTHENTICATED_DEV;
  readonly sourceAuthenticity: 'NOT_ESTABLISHED';
  readonly claimsAdmitted: false;
  readonly notice: string;
  readonly answer: string;
  readonly specialistStatusText: string | null;
  readonly routeStatus: string;
  readonly routeKinds?: readonly string[];
  readonly terminalDecision?: string | null;
  readonly specialists: readonly string[];
  readonly blockedSpecialists: readonly {
    readonly specialist: string;
    readonly reason: string;
  }[];
  readonly toolResults: readonly CopilotDeveloperToolResult[];
  readonly awsOperations: readonly CopilotDeveloperAwsOperation[];
  readonly modelOperations: readonly CopilotDeveloperModelOperation[];
  readonly principalLabel: string | null;
  readonly missingEvidence: readonly string[];
  readonly staleEvidence: readonly string[];
  readonly partialEvidence: readonly string[];
  readonly toolErrors: readonly string[];
  readonly modelErrors: readonly string[];
  /** Host-joined encounter candidates and hazard records. Local preview only. */
  readonly hazardEnrichment?: CopilotHazardEnrichment;
}

export interface CopilotHazardEnrichment {
  readonly candidateCount: number;
  readonly returnedCandidateCount: number;
  readonly distinctHazardCount: number;
  readonly enrichedCount: number;
  readonly omittedCount: number;
  readonly omittedHazardIds: readonly string[];
  readonly truncated: boolean;
  readonly ambiguousCallsign: boolean;
  readonly ambiguousHazard: boolean;
  readonly ungroundedHazard: boolean;
  readonly aircraftUnresolved: boolean;
  readonly budgetExhausted: boolean;
  readonly geometryStatus: 'NOT_EVALUATED';
  readonly crossAircraftCandidateCount: number;
  readonly aircraftId: string | null;
  readonly hazards: readonly CopilotHazardInvestigation[];
}

export interface CopilotHazardInvestigation {
  readonly encounterId: string;
  readonly encounterIds: readonly string[];
  readonly aircraftId: string;
  readonly hazardId: string;
  readonly encounterSelectedSourceVersion: string | null;
  readonly observedSourceVersion: string | null;
  readonly productType: string | null;
  readonly hazardType: string | null;
  readonly severity: string | null;
  readonly lifecycleStatus: string | null;
  readonly materializationStatus: string | null;
  readonly validFromUtc: string | null;
  readonly validToUtc: string | null;
  readonly relationshipState:
    | 'VERSION_MATCHED'
    | 'VERSION_MISMATCH'
    | 'SOURCE_VERSION_MISSING'
    | 'HAZARD_MISSING'
    | 'IDENTITY_MISMATCH'
    | 'READ_REFUSED'
    | 'READ_UNAVAILABLE'
    | 'NOT_EVALUATED';
  readonly currentness: 'CURRENT' | 'NOT_CURRENT' | 'NOT_EVALUATED';
  readonly geometryStatus: 'NOT_EVALUATED';
  readonly limitations: readonly string[];
  readonly sourceTable: 'wilvor-dev-active-hazards';
  readonly observationTimeUtc: string | null;
  readonly evaluationTimeUtc: string | null;
  readonly attributesBelongToSelectedVersion: boolean;
}

export interface CopilotDeveloperObservation {
  readonly field: string;
  readonly label: string;
  readonly value: string;
}

export interface CopilotDeveloperToolResult {
  readonly toolName: string;
  readonly toolCallId: string;
  readonly status: string;
  readonly recordState: string;
  readonly aircraftId: string | null;
  readonly callsign: string | null;
  readonly positionTimeUtc: string | null;
  /** Last-contact clock from the stored row, when the tool result included it. */
  readonly lastContactUtc?: string | null;
  /**
   * Position age stored with the row at processing time.
   * This is not the age against the application request clock.
   */
  readonly storedPositionAgeSeconds?: number | null;
  readonly freshnessStatus?: string | null;
  readonly observations?: readonly CopilotDeveloperObservation[];
  readonly encounterCandidateCount?: number | null;
  /** Confirmed encounter rows. This is not the candidate count. */
  readonly evaluatedEncounterCount?: number | null;
  /** Candidates in operationally_unevaluated. Absence here is not zero candidates. */
  readonly unevaluatedEncounterCount?: number | null;
  readonly asOfUtc: string | null;
  readonly sourceName: string;
  readonly limitations: readonly string[];
}

export interface CopilotDeveloperAwsOperation {
  readonly operation: string;
  readonly table: string;
  readonly indexName?: string | null;
  readonly limit?: number | null;
  readonly consistentRead?: boolean | null;
  readonly keyAttributes: readonly string[];
  readonly bounded: true;
  readonly provenance: typeof OPERATOR_AUTHENTICATED_DEV;
}

export interface CopilotDeveloperModelOperation {
  readonly model: string;
  readonly max_tokens: number;
  readonly stop_reason: string | null;
  readonly usage: { readonly input_tokens?: number; readonly output_tokens?: number } | null;
}

export class CopilotContractError extends Error {
  readonly code: string;

  constructor(code: string, message?: string) {
    super(message ?? code);
    this.name = 'CopilotContractError';
    this.code = code;
  }
}

function assertToken(value: unknown, field: string): string {
  if (typeof value !== 'string' || value.length === 0 || value !== value.trim()) {
    throw new CopilotContractError(`invalid_${field}`);
  }

  if (value.length > TOKEN_MAX_LENGTH) {
    throw new CopilotContractError(`invalid_${field}`);
  }

  return value;
}

function assertUtc(value: unknown, field: string): string {
  const text = assertToken(value, field);

  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/.test(text)) {
    throw new CopilotContractError(`invalid_${field}`);
  }

  const parsed = Date.parse(text);

  if (Number.isNaN(parsed)) {
    throw new CopilotContractError(`invalid_${field}`);
  }

  return text;
}

function assertOptionalToken(
  value: unknown,
  field: string,
): string | null | undefined {
  if (value === undefined) {
    return undefined;
  }

  if (value === null) {
    return null;
  }

  return assertToken(value, field);
}

function assertBooleanFalse(value: unknown, field: string): false {
  if (value !== false) {
    throw new CopilotContractError(field);
  }

  return false;
}

export function assertCopilotQueryRequest(
  request: CopilotQueryRequest,
): CopilotQueryRequest {
  if (request.schemaVersion !== COPILOT_SESSION_QUERY_SCHEMA) {
    throw new CopilotContractError('invalid_schema_version');
  }

  if (request.liveOpsSchemaVersion !== LIVE_OPS_PUBLIC_SCHEMA_VERSION) {
    throw new CopilotContractError('invalid_live_ops_schema_version');
  }

  const masterRequestId = assertToken(request.masterRequestId, 'master_request_id');
  const planningSessionId = assertToken(
    request.planningSessionId,
    'planning_session_id',
  );
  const conversationId = assertToken(request.conversationId, 'conversation_id');
  const correlationId = assertToken(request.correlationId, 'correlation_id');

  const identities = [
    masterRequestId,
    planningSessionId,
    conversationId,
    correlationId,
  ];

  if (new Set(identities).size !== identities.length) {
    throw new CopilotContractError('identity_not_pairwise_distinct');
  }

  assertUtc(request.applicationRequestTimeUtc, 'application_request_time_utc');

  if (
    typeof request.userText !== 'string' ||
    request.userText.trim().length === 0 ||
    request.userText !== request.userText.trim() ||
    request.userText.length > USER_TEXT_MAX_LENGTH
  ) {
    throw new CopilotContractError('invalid_user_text');
  }

  if (!Array.isArray(request.priorTurns)) {
    throw new CopilotContractError('invalid_prior_turns');
  }

  if (request.priorTurns.length > PRIOR_TURN_MAX) {
    throw new CopilotContractError('too_many_prior_turns');
  }

  let priorTotal = 0;

  for (const turn of request.priorTurns) {
    if (turn.role !== 'user' && turn.role !== 'assistant') {
      throw new CopilotContractError('invalid_prior_turn_role');
    }

    if (
      typeof turn.text !== 'string' ||
      turn.text.trim().length === 0 ||
      turn.text.length > PRIOR_TURN_TEXT_MAX_LENGTH
    ) {
      throw new CopilotContractError('invalid_prior_turn_text');
    }

    priorTotal += turn.text.length;
  }

  if (priorTotal > PRIOR_TURNS_TOTAL_MAX_LENGTH) {
    throw new CopilotContractError('prior_turns_too_large');
  }

  const hints = request.selectorHints;

  if (hints != null) {
    const values = [
      hints.aircraftId,
      hints.callsign,
      hints.hazardId,
      hints.airportId,
    ];

    if (values.every((item) => item == null)) {
      throw new CopilotContractError('invalid_selector_hints');
    }

    for (const [field, value] of [
      ['aircraft_id', hints.aircraftId],
      ['callsign', hints.callsign],
      ['hazard_id', hints.hazardId],
      ['airport_id', hints.airportId],
    ] as const) {
      if (value !== undefined) {
        assertToken(value, field);
      }
    }
  }

  return request;
}

function assertStanding(standing: CopilotRouteStanding): CopilotRouteStanding {
  if (standing.routeKey !== AI_QUERY_ROUTE_KEY) {
    throw new CopilotContractError('invalid_route_key');
  }

  if (standing.routeEnabled !== false) {
    throw new CopilotContractError('ai_query_route_must_remain_disabled');
  }

  if (standing.productionAiActive !== false) {
    throw new CopilotContractError('production_ai_must_remain_inactive');
  }

  if (
    standing.transport !== 'LOCAL_DISABLED' &&
    standing.transport !== 'INJECTED_TEST' &&
    standing.transport !== 'HOST_CONTRACT' &&
    standing.transport !== 'LOCAL_DEV_PREVIEW'
  ) {
    throw new CopilotContractError('invalid_transport');
  }

  if (standing.backendRouteOwner !== 'integration_owner') {
    throw new CopilotContractError('backend_route_reserved_for_integrator');
  }

  return standing;
}

function assertEvidenceItem(item: CopilotEvidenceItem): void {
  if (
    item.entityKind !== 'AIRCRAFT' &&
    item.entityKind !== 'HAZARD' &&
    item.entityKind !== 'ENCOUNTER'
  ) {
    throw new CopilotContractError('invalid_entity_kind');
  }

  assertToken(item.entityId, 'entity_id');
  assertToken(item.toolName, 'tool_name');
  assertToken(item.toolCallId, 'tool_call_id');
  assertToken(item.sourceName, 'source_name');
  assertOptionalToken(item.sourceVersion, 'source_version');
  assertOptionalToken(item.callsign, 'callsign');
  assertOptionalToken(item.aircraftId, 'aircraft_id');
  assertOptionalToken(item.hazardId, 'hazard_id');
  assertOptionalToken(item.encounterId, 'encounter_id');

  if (item.observationTimeUtc !== null) {
    assertUtc(item.observationTimeUtc, 'observation_time_utc');
  }

  if (item.evaluationTimeUtc !== null) {
    assertUtc(item.evaluationTimeUtc, 'evaluation_time_utc');
  }

  if (
    item.observationTimeUtc !== null &&
    item.evaluationTimeUtc !== null &&
    item.observationTimeUtc === item.evaluationTimeUtc
  ) {
    throw new CopilotContractError('clocks_must_remain_distinct');
  }

  if (item.freshnessBand !== null) {
    assertToken(item.freshnessBand, 'freshness_band');
  }

  if (!Array.isArray(item.limitationCodes)) {
    throw new CopilotContractError('invalid_limitation_codes');
  }

  if (typeof item.truncated !== 'boolean' || typeof item.hasMore !== 'boolean') {
    throw new CopilotContractError('invalid_pagination_flags');
  }

  if (typeof item.pageEmpty !== 'boolean') {
    throw new CopilotContractError('invalid_page_empty');
  }

  assertBooleanFalse(item.verifiedZeroMinted, 'verified_zero_not_inferred');

  if (item.relationship !== undefined) {
    assertEvidenceRelationship(item.relationship);
  }
}

function assertEvidenceRelationship(value: CopilotEvidenceRelationship): void {
  if (!value || typeof value !== 'object' || !Array.isArray(value.encounterIds)) {
    throw new CopilotContractError('invalid_evidence_relationship');
  }
  for (const encounterId of value.encounterIds) {
    assertToken(encounterId, 'relationship_encounter_id');
  }
  for (const [field, entry] of [
    ['productType', value.productType],
    ['hazardType', value.hazardType],
    ['severity', value.severity],
    ['lifecycleStatus', value.lifecycleStatus],
    ['encounterSelectedSourceVersion', value.encounterSelectedSourceVersion],
    ['observedSourceVersion', value.observedSourceVersion],
  ] as const) {
    assertOptionalToken(entry, field);
  }
  for (const [field, entry] of [
    ['validFromUtc', value.validFromUtc],
    ['validToUtc', value.validToUtc],
  ] as const) {
    if (entry !== null) {
      assertUtc(entry, field);
    }
  }
  if (
    value.relationshipState !== 'VERSION_MATCHED' &&
    value.relationshipState !== 'VERSION_MISMATCH' &&
    value.relationshipState !== 'SOURCE_VERSION_MISSING' &&
    value.relationshipState !== 'HAZARD_MISSING' &&
    value.relationshipState !== 'IDENTITY_MISMATCH' &&
    value.relationshipState !== 'READ_REFUSED' &&
    value.relationshipState !== 'READ_UNAVAILABLE' &&
    value.relationshipState !== 'NOT_EVALUATED'
  ) {
    throw new CopilotContractError('invalid_relationship_state');
  }
  if (
    value.currentness !== 'CURRENT' &&
    value.currentness !== 'NOT_CURRENT' &&
    value.currentness !== 'NOT_EVALUATED'
  ) {
    throw new CopilotContractError('invalid_currentness');
  }
  if (value.geometryStatus !== 'NOT_EVALUATED') {
    throw new CopilotContractError('geometry_must_remain_not_evaluated');
  }
  if (typeof value.attributesBelongToSelectedVersion !== 'boolean') {
    throw new CopilotContractError('invalid_attribute_version_flag');
  }
}

export function assertCopilotQueryResult(
  result: CopilotQueryResult,
): CopilotQueryResult {
  if (result.schemaVersion !== COPILOT_SESSION_QUERY_SCHEMA) {
    throw new CopilotContractError('invalid_schema_version');
  }

  assertStanding(result.standing);
  assertToken(result.masterRequestId, 'master_request_id');
  assertToken(result.planningSessionId, 'planning_session_id');
  assertToken(result.conversationId, 'conversation_id');
  assertToken(result.correlationId, 'correlation_id');
  assertUtc(result.applicationRequestTimeUtc, 'application_request_time_utc');

  if (
    !MASTER_RESPONSE_POLICY_STATES.includes(
      result.state as MasterResponsePolicyState,
    )
  ) {
    throw new CopilotContractError('invalid_response_policy_state');
  }

  if (result.statusText !== MASTER_RESPONSE_STATUS_TEXT[result.state]) {
    throw new CopilotContractError('invalid_status_text');
  }

  if (result.assistantText !== result.statusText) {
    throw new CopilotContractError('assistant_text_must_match_status_text');
  }

  for (const required of REQUIRED_LIMITATION_CODES) {
    if (!result.limitationCodes.includes(required)) {
      throw new CopilotContractError('missing_response_limitation');
    }
  }

  const allowed = new Set<string>(ALLOWED_LIMITATION_CODES);

  for (const code of result.limitationCodes) {
    if (!allowed.has(code)) {
      throw new CopilotContractError('invalid_limitation_codes');
    }
  }

  assertBooleanFalse(result.claimsAdmitted, 'operational_claim_not_admitted');

  if (result.productionAuthority !== 'DENIED') {
    throw new CopilotContractError('production_authority_not_issued');
  }

  if (result.sourceAuthenticity !== 'NOT_ESTABLISHED') {
    throw new CopilotContractError('source_authenticity_not_established');
  }

  if (result.requestCoverage !== 'NOT_ESTABLISHED') {
    throw new CopilotContractError('request_coverage_not_established');
  }

  if (result.completenessNotice !== LIVE_OPS_COMPLETENESS_NOTICE) {
    throw new CopilotContractError('invalid_completeness_notice');
  }

  if (result.routeDisabledNotice !== ROUTE_DISABLED_NOTICE) {
    throw new CopilotContractError('invalid_route_disabled_notice');
  }

  assertBooleanFalse(result.productionAiActive, 'production_ai_must_remain_inactive');
  assertBooleanFalse(result.verifiedZeroMinted, 'verified_zero_not_inferred');

  if (!Array.isArray(result.evidence)) {
    throw new CopilotContractError('invalid_evidence');
  }

  for (const item of result.evidence) {
    assertEvidenceItem(item);
  }

  if (result.evidence.length === 0 && result.pageEmpty !== true) {
    throw new CopilotContractError('empty_evidence_must_be_page_empty');
  }

  if (result.pageEmpty && result.verifiedZeroMinted !== false) {
    throw new CopilotContractError('verified_zero_not_inferred');
  }

  if (typeof result.truncated !== 'boolean' || typeof result.hasMore !== 'boolean') {
    throw new CopilotContractError('invalid_pagination_flags');
  }

  if (result.standing.transport === 'LOCAL_DEV_PREVIEW') {
    assertDeveloperPreview(result.developerPreview);
  } else if (result.developerPreview !== undefined) {
    throw new CopilotContractError('developer_preview_not_allowed');
  }

  const population = (result as { regionPopulation?: unknown }).regionPopulation;
  if (population !== undefined) {
    if (
      regionPopulationValidator === null ||
      population === null ||
      typeof population !== 'object' ||
      Array.isArray(population)
    ) {
      throw new CopilotContractError('invalid_region_population');
    }
    return {
      ...result,
      regionPopulation: regionPopulationValidator(population),
    };
  }

  return result;
}

let regionPopulationValidator: ((value: object) => RegionPopulationView) | null = null;

/** Registered by the Step 31 presentation contract. A missing validator fails closed. */
export function registerRegionPopulationValidator(
  validator: (value: object) => RegionPopulationView,
): void {
  regionPopulationValidator = validator;
}

const HAZARD_ENRICHMENT_KEYS = [
  'candidateCount',
  'returnedCandidateCount',
  'distinctHazardCount',
  'enrichedCount',
  'omittedCount',
  'omittedHazardIds',
  'truncated',
  'ambiguousCallsign',
  'ambiguousHazard',
  'ungroundedHazard',
  'aircraftUnresolved',
  'budgetExhausted',
  'geometryStatus',
  'crossAircraftCandidateCount',
  'aircraftId',
  'hazards',
] as const;

const HAZARD_INVESTIGATION_KEYS = [
  'encounterId',
  'encounterIds',
  'aircraftId',
  'hazardId',
  'encounterSelectedSourceVersion',
  'observedSourceVersion',
  'productType',
  'hazardType',
  'severity',
  'lifecycleStatus',
  'materializationStatus',
  'validFromUtc',
  'validToUtc',
  'relationshipState',
  'currentness',
  'geometryStatus',
  'limitations',
  'sourceTable',
  'observationTimeUtc',
  'evaluationTimeUtc',
  'attributesBelongToSelectedVersion',
] as const;

const HAZARD_RELATIONSHIPS = new Set([
  'VERSION_MATCHED',
  'VERSION_MISMATCH',
  'SOURCE_VERSION_MISSING',
  'HAZARD_MISSING',
  'IDENTITY_MISMATCH',
  'READ_REFUSED',
  'READ_UNAVAILABLE',
  'NOT_EVALUATED',
]);

const HAZARD_BASE_LIMITATIONS = [
  'NOT_AN_ATOMIC_SNAPSHOT',
  'GEOMETRY_NOT_EVALUATED',
  'NOT_A_CONFIRMED_OPERATIONAL_IMPACT',
];

function assertExactKeys(value: object, keys: readonly string[], field: string): void {
  const actual = Object.keys(value);
  if (actual.length !== keys.length || keys.some((key) => !actual.includes(key))) {
    throw new CopilotContractError(`invalid_${field}`);
  }
}

function assertBoundedCount(value: unknown, field: string): number {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0 || value > 100) {
    throw new CopilotContractError(`invalid_${field}`);
  }
  return value;
}

function assertBoolean(value: unknown, field: string): boolean {
  if (typeof value !== 'boolean') {
    throw new CopilotContractError(`invalid_${field}`);
  }
  return value;
}

function assertNullableToken(value: unknown, field: string): string | null {
  if (value === null) {
    return null;
  }
  return assertToken(value, field);
}

function assertNullableUtc(value: unknown, field: string): string | null {
  if (value === null) {
    return null;
  }
  return assertUtc(value, field);
}

function assertHazardEnrichment(value: CopilotHazardEnrichment): void {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new CopilotContractError('invalid_hazard_enrichment');
  }
  assertExactKeys(value, HAZARD_ENRICHMENT_KEYS, 'hazard_enrichment');
  const candidateCount = assertBoundedCount(value.candidateCount, 'hazard_candidate_count');
  const returnedCount = assertBoundedCount(value.returnedCandidateCount, 'hazard_returned_count');
  const distinctCount = assertBoundedCount(value.distinctHazardCount, 'hazard_distinct_count');
  const enrichedCount = assertBoundedCount(value.enrichedCount, 'hazard_enriched_count');
  const omittedCount = assertBoundedCount(value.omittedCount, 'hazard_omitted_count');
  if (enrichedCount > 3 || candidateCount > returnedCount) {
    throw new CopilotContractError('invalid_hazard_enrichment');
  }
  if (!Array.isArray(value.omittedHazardIds) || value.omittedHazardIds.length !== omittedCount) {
    throw new CopilotContractError('invalid_hazard_omitted_ids');
  }
  for (const hazardId of value.omittedHazardIds) {
    assertToken(hazardId, 'hazard_omitted_id');
  }
  assertBoolean(value.truncated, 'hazard_truncated');
  assertBoolean(value.ambiguousCallsign, 'hazard_ambiguous_callsign');
  assertBoolean(value.ambiguousHazard, 'hazard_ambiguous_hazard');
  assertBoolean(value.ungroundedHazard, 'hazard_ungrounded');
  assertBoolean(value.aircraftUnresolved, 'hazard_aircraft_unresolved');
  assertBoolean(value.budgetExhausted, 'hazard_budget_exhausted');
  if (value.geometryStatus !== 'NOT_EVALUATED') {
    throw new CopilotContractError('invalid_hazard_geometry');
  }
  assertBoundedCount(value.crossAircraftCandidateCount, 'hazard_cross_aircraft_count');
  assertNullableToken(value.aircraftId, 'hazard_aircraft_id');
  if (!Array.isArray(value.hazards) || value.hazards.length !== enrichedCount) {
    throw new CopilotContractError('invalid_hazard_enrichment');
  }
  if (distinctCount < enrichedCount) {
    throw new CopilotContractError('invalid_hazard_enrichment');
  }
  for (const hazard of value.hazards) {
    assertHazardInvestigation(hazard);
  }
}

function assertHazardInvestigation(value: CopilotHazardInvestigation): void {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new CopilotContractError('invalid_hazard_investigation');
  }
  assertExactKeys(value, HAZARD_INVESTIGATION_KEYS, 'hazard_investigation');
  const encounterId = assertToken(value.encounterId, 'hazard_encounter_id');
  if (!Array.isArray(value.encounterIds) || value.encounterIds.length === 0 || value.encounterIds.length > 10) {
    throw new CopilotContractError('invalid_hazard_encounter_ids');
  }
  for (const item of value.encounterIds) {
    assertToken(item, 'hazard_encounter_id');
  }
  if (value.encounterIds[0] !== encounterId) {
    throw new CopilotContractError('invalid_hazard_encounter_ids');
  }
  assertToken(value.aircraftId, 'hazard_aircraft_id');
  assertToken(value.hazardId, 'hazard_id');
  const selected = assertNullableToken(value.encounterSelectedSourceVersion, 'hazard_selected_version');
  const observed = assertNullableToken(value.observedSourceVersion, 'hazard_observed_version');
  const relationship = assertToken(value.relationshipState, 'hazard_relationship');
  if (!HAZARD_RELATIONSHIPS.has(relationship)) {
    throw new CopilotContractError('invalid_hazard_relationship');
  }
  const currentness = assertToken(value.currentness, 'hazard_currentness');
  if (currentness !== 'CURRENT' && currentness !== 'NOT_CURRENT' && currentness !== 'NOT_EVALUATED') {
    throw new CopilotContractError('invalid_hazard_currentness');
  }
  if (value.geometryStatus !== 'NOT_EVALUATED') {
    throw new CopilotContractError('invalid_hazard_geometry');
  }
  if (value.sourceTable !== 'wilvor-dev-active-hazards') {
    throw new CopilotContractError('invalid_hazard_source_table');
  }
  if (!Array.isArray(value.limitations) || value.limitations.length === 0 || value.limitations.length > 12) {
    throw new CopilotContractError('invalid_hazard_limitations');
  }
  for (const limitation of value.limitations) {
    assertToken(limitation, 'hazard_limitation');
  }
  for (const required of HAZARD_BASE_LIMITATIONS) {
    if (!value.limitations.includes(required)) {
      throw new CopilotContractError('invalid_hazard_limitations');
    }
  }
  assertNullableUtc(value.observationTimeUtc, 'hazard_observation_time');
  assertNullableUtc(value.evaluationTimeUtc, 'hazard_evaluation_time');
  const matched = relationship === 'VERSION_MATCHED';
  if (value.attributesBelongToSelectedVersion !== matched) {
    throw new CopilotContractError('invalid_hazard_attributes');
  }
  const stored = [
    value.productType,
    value.hazardType,
    value.severity,
    value.lifecycleStatus,
    value.materializationStatus,
  ];
  if (matched) {
    if (selected === null || observed === null || selected !== observed) {
      throw new CopilotContractError('invalid_hazard_version');
    }
    if (currentness === 'NOT_EVALUATED') {
      throw new CopilotContractError('invalid_hazard_currentness');
    }
    for (const item of stored) {
      assertNullableToken(item, 'hazard_stored_field');
    }
    assertNullableUtc(value.validFromUtc, 'hazard_valid_from');
    assertNullableUtc(value.validToUtc, 'hazard_valid_to');
    return;
  }
  if (currentness !== 'NOT_EVALUATED') {
    throw new CopilotContractError('invalid_hazard_currentness');
  }
  for (const item of [...stored, value.validFromUtc, value.validToUtc]) {
    if (item !== null) {
      throw new CopilotContractError('invalid_hazard_attributes');
    }
  }
  if (relationship === 'VERSION_MISMATCH' && (selected === null || observed === null || selected === observed)) {
    throw new CopilotContractError('invalid_hazard_version');
  }
  if (relationship === 'SOURCE_VERSION_MISSING' && selected !== null) {
    throw new CopilotContractError('invalid_hazard_version');
  }
  if (
    (relationship === 'HAZARD_MISSING' ||
      relationship === 'IDENTITY_MISMATCH' ||
      relationship === 'READ_REFUSED' ||
      relationship === 'READ_UNAVAILABLE') &&
    observed !== null
  ) {
    throw new CopilotContractError('invalid_hazard_version');
  }
}

function assertDeveloperPreview(preview: CopilotDeveloperPreview | undefined): void {
  if (preview === undefined) {
    throw new CopilotContractError('developer_preview_required');
  }

  if (
    preview.notProduction !== true ||
    preview.evidenceProvenance !== OPERATOR_AUTHENTICATED_DEV ||
    preview.sourceAuthenticity !== 'NOT_ESTABLISHED'
  ) {
    throw new CopilotContractError('developer_preview_not_production');
  }

  assertBooleanFalse(preview.claimsAdmitted, 'operational_claim_not_admitted');

  if (typeof preview.notice !== 'string' || !preview.notice.includes('NOT PRODUCTION')) {
    throw new CopilotContractError('developer_preview_not_production');
  }

  if (typeof preview.answer !== 'string' || preview.answer.trim().length === 0) {
    throw new CopilotContractError('invalid_developer_preview_answer');
  }

  if (
    preview.specialistStatusText !== null &&
    (typeof preview.specialistStatusText !== 'string' ||
      preview.specialistStatusText.length > 4000)
  ) {
    throw new CopilotContractError('invalid_specialist_status_text');
  }

  assertToken(preview.routeStatus, 'route_status');

  if (!Array.isArray(preview.specialists) || !Array.isArray(preview.blockedSpecialists)) {
    throw new CopilotContractError('invalid_developer_preview');
  }

  if (!Array.isArray(preview.toolResults) || !Array.isArray(preview.awsOperations)) {
    throw new CopilotContractError('invalid_developer_preview');
  }

  if (!Array.isArray(preview.modelOperations) || !Array.isArray(preview.modelErrors)) {
    throw new CopilotContractError('invalid_developer_preview');
  }

  if (!Array.isArray(preview.toolErrors) || !Array.isArray(preview.missingEvidence)) {
    throw new CopilotContractError('invalid_developer_preview');
  }

  if (!Array.isArray(preview.staleEvidence) || !Array.isArray(preview.partialEvidence)) {
    throw new CopilotContractError('invalid_developer_preview');
  }

  if (preview.principalLabel !== null) {
    assertToken(preview.principalLabel, 'principal_label');
  }

  for (const operation of preview.awsOperations) {
    assertToken(operation.operation, 'aws_operation');
    assertToken(operation.table, 'aws_table');
    if (operation.bounded !== true || operation.provenance !== OPERATOR_AUTHENTICATED_DEV) {
      throw new CopilotContractError('developer_preview_not_production');
    }
  }

  if (preview.hazardEnrichment !== undefined) {
    assertHazardEnrichment(preview.hazardEnrichment);
  }
}

export function createRouteDisabledResult(
  request: CopilotQueryRequest,
): CopilotQueryResult {
  assertCopilotQueryRequest(request);

  return assertCopilotQueryResult({
    schemaVersion: COPILOT_SESSION_QUERY_SCHEMA,
    standing: DISABLED_COPILOT_STANDING,
    masterRequestId: request.masterRequestId,
    planningSessionId: request.planningSessionId,
    conversationId: request.conversationId,
    correlationId: request.correlationId,
    applicationRequestTimeUtc: request.applicationRequestTimeUtc,
    state: 'UNAVAILABLE',
    statusText: MASTER_RESPONSE_STATUS_TEXT.UNAVAILABLE,
    assistantText: MASTER_RESPONSE_STATUS_TEXT.UNAVAILABLE,
    limitationCodes: [...REQUIRED_LIMITATION_CODES],
    claimsAdmitted: false,
    productionAuthority: 'DENIED',
    sourceAuthenticity: 'NOT_ESTABLISHED',
    requestCoverage: 'NOT_ESTABLISHED',
    completenessNotice: LIVE_OPS_COMPLETENESS_NOTICE,
    routeDisabledNotice: ROUTE_DISABLED_NOTICE,
    productionAiActive: false,
    evidence: [],
    pageEmpty: true,
    truncated: false,
    hasMore: false,
    verifiedZeroMinted: false,
  });
}
