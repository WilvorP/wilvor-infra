import { StatusPill } from '@/components/StatusPill';
import type {
  CopilotDeveloperPreview,
  CopilotDeveloperToolResult,
  CopilotHazardEnrichment,
  CopilotHazardInvestigation,
  CopilotQueryResult,
} from '@/api/aiContracts';
import { formatUtcDateTime } from '@/utils/format';
import { presentCopilotState, presentLimitationCode } from './display';
import {
  describeObservationAge,
  formatAltitude,
  formatCoordinate,
  formatHeading,
  formatSpeed,
  requestClockAge,
} from './localDevPreviewFormat';

import styles from './ConversationTranscript.module.css';

const SPECIALIST_STOPPED_BEFORE_VERIFICATION =
  'Live operations stopped before verification. No operational facts are verified.';

function verificationCaption(text: string | null): string {
  if (!text) {
    return 'No completed specialist claim verification text was returned. No operational facts are treated as verified.';
  }
  if (text === SPECIALIST_STOPPED_BEFORE_VERIFICATION) {
    return 'Specialist execution stopped before verification. No operational facts are verified. The diagnostic text is in technical details and is not an admitted claim.';
  }
  return 'Deterministic specialist claim verification returned diagnostic text. It is in technical details, it is not the Copilot answer, and it does not admit a claim.';
}

function observationValue(
  tool: CopilotDeveloperToolResult,
  field: string,
): string | null {
  const match = (tool.observations ?? []).find((item) => item.field === field);
  const value = match?.value?.trim();
  return value ? value : null;
}

function displayAircraftId(aircraftId: string | null): string {
  if (!aircraftId) {
    return 'not reported';
  }
  return /^[a-f0-9]{6}$/i.test(aircraftId) ? aircraftId.toUpperCase() : aircraftId;
}

function identityTitle(tool: CopilotDeveloperToolResult): string {
  const callsign = tool.callsign?.trim();
  const aircraftId = displayAircraftId(tool.aircraftId);
  if (callsign && tool.aircraftId) {
    return 'Development observations — ' + callsign + ' (' + aircraftId + ')';
  }
  if (callsign) {
    return 'Development observations — ' + callsign;
  }
  return 'Development observations — ' + aircraftId;
}

function clockLabel(value: string | null | undefined): string {
  if (!value) {
    return 'not returned';
  }
  const formatted = formatUtcDateTime(value);
  return formatted === '—' ? value : formatted;
}

interface SummaryCard {
  label: string;
  value: string;
}

function summaryCards(tool: CopilotDeveloperToolResult): SummaryCard[] {
  const cards: SummaryCard[] = [];
  const altitude = observationValue(tool, 'baro_altitude_ft');
  const geometric = observationValue(tool, 'geo_altitude_ft');
  const speed = observationValue(tool, 'ground_speed_kt');
  const heading = observationValue(tool, 'track_deg');
  const latitude = observationValue(tool, 'latitude');
  const longitude = observationValue(tool, 'longitude');
  const onGround = observationValue(tool, 'on_ground');

  if (altitude) {
    cards.push({ label: 'Barometric altitude', value: formatAltitude(altitude) });
  }
  if (geometric) {
    cards.push({ label: 'Geometric altitude', value: formatAltitude(geometric) });
  }
  if (speed) {
    cards.push({ label: 'Ground speed', value: formatSpeed(speed) });
  }
  if (heading) {
    cards.push({ label: 'Heading', value: formatHeading(heading) });
  }
  if (latitude && longitude) {
    cards.push({
      label: 'Position',
      value: formatCoordinate(latitude) + ', ' + formatCoordinate(longitude),
    });
  } else if (latitude) {
    cards.push({ label: 'Latitude', value: formatCoordinate(latitude) });
  } else if (longitude) {
    cards.push({ label: 'Longitude', value: formatCoordinate(longitude) });
  }
  if (onGround === 'true' || onGround === 'false') {
    cards.push({ label: 'On ground', value: onGround === 'true' ? 'yes' : 'no' });
  } else if (onGround) {
    cards.push({ label: 'On ground', value: onGround });
  }
  return cards;
}

