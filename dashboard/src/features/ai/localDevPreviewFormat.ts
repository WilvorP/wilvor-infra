/**
 * Display-only age between a stored position timestamp and the request clock.
 * This does not recompute freshness_status. That label is copied from the
 * stored aircraft row, where ingestion assigned it against the writer clock.
 */
export function describeObservationAge(
  positionTimeUtc: string | null,
  requestTimeUtc: string,
): string | null {
  const age = requestClockAge(positionTimeUtc, requestTimeUtc);
  if (!age) {
    return null;
  }
  if (age.afterRequest) {
    return 'Stored position time is ' + age.elapsed +
      ' after the request clock; clock alignment needs review.';
  }
  return 'Stored position time was ' + age.elapsed + ' before the request.';
}

export function requestClockAge(
  positionTimeUtc: string | null,
  requestTimeUtc: string,
): { elapsed: string; afterRequest: boolean } | null {
  if (!positionTimeUtc) {
    return null;
  }
  const observedMs = Date.parse(positionTimeUtc);
  const requestMs = Date.parse(requestTimeUtc);
  if (!Number.isFinite(observedMs) || !Number.isFinite(requestMs)) {
    return null;
  }

  const deltaSeconds = Math.floor(Math.abs(requestMs - observedMs) / 1000);
  const hours = Math.floor(deltaSeconds / 3600);
  const minutes = Math.floor((deltaSeconds % 3600) / 60);
  const seconds = deltaSeconds % 60;
  const elapsed = (hours > 0 ? String(hours) + 'h ' : '') +
    String(minutes) + 'm ' + String(seconds) + 's';
  return { elapsed, afterRequest: observedMs > requestMs };
}

function finiteNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return Number.isFinite(value) ? value : null;
}

function groupInteger(value: number): string {
  const sign = value < 0 ? '-' : '';
  const digits = String(Math.abs(Math.trunc(value)));
  return sign + digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

function trimFraction(value: number, places: number): string {
  const factor = 10 ** places;
  const rounded = Math.round(value * factor) / factor;
  const text = rounded.toFixed(places);
  return text.replace(/\.?0+$/, '');
}

/** Altitude for the summary. Extra feet are not shown as exact. */
export function formatAltitude(raw: string): string {
  const value = finiteNumber(raw);
  if (value === null) {
    return raw.trim();
  }
  const rounded = Math.abs(value) >= 1000
    ? Math.round(value / 100) * 100
    : Math.round(value);
  return 'approximately ' + groupInteger(rounded) + ' ft';
}

/** Ground speed for the summary. Fractional knots are not shown as exact. */
export function formatSpeed(raw: string): string {
  const value = finiteNumber(raw);
  if (value === null) {
    return raw.trim();
  }
  return 'approximately ' + groupInteger(Math.round(value)) + ' knots';
}

/** Heading keeps at most two decimal places and does not pad zeros. */
export function formatHeading(raw: string): string {
  const value = finiteNumber(raw);
  if (value === null) {
    return raw.trim();
  }
  return trimFraction(value, 2) + '°';
}

/** Coordinates keep at most four decimal places and do not pad zeros. */
export function formatCoordinate(raw: string): string {
  const value = finiteNumber(raw);
  if (value === null) {
    return raw.trim();
  }
  return trimFraction(value, 4);
}
