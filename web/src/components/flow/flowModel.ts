// What the page "Flow and heat (CFD)" knows without drawing it: the shapes of the answers of routes/flow.py and the rules that turn them into rows.  Pure: node tests it.

export type Num = number | null;
export type Basis = 'given' | 'measured' | 'published' | 'calculated' | 'app_estimate' | 'assumed';
export const BASES: readonly Basis[] = ['given', 'measured', 'published', 'calculated', 'app_estimate', 'assumed'];
export const CASES = ['gap'] as const;                       // the others come with their reference case (settings.CASES of the server)
export const FINENESS = ['coarse', 'medium', 'fine'] as const;
export type FlowCase = (typeof CASES)[number];
export type Fineness = (typeof FINENESS)[number];

export interface Settings { case: FlowCase; air_speed_ms: number; air_temp_c: number; rpm: number; fineness: Fineness; coupled: boolean }
export interface Problem { field: string; code: string; text: string; values?: Record<string, unknown> }
export interface Today {
  duty?: string | null; rpm: Num; current_a: Num; torque_nm: Num; loss_w: Num; air_speed_ms: Num; air_temp_c: Num; computed_at?: string | null; stale?: boolean | null;
  losses: { part: string; watts: number; source: 'em' | 'formula' }[];
  temperatures: { part: string; max_c: Num; mean_c: Num }[];
}
export interface Engine { connected: boolean; kind?: string | null; why?: string | null; last_seen?: Num; cases: string[]; fineness: string[]; coupled: boolean; cpus?: Num; memory_gb?: Num }
export interface Expected { minutes: number; memory_gb: Num; cpus: Num; cells: Num; basis: 'same_motor' | 'other_motor'; runs: number }
export interface Row { id: string; kind: string; title: string; subtitle?: string; created_at: string; duty: string | null; fineness?: string | null; coupled: boolean; verdict: Verdict; views: number; outdated: boolean | null }
export type Verdict = 'passed' | 'unproved' | 'preview' | 'failed' | 'unchecked' | 'unfinished';
/** What of a motor nobody has compared before: a length in clearances outside of the compared ones, slots and poles, or words of the solver. */
export interface NotCompared { key: string; value?: number; low?: number; high?: number; shown?: string; slots?: number; poles?: number; flow?: number; checked?: [number, number][]; text?: string }
export interface Hint { code: string; parts?: NotCompared[]; poles?: number; flow?: number }
export interface Condition { id: string; text: string; value: Num; unit: string }
export interface MeshRow { name: string; role: string; cells: number; layers: number; value: number; unit: string; heat_balance_pct: Num; mass_balance_pct: Num; heat_halves_pct: Num; torque_pct: Num; viscous_number: Num; y_plus: Num; y_plus_sides: Num;
  /** of the air around a whole motor; the rows of its gap have ``stream_pct`` instead of the first ones */
  layers_pct?: Num; part_balance_pct?: Num; swing_pct?: Num; thrust_pct?: Num; slots_g_s?: Num; stream_pct?: Num }