function recordLead(tool: CopilotDeveloperToolResult): string {
  const callsign = tool.callsign?.trim();
  const aircraftId = displayAircraftId(tool.aircraftId);
  const named = callsign || ('aircraft ' + aircraftId);

  if ((tool.limitations ?? []).includes('duplicate_tool_call')) {
    return 'This repeated lookup was not sent to DynamoDB. It is not a missing stored aircraft record.';
  }
  if (
    (tool.limitations ?? []).includes('model_selector_rejected') ||
    tool.recordState === 'REJECTED'
  ) {
    return 'The aircraft selector was rejected before a read. This is a selector-validation failure, not a missing stored aircraft record.';
  }
  if (tool.recordState === 'MISSING') {
    return 'No stored aircraft record was returned for ' + named +
      '. A missing record is not a finding that the aircraft is inactive, and it is not a hazard assessment.';
  }
  if (tool.recordState === 'STALE') {
    return 'Wilvor retrieved a stored aircraft record for ' + named +
      '. The stored record state is stale. This is not current operational status.';
  }
  if (tool.recordState === 'PRESENT') {
    return 'Wilvor retrieved a stored aircraft record for ' + named + '.';
  }
  return 'Wilvor returned an incomplete aircraft tool result for ' + named +
    '. Operational status is not inferred from this result.';
}

function ageLine(
  tool: CopilotDeveloperToolResult,
  requestTimeUtc: string,
): string {
  const age = requestClockAge(tool.positionTimeUtc, requestTimeUtc);
  if (!age) {
    return 'Position age at request: not available. The source observation timestamp was not returned.';
  }
  if (age.afterRequest) {
    return 'Position age at request: ' + age.elapsed +
      ' after the request clock. Clock alignment needs review.';
  }
  return 'Position age at request: ' + age.elapsed;
}

function encounterSentence(tool: CopilotDeveloperToolResult): string {
  const count = tool.encounterCandidateCount;
  const aircraft = displayAircraftId(tool.aircraftId);
  if (count === null || count === undefined) {
    return 'An encounter query for aircraft ' + aircraft +
      ' did not report a candidate count. No hazard conclusion is inferred.';
  }
  if (count === 0 && tool.status === 'PARTIAL') {
    return 'A bounded encounter query for aircraft ' + aircraft +
      ' is partial and did not include an eligible linked hazard candidate. ' +
      'That is not an authoritative empty result, and it does not mean the aircraft is free from hazards.';
  }
  if (count === 0) {
    return 'Zero encounter candidates were returned by a bounded query for aircraft ' +
      aircraft +
      '. That count does not mean the aircraft is free from hazards, and it is not a verified absence of SIGMET intersection or risk.';
  }
  const evaluated = tool.evaluatedEncounterCount ?? 0;
  const unevaluated = tool.unevaluatedEncounterCount ?? 0;
  const split = ' Operationally evaluated encounters: ' + String(evaluated) +
    '. Operationally unevaluated candidates: ' + String(unevaluated) + '.';
  if (count === 1) {
    return 'One encounter candidate was returned by a bounded query for aircraft ' +
      aircraft + '.' + split +
      ' That candidate has not been validated as a hazard impact or risk assessment.';
  }
  return String(count) +
    ' encounter candidates were returned by a bounded query for aircraft ' +
    aircraft + '.' + split +
    ' Those candidates have not been validated as hazard impacts or risk assessments.';
}

function notEvaluatedSentence(count: number): string {
  if (count === 1) {
    return 'One encounter candidate was retrieved, but its related hazard record was not evaluated.';
  }
  const words = ['Zero', 'One', 'Two', 'Three'];
  const label = count >= 0 && count < words.length ? words[count] : String(count);
  return label + ' encounter candidates were retrieved, but their related hazard records were not evaluated.';
}

