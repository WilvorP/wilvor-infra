import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { CopilotContractError } from '@/api/aiContracts';

import { EvidencePanel } from './EvidencePanel';
import { RegionPopulationPanel } from './RegionPopulationPanel';
import { evidenceDisplayResult } from './fixtures';
import {
  assertRegionPopulationView,
  type RegionPopulationEvidence,
} from './regionPopulationContract';
import {
  INTERSECTS,
  kansasRegionPopulationFixture,
  rejectedPopulationRefusal,
  UNEVALUATED,
  unsupportedPopulationRefusal,
} from './regionPopulationFixture';

type Mutable<T> = T extends readonly (infer Item)[]
  ? Mutable<Item>[]
  : T extends object
    ? { -readonly [Key in keyof T]: Mutable<T[Key]> }
    : T;

function vary(edit: (value: Mutable<RegionPopulationEvidence>) => void): RegionPopulationEvidence {
  const copy = structuredClone(kansasRegionPopulationFixture()) as Mutable<RegionPopulationEvidence>;
  edit(copy);
  const view = assertRegionPopulationView(copy);
  if (view.presentation !== 'REGION_POPULATION') {
    throw new Error('expected population evidence');
  }
  return view;
}

describe('RegionPopulationPanel', () => {
  it('renders the Kansas chain as a bounded subset with closed authenticity', () => {
    render(<RegionPopulationPanel view={kansasRegionPopulationFixture()} />);

    expect(screen.getByRole('heading', { name: 'Regional investigation — Kansas (KS)' })).toBeInTheDocument();
    expect(screen.getByText('Geographic scope: Kansas state polygon')).toBeInTheDocument();
    expect(screen.getByText(/not complete statewide totals/i)).toBeInTheDocument();
    expect(screen.getByTestId('region-count-hazards')).toHaveTextContent('1');
    expect(screen.getByTestId('region-count-intersects')).toHaveTextContent('1');
    expect(screen.getByTestId('region-count-encounters')).toHaveTextContent('1');
    expect(screen.getByTestId('region-count-aircraft-records')).toHaveTextContent('1');
    expect(screen.getByText('Intersects state polygon')).toBeInTheDocument();
    expect(screen.getByText(INTERSECTS)).toBeInTheDocument();
    expect(screen.getByText(/does not place this aircraft inside the state/i)).toBeInTheDocument();
    expect(screen.getByText('NOT_ESTABLISHED')).toBeInTheDocument();
    expect(screen.getByText('NOT_EVALUATED')).toBeInTheDocument();
    expect(screen.getByText('N980DT')).toBeInTheDocument();
    expect(screen.getByTestId('region-operation-count')).toHaveTextContent(
      'DynamoDB operations: 5 of 6. Specialist model tool calls: 0.',
    );
    expect(screen.getByText(/Five of six permitted DynamoDB operations were used/)).toBeInTheDocument();
    expect(screen.queryByText(/refused a further/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('region-authenticity')).toHaveTextContent('Claims admitted: no');
    expect(screen.getByTestId('region-authenticity')).toHaveTextContent('NOT_ESTABLISHED');
    expect(screen.getByTestId('region-authenticity')).toHaveTextContent('DENIED');
    expect(screen.getByTestId('region-authenticity')).toHaveTextContent('Verified zero minted: false');
  });

  it('keeps two encounters for one aircraft and shows a version mismatch', () => {
    const view = vary((value) => {
      value.encounters = [
        value.encounters[0],
        {
          ...value.encounters[0],
          encounterId: 'enc-2',
          encounterSourceVersion: 'ver-other',
          versionRelationship: 'VERSION_MISMATCH',
          relationshipKey: '["sigmet-a","enc-2","adab81"]',
        },
      ];
      value.aircraft[0].encounterIds = ['enc-1', 'enc-2'];
      value.counts.encounterCandidates = 2;
      value.hazards[0].observedEncounterCount = 2;
      value.hazards[0].observedSourceVersion = 'ver-index';
      value.hazards[0].versionRelationship = 'VERSION_MISMATCH';
    });
    render(<RegionPopulationPanel view={view} />);
    const rows = screen.getAllByTestId('region-encounter-row');
    expect(rows).toHaveLength(2);
    expect(screen.getAllByTestId('region-aircraft-card')).toHaveLength(1);
    expect(screen.getAllByText('VERSION_MISMATCH').length).toBeGreaterThan(0);
    expect(screen.getByText('ver-index')).toBeInTheDocument();
    expect(screen.getByText('ver-parent')).toBeInTheDocument();
  });

  it('shows an expired parent and truncated coordinates as unevaluated', () => {
    const view = vary((value) => {
      value.hazards[0].currentness = 'NOT_CURRENT';
      value.hazards[0].overlap = 'UNEVALUATED';
      value.hazards[0].overlapWording = UNEVALUATED;
      value.hazards[0].coordinateCoverage = 'TRUNCATED';
      value.hazards[0].limitations = ['COORDINATE_PAGE_TRUNCATED'];
      value.coordinatePageTruncated = true;
      value.encounters = [];
      value.aircraft = [];
      value.counts.encounterCandidates = 0;
      value.counts.distinctAircraftIds = 0;
      value.counts.aircraftRecordsRetrieved = 0;
      value.counts.hazardsIntersecting = 0;
      value.counts.hazardsEvaluatedForOverlap = 0;
      value.hazards[0].observedEncounterCount = 0;
      value.coverageStatements = [
        'At least one coordinate page was truncated. Overlap for that hazard stays unevaluated.',
        value.coverageStatements[1],
      ];
    });
    render(<RegionPopulationPanel view={view} />);
    expect(screen.getByText('Not current')).toBeInTheDocument();
    expect(screen.getByText('Overlap unevaluated')).toBeInTheDocument();
    expect(screen.getByText(UNEVALUATED)).toBeInTheDocument();
    expect(screen.queryByText('Intersects state polygon')).not.toBeInTheDocument();
    expect(screen.queryByTestId('region-encounter-row')).not.toBeInTheDocument();
  });

  it('keeps omitted ids, a missing record, and an empty page distinct', () => {
    const omitted = vary((value) => {
      value.omittedHazardIds = ['sigmet-b'];
      value.omittedAircraftIds = ['aa0001'];
      value.counts.knownOmittedHazards = 1;
      value.counts.knownOmittedAircraft = 1;
      value.counts.distinctAircraftIds = 2;
      value.aircraft.push({
        aircraftId: 'aa0001',
        callsign: null,
        observedAtUtc: null,
        retrieval: 'NOT_RETRIEVED',
        locationInRegion: 'NOT_ESTABLISHED',
        hazardIntersection: 'NOT_EVALUATED',
        hazardIds: [],
        encounterIds: [],
      });
      value.operationsAttempted = 6;
      value.operationsRemaining = 0;
      value.budgetExhausted = true;
      value.seventhReadRefused = true;
      value.coverageStatements = [
        'Known hazards were not fully inspected: sigmet-b.',
        'Known aircraft were not retrieved: aa0001.',
        'The read budget refused a further DynamoDB operation after 6 of 6.',
      ];
    });
    render(<RegionPopulationPanel view={omitted} />);
    expect(screen.getByText(/Known hazards were not fully inspected: sigmet-b/)).toBeInTheDocument();
    expect(screen.getAllByText('Not retrieved').length).toBeGreaterThan(0);
    expect(screen.getByText(/refused a further DynamoDB operation/)).toBeInTheDocument();

    cleanup();
    const missing = vary((value) => {
      value.aircraft[0].retrieval = 'MISSING';
      value.aircraft[0].callsign = null;
      value.aircraft[0].observedAtUtc = null;
      value.counts.aircraftRecordsRetrieved = 0;
    });
    render(<RegionPopulationPanel view={missing} />);
    expect(screen.getAllByText('Missing record').length).toBeGreaterThan(0);
    expect(screen.queryByText('N980DT')).not.toBeInTheDocument();

    cleanup();
    const empty = vary((value) => {
      value.hazards = [];
      value.encounters = [];
      value.aircraft = [];
      value.observedEmptyHazardPage = true;
      value.counts = {
        hazardCandidatesObserved: 0,
        hazardsEvaluatedForOverlap: 0,
        hazardsIntersecting: 0,
        encounterCandidates: 0,
        distinctAircraftIds: 0,
        aircraftRecordsRetrieved: 0,
        knownOmittedHazards: 0,
        knownOmittedAircraft: 0,
      };
      value.operationsAttempted = 1;
      value.operationsRemaining = 5;
      value.journal = [value.journal[0]];
      value.coverageStatements = [
        '1 of 6 permitted DynamoDB operations were used. Results cover a bounded observed subset; additional SIGMETs and aircraft may exist outside the inspected pages.',
        'The population outside the observed pages is unknown. An empty or partial page is not an authoritative zero.',
      ];
    });
    render(<RegionPopulationPanel view={empty} />);
    expect(screen.getByText(/not a finding that the state has no SIGMETs/i)).toBeInTheDocument();
    expect(screen.queryByText(/kansas has no/i)).not.toBeInTheDocument();
  });

  it('does not render population rows for an unsupported or rejected plan', () => {
    const { rerender } = render(<RegionPopulationPanel view={unsupportedPopulationRefusal()} />);
    expect(screen.getByTestId('region-population-refusal')).toHaveTextContent(/unsupported/i);
    expect(screen.queryByTestId('region-hazard-card')).not.toBeInTheDocument();
    rerender(<RegionPopulationPanel view={rejectedPopulationRefusal()} />);
    expect(screen.getByText(/planner was rejected/i)).toBeInTheDocument();
    expect(screen.queryByTestId('region-aircraft-card')).not.toBeInTheDocument();
  });

  it('treats Kansas City as an unsupported scope rather than an empty Kansas result', () => {
    const view = vary((value) => {
      value.regionCode = null;
      value.regionName = null;
      value.regionState = 'CITY_EXPRESSION';
      value.geographicScope = 'No statewide polygon was selected.';
      value.hazards = [];
      value.encounters = [];
      value.aircraft = [];
      value.observedEmptyHazardPage = false;
      value.operationsAttempted = 0;
      value.operationsRemaining = 6;
      value.journal = [];
      value.counts = {
        hazardCandidatesObserved: 0,
        hazardsEvaluatedForOverlap: 0,
        hazardsIntersecting: 0,
        encounterCandidates: 0,
        distinctAircraftIds: 0,
        aircraftRecordsRetrieved: 0,
        knownOmittedHazards: 0,
        knownOmittedAircraft: 0,
      };
    });
    render(<RegionPopulationPanel view={view} />);
    expect(screen.getByText(/not a statewide investigation/i)).toBeInTheDocument();
    expect(screen.queryByTestId('region-count-hazards')).not.toBeInTheDocument();
    expect(screen.queryByText('Regional investigation — Kansas (KS)')).not.toBeInTheDocument();

    const unresolved = vary((value) => {
      value.regionState = 'UNRESOLVED';
      value.regionCode = null;
      value.regionName = null;
      value.geographicScope = 'No statewide polygon was selected.';
    });
    cleanup();
    render(<RegionPopulationPanel view={unresolved} />);
    expect(screen.getByText(/No single state was resolved/i)).toBeInTheDocument();
    expect(screen.queryByTestId('region-count-hazards')).not.toBeInTheDocument();
  });

  it('rejects truncated geometry marked as intersecting and does not replace the Step 29 panel', () => {
    expect(() =>
      assertRegionPopulationView({
        ...kansasRegionPopulationFixture(),
        hazards: [
          {
            ...kansasRegionPopulationFixture().hazards[0],
            overlap: 'INTERSECTS',
            coordinateCoverage: 'TRUNCATED',
          },
        ],
      }),
    ).toThrow(CopilotContractError);

    expect(() =>
      assertRegionPopulationView({
        ...kansasRegionPopulationFixture(),
        hazards: [{ ...kansasRegionPopulationFixture().hazards[0], modelAnswer: 'clear' }],
      }),
    ).toThrow(CopilotContractError);

    const missingCount = structuredClone(
      kansasRegionPopulationFixture(),
    ) as Mutable<RegionPopulationEvidence>;
    missingCount.counts.hazardCandidatesObserved = null as unknown as number;
    expect(() => assertRegionPopulationView(missingCount)).toThrow(CopilotContractError);

    render(
      <MemoryRouter>
        <EvidencePanel result={evidenceDisplayResult()} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('summary-aircraft')).toBeInTheDocument();
    expect(screen.queryByTestId('region-population-evidence')).not.toBeInTheDocument();

    cleanup();
    render(
      <MemoryRouter>
        <EvidencePanel result={evidenceDisplayResult()} population={kansasRegionPopulationFixture()} />
      </MemoryRouter>,
    );
    const regional = screen.getByTestId('region-population-evidence');
    expect(within(regional).queryByTestId('summary-aircraft')).not.toBeInTheDocument();
    expect(regional).not.toHaveStyle({ overflowX: 'auto' });
  });
});