/** The meshes in the tables they belong to: the air around a whole motor (known by its wall layers), and gap and slot mouths. */
export const meshTables = (rows: readonly MeshRow[]): { around: MeshRow[]; inside: MeshRow[] } => { const out = (m: MeshRow): boolean => m.layers_pct !== undefined; return { around: rows.filter(out), inside: rows.filter((m) => !out(m)) }; };
export interface Run { id: string; status: string; stage?: string | null; fraction?: Num; text?: string | null; passes?: Pass[]; elapsed_s?: Num; left_s?: Num; error?: string | null; settings?: Partial<Settings>; created?: Num; can_stop?: boolean; result_id?: string | null; waits_for?: string | null; waiting?: { since: Num; before: Num } | null }
export interface Plan {
  die: string; config: string; duty: string; duties: string[]; today: Today; defaults: Settings; defaults_basis: Record<string, string>; settings: Settings; problems: Problem[]; hints?: Hint[];
  engine: Engine; expected: Expected | null; limits: Record<string, [number, number]>; results: Row[]; runs: Run[]; can_delete: boolean; broken?: { id: string; why: string }[]; ahead?: Num;
}
export type Pass = Record<string, Num>;
/** One start of the rounds of losses and temperatures, with its own proof. */
export interface Start { start: string; settled: boolean; rounds: Num; steps: Num; winding_c: Num; magnet_c: Num; bearing_c: Num; in_w: Num; out_w: Num; balance_pct: Num; change_k: Num }
export interface Axis { label: string; unit: string; log?: boolean }
export interface Series { id: string; title: string; note?: string; x: Axis; y: Axis; refs?: { axis: 'x' | 'y'; value: number; label: string }[]; lines: { label: string; basis: Basis; x: number[]; y: Num[]; mark: string }[] }
export interface Table { id: string; title: string; note?: string; columns: { key: string; label: string; unit?: string; digits?: number; align?: string }[]; rows: Record<string, Num | string>[] }
export interface ViewField { key: string; label: string; unit: string; scale: string; min: number; max: number; mid?: number; digits?: number }
export interface ViewFile { file: string; bytes: number; layer?: string; on?: boolean; plain?: boolean; repeat?: { count: number; angle_deg: number } }
export interface View { id: string; title: string; note?: string; default_field?: string; fields: ViewField[]; files: ViewFile[] }
export interface Check { id?: string; name: string; value: Num; unit: string; limit: Num; at_least?: boolean; ok: boolean | null; note?: string }
export interface Result {
  id: string; kind: string; title: string; subtitle?: string; created_at: string; state: string; belongs_to: { die: string; configuration: string; duty: string };
  solver?: { name?: string; version?: string; cpus?: Num; hours?: Num; programs?: Record<string, string | string[]> } | null; settings?: Partial<Settings> | null; run?: { stage?: string; line?: string; history?: { x: Axis; lines: { label: string; unit: string; x: number[]; y: Num[] }[] } | null } | null;
  inputs: { name: string; value: Num | string; unit: string; basis: Basis; source?: string; unc?: Num }[];
  method: { equations?: string; turbulence?: string; mesh?: string; time_step?: string; averaging?: string; left_out?: string[] } | null;
  checks: Check[]; views: View[]; sources: { id: string; text: string; url?: string | null }[];
  headline: { name: string; value: Num; unit: string; unc?: Num; low?: Num; high?: Num; note?: string }[]; statements: string[]; tables: Table[]; series: Series[];
  heat_paths: null | { nodes: { id: string; label: string; temperature_c?: { mean: Num; max: Num } }[]; links: { from: string; to: string; watts: Num; how: string; basis: Basis; app_watts?: Num }[]; balance: { in_w: Num; out_w: Num; open_pct: Num }; note?: string };
  losses: { id: string; label: string; part: string; watts: Num; basis: Basis; source?: string; where: string; counted: boolean; note?: string }[];
  limits: { part: string; what: string; value: Num; limit: Num; unit: string; ok: boolean | null; note?: string }[];
  coupling: null | { held?: string; start?: string; settled?: boolean; limit_k?: Num; passes?: Pass[]; starts?: Start[] };
  compare: null | { title: string; note?: string; rows: { name: string; unit: string; calculated: Num; unc?: Num; app_estimate?: Num; measured?: Num; digits?: number; note?: string }[] };
  mesh_study: null | { quantity: string; unit: string; levels: { cells: number; value: number }[]; extrapolated?: Num; unc_pct: Num };
  meshes: MeshRow[] | null; conditions: Condition[]; scope?: { poles?: Num; poles_in_flow?: Num } | null;
  temperatures: { part: string; mean_c: Num; max_c: Num; unc: Num; low_c?: Num; high_c?: Num; max_low_c?: Num; max_high_c?: Num; formulas_mean_c?: Num; formulas_max_c?: Num; from: string }[];
  verdict: { status: Verdict; usable: boolean; failed: string[]; missing: string[]; judged: number; open: number; preview: Num; not_compared: NotCompared[] }; withheld?: string[];
  today: Today | null; outdated: boolean | null; bytes: number;
}