function storedAgeLabel(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) {
    return 'not returned';
  }
  return String(seconds) + 's at processing';
}

function AircraftObservation({
  tool,
  requestTimeUtc,
  encounters,
}: {
  tool: CopilotDeveloperToolResult;
  requestTimeUtc: string;
  encounters: readonly CopilotDeveloperToolResult[];
}) {
  const cards = tool.recordState === 'MISSING' ? [] : summaryCards(tool);
  const ageExplanation = describeObservationAge(tool.positionTimeUtc, requestTimeUtc);

  return (
    <article
      className={styles.previewEntity}
      aria-label={'Development observations for ' + displayAircraftId(tool.aircraftId)}
    >
      <header className={styles.previewIdentity}>
        <h3 className={styles.previewEntityTitle}>{identityTitle(tool)}</h3>
        <p className={styles.previewAge} data-testid="copilot-observation-age">
          {ageLine(tool, requestTimeUtc)}
        </p>
      </header>
      <p className={styles.previewLead}>{recordLead(tool)}</p>
      <p className={styles.previewDetail}>
        Callsign: {tool.callsign?.trim() || 'not reported'}
      </p>
      {cards.length > 0 ? (
        <dl className={styles.previewCards}>
          {cards.map((card) => (
            <div key={card.label} className={styles.previewCard}>
              <dt>{card.label}</dt>
              <dd>{card.value}</dd>
            </div>
          ))}
        </dl>
      ) : tool.recordState === 'MISSING' ? null : (
        <p className={styles.previewDetail}>No observed scalar fields returned.</p>
      )}
      {encounters.map((encounter) => (
        <p key={encounter.toolCallId} className={styles.previewDetail}>
          {encounterSentence(encounter)}
        </p>
      ))}
      <dl className={styles.previewClocks}>
        <div>
          <dt>Source observation timestamp</dt>
          <dd>{clockLabel(tool.positionTimeUtc)}</dd>
        </div>
        <div>
          <dt>Last contact timestamp</dt>
          <dd>{clockLabel(tool.lastContactUtc)}</dd>
        </div>
        <div>
          <dt>Application request timestamp</dt>
          <dd>{clockLabel(requestTimeUtc)}</dd>
        </div>
        <div>
          <dt>Evaluation timestamp</dt>
          <dd>{clockLabel(tool.asOfUtc)}</dd>
        </div>
        <div>
          <dt>Record ingestion and processing time</dt>
          <dd>not on this developer-preview tool result</dd>
        </div>
      </dl>
      {ageExplanation ? (
        <p className={styles.previewDetail}>
          {ageExplanation} This observation age uses the application request
          clock only. It is not the evaluation clock, and it is not an
          independently verified source-freshness verdict.
        </p>
      ) : (
        <p className={styles.previewDetail}>
          Observation age is not calculated.
        </p>
      )}
      <p className={styles.previewCaution} data-testid="copilot-stored-freshness">
        Stored label: {tool.freshnessStatus ?? 'not reported'}.
        This stored label is not an independently verified source-freshness verdict.
      </p>
      <p className={styles.previewDetail}>
        Stored processing-time position age: {storedAgeLabel(tool.storedPositionAgeSeconds)}.
        That stored age is not the age at this request.
      </p>
      <p className={styles.previewDetail} data-testid="copilot-independent-freshness">
        Independently verified source freshness: unavailable.
      </p>
    </article>
  );
}

