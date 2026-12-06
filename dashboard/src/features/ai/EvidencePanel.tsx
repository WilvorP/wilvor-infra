import { useState } from 'react';
import { Link } from 'react-router-dom';

import { DataField, DataFieldGrid } from '@/components/DataField';
import { Notice } from '@/components/QueryState';
import { StatusPill } from '@/components/StatusPill';
import type {
  CopilotDeveloperToolResult,
  CopilotEvidenceItem,
  CopilotEvidenceRelationship,
  CopilotHazardEnrichment,
  CopilotHazardInvestigation,
  CopilotQueryResult,
} from '@/api/aiContracts';
import { formatUtcDateTime, humaniseToken, NOT_REPORTED } from '@/utils/format';
import { presentFreshness } from '@/utils/status';

import {
  emptyEvidenceCaption,
  evidenceIdentity,
  evidenceInvestigationPath,
  presentLimitationCode,
  presentSourceAuthenticity,
} from './display';
import { describeObservationAge } from './localDevPreviewFormat';

import type { RegionPopulationView } from './regionPopulationContract';
import { RegionPopulationPanel } from './RegionPopulationPanel';

import styles from './EvidencePanel.module.css';

export interface EvidencePanelProps {
  result: CopilotQueryResult | null;
  /** Step 31 regional presentation. When set, the Step 29 layout is not mixed in. */
  population?: RegionPopulationView | null;
}

const HAZARD_CAP = 3;

function observedFields(result: CopilotQueryResult, toolCallId: string) {
  return (result.developerPreview?.toolResults ?? [])
    .filter((tool) => tool.toolCallId === toolCallId)
    .flatMap((tool) => tool.observations ?? []);
}

function shown(value: string | null | undefined): string {
  return value?.trim() ? value : 'not returned';
}

function countText(value: number | null): string {
  return value === null ? NOT_REPORTED : String(value);
}

function encounterStatus(item: CopilotEvidenceItem): string {
  if (item.limitationCodes.includes('OPERATIONALLY_UNEVALUATED_PRESENT')) {
    return 'Unevaluated';
  }
  return 'Not reported';
}

function versionBadgeClass(state: string): string {
  if (state === 'VERSION_MATCHED') {
    return styles.versionMatched;
  }
  if (state === 'VERSION_MISMATCH' || state === 'SOURCE_VERSION_MISSING') {
    return styles.versionMismatch;
  }
  if (state === 'HAZARD_MISSING' || state === 'IDENTITY_MISMATCH' || state === 'READ_REFUSED' || state === 'READ_UNAVAILABLE') {
    return styles.versionMissing;
  }
  return styles.versionOpen;
}

function currentBadgeClass(currentness: string): string {
  if (currentness === 'CURRENT') {
    return styles.currentNow;
  }
  if (currentness === 'NOT_CURRENT') {
    return styles.currentStale;
  }
  return styles.currentOpen;
}