/** What the solver watched while it ran (heat of the surfaces and of the stream over the turns) as a curve like the others: the eye sees whether it has settled. */
export const settling = (r: Pick<Result, 'run'>): Series | null => {
  const h = r.run?.history, unit = h?.lines?.[0]?.unit;
  return h && unit ? { id: 'settling', title: 'Did it settle', x: h.x, y: { label: 'Heat per kelvin', unit }, lines: h.lines.filter((l) => l.unit === unit).map((l) => ({ ...l, basis: 'calculated', mark: 'line' })) } : null;
};

// ── numbers and words ──

/** A number with `digits` significant digits, never in the 1e-7 form in the range people read. */
export function fmt(v: unknown, digits = 3): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '–';
  const a = Math.abs(v);
  if (a < 1e-9) return '0';                                  // a balance that closes to the last bit, no quantity of this page is that small
  if (a >= 10 ** digits) return String(Math.round(v));
  if (a < 1e-4) return v.toExponential(1);
  return String(Number(v.toPrecision(digits)));
}
/** Fixed digits after the point where the result asks for them. */
export const fixed = (v: unknown, digits?: number): string => (typeof v === 'number' && Number.isFinite(v) ? (digits === undefined ? fmt(v) : v.toFixed(Math.max(0, Math.min(6, digits)))) : typeof v === 'string' ? v : '–');
export const unitText = (u?: string): string => (u ?? '').replace('W/m2', 'W/m²').replace('m2', 'm²').replace('/(m² K)', '/(m²·K)').replace(/^C$/, '°C');
export const slug = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
/** A line of the solver taken apart: its words (key of the translation, every number is an `n`, so is a row like 8560 / 26032) and its numbers in their order; a minus counts where a number begins, not in 1-2. */
export const spoken = (s: string): { key: string; numbers: string[] } => {
  const numbers: string[] = [];
  return { key: slug(s.replace(/-?\d+(?:\.\d+)?(?: \/ \d+(?:\.\d+)?)*/g, (x, at: number) => { numbers.push(x.replace(/^-/, at === 0 || ' ('.includes(s[at - 1]) ? '\u2212' : '')); return ' n '; })), numbers };
};
/** Where the words are: of a line by its key, of a name; undefined = there are none. */
export interface Words { line: (key: string, numbers: string[]) => string | undefined; name: (text: string) => string | undefined }
/** A text of the solver in the words of the page.  A note of several pieces ("..; ..; ..") and a piece with the name of a part in front of it ("Rotor: ..") or in brackets behind it ("... (Rotor)") are put
 *  together, but only when there are words for all of it: never half a translation. */
export const sentence = (text: string, w: Words): string | undefined => {
  const plain = (s: string): string | undefined => { const { key, numbers } = spoken(s); return w.line(key, numbers); };
  const piece = (s: string): string | undefined => {
    const all = plain(s), front = /^([A-Z][^:;()]*): (.+)$/.exec(s), behind = /^(.+) \(([A-Z][^()]*)\)$/.exec(s);
    if (all !== undefined || !(front || behind)) return all;
    const name = w.name(front ? front[1] : behind![2]), rest = plain(front ? front[2] : behind![1]);
    return name === undefined || rest === undefined ? undefined : front ? `${name}: ${rest}` : `${rest} (${name})`;
  };
  const one = piece(text);
  if (one !== undefined || !text.includes('; ')) return one;
  const all = text.split('; ').map(piece);
  if (all.some((p) => p === undefined)) return undefined;
  return (all as string[]).map((p) => (/[.\u3002]$/.test(p) ? p : `${p}${/[\u4e00-\u9fff]/.test(p) ? '\u3002' : '.'}`)).join(' ').replace(/\u3002 /g, '\u3002');
};
export function span(seconds: number): { unit: 's' | 'min' | 'h'; value: string } {
  if (seconds < 90) return { unit: 's', value: String(Math.max(1, Math.round(seconds))) };
  if (seconds < 5400) return { unit: 'min', value: String(Math.round(seconds / 60)) };
  return { unit: 'h', value: (seconds / 3600).toFixed(1) };
}
/** A moment: the text of a result file, or the server's clock in seconds. */
export function when(at: string | number | null | undefined, lang: string): string {
  const d = at ? new Date(typeof at === 'number' ? 1000 * at : at) : null;
  return !d || Number.isNaN(d.getTime()) ? '–' : d.toLocaleString(lang, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
/** The hour of a moment of today; of another day with its date. */
export function hour(at: number | null | undefined, lang: string, now = new Date()): string {
  const d = new Date(1000 * (at ?? NaN));
  return d.toDateString() === now.toDateString() ? d.toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }) : when(at, lang);
}
/** The day of a stored value, for the head of its column; the year only when it is another one. */
export function day(at: string | number | null | undefined, lang: string, now = new Date()): string | null {
  const d = at ? new Date(typeof at === 'number' ? 1000 * at : at) : null;
  return !d || Number.isNaN(d.getTime()) ? null : d.toLocaleDateString(lang, { day: 'numeric', month: 'short', ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) });
}
/** What was typed in a number field: a number, or the text itself, so that the server can say what is wrong with it. */
export function typed(text: string): number | string { const s = text.trim().replace(',', '.'); return s !== '' && Number.isFinite(Number(s)) ? Number(s) : text; }