function StatusLayers({
  result,
  preview,
}: {
  result: CopilotQueryResult;
  preview: CopilotDeveloperPreview;
}) {
  const routeKinds = preview.routeKinds ?? [];
  const toolOutcomes = preview.toolResults.map(
    (tool) =>
      tool.toolName + ' ' + tool.status + ', ' + tool.recordState.toLowerCase() + ' record',
  );
  const execution = [
    preview.specialists.length > 0
      ? 'Specialists named on the plan: ' + preview.specialists.join(', ') + '.'
      : 'No specialist was named on this plan.',
    toolOutcomes.length > 0
      ? 'Tool outcomes: ' + toolOutcomes.join('; ') + '.'
      : 'No specialist tool outcome was returned.',
    ...preview.blockedSpecialists.map(
      (blocked) => blocked.specialist + ' not executed: ' + blocked.reason,
    ),
    preview.modelErrors.length > 0
      ? 'Model diagnostics: ' + preview.modelErrors.join(', ') + '.'
      : '',
    preview.toolErrors.length > 0
      ? 'Tool diagnostics: ' + preview.toolErrors.join(', ') + '.'
      : '',
    'Execution status is not production evidence admission.',
  ].filter((sentence) => sentence.length > 0).join(' ');

  return (
    <dl className={styles.previewLayers}>
      <div>
        <dt>Master route authorization</dt>
        <dd>
          {preview.routeStatus}
          {routeKinds.length > 0 ? ' (' + routeKinds.join(', ') + ')' : ''}.
          {' '}Terminal decision: {preview.terminalDecision ?? 'not reported'}.
          {' '}Route authorization is not production evidence admission.
        </dd>
      </div>
      <div>
        <dt>Specialist execution</dt>
        <dd>{execution}</dd>
      </div>
      <div>
        <dt>Deterministic specialist claim verification</dt>
        <dd>{verificationCaption(preview.specialistStatusText)}</dd>
      </div>
      <div>
        <dt>Production evidence admission</dt>
        <dd>
          Production evidence admission remains closed.
          Claims admitted: no.
          Source authenticity: {result.sourceAuthenticity}.
          Production authority: {result.productionAuthority}.
          Production AI active: no.
        </dd>
      </div>
    </dl>
  );
}

function sameAircraft(
  left: CopilotDeveloperToolResult,
  right: CopilotDeveloperToolResult,
): boolean {
  return Boolean(left.aircraftId) && left.aircraftId === right.aircraftId;
}

const RELATIONSHIP_LABEL: Record<CopilotHazardInvestigation['relationshipState'], string> = {
  VERSION_MATCHED: 'Version matched',
  VERSION_MISMATCH: 'Version mismatch',
  SOURCE_VERSION_MISSING: 'Selected source version was not stored',
  HAZARD_MISSING: 'Hazard record was not returned',
  IDENTITY_MISMATCH: 'Fetched hazard identity did not match the candidate',
  READ_REFUSED: 'Read refused',
  READ_UNAVAILABLE: 'Read unavailable',
  NOT_EVALUATED: 'Not evaluated',
};

const CURRENTNESS_LABEL: Record<CopilotHazardInvestigation['currentness'], string> = {
  CURRENT: 'Current under stored lifecycle and materialization checks',
  NOT_CURRENT: 'Not current',
  NOT_EVALUATED: 'Not evaluated',
};

function shownOrUnknown(value: string | null): string {
  return value?.trim() ? value : 'not returned';
}

function investigationLead(enrichment: CopilotHazardEnrichment): string {
  if (enrichment.ambiguousCallsign) {
    return 'More than one aircraft matches this callsign. No aircraft was selected, and no related hazard was read.';
  }
  if (enrichment.aircraftUnresolved) {
    return 'No single aircraft identity was resolved, so no related hazard was read.';
  }
  if (enrichment.ungroundedHazard) {
    return 'The requested hazard was not among the encounter candidates for this aircraft. No additional hazard was read.';
  }
  if (enrichment.ambiguousHazard) {
    return 'More than one related hazard was returned. No single hazard was selected.';
  }
  const retrieved = enrichment.candidateCount || enrichment.returnedCandidateCount;
  if (retrieved === 0) {
    return 'No encounter candidates were returned within the bounded query scope. That does not mean the aircraft is free from hazards.';
  }
  if (enrichment.enrichedCount === 0) {
    return notEvaluatedSentence(retrieved);
  }
  const noun = enrichment.candidateCount === 1 ? 'encounter candidate' : 'encounter candidates';
  const aircraft = enrichment.aircraftId ? ' for aircraft ' + displayAircraftId(enrichment.aircraftId) : '';
  return 'Wilvor retrieved recent stored aircraft information and found ' +
    String(enrichment.candidateCount) + ' ' + noun + aircraft + '.';
}

