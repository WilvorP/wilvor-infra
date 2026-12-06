import { useState } from 'react';

import { Notice } from '@/components/QueryState';
import { formatUtcDateTime, NOT_REPORTED } from '@/utils/format';

import type {
  RegionPopulationAircraft,
  RegionPopulationEncounter,
  RegionPopulationEvidence,
  RegionPopulationHazard,
  RegionPopulationView,
} from './regionPopulationContract';

import styles from './RegionPopulationPanel.module.css';

export interface RegionPopulationPanelProps {
  view: RegionPopulationView;
}

function shown(value: string | null | undefined): string {
  return value?.trim() ? value : 'not returned';
}

function overlapClass(overlap: RegionPopulationHazard['overlap']): string {
  if (overlap === 'INTERSECTS') {
    return styles.overlapIntersects;
  }
  if (overlap === 'DOES_NOT_INTERSECT') {
    return styles.overlapClear;
  }
  return styles.overlapUnevaluated;
}

function overlapLabel(overlap: RegionPopulationHazard['overlap']): string {
  if (overlap === 'INTERSECTS') {
    return 'Intersects state polygon';
  }
  if (overlap === 'DOES_NOT_INTERSECT') {
    return 'Does not intersect state polygon';
  }
  return 'Overlap unevaluated';
}

function retrievalLabel(retrieval: RegionPopulationAircraft['retrieval']): string {
  if (retrieval === 'PRESENT') {
    return 'Retrieved';
  }
  if (retrieval === 'MISSING') {
    return 'Missing record';
  }
  return 'Not retrieved';
}

function CopyIdButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={styles.copy}
      aria-label={label}
      onClick={() => {
        const write = navigator.clipboard?.writeText(value);
        if (!write) {
          return;
        }
        void write.then(
          () => setCopied(true),
          () => setCopied(false),
        );
      }}
    >
      {copied ? 'Copied' : label}
    </button>
  );
}

function heading(evidence: RegionPopulationEvidence): string {
  if (evidence.regionState === 'RESOLVED' && evidence.regionName && evidence.regionCode) {
    return `Regional investigation — ${evidence.regionName} (${evidence.regionCode})`;
  }
  if (evidence.regionState === 'CITY_EXPRESSION') {
    return 'Regional investigation — city expression not accepted';
  }
  if (evidence.regionState === 'AMBIGUOUS') {
    return 'Regional investigation — ambiguous state';
  }
  return 'Regional investigation — state not resolved';
}

function scopeMessage(evidence: RegionPopulationEvidence): string | null {
  if (evidence.regionState === 'CITY_EXPRESSION') {
    return 'A city expression such as Kansas City is not a statewide investigation. No Kansas population is shown.';
  }
  if (evidence.regionState === 'AMBIGUOUS') {
    return 'More than one state was named. No statewide population is shown.';
  }
  if (evidence.regionState === 'UNRESOLVED') {
    return 'No single state was resolved. No statewide population is shown.';
  }
  return null;
}

