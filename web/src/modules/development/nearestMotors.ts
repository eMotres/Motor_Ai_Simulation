// The Link motor dialog's first tab: the catalog motors nearest to the specification (GET /api/projects/{id}/motors/nearest, staff only).
// The verdicts and the order are the server's (development/nearest_motors.py); these pure helpers only word them.  No React.
import { figure } from './requirementCheck.ts';

export const ASKED = ['torque_nm', 'speed_rpm', 'voltage_v', 'diameter_mm', 'length_mm', 'mass_kg'] as const;
export type AskedKey = (typeof ASKED)[number];
export const UNIT: Record<AskedKey, string> = { torque_nm: 'N·m', speed_rpm: 'rpm', voltage_v: 'V', diameter_mm: 'mm', length_mm: 'mm', mass_kg: 'kg' };
export type Cooling = '' | 'air' | 'liquid';
export type Asked = Partial<Record<AskedKey, number | null>> & { cooling?: string | null; continuous?: boolean };
export interface Missing { what: AskedKey | 'cooling' | 'short_time'; off_pct?: number; unknown?: boolean; is?: string; seconds?: number }
export interface NearMotor {
  die: string; canonical_die?: string; config: string; slots?: number; poles?: number; disabled?: boolean; duty: string; torque_nm: number; torque_margin_pct?: number; speed_rpm: number;
  power_w: number | null; efficiency_pct: number | null; ripple_pct: number | null; ripple_final: boolean; voltage_v: number | null; diameter_mm: number | null; length_mm: number | null;
  mass_kg: number | null; mass_active_only: boolean; kw_per_kg: number | null; cooling: string | null; missing: Missing[];
}
export interface Nearest { source: string; asked: Asked; fits: NearMotor[]; nearly: NearMotor[] }
type T = (key: string, o?: Record<string, unknown>) => string;

/** What stands in the fields: text, so that a half-typed number is not thrown away. */
export type Fields = Record<AskedKey, string> & { cooling: Cooling };
export const fieldsOf = (asked: Asked): Fields => ({
  ...(Object.fromEntries(ASKED.map((k) => [k, typeof asked[k] === 'number' ? String(asked[k]) : ''])) as Record<AskedKey, string>),
  cooling: asked.cooling === 'air' || asked.cooling === 'liquid' ? asked.cooling : '',
});
/** An empty field is not asked; the torque and the speed are needed.  A decimal comma is a decimal point. */
const numberOf = (text: string): number => Number(text.trim().replace(',', '.'));
export const fieldError = (key: AskedKey, text: string): boolean => {
  if (!text.trim()) return key === 'torque_nm' || key === 'speed_rpm';
  const v = numberOf(text);
  return !(Number.isFinite(v) && v > 0);
};
/** The query of the asked values, or null while a field cannot be read. */
export function askedQuery(fields: Fields): string | null {
  if (ASKED.some((k) => fieldError(k, fields[k]))) return null;
  const q = new URLSearchParams({ own: '1' });
  for (const k of ASKED) if (fields[k].trim()) q.set(k, String(numberOf(fields[k])));
  if (fields.cooling) q.set('cooling', fields.cooling);
  return q.toString();
}

/** "+14 %", "−5 %"; a miss below half a per cent is still a miss, so it keeps its digit. */
export function offText(pct: number): string {
  const a = Math.abs(pct), n = a >= 9.95 ? a.toFixed(0) : a.toFixed(1).replace(/\.0$/, '');
  return `${pct < 0 ? '−' : '+'}${Number(n) === 0 && a > 0 ? '<0.1' : n} %`;
}
export const seconds = (s: number, t: T): string => (s >= 120 ? t('nearest.minutes', { n: figure(s / 60) }) : t('nearest.seconds', { n: figure(s) }));
/** What is missing, in one line: "voltage +16 %, mass +9 %". */
export function missingText(m: NearMotor, t: T): string {
  return m.missing.map((x) => {
    const what = t(`nearest.what.${x.what}`);
    if (x.what === 'short_time') return x.unknown ? t('nearest.lastsUnknown') : t('nearest.onlyFor', { time: seconds(x.seconds ?? 0, t) });
    if (x.is) return `${what}: ${t(`nearest.cooling.${COOLING_WORDS.has(x.is) ? x.is : 'other'}`)}`;
    return x.unknown ? t('nearest.unknown', { what }) : `${what} ${offText(x.off_pct ?? 0)}`;
  }).join(', ');
}
const COOLING_WORDS = new Set(['air', 'liquid', 'robotics']);
export const isMissing = (m: NearMotor, what: Missing['what']): boolean => m.missing.some((x) => x.what === what && !x.unknown);
export const value = (v: number | null | undefined, digits?: number): string => (typeof v !== 'number' ? '–' : digits === undefined ? figure(v) : v.toFixed(digits));