// ── what is shown ──

export const LIVE = ['queued', 'running', 'stopping'];
export const live = (r: Run | null | undefined): boolean => !!r && LIVE.includes(r.status);

/** From a result down to what is only a look: the order in which they are opened. */
const WORTH: readonly Verdict[] = ['passed', 'unproved', 'preview'];
/** The result to open: the one asked for, else the best at this duty (a result before a motor nobody compared, that before a preview; the newest of each), else the best, else the newest. */
export function pick(rows: readonly Row[], wanted: string | null, duty: string): string | null {
  if (wanted && rows.some((r) => r.id === wanted)) return wanted;
  const best = (of: readonly Row[]): Row | undefined => WORTH.map((w) => of.find((r) => r.verdict === w)).find((r) => r);
  return (best(rows.filter((r) => r.duty === duty)) ?? best(rows) ?? rows[0])?.id ?? null;
}

/** What only the changed settings are: the rest stays with the duty, so a changed duty is followed. */
export function changed(settings: Settings, base: Settings): Partial<Settings> {
  return Object.fromEntries(Object.entries(settings).filter(([k, v]) => v !== base[k as keyof Settings])) as Partial<Settings>;
}

export interface PointChange { key: 'rpm' | 'air_temp_c' | 'air_speed_ms'; then: number; now: number }
/** Speed and air of the result against those of the point today: a result made for another point must not stand beside today's numbers as if it were the same. */
export function pointChanges(r: Pick<Result, 'settings' | 'inputs'>, today: Today | null): PointChange[] {
  if (!today) return [];
  const input = (name: string): number | undefined => { const v = r.inputs.find((i) => i.name === name && (i.basis === 'given' || i.basis === 'app_estimate'))?.value; return typeof v === 'number' ? v : undefined; };
  const then: Record<PointChange['key'], number | undefined | null> = { rpm: r.settings?.rpm ?? input('Speed'), air_temp_c: r.settings?.air_temp_c ?? input('Air coming in'), air_speed_ms: r.settings?.air_speed_ms };
  const allowed = { rpm: (n: number): number => 0.005 * Math.abs(n), air_temp_c: (): number => 0.5, air_speed_ms: (n: number): number => 0.02 * Math.abs(n) };
  return (['rpm', 'air_temp_c', 'air_speed_ms'] as const).flatMap((key) => {
    const a = then[key], b = today[key];
    return typeof a === 'number' && typeof b === 'number' && Math.abs(a - b) > allowed[key](b) ? [{ key, then: a, now: b }] : [];
  });
}

