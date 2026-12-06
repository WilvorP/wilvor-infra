import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
  assertCopilotQueryResult,
  MASTER_RESPONSE_STATUS_TEXT,
} from '@/api/aiContracts';

import { LocalDevPreviewAnswer } from './LocalDevPreviewAnswer';
import { assertRegionPopulationView, type RegionPopulationEvidence } from './regionPopulationContract';
import { kansasRegionPopulationFixture, unsupportedPopulationRefusal } from './regionPopulationFixture';
import {
  describeObservationAge,
  formatAltitude,
  formatCoordinate,
  formatHeading,
  formatSpeed,
} from './localDevPreviewFormat';
import {
  developerPreview,
  developerTool,
  encounterTool,
  evidenceDisplayResult,
  hazardEnrichment,
  hazardInvestigation,
  localPreviewResult,
  testRequest,
} from './fixtures';

const STOPPED_BEFORE_VERIFICATION =
  'Live operations stopped before verification. No operational facts are verified.';

function expectNoUnsupportedConclusion() {
  const text = document.body.textContent ?? '';
  expect(text).not.toMatch(/The aircraft is free from hazards/);
  expect(text).not.toMatch(/The aircraft is clear of hazards/);
  expect(text).not.toMatch(/safe to fly/i);
  expect(text).not.toMatch(/no hazards were found/i);
  expect(text).not.toMatch(/verified zero/i);
  expect(text).not.toMatch(/source freshness is established/i);
  expect(text).not.toMatch(/the observation is fresh/i);
  expect(text).not.toMatch(/complete coverage/i);
}

describe('describeObservationAge', () => {
  it('reports the stored position age against the request clock', () => {
    expect(
      describeObservationAge('2026-11-08T23:48:12Z', '2026-11-08T23:59:54Z'),
    ).toBe('Stored position time was 11m 42s before the request.');
  });

  it('does not invent an age when the timestamp is missing or unusable', () => {
    expect(describeObservationAge(null, '2026-11-08T23:59:54Z')).toBeNull();
    expect(describeObservationAge('not-a-timestamp', '2026-11-08T23:59:54Z')).toBeNull();
  });

  it('flags a position timestamp later than the request clock', () => {
    expect(
      describeObservationAge('2026-11-08T23:59:54Z', '2026-11-08T23:48:12Z'),
    ).toMatch(/after the request clock/);
  });
});

describe('observation formatting', () => {
  it('rounds altitude and speed without adding coordinate precision', () => {
    expect(formatAltitude('38012.6')).toBe('approximately 38,000 ft');
    expect(formatSpeed('335.4')).toBe('approximately 335 knots');
    expect(formatHeading('262.28')).toBe('262.28°');
    expect(formatHeading('270')).toBe('270°');
    expect(formatCoordinate('35.26771234')).toBe('35.2677');
    expect(formatCoordinate('37.62')).toBe('37.62');
    expect(formatCoordinate('-103.7088')).toBe('-103.7088');
  });
});