function CountList({ evidence }: { evidence: RegionPopulationEvidence }) {
  const figures: ReadonlyArray<{ id: string; label: string; value: number }> = [
    { id: 'region-count-hazards', label: 'Hazard candidates observed', value: evidence.counts.hazardCandidatesObserved },
    { id: 'region-count-evaluated', label: 'Hazards evaluated for overlap', value: evidence.counts.hazardsEvaluatedForOverlap },
    { id: 'region-count-intersects', label: 'Hazards intersecting the state polygon', value: evidence.counts.hazardsIntersecting },
    { id: 'region-count-encounters', label: 'Encounter candidates retrieved', value: evidence.counts.encounterCandidates },
    { id: 'region-count-aircraft-ids', label: 'Distinct aircraft IDs observed', value: evidence.counts.distinctAircraftIds },
    { id: 'region-count-aircraft-records', label: 'Aircraft records retrieved', value: evidence.counts.aircraftRecordsRetrieved },
    { id: 'region-count-omitted-hazards', label: 'Known omitted hazards', value: evidence.counts.knownOmittedHazards },
    { id: 'region-count-omitted-aircraft', label: 'Known omitted aircraft', value: evidence.counts.knownOmittedAircraft },
  ];
  return (
    <dl className={styles.stats}>
      {figures.map((figure) => (
        <div key={figure.id} className={styles.stat}>
          <dt>{figure.label}</dt>
          <dd className="wv-numeric" data-testid={figure.id}>
            {Number.isInteger(figure.value) ? String(figure.value) : 'unavailable'}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function HazardCard({ hazard }: { hazard: RegionPopulationHazard }) {
  const anchor = `region-hazard-${encodeURIComponent(hazard.hazardId)}`;
  return (
    <article className={styles.card} data-testid="region-hazard-card" id={anchor}>
      <header className={styles.cardHeader}>
        <span className={styles.kind}>SIGMET</span>
        <span className={`${styles.identity} wv-numeric`}>{hazard.hazardId}</span>
        <span className={`${styles.badge} ${overlapClass(hazard.overlap)}`}>
          <span className="wv-visually-hidden">Hazard-region overlap: </span>
          {overlapLabel(hazard.overlap)}
        </span>
        <span className={`${styles.badge} ${styles.currentBadge}`}>
          <span className="wv-visually-hidden">Stored currentness: </span>
          {hazard.currentness === 'CURRENT' ? 'Current' : hazard.currentness === 'NOT_CURRENT' ? 'Not current' : 'Currentness unevaluated'}
        </span>
      </header>
      <p className={styles.note}>{hazard.overlapWording}</p>
      <dl className={styles.fields}>
        <div>
          <dt>Product</dt>
          <dd>{shown(hazard.productType)}</dd>
        </div>
        <div>
          <dt>Parent source version</dt>
          <dd className="wv-numeric">{shown(hazard.selectedSourceVersion)}</dd>
        </div>
        <div>
          <dt>Index source version</dt>
          <dd className="wv-numeric">{shown(hazard.observedSourceVersion)}</dd>
        </div>
        <div>
          <dt>Version relationship</dt>
          <dd>{hazard.versionRelationship}</dd>
        </div>
        <div>
          <dt>Coordinate coverage</dt>
          <dd>{hazard.coordinateCoverage}</dd>
        </div>
        <div>
          <dt>Valid from</dt>
          <dd>{hazard.validFromUtc ? formatUtcDateTime(hazard.validFromUtc) : 'not returned'}</dd>
        </div>
        <div>
          <dt>Valid to</dt>
          <dd>{hazard.validToUtc ? formatUtcDateTime(hazard.validToUtc) : 'not returned'}</dd>
        </div>
        <div>
          <dt>Observed encounters</dt>
          <dd className="wv-numeric">{String(hazard.observedEncounterCount)}</dd>
        </div>
      </dl>
      {hazard.limitations.length > 0 ? (
        <ul className={styles.limits} aria-label="Hazard limitations">
          {hazard.limitations.map((code) => (
            <li key={code}>{code}</li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}

function EncounterGroup({
  hazardId,
  rows,
}: {
  hazardId: string;
  rows: readonly RegionPopulationEncounter[];
}) {
  return (
    <section className={styles.group} aria-label={`Encounters for ${hazardId}`}>
      <h4 className={styles.groupTitle}>
        Linked hazard <span className="wv-numeric">{hazardId}</span>
      </h4>
      <ol className={styles.encounterList}>
        {rows.map((row, index) => (
          <li
            key={row.relationshipKey}
            className={styles.encounterRow}
            data-testid="region-encounter-row"
          >
            <span className={styles.encounterNumber}>{index + 1}</span>
            <span className={styles.cell}>
              <span className={styles.cellLabel}>Aircraft</span>
              <span className={`${styles.wrap} wv-numeric`}>{row.aircraftId ?? 'none on this encounter'}</span>
            </span>
            <span className={styles.cell}>
              <span className={styles.cellLabel}>Version relationship</span>
              <span>{row.versionRelationship}</span>
            </span>
            <span className={styles.cell}>
              <span className={styles.cellLabel}>Operational evaluation</span>
              <span>Not evaluated</span>
            </span>
            <details className={styles.technical}>
              <summary>Encounter identity and source versions</summary>
              <p className={styles.wrap}>Encounter {row.encounterId}</p>
              <p className={styles.wrap}>
                Encounter-selected version {shown(row.encounterSourceVersion)}. Parent version{' '}
                {shown(row.parentSourceVersion)}.
              </p>
              <p>An encounter candidate is not a verified aircraft impact.</p>
              <CopyIdButton value={row.encounterId} label="Copy encounter id" />
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}

function AircraftCard({ aircraft }: { aircraft: RegionPopulationAircraft }) {
  return (
    <article className={styles.card} data-testid="region-aircraft-card">
      <header className={styles.cardHeader}>
        <span className={styles.kind}>Aircraft</span>
        <span className={`${styles.identity} wv-numeric`}>{aircraft.aircraftId}</span>
        <span className={styles.badge}>{retrievalLabel(aircraft.retrieval)}</span>
      </header>
      <p className={styles.note}>
        Aircraft location in the selected state is not established. A SIGMET overlapping that
        state does not place this aircraft inside the state. Aircraft-hazard geometry is not evaluated.
      </p>
      <dl className={styles.fields}>
        <div>
          <dt>Callsign</dt>
          <dd className="wv-numeric">{shown(aircraft.callsign)}</dd>
        </div>
        <div>
          <dt>Source observation</dt>
          <dd>{aircraft.observedAtUtc ? formatUtcDateTime(aircraft.observedAtUtc) : 'not returned'}</dd>
        </div>
        <div>
          <dt>Retrieval</dt>
          <dd>{retrievalLabel(aircraft.retrieval)}</dd>
        </div>
        <div>
          <dt>Location in region</dt>
          <dd>{aircraft.locationInRegion}</dd>
        </div>
        <div>
          <dt>Aircraft-hazard geometry</dt>
          <dd>{aircraft.hazardIntersection}</dd>
        </div>
      </dl>
      {aircraft.hazardIds.length > 0 ? (
        <ul className={styles.links} aria-label="Associated hazards">
          {aircraft.hazardIds.map((hazardId) => (
            <li key={hazardId}>
              <a href={`#region-hazard-${encodeURIComponent(hazardId)}`}>Hazard {hazardId}</a>
            </li>
          ))}
        </ul>
      ) : (
        <p className={styles.note}>No associated hazard id was on the observed encounters.</p>
      )}
      {aircraft.encounterIds.length > 0 ? (
        <p className={styles.note}>
          Encounter relationships: {aircraft.encounterIds.join(', ')}
        </p>
      ) : null}
    </article>
  );
}

function PopulationBody({ evidence }: { evidence: RegionPopulationEvidence }) {
  const blocked = scopeMessage(evidence);
  const groups = new Map<string, RegionPopulationEncounter[]>();
  for (const encounter of evidence.encounters) {
    const rows = groups.get(encounter.hazardId) ?? [];
    rows.push(encounter);
    groups.set(encounter.hazardId, rows);
  }

  return (
    <div className={styles.panel} data-testid="region-population-evidence">
      <header className={styles.header}>
        <h3 className={styles.title}>{heading(evidence)}</h3>
        <p className={styles.note}>
          Counts are a bounded observed subset. They are not complete statewide totals.
        </p>
        <p className={styles.note}>Geographic scope: {evidence.geographicScope}</p>
        <p className={styles.note} data-testid="region-authenticity">
          Claims admitted: no. Source authenticity: NOT_ESTABLISHED. Production authority: DENIED.
          Production AI active: no. Verified zero minted: false.
        </p>
        <dl className={styles.clocks}>
          <div>
            <dt>Evaluation time</dt>
            <dd>{formatUtcDateTime(evidence.evaluationTimeUtc)}</dd>
          </div>
          <div>
            <dt>Application request time</dt>
            <dd>
              {evidence.applicationRequestTimeUtc
                ? formatUtcDateTime(evidence.applicationRequestTimeUtc)
                : NOT_REPORTED}
            </dd>
          </div>
        </dl>
        <p className={styles.note}>
          The evaluation time is the clock used for this investigation. It is not independently
          verified source freshness.
        </p>
      </header>

      {blocked ? <Notice tone="warning">{blocked}</Notice> : null}

      {evidence.observedEmptyHazardPage ? (
        <Notice>
          The bounded hazard page returned no candidate rows. The population outside that page
          is unknown. This is not a finding that the state has no SIGMETs.
        </Notice>
      ) : null}

      {blocked ? null : <CountList evidence={evidence} />}

      <p className={styles.note} data-testid="region-operation-count">
        DynamoDB operations: {String(evidence.operationsAttempted)} of {String(evidence.operationLimit)}.
        Specialist model tool calls: {String(evidence.specialistToolCalls)}.
      </p>

      {evidence.coverageStatements.length > 0 ? (
        <ul className={styles.coverage} aria-label="Coverage warnings">
          {evidence.coverageStatements.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}

      {blocked ? null : (
        <section className={styles.section} aria-label="Regional SIGMET evidence">
          <h3 className={styles.sectionTitle}>Regional SIGMET evidence</h3>
          {evidence.hazards.length === 0 ? (
            <p className={styles.note}>No hazard row was in the observed subset.</p>
          ) : (
            evidence.hazards.map((hazard) => <HazardCard key={hazard.hazardId} hazard={hazard} />)
          )}
        </section>
      )}

      {blocked ? null : (
        <section className={styles.section} aria-label="Encounter evidence">
          <h3 className={styles.sectionTitle}>Encounter evidence</h3>
          <p className={styles.note}>
            Version matched is separate from geographic overlap and from operational evaluation.
          </p>
          {evidence.encounters.length === 0 ? (
            <p className={styles.note}>
              No encounter identity was in the observed subset. That is not a clear-aircraft finding.
            </p>
          ) : (
            Array.from(groups.entries()).map(([hazardId, rows]) => (
              <EncounterGroup key={hazardId} hazardId={hazardId} rows={rows} />
            ))
          )}
        </section>
      )}

      {blocked ? null : (
        <section className={styles.section} aria-label="Aircraft evidence">
          <h3 className={styles.sectionTitle}>Aircraft evidence</h3>
          {evidence.aircraft.length === 0 ? (
            <p className={styles.note}>
              No aircraft identity was in the observed subset. That is not a finding that no aircraft exist.
            </p>
          ) : (
            evidence.aircraft.map((aircraft) => (
              <AircraftCard key={aircraft.aircraftId} aircraft={aircraft} />
            ))
          )}
        </section>
      )}
    </div>
  );
}

/**
 * Step 31 regional population presentation.
 * A refusal renders no hazard, encounter, or aircraft rows.
 */
export function RegionPopulationPanel({ view }: RegionPopulationPanelProps) {
  if (view.presentation === 'REGION_POPULATION_REFUSAL') {
    const label =
      view.refusal === 'UNSUPPORTED'
        ? 'The planner returned unsupported. No regional population evidence is shown.'
        : view.refusal === 'PLANNER_REJECTED'
          ? 'The planner was rejected. No regional population evidence is shown.'
          : 'The population investigation did not run. No regional population evidence is shown.';
    return (
      <div className={styles.panel} data-testid="region-population-refusal">
        <h3 className={styles.title}>Regional investigation</h3>
        <Notice>{label}</Notice>
        <p className={styles.note} data-testid="region-authenticity">
          Claims admitted: no. Source authenticity: NOT_ESTABLISHED. Production authority: DENIED.
        </p>
      </div>
    );
  }
  return <PopulationBody evidence={view} />;
}
