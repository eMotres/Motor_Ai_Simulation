// The specification beside the computed values of the project's motors (GET /api/projects/{id}/motors, staff only): what the table
// "Motors & results" shows for each cell.  The verdicts are the server's (development/requirement_check.py, the report's own rules);
// nothing is judged here.  Pure helpers, no React.
import { activityForMotor, etaClock, type ActivityClock, type ActivityRow, defaultClock } from './projectActivity.ts';
import type { ProjectMotor } from './types';

export type CellState = 'met' | 'not_met' | 'not_computed' | 'open';
export interface RequirementRow { id: string; group: 'points' | 'supply' | 'thermal'; kind: string; op: 'ge' | 'le' | 'lt'; required: number | null; unit: string; vars: { point?: string; rpm?: number } }
export interface RequirementCell { state: CellState; value?: number; delta?: number; delta_unit?: '%' | 'abs'; duty?: string; note?: string; reason?: string; limit_c?: number }
export interface MotorCheck { cells: Record<string, RequirementCell>; met: number; not_met: number; not_computed: number; mass_kg: number | null; diameter_mm?: number | null; stack_mm?: number | null }
export interface ProjectRequirements { source: string; rows: RequirementRow[] }
type T = (key: string, o?: Record<string, unknown>) => string;

export const GROUPS = ['points', 'supply', 'thermal'] as const;

/** A number for the table: enough digits to tell two motors apart, never more than the figure carries. */
export function figure(v: number): string {
  const a = Math.abs(v);
  const digits = a >= 1000 ? 0 : a >= 100 ? 1 : a >= 10 ? 1 : 2;
  const s = v.toFixed(digits);
  return digits ? s.replace(/\.?0+$/, '') : s;
}
export const withUnit = (v: number, unit: string): string => (unit ? `${figure(v)} ${unit}` : figure(v));

export function requirementLabel(row: RequirementRow, t: T): string {
  return t(`requirements.kind.${row.kind}`, { point: row.vars.point ?? '', rpm: row.vars.rpm === undefined ? '' : String(Math.round(row.vars.rpm)) });
}
export function requiredText(row: RequirementRow, t: T): string {
  return row.required === null ? t('requirements.notGiven') : `${row.op === 'ge' ? '≥' : row.op === 'lt' ? '<' : '≤'} ${withUnit(row.required, row.unit)}`;
}
/** By how much: "+6 %", "−1.1" (points of a value that is a percentage itself).  Nothing where a difference says nothing. */
export function deltaText(cell: RequirementCell): string {
  if (typeof cell.delta !== 'number' || !Number.isFinite(cell.delta)) return '';
  const a = Math.abs(cell.delta), pct = cell.delta_unit !== 'abs';
  const n = pct ? (a >= 10 ? a.toFixed(0) : figure(Number(a.toFixed(1)))) : figure(a);
  if (Number(n) === 0) return cell.state === 'not_met' ? `${cell.delta < 0 ? '−' : '+'}<${pct ? '0.1 %' : '0.01'}` : '';
  return `${cell.delta < 0 ? '−' : '+'}${n}${pct ? ' %' : ''}`;
}
/** Everything a cell has to say beyond its figure, for its tooltip. */
export function cellTip(cell: RequirementCell, t: T): string {
  const parts = [cell.duty ? t('requirements.duty', { duty: cell.duty }) : '', cell.limit_c !== undefined ? t('requirements.limit', { limit: figure(cell.limit_c) }) : '',
    cell.note ? t(`requirements.note.${cell.note}`) : '', cell.reason ? t(`requirements.reason.${cell.reason}`) : ''];
  return parts.filter(Boolean).join(' ');
}

const mass = (m: ProjectMotor): number => m.requirements?.mass_kg ?? Number.POSITIVE_INFINITY;
/** The best motor first: the most requirements met, then the fewest not met, then the lightest; a tie keeps the project's order.  (A motor
 *  nobody computed yet has nothing "not met" either: that count alone would put it first.) */
export function bestFirst(motors: ProjectMotor[]): ProjectMotor[] {
  const n = (v: number | undefined) => v ?? Number.POSITIVE_INFINITY;
  const by = (a: number, b: number) => (a === b ? 0 : a < b ? -1 : 1);
  return motors.map((m, i) => ({ m, i })).sort((a, b) => by(-(a.m.requirements?.met ?? -1), -(b.m.requirements?.met ?? -1))
    || by(n(a.m.requirements?.not_met), n(b.m.requirements?.not_met)) || by(mass(a.m), mass(b.m)) || a.i - b.i).map((x) => x.m);
}

/** The motors of the table: the linked variants (history snapshots are not motors one can choose). */
export const checkedMotors = (motors: ProjectMotor[]): ProjectMotor[] => bestFirst(motors.filter((m) => m.kind !== 'history'));

export interface MotorVerdict { tone: 'good' | 'bad' | 'open'; text: string }
/** The chip beside a motor's name.  "Met" is said only when nothing is missing. */
export function verdict(check: MotorCheck | null | undefined, running: boolean, t: T): MotorVerdict {
  if (!check) return { tone: 'open', text: t('requirements.notChecked') };
  const total = check.met + check.not_met + check.not_computed;
  const rest = check.not_computed ? t(running ? 'requirements.running' : 'requirements.missing', { count: check.not_computed }) : '';
  if (check.not_met) return { tone: 'bad', text: [t('requirements.notMet', { count: check.not_met }), rest].filter(Boolean).join(', ') };
  if (!check.not_computed) return { tone: 'good', text: t('requirements.allMet', { total }) };
  return { tone: 'open', text: [t('requirements.metOf', { met: check.met, total }), rest].join(', ') };
}

/** A value that is being computed now: when it is expected ("~19:00"), "" without an estimate, null when nothing runs for this motor. */
export function awaited(rows: ActivityRow[], motor: ProjectMotor, nowMs: number, clock: ActivityClock = defaultClock): string | null {
  const mine = activityForMotor(rows, motor);
  if (!mine.length) return null;
  const last = mine.map((r) => r.eta?.expected_finish ?? '').filter(Boolean).sort().pop();
  return etaClock(last, nowMs, clock) ?? '';
}

/** "80 mm · 15 mm long · 0.58 kg" */
export function motorSize(m: ProjectMotor, t: T): string {
  const { mass_kg: kg, diameter_mm: od, stack_mm: long } = m.requirements ?? {};
  return [od ? `${figure(od)} mm` : '', long ? t('requirements.long', { mm: figure(long) }) : '', typeof kg === 'number' ? `${figure(kg)} kg` : ''].filter(Boolean).join(' · ');
}