describe('LocalDevPreviewAnswer', () => {
  it('shows a completed local preview without admitting the observations', () => {
    const request = testRequest({
      applicationRequestTimeUtc: '2026-11-08T23:59:54Z',
    });
    const result = localPreviewResult(request, {
      toolResults: [
        developerTool({
          positionTimeUtc: '2026-11-08T23:48:12Z',
          callsign: null,
        }),
        encounterTool(),
      ],
    });

    const admitted = assertCopilotQueryResult(result);
    expect(admitted.assistantText).toBe(admitted.statusText);
    expect(admitted.assistantText).toBe(
      MASTER_RESPONSE_STATUS_TEXT.INSUFFICIENT_EVIDENCE,
    );
    expect(admitted.claimsAdmitted).toBe(false);
    expect(admitted.sourceAuthenticity).toBe('NOT_ESTABLISHED');
    expect(admitted.productionAuthority).toBe('DENIED');
    expect(admitted.productionAiActive).toBe(false);
    expect(admitted.standing.routeEnabled).toBe(false);
    expect(admitted.developerPreview?.answer).not.toBe(admitted.assistantText);
    expect(admitted.developerPreview?.specialistStatusText).not.toBe(
      admitted.assistantText,
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/Developer-preview observations only/)).toBeInTheDocument();
    expect(screen.getByText(/Not production-verified aviation information/)).toBeInTheDocument();
    expect(screen.getByText(/not independently authenticated/)).toBeInTheDocument();
    expect(screen.getByText(/Development observations — 407D6C/)).toBeInTheDocument();
    expect(screen.getByText(/Callsign: not reported/)).toBeInTheDocument();
    expect(screen.getByText(/Source observation timestamp/)).toBeInTheDocument();
    expect(screen.getByText(/2026-11-08 23:48:12Z/)).toBeInTheDocument();
    expect(screen.getByText(/Application request timestamp/)).toBeInTheDocument();
    expect(screen.getByText(/Evaluation timestamp/)).toBeInTheDocument();
    expect(screen.getByTestId('copilot-observation-age')).toHaveTextContent(
      'Position age at request: 11m 42s',
    );
    expect(screen.getByText(/approximately 35,000 ft/)).toBeInTheDocument();
    expect(screen.getByText(/37\.62, -122\.38/)).toBeInTheDocument();
    expect(screen.getByTestId('copilot-stored-freshness')).toHaveTextContent(
      'Stored label: FRESH',
    );
    expect(screen.getByTestId('copilot-independent-freshness')).toHaveTextContent(
      'Independently verified source freshness: unavailable',
    );
    expect(
      screen.getAllByText(/not an independently verified source-freshness verdict/).length,
    ).toBeGreaterThan(0);
    expect(screen.getByText(/not the evaluation clock/)).toBeInTheDocument();
    expect(screen.getByText(/Zero encounter candidates were returned/)).toBeInTheDocument();
    expect(
      screen.getByText(/does not mean the aircraft is free from hazards/),
    ).toBeInTheDocument();
    const details = screen
      .getByText('Response policy and technical details')
      .closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(details).toHaveTextContent(MASTER_RESPONSE_STATUS_TEXT.INSUFFICIENT_EVIDENCE);
    expect(details).toHaveTextContent('Master route authorization');
    expect(details).toHaveTextContent('AUTHORIZED_PLAN');
    expect(details).toHaveTextContent('LIVE_OPS_ANSWER');
    expect(details).toHaveTextContent('Specialist execution');
    expect(details).toHaveTextContent('DECISION not executed');
    expect(details).toHaveTextContent('HISTORICAL_ANALYTICS not executed');
    expect(details).toHaveTextContent('Production evidence admission remains closed');
    expect(details).toHaveTextContent('Production authority: DENIED');
    expect(details).toHaveTextContent('Latitude: 37.62');
    expect(details).toHaveTextContent('Baro altitude ft: 35000');
    expect(details).toHaveTextContent('DIAGNOSTIC_NARRATIVE_ONLY');
    expect(details).toHaveTextContent(
      'Deterministic renderer output for local verification only.',
    );
    expectNoUnsupportedConclusion();
  });

  it('labels a budget stop without turning stored rows into admitted claims', () => {
    const result = localPreviewResult(testRequest(), {
      specialistStatusText: STOPPED_BEFORE_VERIFICATION,
      modelErrors: ['BUDGET_EXHAUSTED'],
      toolResults: [developerTool()],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/not independently authenticated/)).toBeInTheDocument();
    expect(screen.getByText(/developer-preview budget was exhausted/)).toBeInTheDocument();
    const details = screen
      .getByText('Response policy and technical details')
      .closest('details');
    expect(details).toHaveTextContent('Specialist execution stopped before verification');
    expect(details).toHaveTextContent('Model diagnostics: BUDGET_EXHAUSTED');
    expect(details).toHaveTextContent('Claims admitted: no');
    expect(result.assistantText).toBe(result.statusText);
    expectNoUnsupportedConclusion();
  });

  it('does not infer status when the aircraft row is missing', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({
          recordState: 'MISSING',
          status: 'SUCCESS',
          callsign: null,
          positionTimeUtc: null,
          freshnessStatus: null,
          observations: [],
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByRole('article', { name: 'Development observations for 407D6C' }),
    ).toHaveTextContent('No stored aircraft record was returned');
    expect(screen.getByText(/not a finding that the aircraft is inactive/)).toBeInTheDocument();
    expect(screen.getByText(/Callsign: not reported/)).toBeInTheDocument();
    expect(screen.getByText(/Source observation timestamp/)).toBeInTheDocument();
    expect(screen.getAllByText(/not returned/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Stored label: not reported/)).toBeInTheDocument();
    expect(screen.queryByText('37.62')).not.toBeInTheDocument();
    expect(screen.getByTestId('copilot-observation-age')).toHaveTextContent(
      'Position age at request: not available',
    );
    expectNoUnsupportedConclusion();
  });

  it('describes a rejected aircraft selector as validation, not a missing record', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({
          recordState: 'REJECTED',
          status: 'REFUSED',
          callsign: null,
          aircraftId: null,
          positionTimeUtc: null,
          freshnessStatus: null,
          observations: [],
          limitations: ['model_selector_rejected', 'SOURCE_AUTHENTICITY_NOT_ESTABLISHED'],
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByText(/selector-validation failure, not a missing stored aircraft record/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/No stored aircraft record was returned/)).not.toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('describes a repeated lookup as a skipped query, not a missing record', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({
          recordState: 'REJECTED',
          status: 'REFUSED',
          callsign: null,
          aircraftId: null,
          positionTimeUtc: null,
          freshnessStatus: null,
          observations: [],
          limitations: ['duplicate_tool_call', 'SOURCE_AUTHENTICITY_NOT_ESTABLISHED'],
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/repeated lookup was not sent to DynamoDB/)).toBeInTheDocument();
    expect(screen.queryByText(/No stored aircraft record was returned/)).not.toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('treats zero encounter rows as an unevaluated count', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [encounterTool({ encounterCandidateCount: 0 })],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/Zero encounter candidates were returned/)).toBeInTheDocument();
    expect(
      screen.getByText(/does not mean the aircraft is free from hazards/),
    ).toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('does not calculate an age when the observation timestamp is absent', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({
          positionTimeUtc: null,
          observations: [
            { field: 'latitude', label: 'Latitude', value: '37.62' },
          ],
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/Position age at request: not available/)).toBeInTheDocument();
    expect(screen.getByText(/Observation age is not calculated/)).toBeInTheDocument();
    expect(screen.queryByText(/before the request/)).not.toBeInTheDocument();
    expect(screen.getByText('37.62')).toBeInTheDocument();
  });

  it('shows a stale stored row without calling it current', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({
          recordState: 'STALE',
          freshnessStatus: 'STALE',
          positionTimeUtc: '2026-11-07T16:00:00Z',
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByRole('article', { name: 'Development observations for 407D6C' }),
    ).toHaveTextContent('stored record state is stale');
    expect(screen.getByText(/not current operational status/)).toBeInTheDocument();
    expect(screen.getByText(/Stored label: STALE/)).toBeInTheDocument();
    expect(screen.getByTestId('copilot-observation-age')).toBeInTheDocument();
    expect(screen.queryByText(/This is current operational status/)).not.toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('keeps two returned aircraft as separate identities', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool(),
        developerTool({
          toolCallId: 'tool-aircraft-2',
          aircraftId: 'ad1cf5',
          callsign: 'JCM944',
          observations: [
            { field: 'baro_altitude_ft', label: 'Baro altitude ft', value: '38000' },
            { field: 'ground_speed_kt', label: 'Ground speed kt', value: '335' },
          ],
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByText(/Development observations — UAL407 \(407D6C\)/)).toBeInTheDocument();
    expect(screen.getByText(/Development observations — JCM944 \(AD1CF5\)/)).toBeInTheDocument();
    expect(screen.getByText(/approximately 35,000 ft/)).toBeInTheDocument();
    expect(screen.getByText(/approximately 38,000 ft/)).toBeInTheDocument();
    expect(screen.getByText(/approximately 335 knots/)).toBeInTheDocument();
    expect(screen.queryByText(/UAL407 \(AD1CF5\)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/JCM944 \(407D6C\)/)).not.toBeInTheDocument();
  });

  it('does not treat one encounter candidate as a verified impact', () => {
    const result = localPreviewResult(testRequest(), {
      toolResults: [
        developerTool({ callsign: 'JCM944', aircraftId: 'ad1cf5' }),
        encounterTool({
          aircraftId: 'ad1cf5',
          callsign: 'JCM944',
          encounterCandidateCount: 1,
        }),
      ],
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByText(/One encounter candidate was returned by a bounded query/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/has not been validated as a hazard impact or risk assessment/),
    ).toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('hides developer observations for non-preview clients', () => {
    const injected = evidenceDisplayResult();
    const { rerender } = render(<LocalDevPreviewAnswer result={injected} />);
    expect(screen.queryByTestId('copilot-developer-preview')).not.toBeInTheDocument();

    rerender(
      <LocalDevPreviewAnswer
        result={{
          ...injected,
          developerPreview: developerPreview({
            toolResults: [developerTool()],
          }),
        }}
      />,
    );
    expect(screen.queryByTestId('copilot-developer-preview')).not.toBeInTheDocument();
  });

  it('shows stored hazard cards and keeps geometry unevaluated', () => {
    const hazards = ['haz-a', 'haz-b', 'haz-c'].map((hazardId, index) =>
      hazardInvestigation({
        hazardId,
        encounterId: 'enc-' + String(index + 1),
        encounterIds: ['enc-' + String(index + 1)],
      }),
    );
    const result = assertCopilotQueryResult(
      localPreviewResult(testRequest(), {
        toolResults: [
          developerTool({ aircraftId: 'a1a89a', callsign: 'KOW206' }),
          encounterTool({ aircraftId: 'a1a89a', encounterCandidateCount: 3 }),
        ],
        hazardEnrichment: hazardEnrichment({
          candidateCount: 3,
          returnedCandidateCount: 3,
          distinctHazardCount: 3,
          enrichedCount: 3,
          aircraftId: 'a1a89a',
          hazards,
        }),
      }),
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getAllByTestId('copilot-hazard-card')).toHaveLength(3);
    expect(screen.getByText('haz-a')).toBeInTheDocument();
    expect(screen.getAllByText('enc-1').length).toBeGreaterThan(0);
    expect(screen.getAllByText('CONVECTIVE').length).toBeGreaterThan(0);
    expect(screen.getAllByText('MODERATE').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/2026-11-07T18:00:00Z to 2026-11-07T22:00:00Z/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('sv-1').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not an atomic snapshot').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Geometry not evaluated').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not a confirmed operational impact').length).toBeGreaterThan(0);
    expect(
      screen.getByText(/found 3 encounter candidates for aircraft A1A89A/),
    ).toBeInTheDocument();
    expect(screen.getByText(/confirmed geometric intersection or operational risk/)).toBeInTheDocument();
    expect(screen.getAllByText('Not evaluated').length).toBeGreaterThan(0);
    expect(result.assistantText).toBe(result.statusText);
    expect(result.claimsAdmitted).toBe(false);
    expectNoUnsupportedConclusion();
  });

  it('shows a version mismatch without presenting the fetched row as the selected version', () => {
    const result = assertCopilotQueryResult(
      localPreviewResult(testRequest(), {
        hazardEnrichment: hazardEnrichment({
          candidateCount: 1,
          returnedCandidateCount: 1,
          distinctHazardCount: 1,
          enrichedCount: 1,
          hazards: [
            hazardInvestigation({
              encounterSelectedSourceVersion: 'sv-selected',
              observedSourceVersion: 'sv-observed',
              relationshipState: 'VERSION_MISMATCH',
              currentness: 'NOT_EVALUATED',
              productType: null,
              hazardType: null,
              severity: null,
              lifecycleStatus: null,
              materializationStatus: null,
              validFromUtc: null,
              validToUtc: null,
              observationTimeUtc: null,
              attributesBelongToSelectedVersion: false,
              limitations: [
                'NOT_AN_ATOMIC_SNAPSHOT',
                'GEOMETRY_NOT_EVALUATED',
                'NOT_A_CONFIRMED_OPERATIONAL_IMPACT',
                'VERSION_MISMATCH',
              ],
            }),
          ],
        }),
      }),
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getAllByText('Version mismatch').length).toBeGreaterThan(0);
    expect(screen.getByText('sv-selected')).toBeInTheDocument();
    expect(screen.getByText('sv-observed')).toBeInTheDocument();
    expect(screen.getAllByText('not established for the selected source version').length).toBeGreaterThan(0);
    expect(screen.queryByText('MODERATE')).not.toBeInTheDocument();
  });

  it('does not describe zero candidates as a hazard-free aircraft', () => {
    const result = assertCopilotQueryResult(
      localPreviewResult(testRequest(), {
        hazardEnrichment: hazardEnrichment({
          candidateCount: 0,
          returnedCandidateCount: 0,
          distinctHazardCount: 0,
          enrichedCount: 0,
          hazards: [],
        }),
      }),
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByText(/does not mean the aircraft is free from hazards/),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('copilot-hazard-card')).not.toBeInTheDocument();
    expectNoUnsupportedConclusion();
  });

  it('does not describe retrieved candidates as absent when hazards were not enriched', () => {
    const result = assertCopilotQueryResult(
      localPreviewResult(testRequest(), {
        toolResults: [
          encounterTool({
            aircraftId: 'aaadf8',
            encounterCandidateCount: 3,
            evaluatedEncounterCount: 0,
            unevaluatedEncounterCount: 3,
          }),
        ],
        hazardEnrichment: hazardEnrichment({
          candidateCount: 3,
          returnedCandidateCount: 3,
          distinctHazardCount: 3,
          enrichedCount: 0,
          omittedCount: 3,
          omittedHazardIds: ['haz-a', 'haz-b', 'haz-c'],
          budgetExhausted: true,
          truncated: true,
          aircraftId: 'aaadf8',
          hazards: [],
        }),
      }),
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByText('Three encounter candidates were retrieved, but their related hazard records were not evaluated.'),
    ).toBeInTheDocument();
    expect(screen.getByText(/Operationally unevaluated candidates: 3/)).toBeInTheDocument();
    expect(screen.queryByText(/No encounter candidates were returned/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Zero encounter candidates were returned/)).not.toBeInTheDocument();
  });

  it('describes a partial encounter result without eligible candidates as partial', () => {
    const result = assertCopilotQueryResult(
      localPreviewResult(testRequest(), {
        toolResults: [
          encounterTool({
            aircraftId: 'ac66dc',
            status: 'PARTIAL',
            encounterCandidateCount: 0,
            evaluatedEncounterCount: 0,
            unevaluatedEncounterCount: 0,
          }),
        ],
      }),
    );

    render(<LocalDevPreviewAnswer result={result} />);

    expect(
      screen.getByText(/is partial and did not include an eligible linked hazard candidate/),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('region-conversation-summary')).not.toBeInTheDocument();
    expect(screen.queryByText(/Zero encounter candidates were returned/)).not.toBeInTheDocument();
    expect(screen.getByText(/does not mean the aircraft is free from hazards/)).toBeInTheDocument();
  });
});

const KANSAS_FINDINGS = [
  'Wilvor evaluated two observed SIGMETs for overlap with Kansas.',
  'One had complete geometry intersecting the Kansas state polygon.',
  'One encounter candidate linked to that SIGMET referenced aircraft a84e3f.',
  "The aircraft's full record was not retrieved because the six-operation read budget was exhausted.",
  'The encounter does not establish that the aircraft was inside Kansas, intersected the SIGMET, or experienced an operational impact.',
  'The read budget refused a further DynamoDB operation after 6 of 6.',
  'The investigation covers only the bounded observed subset.',
  'The population outside the observed pages is unknown.',
].join(' ');

type Mutable<T> = T extends readonly (infer Item)[]
  ? Mutable<Item>[]
  : T extends object
    ? { -readonly [Key in keyof T]: Mutable<T[Key]> }
    : T;

function boundedKansasPopulation(): RegionPopulationEvidence {
  const population = structuredClone(kansasRegionPopulationFixture()) as Mutable<RegionPopulationEvidence>;
  population.operationsAttempted = 6;
  population.operationsRemaining = 0;
  population.seventhReadRefused = true;
  population.budgetExhausted = true;
  population.specialistToolCalls = 0;
  population.counts = {
    ...population.counts,
    hazardCandidatesObserved: 2,
    hazardsEvaluatedForOverlap: 2,
    hazardsIntersecting: 1,
    encounterCandidates: 1,
    distinctAircraftIds: 1,
    aircraftRecordsRetrieved: 0,
    knownOmittedHazards: 0,
    knownOmittedAircraft: 1,
  };
  const second = structuredClone(population.hazards[0]);
  second.hazardId = 'sigmet-b';
  second.overlap = 'DOES_NOT_INTERSECT';
  population.hazards = [population.hazards[0], second];
  population.encounters = [{
    ...population.encounters[0],
    aircraftId: 'a84e3f',
  }];
  population.aircraft = [{
    ...population.aircraft[0],
    aircraftId: 'a84e3f',
    callsign: null,
    observedAtUtc: null,
    retrieval: 'NOT_RETRIEVED',
  }];
  population.coverageStatements = [
    'The read budget refused a further DynamoDB operation after 6 of 6.',
    'The population outside the observed pages is unknown. An empty or partial page is not an authoritative zero.',
  ];
  return assertRegionPopulationView(population) as RegionPopulationEvidence;
}

describe('regional investigation conversation', () => {
  it('leads with the observed Kansas findings when specialist tool calls are zero', () => {
    const result = assertCopilotQueryResult({
      ...localPreviewResult(testRequest(), { toolResults: [], answer: KANSAS_FINDINGS }),
      regionPopulation: boundedKansasPopulation(),
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByRole('heading', { name: 'Regional investigation — Kansas (KS)' })).toBeInTheDocument();
    expect(screen.getByText(/evaluated two observed SIGMETs/)).toBeInTheDocument();
    expect(screen.getByText(/referenced aircraft a84e3f/)).toBeInTheDocument();
    expect(screen.getByText(/was not retrieved/)).toBeInTheDocument();
    expect(screen.getByText(/refused a further DynamoDB operation after 6 of 6/)).toBeInTheDocument();
    expect(screen.getByText(/bounded observed subset/)).toBeInTheDocument();
    expect(screen.getByText(/Specialist model tool calls recorded: 0/)).toBeInTheDocument();
    expect(screen.getByText(/does not erase the host observations/)).toBeInTheDocument();
    expect(screen.getByText(/Evidence panel/)).toBeInTheDocument();
    expect(screen.queryByText(/No specialist tool observations were returned/)).not.toBeInTheDocument();
    expect(screen.queryByText('Developer diagnostic narrative:')).not.toBeInTheDocument();
    expect(result.assistantText).toBe(result.statusText);
    expect(result.claimsAdmitted).toBe(false);
    expect(result.regionPopulation?.presentation).toBe('REGION_POPULATION');
  });

  it('keeps the no-observations statement when no validated observations exist', () => {
    render(<LocalDevPreviewAnswer result={assertCopilotQueryResult(localPreviewResult(testRequest(), { toolResults: [] }))} />);

    expect(screen.getByText(/No specialist tool observations were returned/)).toBeInTheDocument();
    expect(screen.queryByTestId('region-conversation-summary')).not.toBeInTheDocument();
  });

  it('does not present a scope refusal as regional findings', () => {
    const result = assertCopilotQueryResult({
      ...localPreviewResult(
        testRequest(),
        {
          toolResults: [],
          answer: 'The request names a city expression. That is not a statewide SIGMET investigation. No DynamoDB read was made. The regional population investigation did not run. No hazard, encounter, or aircraft rows are shown.',
        },
        { state: 'UNSUPPORTED' },
      ),
      regionPopulation: unsupportedPopulationRefusal(),
    });

    render(<LocalDevPreviewAnswer result={result} />);

    expect(screen.getByTestId('region-conversation-refusal')).toBeInTheDocument();
    expect(screen.getByText(/names a city expression/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Kansas/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/No specialist tool observations were returned/)).not.toBeInTheDocument();
  });
});
