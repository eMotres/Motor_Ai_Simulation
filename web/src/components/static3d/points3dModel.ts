import { BEARING_RINGS_APART_K, type BearingRing } from './run3dModel.ts';

export type Words = (key: string, vars?: Record<string, unknown>) => string;
export type PointChange = { key: string; part?: string | null; from: unknown; to: unknown; unit?: string };
/** A card of the library that says something else today than when the result was calculated: `what` are the changed groups, or `gone`. */
export type OtherCard = { part: string; card: string; what: string[] };
export type AssumedRow = { what: string; value?: number | null; unit?: string | null; source?: string; parts?: string[] };

export const kindText = (kind: string, t: Words): string => t(`points.kinds.${kind}`, { defaultValue: kind });
export const missingText = (name: string, t: Words): string => t(`points.missing.${name}`, { defaultValue: name });
const assumedNames = ['sheet_resistivity', 'inside_air_film', 'inside_air_faces', 'holder_geometry', 'seat_resistance'] as const;
const assumedUnit = (what: string, unit: string | null | undefined): string => {
  if (what === 'sheet_resistivity') return 'µOhm m';
  if (what === 'inside_air_film') return 'W/(m2 K)';
  return unit ?? '';
};
const assumedValue = (row: AssumedRow): string | null => {
  if (row.value == null || !Number.isFinite(row.value)) return null;
  const value = row.what === 'sheet_resistivity' ? row.value * 1e6 : row.value;
  if (!Number.isFinite(value)) return null;
  const precision = row.what === 'sheet_resistivity'
    ? { minimumFractionDigits: 2, maximumFractionDigits: 2 }
    : row.what === 'inside_air_film'
      ? { maximumFractionDigits: 0 }
      : { maximumSignificantDigits: 3 };
  return `${new Intl.NumberFormat(undefined, precision).format(value)}${assumedUnit(row.what, row.unit) ? ` ${assumedUnit(row.what, row.unit)}` : ''}`;
};
export const assumedText = (row: AssumedRow, t: Words): string => {
  const label = t(`points.assumed.${row.what}`, { defaultValue: row.what });
  const value = assumedValue(row);
  if (!value) return label;
  const reason = row.source || t(`points.assumedReasons.${row.what}`, { defaultValue: '' });
  return [label, value, reason ? `(${reason})` : ''].filter(Boolean).join(' ');
};
export const assumedLine = (rows: AssumedRow[] | null | undefined, t: Words): string => {
  if (!rows?.length) return '';
  const known = rows.filter((r) => assumedNames.includes(r.what as typeof assumedNames[number])).map((r) => assumedText(r, t)).filter(Boolean);
  return known.length ? `${t('points.assumedLabel')}: ${known.join('; ')}` : '';
};
export const quantityText = (name: string, t: Words): string => t(`points.quantities.${name}`, { defaultValue: name });
export const numberText = (value: unknown, unit = ''): string => typeof value === 'number' && Number.isFinite(value)
  ? `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 }).format(value)}${unit ? ` ${unit}` : ''}` : '—';
/** 3-D less 2-D, two decimals at most; between two values in per cent it is counted in points. */
export const differenceText = (row: { unit?: string; diff?: unknown; diff_unit?: string }, t: Words): string =>
  typeof row.diff === 'number' && Number.isFinite(row.diff)
    ? numberText(Math.round(row.diff * 100) / 100 || 0, row.unit === '%' ? t('points.percentagePoints') : row.diff_unit) : '—';
/** Under a 2-D torque or voltage: is what the ends of the stack take in it? */
export const endsText = (row: { two_d?: unknown; two_d_ends?: string | null }, t: Words): string =>
  typeof row.two_d === 'number' && (row.two_d_ends === 'with' || row.two_d_ends === 'without') ? t(`points.ends.${row.two_d_ends}`) : '';
/** The moment a result was taken over, to the minute, in the time of the reader. */
export const dateText = (iso: string | null | undefined, language?: string): string => {
  const at = iso ? new Date(iso) : null;
  return at && !Number.isNaN(at.getTime())
    ? at.toLocaleString(language || undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
};

/** The line about the cards that have other values now. */
export const cardsText = (cards: OtherCard[] | null | undefined, t: Words): string => cards?.length
  ? t('points.cards', { list: cards.map((c) => t('points.card.row', {
    part: t(`matPart.${c.part}`, { defaultValue: t(`points.card.part.${c.part}`, { defaultValue: c.part }) }), card: c.card,
    what: c.what.map((w) => t(`points.card.what.${w}`, { defaultValue: w })).join(', '),
  })).join('; ') }) : '';

export const markUnit = (key: string): string => key.endsWith('_C') ? '°C' : key.endsWith('_V') ? 'V' : key.endsWith('_pct') ? '%' : '';
export const markText = (mark: { key: string; value: number; limit: number }, t: Words): string => {
  const unit = markUnit(mark.key);
  return t('points.mark', { key: quantityText(mark.key, t), value: numberText(mark.value, unit), limit: numberText(mark.limit, unit) });
};
export const hasMarks = (rows: Array<{ marks?: unknown[] }>): boolean => rows.some((r) => !!r.marks?.length);
export const bearingRingText = (ring: BearingRing, t: Words): string => t('points.rings.row', {
  end: ring.end, inner: numberText(ring.inner_ring_C, '°C'), outer: numberText(ring.outer_ring_C, '°C'),
});
export const bearingRingWarning = (ring: BearingRing, t: Words): string | null => ring.difference_K > BEARING_RINGS_APART_K
  ? t('points.rings.apart', { value: numberText(ring.difference_K) }) : null;

export const coolingText = (value: { outer?: Record<string, unknown>; inner?: Record<string, unknown> }, t: Words): string => {
  const outer = value.outer ?? {};
  const mode = (raw: unknown): string => t(`points.cooling.modes.${String(raw ?? 'none')}`, { defaultValue: String(raw ?? t('points.none')) });
  let text = mode(outer.mode);
  if (outer.air_speed_mps != null) text += ` ${numberText(outer.air_speed_mps, 'm/s')}`;
  if (outer.t_sink_c != null) text = t('points.cooling.at', { cooling: text, temperature: numberText(outer.t_sink_c, '°C') });
  if (outer.mode === 'manual' && outer.h_conv != null) text += `, ${t('points.cooling.coefficient', { value: numberText(outer.h_conv, 'W/(m²·K)') })}`;
  if (value.inner?.mode != null) text += `; ${t('points.cooling.inner', { mode: mode(value.inner.mode) })}`;
  return text;
};

export const changeText = (change: PointChange, t: Words): string => {
  const rawPart = change.part ?? change.key;
  const part = change.key === 'material' ? t(`matPart.${rawPart}`, { defaultValue: rawPart }) : t(`points.change.${rawPart}`, { defaultValue: quantityText(rawPart, t) });
  const name = change.key === 'material' ? t('points.changeMaterial', { part }) : t('points.changePart', { part });
  const value = (x: unknown): string => {
    if (x == null) return t('points.none');
    if (typeof x === 'number') return numberText(x);
    if (change.key === 'cooling' && typeof x === 'object') {
      return coolingText(x as { outer?: Record<string, unknown>; inner?: Record<string, unknown> }, t);
    }
    return String(x);
  };
  return `${name}: ${value(change.from)} → ${value(change.to)}${change.unit ? ` ${change.unit}` : ''}`;
};