export interface TempRow { part: string; is: 'max' | 'mean'; flow: Num; less: Num; more: Num; formulas: Num; diff: Num; stored: Num }
/** Lines of the comparison that are temperatures: what the same losses give in the same map with today's formulas.  They stand in the table of temperatures, everything else (`rest`) in its own card. */
const SAME_LOSSES: Record<string, string> = { 'Winding, mean': 'winding', 'Magnets, mean': 'magnet' };
export function byFormulas(c: Result['compare']): { at: Record<string, number>; rest: NonNullable<Result['compare']>['rows'] } {
  const rows = c?.rows ?? [], mine = (x: (typeof rows)[number]): boolean => x.unit === 'C' && x.name in SAME_LOSSES && typeof x.app_estimate === 'number';
  return { at: Object.fromEntries(rows.filter(mine).map((x) => [SAME_LOSSES[x.name], x.app_estimate as number])), rest: rows.filter((x) => !mine(x)) };
}
export const PARTS = ['winding', 'magnet', 'stator', 'rotor', 'housing', 'bearing', 'shaft'] as const;
/** The parts of the application's motor that turn, by their keys. */
export const turning = (key: string): boolean => /^(rotor|magnet|shaft|sleeve)/.test(key);
/** Radii and heights between which points lie, given flat (x, y, z, x, …) or one by one; null without any. */
export function extentOf(sets: readonly (ArrayLike<number> | readonly (readonly number[])[])[]): { r0: number; r1: number; z0: number; z1: number } | null {
  let r0 = Infinity, r1 = 0, z0 = Infinity, z1 = -Infinity;
  const see = (x: number, y: number, z: number): void => { const r = Math.hypot(x, y); r0 = Math.min(r0, r); r1 = Math.max(r1, r); z0 = Math.min(z0, z); z1 = Math.max(z1, z); };
  for (const v of sets) if (Array.isArray(v[0])) for (const q of v as number[][]) see(q[0], q[1], q[2]); else for (let i = 0, f = v as ArrayLike<number>; i + 2 < f.length; i += 3) see(f[i], f[i + 1], f[i + 2]);
  return z0 <= z1 ? { r0, r1, z0, z1 } : null;
}
/** One row for the highest and one for the mean temperature of a part, so that nobody takes the one for the other: what the run gives, what today's formulas give for the SAME losses, the
 *  difference of these two, and what the application has stored (another day, other losses: beside it, without a difference).  Of a part that the run says nothing about the highest is
 *  enough.  Older results have the formulas for two means only, in their comparison (`formulas`).  `less` and `more`: kelvin below and above the number that is SHOWN; the range of the mean is not that of the hottest place. */
export function temperatureRows(run: Result['temperatures'], formulas: Record<string, number>, today: Today | null): TempRow[] {
  const names = [...new Set([...run.map((t) => t.part), ...(today?.temperatures ?? []).map((t) => t.part)])], at = (p: string): number => { const i = (PARTS as readonly string[]).indexOf(p); return i < 0 ? 99 : i; };
  const num = (v: Num | undefined): Num => (typeof v === 'number' ? v : null);
  return names.sort((a, b) => at(a) - at(b)).flatMap((part) => {
    const f = run.find((t) => t.part === part), d = today?.temperatures.find((t) => t.part === part);
    const row = (is: 'max' | 'mean', v: Num, low: Num, high: Num, same: Num, stored: Num): TempRow => ({ part, is, flow: v, less: v !== null && low !== null ? Math.abs(v - low) : null, more: v !== null && high !== null ? Math.abs(high - v) : null,
      formulas: v === null ? null : same, diff: v !== null && same !== null ? v - same : null, stored });
    const rows = [row('max', num(f?.max_c), num(f?.max_low_c), num(f?.max_high_c), num(f?.formulas_max_c), num(d?.max_c)), row('mean', num(f?.mean_c), num(f?.low_c), num(f?.high_c), num(f?.formulas_mean_c) ?? num(formulas[part]), num(d?.mean_c))].filter((x) => x.flow !== null || x.stored !== null);
    return rows.some((x) => x.flow !== null) ? rows : rows.slice(0, 1);
  });
}

/** What the answer moves by between the two finest meshes, in per cent of it; not an uncertainty, only that. */
export function meshStep(m: Result['mesh_study']): Num {
  const [a, b] = [...(m?.levels ?? [])].sort((x, y) => x.cells - y.cells).slice(-2);
  return a && b && b.value !== 0 ? 100 * Math.abs((b.value - a.value) / b.value) : null;
}

export interface LossRow { part: string; watts: Num; source: 'flow' | 'flow_input' | 'em' | 'formula' | 'assumed' | 'measured'; label?: string; note?: string; counted: boolean }
/** Every loss by part.  A coupled run brings the whole list, and its counted lines are the heat of its balance.  A run of the flow alone knows only the friction of the air: the list is the
 *  application's, and what the run found stands beside it, not in the sum. */