function HazardInvestigation({
  enrichment,
}: {
  enrichment: CopilotHazardEnrichment;
}) {
  return (
    <section className={styles.previewHazards} aria-label="Related hazard observations">
      <p className={styles.previewLead}>{investigationLead(enrichment)}</p>
      {enrichment.crossAircraftCandidateCount > 0 ? (
        <p className={styles.previewDetail}>
          {String(enrichment.crossAircraftCandidateCount)} encounter
          {enrichment.crossAircraftCandidateCount === 1 ? ' candidate belonged' : ' candidates belonged'} to
          a different aircraft and {enrichment.crossAircraftCandidateCount === 1 ? 'was' : 'were'} not used.
        </p>
      ) : null}
      {enrichment.hazards.length > 0 ? (
        <p className={styles.previewDetail}>
          The following related weather-hazard records were investigated.
        </p>
      ) : null}
      {enrichment.hazards.map((hazard, index) => (
        <article
          key={hazard.hazardId + '-' + hazard.encounterId}
          className={styles.previewHazard}
          data-testid="copilot-hazard-card"
        >
          <h4 className={styles.previewHazardTitle}>Hazard {index + 1}</h4>
          <dl className={styles.previewCards}>
            <div className={styles.previewCard}>
              <dt>Hazard ID</dt>
              <dd>{hazard.hazardId}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Aircraft</dt>
              <dd>{displayAircraftId(hazard.aircraftId)}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Encounter</dt>
              <dd>{hazard.encounterIds.join(', ')}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Type</dt>
              <dd>
                {hazard.attributesBelongToSelectedVersion
                  ? shownOrUnknown(hazard.hazardType)
                  : 'not established for the selected source version'}
              </dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Product</dt>
              <dd>
                {hazard.attributesBelongToSelectedVersion
                  ? shownOrUnknown(hazard.productType)
                  : 'not established for the selected source version'}
              </dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Severity</dt>
              <dd>
                {hazard.attributesBelongToSelectedVersion
                  ? shownOrUnknown(hazard.severity)
                  : 'not established for the selected source version'}
              </dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Validity</dt>
              <dd>
                {hazard.attributesBelongToSelectedVersion
                  ? shownOrUnknown(hazard.validFromUtc) + ' to ' + shownOrUnknown(hazard.validToUtc)
                  : 'not established for the selected source version'}
              </dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Lifecycle status</dt>
              <dd>
                {hazard.attributesBelongToSelectedVersion
                  ? shownOrUnknown(hazard.lifecycleStatus)
                  : 'not established for the selected source version'}
              </dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Selected source version</dt>
              <dd>{hazard.encounterSelectedSourceVersion ?? 'not stored'}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Observed source version</dt>
              <dd>{hazard.observedSourceVersion ?? 'not returned'}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Relationship</dt>
              <dd>{RELATIONSHIP_LABEL[hazard.relationshipState]}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Currentness</dt>
              <dd>{CURRENTNESS_LABEL[hazard.currentness]}</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Geometry</dt>
              <dd>Not evaluated</dd>
            </div>
            <div className={styles.previewCard}>
              <dt>Relationship limitations</dt>
              <dd>
                <ul aria-label="Relationship limitations">
                  {hazard.limitations.map((code) => (
                    <li key={code}>{presentLimitationCode(code)}</li>
                  ))}
                </ul>
              </dd>
            </div>
          </dl>
        </article>
      ))}
      {enrichment.omittedCount > 0 ? (
        <p className={styles.previewCaution}>
          {String(enrichment.omittedCount)} related
          {enrichment.omittedCount === 1 ? ' hazard was' : ' hazards were'} not enriched.
          This investigation is incomplete.
        </p>
      ) : null}
      {enrichment.budgetExhausted ? (
        <p className={styles.previewCaution}>
          The developer-preview read budget was exhausted before every related hazard could be read.
        </p>
      ) : null}
      {enrichment.hazards.length > 0 ? (
        <p className={styles.previewDetail}>
          These relationships originate from stored encounter candidates. They do not,
          by themselves, establish a confirmed geometric intersection or operational risk.
        </p>
      ) : null}
    </section>
  );
}

