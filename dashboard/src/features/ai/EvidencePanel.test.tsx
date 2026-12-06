import { MemoryRouter } from 'react-router-dom';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { EvidencePanel } from './EvidencePanel';
import {
  AIRCRAFT_EVIDENCE,
  developerTool,
  emptyEvidenceResult,
  encounterTool,
  evidenceDisplayResult,
  hazardEnrichment,
  hazardInvestigation,
  localPreviewResult,
} from './fixtures';
import type { CopilotEvidenceItem, CopilotHazardInvestigation } from '@/api/aiContracts';

describe('EvidencePanel', () => {
  it('waits for a result without inventing aircraft or hazard rows', () => {
    render(
      <MemoryRouter>
        <EvidencePanel result={null} />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('copilot-evidence-idle')).toBeInTheDocument();
    expect(screen.queryByText('UAL9')).not.toBeInTheDocument();
  });

  it('does not treat an empty page as a verified-zero or impacted count', () => {
    render(
      <MemoryRouter>
        <EvidencePanel result={emptyEvidenceResult()} />
      </MemoryRouter>,
    );

    expect(
      screen.getByText(/not a verified-zero claim/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/0 aircraft/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/verified zero/i)).not.toBeInTheDocument();
  });

  it('renders injected aircraft and hazard evidence with distinct clocks', () => {
    render(
      <MemoryRouter>
        <EvidencePanel result={evidenceDisplayResult()} />
      </MemoryRouter>,
    );

    expect(screen.getAllByText('UAL9').length).toBeGreaterThan(0);
    expect(screen.getAllByText('sigmet-a').length).toBeGreaterThan(0);
    expect(screen.getByText('wilvor_aircraft_current_state')).toBeInTheDocument();
    expect(screen.getByText('v-aircraft-17')).toBeInTheDocument();
    expect(screen.getAllByText(/2026-11-07 17:59:40Z/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/2026-11-07 18:00:05Z/).length).toBeGreaterThan(0);
    expect(
      screen.getByText(/Source authenticity: not established/),
    ).toBeInTheDocument();
    const investigationLinks = screen.getAllByRole('link', {
      name: 'Open aircraft investigation',
    });
    expect(investigationLinks.length).toBeGreaterThan(0);
    expect(investigationLinks[0]).toHaveAttribute('href', '/aircraft/aa0001');
    expect(
      screen.getByText(/truncated or has additional pages/i),
    ).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });

  it('shows aircraft, encounter counts, and three hazard cards', () => {
    renderPanel(previewResult());

    expect(screen.getByRole('region', { name: 'Aircraft evidence' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Encounter evidence' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Related weather hazards' })).toBeInTheDocument();
    expect(screen.getAllByText('N980DT').length).toBeGreaterThan(0);
    expect(screen.getByTestId('summary-candidates')).toHaveTextContent('3');
    expect(screen.getByTestId('summary-evaluated')).toHaveTextContent('0');
    expect(screen.getByTestId('summary-unevaluated')).toHaveTextContent('3');
    expect(screen.getAllByText(/not a confirmed operational impact/i).length).toBeGreaterThan(0);
    expect(screen.getAllByTestId('evidence-hazard-card')).toHaveLength(3);
    expect(screen.getAllByText('sigmet-convective-01').length).toBeGreaterThan(0);
    expect(screen.getAllByText('sigmet-icing-01').length).toBeGreaterThan(0);
    expect(screen.getAllByText('sigmet-turbulence-01').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/not a geographic intersection/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Production authority: denied/)).toBeInTheDocument();
  });

  it('distinguishes missing, mismatched, expired, and unevaluated hazards', () => {
    renderPanel(
      previewResult({
        hazards: [
          hazardInvestigation({
            hazardId: 'sigmet-missing',
            encounterId: 'enc-missing',
            encounterIds: ['enc-missing'],
            relationshipState: 'HAZARD_MISSING',
            currentness: 'NOT_EVALUATED',
            hazardType: null,
            productType: null,
            severity: null,
            observedSourceVersion: null,
            attributesBelongToSelectedVersion: false,
          }),
          hazardInvestigation({
            hazardId: 'sigmet-mismatch',
            encounterId: 'enc-mismatch',
            encounterIds: ['enc-mismatch'],
            relationshipState: 'VERSION_MISMATCH',
            currentness: 'NOT_EVALUATED',
            encounterSelectedSourceVersion: 'ver-a',
            observedSourceVersion: 'ver-b',
            hazardType: null,
            severity: null,
            attributesBelongToSelectedVersion: false,
          }),
          hazardInvestigation({
            hazardId: 'sigmet-expired',
            encounterId: 'enc-expired',
            encounterIds: ['enc-expired'],
            currentness: 'NOT_CURRENT',
            limitations: ['HAZARD_NOT_CURRENT', 'GEOMETRY_NOT_EVALUATED'],
          }),
          hazardInvestigation({
            hazardId: 'sigmet-open',
            encounterId: 'enc-open',
            encounterIds: ['enc-open'],
            relationshipState: 'NOT_EVALUATED',
            currentness: 'NOT_EVALUATED',
            hazardType: null,
            severity: null,
            attributesBelongToSelectedVersion: false,
          }),
        ],
      }),
    );

    expect(screen.getAllByText('Hazard missing').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Version mismatch').length).toBeGreaterThan(0);
    expect(screen.getByText('ver-a')).toBeInTheDocument();
    expect(screen.getByText('ver-b')).toBeInTheDocument();
    expect(screen.getAllByText('Not current').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Version matched').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not evaluated').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/not established for the selected source version/i).length).toBeGreaterThan(0);
  });

  it('keeps every encounter identity when several share one hazard', () => {
    renderPanel(
      previewResult({
        hazards: [
          hazardInvestigation({
            hazardId: 'sigmet-shared',
            encounterId: 'enc-1',
            encounterIds: ['enc-1', 'enc-2', 'enc-3'],
          }),
        ],
        encounters: [
          encounterEvidence('enc-1', 'sigmet-shared'),
          encounterEvidence('enc-2', 'sigmet-shared'),
          encounterEvidence('enc-3', 'sigmet-shared'),
        ],
      }),
    );

    const rows = screen.getAllByTestId('evidence-encounter-row');
    expect(rows).toHaveLength(3);
    const firstDetails = within(rows[0]).getByText('Encounter id').closest('details');
    expect(firstDetails).not.toHaveAttribute('open');
    fireEvent.click(within(rows[0]).getByText('Encounter id'));
    fireEvent.click(within(rows[1]).getByText('Encounter id'));
    fireEvent.click(within(rows[2]).getByText('Encounter id'));
    expect(firstDetails).toHaveAttribute('open');
    expect(within(rows[0]).getByText('enc-1')).toBeInTheDocument();
    expect(within(rows[1]).getByText('enc-2')).toBeInTheDocument();
    expect(within(rows[2]).getByText('enc-3')).toBeInTheDocument();
    expect(screen.getAllByTestId('evidence-hazard-card')).toHaveLength(1);
  });

  it('shows the enrichment cap and does not invent omitted hazard attributes', () => {
    const result = previewResult({
      hazards: [
        hazardInvestigation({
          hazardId: 'sigmet-convective-01',
          encounterId: 'enc-1',
          encounterIds: ['enc-1'],
          hazardType: 'CONVECTIVE',
        }),
        hazardInvestigation({
          hazardId: 'sigmet-dust-01',
          encounterId: 'enc-2',
          encounterIds: ['enc-2'],
          hazardType: 'DUST',
        }),
        hazardInvestigation({
          hazardId: 'sigmet-icing-01',
          encounterId: 'enc-3',
          encounterIds: ['enc-3'],
          hazardType: 'ICING',
        }),
      ],
      enrichment: {
        candidateCount: 5,
        distinctHazardCount: 5,
        enrichedCount: 3,
        omittedCount: 2,
        omittedHazardIds: ['sigmet-turbulence-01', 'sigmet-wind-01'],
        truncated: true,
      },
    });
    renderPanel({ ...result, truncated: true, hasMore: true });

    expect(screen.getByText(/2 related hazards were not enriched because the investigation cap is 3 hazards/i)).toBeInTheDocument();
    expect(screen.getByText(/sigmet-turbulence-01, sigmet-wind-01/)).toBeInTheDocument();
    expect(screen.getAllByText(/not complete coverage/i).length).toBeGreaterThan(0);
    expect(screen.queryByText('TURBULENCE')).not.toBeInTheDocument();
  });

  it('keeps a zero-candidate page from looking like a clear aircraft', () => {
    renderPanel(
      previewResult({
        hazards: [],
        enrichment: {
          candidateCount: 0,
          returnedCandidateCount: 0,
          distinctHazardCount: 0,
          enrichedCount: 0,
          hazards: [],
        },
        encounter: encounterTool({
          encounterCandidateCount: 0,
          evaluatedEncounterCount: 0,
          unevaluatedEncounterCount: 0,
          status: 'SUCCESS',
        }),
        encounters: [],
      }),
    );

    expect(screen.getByTestId('summary-candidates')).toHaveTextContent('0');
    expect(screen.getByText(/not a confirmed clear aircraft/i)).toBeInTheDocument();
    expect(screen.getByText(/free from hazards/i)).toBeInTheDocument();
    expect(screen.queryByText(/verified-zero/i)).not.toBeInTheDocument();
  });

  it('reports partial encounter coverage without calling the page empty', () => {
    const result = previewResult({
      hazards: [],
      enrichment: {
        candidateCount: 0,
        enrichedCount: 0,
        hazards: [],
        truncated: true,
      },
      encounter: encounterTool({
        status: 'PARTIAL',
        encounterCandidateCount: 0,
        evaluatedEncounterCount: 0,
        unevaluatedEncounterCount: 0,
        limitations: [
          'Bounded query page ended with LastEvaluatedKey; coverage is partial and is not a verified zero.',
        ],
      }),
      encounters: [],
    });
    renderPanel({ ...result, truncated: true, hasMore: true, pageEmpty: false });

    expect(screen.getByText(/Encounter retrieval is partial/i)).toBeInTheDocument();
    expect(screen.getAllByText(/not complete coverage/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/not an authoritative empty result/i)).toBeInTheDocument();
    expect(screen.queryByText(/not a verified-zero claim/i)).not.toBeInTheDocument();
  });

  it('leaves missing timestamps and attributes unreported', () => {
    renderPanel(
      previewResult({
        aircraft: {
          ...AIRCRAFT_EVIDENCE,
          callsign: 'N980DT',
          observationTimeUtc: null,
          freshnessBand: null,
        },
        hazards: [
          hazardInvestigation({
            hazardType: 'ICING',
            productType: null,
            severity: null,
            validFromUtc: null,
            validToUtc: null,
            observationTimeUtc: null,
          }),
        ],
      }),
    );

    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
    expect(screen.getByText(/not returned/i)).toBeInTheDocument();
  });

  it('summarises the investigation without treating a version match as currentness', () => {
    renderPanel(previewResult());

    const summary = screen.getByRole('region', { name: 'Investigation summary' });
    expect(within(summary).getByTestId('summary-aircraft')).toHaveTextContent('adab81 / N980DT');
    expect(within(summary).getByTestId('summary-enriched')).toHaveTextContent('3');
    expect(within(summary).getByTestId('summary-version-matches')).toHaveTextContent('3');
    expect(within(summary).getByTestId('summary-excluded')).toHaveTextContent('0');
    expect(within(summary).getByText('Version matches')).toBeInTheDocument();
    expect(within(summary).getByText('Excluded by cap')).toBeInTheDocument();
  });

  it('keeps encounter rows compact until the full id is expanded', () => {
    const longId = 'projection-c4acce4016b9f4d53e3815535a30db39#sigmet-42ece0ae217564c9da210822#9e0c3275b4788f4e2443f3ebf8e73e99';
    renderPanel(
      previewResult({
        encounters: [
          {
            ...encounterEvidence(longId, 'sigmet-42ece0ae217564c9da210822'),
            limitationCodes: ['OPERATIONALLY_UNEVALUATED_PRESENT', 'NOT_A_CONFIRMED_OPERATIONAL_IMPACT'],
          },
        ],
        hazards: [
          hazardInvestigation({
            hazardId: 'sigmet-42ece0ae217564c9da210822',
            encounterId: longId,
            encounterIds: [longId],
            currentness: 'NOT_CURRENT',
            relationshipState: 'VERSION_MATCHED',
          }),
        ],
      }),
    );

    const row = screen.getByTestId('evidence-encounter-row');
    expect(within(row).getByText('1')).toBeInTheDocument();
    expect(within(row).getByText('sigmet-42ece0ae217564c9da210822')).toBeInTheDocument();
    expect(within(row).getByText('Unevaluated')).toBeInTheDocument();
    const encounterDetails = within(row).getByText('Encounter id').closest('details');
    expect(encounterDetails).not.toHaveAttribute('open');
    expect(encounterDetails).toHaveTextContent(longId);
    fireEvent.click(within(row).getByText('Encounter id'));
    expect(encounterDetails).toHaveAttribute('open');
    expect(within(row).getByRole('button', { name: 'Copy encounter id' })).toBeInTheDocument();

    const card = screen.getByTestId('evidence-hazard-card');
    expect(within(card).getByText('Version matched')).toBeInTheDocument();
    expect(within(card).getByText('Not current')).toBeInTheDocument();
    const hazardDetails = within(card).getByText('Identifiers, provenance, and limitations').closest('details');
    expect(hazardDetails).not.toHaveAttribute('open');
    fireEvent.click(within(card).getByText('Identifiers, provenance, and limitations'));
    expect(hazardDetails).toHaveAttribute('open');
    expect(within(card).getByText('Not an atomic snapshot')).toBeInTheDocument();
    expect(within(card).getByText(longId)).toBeInTheDocument();
  });
});