export function lossRows(run: Result['losses'], today: Today | null): LossRow[] {
  const whole = run.some((l) => l.counted && l.source === 'em');
  const own = run.map((l): LossRow => ({ part: l.part, watts: l.watts, label: l.label, note: l.note || undefined, counted: whole && l.counted,
    source: l.source === 'em' ? 'em' : l.basis === 'calculated' ? 'flow' : l.basis === 'app_estimate' ? 'formula' : l.basis === 'assumed' ? 'assumed' : l.basis === 'measured' ? 'measured' : 'flow_input' }));
  const rest = whole ? [] : (today?.losses ?? []).map((l): LossRow => ({ part: l.part, watts: l.watts, source: l.source, counted: true }));
  return [...own.filter((l) => l.counted), ...rest, ...own.filter((l) => !l.counted)];
}
/** The columns of the table of rounds: the known ones in their order, then whatever else the solver sent. */
export function passColumns(passes: readonly Pass[]): string[] {
  const known = ['n', 'loss_w', 'copper_w', 'sheet_w', 'magnet_w', 'air_w', 'bearing_w', 'winding_c', 'magnet_c', 'housing_c', 'bearing_c', 'torque_nm', 'current_a', 'change_k'], have = new Set(passes.flatMap((p) => Object.keys(p).filter((k) => p[k] !== null)));
  return [...known.filter((k) => have.has(k)), ...[...have].filter((k) => !known.includes(k))];
}

// ── cuts ──

export type SectionKind = 'x' | 'y' | 'z' | 'free';
export interface SectionDef { id: string; kind: SectionKind; pos: number; turn: number; tilt: number; on: boolean; away: boolean }
export interface Reach { r: number; z0: number; z1: number }
export const startSections = (reach: Reach): SectionDef[] => [{ id: 's1', kind: 'z', pos: (reach.z0 + reach.z1) / 2, turn: 0, tilt: 0, on: true, away: false }];
export function planeOf(s: SectionDef): { n: [number, number, number]; d: number } {
  if (s.kind === 'x') return { n: [1, 0, 0], d: s.pos };
  if (s.kind === 'y') return { n: [0, 1, 0], d: s.pos };
  if (s.kind === 'z') return { n: [0, 0, 1], d: s.pos };
  const a = s.turn * Math.PI / 180, b = s.tilt * Math.PI / 180;
  return { n: [Math.cos(b) * Math.cos(a), Math.cos(b) * Math.sin(a), Math.sin(b)], d: s.pos };
}
export const travel = (kind: SectionKind, reach: Reach): [number, number] => (kind === 'z' ? [reach.z0, reach.z1] : [-reach.r, reach.r]);
export function readSections(raw: unknown): SectionDef[] | null {
  if (!Array.isArray(raw) || raw.length > 6) return null;
  const n = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
  const ok = raw.filter((s): s is SectionDef => !!s && typeof s.id === 'string' && ['x', 'y', 'z', 'free'].includes(s.kind) && n(s.pos) && n(s.turn) && n(s.tilt) && typeof s.on === 'boolean' && typeof s.away === 'boolean');
  return ok.length === raw.length ? ok : null;
}

/** Every quantity of the pictures once, with the range of the view that shows it. */
export function fieldsOf(views: readonly View[]): ViewField[] {
  const out = new Map<string, ViewField>();
  // one name in two pictures with two meanings (air and part temperature): both names
  for (const v of views) for (const f of v.fields) { const had = out.get(f.key); out.set(f.key, had ? { ...had, label: had.label.split(' / ').includes(f.label) ? had.label : `${had.label} / ${f.label}`, min: Math.min(had.min, f.min), max: Math.max(had.max, f.max) } : f); }
  return [...out.values()];
}
/** The range of the colours; a quantity with a sign keeps its middle (0 or what the result names) in the middle of the colours. */
export function colourRange(range: [number, number], f: Pick<ViewField, 'scale' | 'mid'>): [number, number] {
  if (f.scale !== 'diverging') return range;
  const m = f.mid ?? 0, d = Math.max(Math.abs(range[0] - m), Math.abs(range[1] - m)) || 1;
  return [m - d, m + d];
}