/**
 * Human-readable local observations, not a second authoritative answer.
 * Facts shown here come from the validated local preview envelope.
 * assistantText, claims admission, and production authority stay unchanged.
 */
export function LocalDevPreviewAnswer({ result }: { result: CopilotQueryResult }) {
  const preview = result.developerPreview;
  if (result.standing.transport !== 'LOCAL_DEV_PREVIEW' || !preview) {
    return null;
  }

  const aircraft = preview.toolResults.filter(
    (tool) => tool.toolName === 'get_aircraft_operational_context',
  );
  const encounters = preview.toolResults.filter(
    (tool) => tool.toolName === 'search_current_encounters',
  );
  const attachedEncounterIds = new Set<string>();
  const aircraftEncounters = aircraft.map((tool) => {
    const matches = encounters.filter((encounter) => {
      const owners = aircraft.filter((candidate) => sameAircraft(candidate, encounter));
      return owners.length === 1 && sameAircraft(tool, encounter);
    });
    for (const match of matches) {
      attachedEncounterIds.add(match.toolCallId);
    }
    return matches;
  });
  const looseEncounters = encounters.filter(
    (tool) => !attachedEncounterIds.has(tool.toolCallId),
  );
  const shownAircraftIds = new Set(
    aircraft.map((tool) => tool.aircraftId).filter((id): id is string => Boolean(id)),
  );
  const other = preview.toolResults.filter((tool) => {
    if (tool.toolName === 'get_aircraft_operational_context') {
      return false;
    }
    if (tool.toolName === 'search_current_encounters') {
      return false;
    }
    if (tool.toolName === 'get_hazard_operational_context') {
      return false;
    }
    if (
      tool.toolName === 'find_aircraft_by_callsign' &&
      tool.aircraftId &&
      shownAircraftIds.has(tool.aircraftId)
    ) {
      return false;
    }
    return true;
  });
  const budgetStopped = preview.modelErrors.includes('BUDGET_EXHAUSTED') ||
    (preview.specialistStatusText ?? '').includes('BUDGET_EXHAUSTED') ||
    preview.answer.includes('BUDGET_EXHAUSTED');
  const population = result.regionPopulation;
  const populationFindings = population?.presentation === 'REGION_POPULATION';
  const populationRefusal = population?.presentation === 'REGION_POPULATION_REFUSAL';

  return (
    <section className={styles.previewWrap} data-testid="copilot-developer-preview">
      <p className={styles.previewNotice}>
        Developer-preview observations only. Not production-verified aviation information.
      </p>
      <p className={styles.previewAuth}>
        These observations are not independently authenticated. Source authenticity
        is not established.
      </p>
      {populationFindings ? (
        <div data-testid="region-conversation-summary">
          <h3 className={styles.previewTitle}>
            {population.regionName && population.regionCode
              ? `Regional investigation — ${population.regionName} (${population.regionCode})`
              : 'Regional investigation'}
          </h3>
          <p className={styles.previewFindings}>{preview.answer}</p>
          <p className={styles.previewDetail}>
            Detailed SIGMET, encounter, and aircraft records are in the Evidence panel.
            Specialist model tool calls recorded: {String(population.specialistToolCalls)}.
            A count of zero does not erase the host observations above.
          </p>
        </div>
      ) : null}
      {populationRefusal ? (
        <div data-testid="region-conversation-refusal">
          <h3 className={styles.previewTitle}>Regional investigation</h3>
          <p className={styles.previewFindings}>{preview.answer}</p>
        </div>
      ) : null}
      {preview.toolResults.length === 0 && !population ? (
        <p className={styles.previewDetail}>
          No specialist tool observations were returned. No aircraft or hazard
          status is inferred.
        </p>
      ) : null}
      {aircraft.map((tool, index) => (
        <AircraftObservation
          key={tool.toolCallId}
          tool={tool}
          requestTimeUtc={result.applicationRequestTimeUtc}
          encounters={aircraftEncounters[index] ?? []}
        />
      ))}
      {looseEncounters.map((tool) => (
        <p key={tool.toolCallId} className={styles.previewDetail}>
          {encounterSentence(tool)}
        </p>
      ))}
      {preview.hazardEnrichment ? (
        <HazardInvestigation enrichment={preview.hazardEnrichment} />
      ) : null}
      {other.map((tool) => (
        <p key={tool.toolCallId} className={styles.previewDetail}>
          Tool {tool.toolName}: {tool.status} ({tool.recordState}).
          {tool.aircraftId ? ' Aircraft ' + displayAircraftId(tool.aircraftId) + '.' : ''}
          {' '}No additional operational conclusion is inferred, and this result
          is not merged into another aircraft identity.
        </p>
      ))}
      {budgetStopped ? (
        <p className={styles.previewCaution}>
          Live operations stopped because the developer-preview budget was exhausted.
          Returned observations stay visible. No operational conclusion is added.
        </p>
      ) : null}
      <details className={styles.previewTechnical}>
        <summary>Response policy and technical details</summary>
        <p className={styles.policyStatus}>{result.statusText}</p>
        <StatusPill presentation={presentCopilotState(result.state)} />
        <ul className={styles.limitations} aria-label="Response limitations">
          {result.limitationCodes.map((code) => (
            <li key={code}>{presentLimitationCode(code)}</li>
          ))}
        </ul>
        <p>{result.completenessNotice}</p>
        <p>{result.routeDisabledNotice}</p>
        <p>Claims admitted: no. Source authenticity is not established.</p>
        <StatusLayers result={result} preview={preview} />
        <p>{preview.notice}</p>
        {preview.specialistStatusText ? (
          <p>
            Deterministic specialist claim verification (local DEV diagnostic,
            not the Copilot answer): {preview.specialistStatusText}
          </p>
        ) : null}
        {population ? (
          <p>
            The investigation summary above is the developer-preview answer. Host
            DynamoDB reads are not reclassified as specialist model tool calls.
          </p>
        ) : (
          <p>Developer diagnostic narrative: {preview.answer}</p>
        )}
        <p>Model calls recorded: {preview.modelOperations.length}</p>
        {preview.toolResults.some((tool) => (tool.observations ?? []).length > 0) ? (
          <>
            <p>Recorded values, unchanged:</p>
            <ul>
              {preview.toolResults.flatMap((tool) =>
                (tool.observations ?? []).map((observation) => (
                  <li key={tool.toolCallId + '-' + observation.field}>
                    {observation.label}: {observation.value}
                  </li>
                )),
              )}
            </ul>
          </>
        ) : null}
        {preview.missingEvidence.length > 0 ? (
          <p>Missing evidence: {preview.missingEvidence.join(', ')}</p>
        ) : null}
        {preview.staleEvidence.length > 0 ? (
          <p>Stale evidence: {preview.staleEvidence.join(', ')}</p>
        ) : null}
        {preview.partialEvidence.length > 0 ? (
          <p>Partial evidence: {preview.partialEvidence.join(', ')}</p>
        ) : null}
        {preview.awsOperations.length > 0 ? (
          <ul>
            {preview.awsOperations.map((operation, index) => (
              <li key={operation.operation + '-' + operation.table + '-' + String(index)}>
                {operation.provenance} {operation.operation} {operation.table}
              </li>
            ))}
          </ul>
        ) : null}
      </details>
    </section>
  );
}