function EvidenceIdentity({
  result,
  item,
}: {
  result: CopilotQueryResult;
  item: CopilotEvidenceItem;
}) {
  const path = item.entityKind === 'AIRCRAFT' ? evidenceInvestigationPath(item) : null;
  const observations = observedFields(result, item.toolCallId);

  return (
    <article className={styles.item}>
      <header className={styles.itemHeader}>
        <span className={styles.kind}>{humaniseToken(item.entityKind)}</span>
        <span className={`${styles.identity} wv-numeric`}>{evidenceIdentity(item)}</span>
        {result.developerPreview && item.entityKind === 'AIRCRAFT' ? (
          <span className={styles.storedLabel}>
            Stored label: {item.freshnessBand ?? 'not reported'}
          </span>
        ) : item.freshnessBand ? (
          <StatusPill size="sm" presentation={presentFreshness(item.freshnessBand)} />
        ) : (
          <StatusPill
            size="sm"
            prefix="Freshness"
            presentation={presentFreshness(null)}
          />
        )}
      </header>

      {result.developerPreview && item.entityKind === 'AIRCRAFT' ? (
        <p className={styles.storedNote}>
          Independently verified source freshness: unavailable.
          {' '}
          {describeObservationAge(
            item.observationTimeUtc,
            result.applicationRequestTimeUtc,
          ) ?? 'Observation age is not calculated.'}
        </p>
      ) : null}

      {observations.length > 0 ? (
        <>
          <p className={styles.storedNote}>
            Developer observations. Not an admitted operational claim.
          </p>
          <ul className={styles.observations} aria-label="Observed aircraft fields">
            {observations.map((observation) => (
              <li key={observation.field}>
                {observation.label}: {observation.value}
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <DataFieldGrid columns={2}>
        <DataField label="Entity id" value={item.entityId} numeric />
        <DataField label="Callsign" value={item.callsign} numeric />
        <DataField label="Aircraft" value={item.aircraftId} numeric />
        <DataField label="Hazard" value={item.hazardId} numeric />
        <DataField label="Encounter" value={item.encounterId} numeric />
        <DataField label="Source" value={item.sourceName} numeric />
        <DataField label="Source version" value={item.sourceVersion} numeric />
        <DataField
          label="Observed"
          value={formatUtcDateTime(item.observationTimeUtc)}
          numeric
        />
        <DataField
          label="Evaluated"
          value={formatUtcDateTime(item.evaluationTimeUtc)}
          numeric
        />
      </DataFieldGrid>

      {item.limitationCodes.length > 0 ? (
        <ul className={styles.itemLimits} aria-label="Evidence limitations">
          {item.limitationCodes.map((code) => (
            <li key={code}>{presentLimitationCode(code)}</li>
          ))}
        </ul>
      ) : null}

      {item.pageEmpty ? (
        <Notice>This evidence page is empty. That does not mint a verified-zero claim.</Notice>
      ) : null}

      {item.truncated || item.hasMore ? (
        <p className={styles.pageNote}>
          Pagination: truncated {item.truncated ? 'yes' : 'no'}, more pages{' '}
          {item.hasMore ? 'yes' : 'no'}.
        </p>
      ) : null}

      {path ? (
        <Link className={styles.open} to={path}>
          Open aircraft investigation
        </Link>
      ) : null}

      <details className={styles.technical}>
        <summary>Tool provenance</summary>
        <p>
          Tool {item.toolName}. Call {item.toolCallId}. This is developer
          evidence, not production admission.
        </p>
      </details>
    </article>
  );
}

function RelationshipCard({
  hazardId,
  aircraftId,
  encounterIds,
  relationship,
  limitations,
  sourceName,
}: {
  hazardId: string;
  aircraftId: string;
  encounterIds: readonly string[];
  relationship: CopilotEvidenceRelationship | CopilotHazardInvestigation;
  limitations: readonly string[];
  sourceName?: string | null;
}) {
  const state = relationship.relationshipState;
  const currentness = relationship.currentness;
  const attributes = relationship.attributesBelongToSelectedVersion;
  const established = 'not established for the selected source version';

  return (
    <article
      className={styles.item}
      data-testid="evidence-hazard-card"
    >
      <header className={styles.itemHeader}>
        <span className={styles.kind}>Hazard</span>
        <span className={`${styles.identity} wv-numeric`}>{hazardId}</span>
        <span className={`${styles.badge} ${versionBadgeClass(state)}`}>
          <span className="wv-visually-hidden">Version comparison: </span>
          {humaniseToken(state)}
        </span>
        <span className={`${styles.badge} ${currentBadgeClass(currentness)}`}>
          <span className="wv-visually-hidden">Currentness: </span>
          {humaniseToken(currentness)}
        </span>
      </header>
      <DataFieldGrid columns={2}>
        <DataField label="Type" value={attributes ? relationship.hazardType : established} />
        <DataField label="Product" value={attributes ? relationship.productType : established} />
        <DataField label="Severity" value={attributes ? relationship.severity : established} />
        <DataField
          label="Validity"
          value={
            attributes
              ? shown(relationship.validFromUtc) + ' to ' + shown(relationship.validToUtc)
              : established
          }
        />
        <DataField label="Selected source version" value={relationship.encounterSelectedSourceVersion} numeric />
        <DataField label="Retrieved source version" value={relationship.observedSourceVersion} numeric />
      </DataFieldGrid>
      <details className={styles.technical}>
        <summary>Identifiers, provenance, and limitations</summary>
        <DataFieldGrid columns={2}>
          <DataField label="Aircraft" value={aircraftId} numeric />
          <DataField label="Lifecycle" value={attributes ? relationship.lifecycleStatus : established} />
          <DataField label="Source" value={sourceName} numeric />
        </DataFieldGrid>
        {encounterIds.length > 0 ? (
          <ul className={styles.idList} aria-label="Associated encounters">
            {encounterIds.map((encounterId) => (
              <li key={hazardId + '-' + encounterId} className={styles.wrapId}>
                {encounterId}
              </li>
            ))}
          </ul>
        ) : null}
        {limitations.length > 0 ? (
          <ul className={styles.itemLimits} aria-label="Evidence limitations">
            {limitations.map((code) => (
              <li key={hazardId + '-' + code}>{presentLimitationCode(code)}</li>
            ))}
          </ul>
        ) : null}
        <p>
          Developer-preview hazard evidence is not production admission.
          Geometry was not evaluated.
        </p>
      </details>
    </article>
  );
}

function CopyIdButton({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);

  return (
    <button
      type="button"
      className={styles.copy}
      aria-label="Copy encounter id"
      onClick={() => {
        const write = navigator.clipboard?.writeText(value);
        if (!write) {
          return;
        }
        void write.then(
          () => {
            setCopied(true);
          },
          () => {
            setCopied(false);
          },
        );
      }}
    >
      {copied ? 'Copied' : 'Copy encounter id'}
    </button>
  );
}

function EncounterRow({ item, number }: { item: CopilotEvidenceItem; number: number }) {
  const encounterId = item.encounterId ?? item.entityId;

  return (
    <li className={styles.encounterRow} data-testid="evidence-encounter-row">
      <span className={styles.encounterNumber}>{number}</span>
      <span className={styles.encounterCell}>
        <span className={styles.cellLabel}>Hazard</span>
        <span className={`${styles.wrapId} wv-numeric`}>{item.hazardId ?? NOT_REPORTED}</span>
      </span>
      <span className={styles.encounterCell}>
        <span className={styles.cellLabel}>Source version</span>
        <span className={`${styles.wrapId} wv-numeric`}>{item.sourceVersion ?? NOT_REPORTED}</span>
      </span>
      <span className={styles.encounterCell}>
        <span className={styles.cellLabel}>Status</span>
        <span>{encounterStatus(item)}</span>
      </span>
      <details className={styles.technical}>
        <summary>Encounter id</summary>
        <p className={styles.wrapId}>{encounterId}</p>
        <CopyIdButton value={encounterId} />
      </details>
    </li>
  );
}

function InvestigationSummary({
  aircraftId,
  callsign,
  candidates,
  evaluated,
  unevaluated,
  enriched,
  versionMatches,
  excluded,
}: {
  aircraftId: string | null;
  callsign: string | null;
  candidates: number | null;
  evaluated: number | null;
  unevaluated: number | null;
  enriched: number | null;
  versionMatches: number | null;
  excluded: number | null;
}) {
  const aircraft = aircraftId
    ? callsign
      ? `${aircraftId} / ${callsign}`
      : aircraftId
    : null;
  const figures: ReadonlyArray<{ id: string; label: string; value: string }> = [
    { id: 'summary-aircraft', label: 'Aircraft', value: aircraft ?? NOT_REPORTED },
    { id: 'summary-candidates', label: 'Candidates', value: countText(candidates) },
    { id: 'summary-evaluated', label: 'Evaluated', value: countText(evaluated) },
    { id: 'summary-unevaluated', label: 'Unevaluated', value: countText(unevaluated) },
    { id: 'summary-enriched', label: 'Enriched', value: countText(enriched) },
    { id: 'summary-version-matches', label: 'Version matches', value: countText(versionMatches) },
    { id: 'summary-excluded', label: 'Excluded by cap', value: countText(excluded) },
  ];

  return (
    <section className={styles.section} aria-label="Investigation summary">
      <h3 className={styles.sectionTitle}>Investigation summary</h3>
      <dl className={styles.stats}>
        {figures.map((figure) => (
          <div key={figure.id} className={styles.stat}>
            <dt>{figure.label}</dt>
            <dd className="wv-numeric" data-testid={figure.id}>{figure.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function summaryCounts(
  aircraft: readonly CopilotEvidenceItem[],
  encounters: readonly CopilotEvidenceItem[],
  encounterTool: CopilotDeveloperToolResult | undefined,
  enrichment: CopilotHazardEnrichment | undefined,
) {
  const aircraftRow = aircraft[0];
  return {
    aircraftId: aircraftRow?.aircraftId ?? enrichment?.aircraftId ?? null,
    callsign: aircraftRow?.callsign ?? null,
    candidates: encounterTool?.encounterCandidateCount ?? (enrichment ? enrichment.candidateCount : encounters.length > 0 ? encounters.length : null),
    evaluated: encounterTool ? encounterTool.evaluatedEncounterCount ?? null : null,
    unevaluated: encounterTool ? encounterTool.unevaluatedEncounterCount ?? null : null,
    enriched: enrichment ? enrichment.enrichedCount : null,
    versionMatches: enrichment
      ? enrichment.hazards.filter((hazard) => hazard.relationshipState === 'VERSION_MATCHED').length
      : null,
    excluded: enrichment ? enrichment.omittedCount : null,
  };
}

/**
 * Display-only aircraft, encounter, and hazard evidence.
 *
 * Empty pages stay empty. They are not a verified-zero, a LOW risk, or an
 * impacted-aircraft count. Missing source version and freshness stay
 * not-reported. A version match is not currentness and not geometry.
 */
export function EvidencePanel({ result, population = null }: EvidencePanelProps) {
  if (population) {
    return <RegionPopulationPanel view={population} />;
  }

  if (result === null) {
    return (
      <div className={styles.empty} data-testid="copilot-evidence-idle">
        <p className={styles.emptyTitle}>No evidence selected</p>
        <p className={styles.emptyDetail}>
          Evidence from the latest Copilot result appears here. Source
          authenticity stays not established until the integration owner
          admits it.
        </p>
      </div>
    );
  }

  const emptyCaption = emptyEvidenceCaption(result.pageEmpty);
  const aircraft = result.evidence.filter((item) => item.entityKind === 'AIRCRAFT');
  const encounters = result.evidence.filter((item) => item.entityKind === 'ENCOUNTER');
  const hazards = result.evidence.filter((item) => item.entityKind === 'HAZARD');
  const preview = result.developerPreview;
  const encounterTool = preview?.toolResults.find(
    (tool) => tool.toolName === 'search_current_encounters',
  );
  const enrichment = preview?.hazardEnrichment;
  const counts = summaryCounts(aircraft, encounters, encounterTool, enrichment);
  const partial =
    encounterTool?.status === 'PARTIAL' ||
    (encounterTool?.limitations ?? []).some(
      (code) => code === 'QUERY_PAGE_TRUNCATED' || code.includes('LastEvaluatedKey'),
    );
  const capExcluded = enrichment != null && enrichment.omittedCount > 0 && enrichment.budgetExhausted !== true;

  return (
    <div className={styles.panel} data-testid="copilot-evidence">
      <div className={styles.summary}>
        <StatusPill presentation={presentSourceAuthenticity()} prefix="Authenticity" />
        <p className={styles.authenticity}>
          Source authenticity: not established. Production authority: denied.
        </p>
        {preview ? <Notice tone="warning">{preview.notice}</Notice> : null}
        {result.truncated || result.hasMore ? (
          <Notice tone="warning">
            Evidence is truncated or has additional pages. A partial page is
            not complete coverage.
          </Notice>
        ) : null}
        {emptyCaption ? <Notice>{emptyCaption}</Notice> : null}
      </div>

      {result.evidence.length > 0 || enrichment ? (
        <InvestigationSummary {...counts} />
      ) : null}

      <section className={styles.section} aria-label="Aircraft evidence">
        <h3 className={styles.sectionTitle}>Aircraft evidence</h3>
        {aircraft.length === 0 ? (
          <p className={styles.storedNote}>No aircraft evidence row was returned.</p>
        ) : (
          aircraft.map((item) => (
            <EvidenceIdentity
              key={item.toolCallId + '-' + item.entityId}
              result={result}
              item={item}
            />
          ))
        )}
      </section>

      <section className={styles.section} aria-label="Encounter evidence">
        <h3 className={styles.sectionTitle}>Encounter evidence</h3>
        <p className={styles.storedNote}>
          A candidate is not a confirmed operational impact.
        </p>
        {partial ? (
          <Notice tone="warning">
            Encounter retrieval is partial. Partial coverage is not complete
            coverage and it is not an authoritative empty result.
          </Notice>
        ) : null}
        {encounters.length === 0 ? (
          <p className={styles.storedNote}>
            No encounter identity was projected. A missing candidate is not a
            confirmed clear aircraft.
          </p>
        ) : (
          <ol className={styles.encounterList} aria-label="Encounter candidates">
            {encounters.map((item, index) => (
              <EncounterRow
                key={item.encounterId ?? item.entityId}
                item={item}
                number={index + 1}
              />
            ))}
          </ol>
        )}
      </section>

      <section className={styles.section} aria-label="Related weather hazards">
        <h3 className={styles.sectionTitle}>Related weather hazards</h3>
        <p className={styles.storedNote}>
          Geometry was not evaluated. A source-version match is not a
          geographic intersection and it is not an operational risk assessment.
          Version comparison and currentness are separate.
        </p>
        {capExcluded ? (
          <Notice tone="warning">
            {String(enrichment.omittedCount)} related{' '}
            {enrichment.omittedCount === 1 ? 'hazard was' : 'hazards were'} not
            enriched because the investigation cap is {String(HAZARD_CAP)} hazards
            {enrichment.omittedHazardIds.length > 0
              ? ': ' + enrichment.omittedHazardIds.join(', ')
              : ''}
            . This page is not complete coverage.
          </Notice>
        ) : null}
        {enrichment && enrichment.omittedCount > 0 && enrichment.budgetExhausted ? (
          <Notice tone="warning">
            {String(enrichment.omittedCount)} related{' '}
            {enrichment.omittedCount === 1 ? 'hazard was' : 'hazards were'} not
            enriched because the shared read budget was exhausted
            {enrichment.omittedHazardIds.length > 0
              ? ': ' + enrichment.omittedHazardIds.join(', ')
              : ''}
            . This page is not complete coverage.
          </Notice>
        ) : null}
        {enrichment && enrichment.hazards.length > 0 ? (
          <div className={styles.cards}>
            {enrichment.hazards.map((hazard) => (
              <RelationshipCard
                key={hazard.hazardId}
                hazardId={hazard.hazardId}
                aircraftId={hazard.aircraftId}
                encounterIds={hazard.encounterIds}
                relationship={hazard}
                limitations={hazard.limitations}
                sourceName={hazard.sourceTable}
              />
            ))}
          </div>
        ) : hazards.length > 0 ? (
          <div className={styles.cards}>
            {hazards.map((item) =>
              item.relationship ? (
                <RelationshipCard
                  key={item.toolCallId + '-' + (item.encounterId ?? item.entityId)}
                  hazardId={item.entityId}
                  aircraftId={item.aircraftId ?? item.entityId}
                  encounterIds={item.relationship.encounterIds}
                  relationship={item.relationship}
                  limitations={item.limitationCodes}
                  sourceName={item.sourceName}
                />
              ) : (
                <EvidenceIdentity
                  key={item.toolCallId + '-' + item.entityId}
                  result={result}
                  item={item}
                />
              ),
            )}
          </div>
        ) : (
          <p className={styles.storedNote}>
            No related hazard record was projected. That is not a finding that
            the aircraft is free from hazards.
          </p>
        )}
      </section>

      <p className={styles.footer}>
        Unknown freshness stays {NOT_REPORTED}. Observation and evaluation
        clocks are displayed separately and are not merged.
      </p>
    </div>
  );
}