function renderPanel(result: Parameters<typeof EvidencePanel>[0]['result']) {
  return render(
    <MemoryRouter>
      <EvidencePanel result={result} />
    </MemoryRouter>,
  );
}

function encounterEvidence(encounterId: string, hazardId: string): CopilotEvidenceItem {
  return {
    entityKind: 'ENCOUNTER',
    entityId: encounterId,
    callsign: null,
    aircraftId: 'adab81',
    hazardId,
    encounterId,
    toolName: 'search_current_encounters',
    toolCallId: 'tool-encounter-1',
    sourceName: 'wilvor-dev-aircraft-hazard-encounter',
    sourceVersion: 'ver-1',
    observationTimeUtc: null,
    evaluationTimeUtc: '2026-11-07T18:00:05Z',
    freshnessBand: null,
    limitationCodes: ['NOT_A_CONFIRMED_OPERATIONAL_IMPACT'],
    truncated: false,
    hasMore: false,
    pageEmpty: false,
    verifiedZeroMinted: false,
  };
}

function previewResult(options: {
  hazards?: readonly CopilotHazardInvestigation[];
  encounters?: readonly CopilotEvidenceItem[];
  aircraft?: CopilotEvidenceItem;
  encounter?: ReturnType<typeof encounterTool>;
  enrichment?: Parameters<typeof hazardEnrichment>[0];
} = {}) {
  const hazards = options.hazards ?? [
    hazardInvestigation({
      hazardId: 'sigmet-convective-01',
      encounterId: 'enc-conv',
      encounterIds: ['enc-conv'],
      hazardType: 'CONVECTIVE',
      severity: 'MODERATE',
    }),
    hazardInvestigation({
      hazardId: 'sigmet-icing-01',
      encounterId: 'enc-ice',
      encounterIds: ['enc-ice'],
      hazardType: 'ICING',
      severity: 'SEVERE',
    }),
    hazardInvestigation({
      hazardId: 'sigmet-turbulence-01',
      encounterId: 'enc-turb',
      encounterIds: ['enc-turb'],
      hazardType: 'TURBULENCE',
      severity: 'LIGHT',
    }),
  ];
  const encounters = options.encounters ?? hazards.flatMap((hazard) =>
    hazard.encounterIds.map((encounterId) => encounterEvidence(encounterId, hazard.hazardId)),
  );

  return localPreviewResult(
    undefined,
    {
      toolResults: [
        developerTool({
          aircraftId: 'adab81',
          callsign: 'N980DT',
          freshnessStatus: 'FRESH',
          positionTimeUtc: '2026-11-07T17:35:30Z',
          observations: [
            { field: 'latitude', label: 'Latitude', value: '37.62' },
          ],
        }),
        options.encounter ?? encounterTool({
          aircraftId: 'adab81',
          status: 'PARTIAL',
          encounterCandidateCount: encounters.length,
          evaluatedEncounterCount: 0,
          unevaluatedEncounterCount: encounters.length,
        }),
      ],
      hazardEnrichment: hazardEnrichment({
        aircraftId: 'adab81',
        candidateCount: hazards.length,
        distinctHazardCount: hazards.length,
        enrichedCount: hazards.length,
        hazards,
        ...options.enrichment,
      }),
    },
    {
      evidence: [
        options.aircraft ?? {
          ...AIRCRAFT_EVIDENCE,
          entityId: 'adab81',
          aircraftId: 'adab81',
          callsign: 'N980DT',
          sourceName: 'wilvor-dev-aircraft-current-state',
        },
        ...encounters,
      ],
    },
  );
}
