// What the 3-D Simulation page shows and asks, without React and without fetch (tests: __tests__/run3dModel.test.mjs).
import { waveSpectrum, type Spectrum } from '../../lib/waveSpectrum.ts';
import { DAMAGE, type FieldSteps } from '../../lib/fieldSteps.ts';
import type { SectionDef, VolumeQuantity, VolumeRange } from '../../modules/viewer3d';

export interface Region { id: number; name: string; kind: string; material?: string; phase?: string }
export interface Problem { field: string; text: string; code?: string; args?: Record<string, string | number> }
export interface Change { key: string; part?: string | null; from: unknown; to: unknown; unit: string }
export interface RunRow {
  run_id: string; created_utc: string | null; finished_utc: string | null; preset: string; solve_type: string; duty: string | null; older: boolean;
  cells: number | null; states: number; wall_s: number | null; converged: boolean | null; bytes: number; changes?: Change[];
  /** the agent account that ran it; absent on a run of one's own, the only ones that can be deleted */
  ran_by?: string;
  /** the address on this site that opens this page with the motor and this run; null for a run without a motor */
  link?: string | null;
}
export interface TableRow { key: string; unit: string; value: number | null; ref: number | null; diff: number | null; diff_unit: string; notes: string[] }
/** `shaft`: power and efficiency, empty while there is no total; `left_out`: what the total does not hold (keys of `leftOut`). */
export interface Tables { main: TableRow[]; losses: TableRow[]; total: TableRow; shaft?: TableRow[]; left_out?: string[]; two_d: { missing?: string; differs?: Change[]; computed_at?: string; checked?: boolean; source?: 'run' | 'card'; end_factor?: number } }
export interface RunState { theta_deg: number; electrical_deg: number | null; current_A: Record<string, number>; fields: string[] }
export interface BearingRing { end: 'A' | 'B'; card: string | null; inner_ring_C: number; outer_ring_C: number; balls_C: number | null; holder_C: number | null; shaft_seat_C: number | null; difference_K: number }
// Above 20 K, running clearance needs checking before grease life.
export const BEARING_RINGS_APART_K = 20;
export interface RunDoc {
  run_id: string; preset: string; solve_type: string; older?: boolean; created_utc?: string; finished_utc?: string; regions: Region[]; states: RunState[]; has_coil: boolean; warnings: Array<string | { code: string; message?: string; missing_cards?: string[]; card_names?: string[]; bearing_node_off?: boolean }>;
  mesh: { kind: string; cells: number | null; unknowns: number | null }; solver: { wall_s?: number | null; peak_gb?: number | null; converged?: boolean | null; formulation?: string; error_bound?: number | null; error_meaning?: string; magnet_slices?: number | null; magnet_slice_mm?: number | null; copper_beyond_dc_in_slots_W?: number | null; copper_beyond_dc_in_end_turns_W?: number | null; taken_from_the_rotor_W?: Record<string, number> | null; end_turns_up_to_harmonic?: number | null; shaft_conductivity_S_m?: number | null; shaft_conductivity_of_the_card?: boolean | null; sleeve_conductivity_S_m?: number | null; thin_iron?: { asked: number; across?: number; at_mm?: number; few?: number } | null; settled?: { passes?: number | null; current_A_rms?: number | null; coil_temp_c?: number | null; magnet_temp_c?: number | null; bearing_temp_c?: number | null } | null };
  series: Record<string, number[]>; tables: Tables; inputs?: { [key: string]: unknown; current_A_rms?: number | null; coil_temp_c?: number | null; magnet_temp_c?: number | null; bearing_temp_c?: number | null }; symmetry: { sector_deg: number; half_length: boolean };
  thermal?: { bearing_rings?: unknown; field?: { cooling?: { bearing_node?: { ends?: unknown } } }; losses_W?: Record<string, unknown>; passes?: number | null; heat_balance?: { heat_not_in_the_thermal_model_W?: Record<string, unknown> | null } | null } | null;
}
export type Settings = Record<string, string | number | boolean>;
/** The mesh of these settings, built without a solve. */
export interface ThinIron { asked: number; places: number; across?: number; at_mm?: number; thinnest_mm?: number; few?: number }
export interface MeshDoc {
  run_id: string; regions: Region[]; symmetry: { sector_deg: number; half_length: boolean }; has_coil: boolean; warnings?: string[];
  mesh: { kind: string; cells: number; points: number; unknowns: number | null; levels_mm?: number[]; gap_rows?: number | null }; solver?: { thin_iron?: ThinIron };
}
/** Settings that were typed, with the motor they were typed for ("die\nconfiguration"): lengths of one motor do not fit another. */
export interface KeptSettings { of: string; s: Settings }
export function keptSettings(raw: unknown): KeptSettings | null {
  const k = raw as KeptSettings | null; if (!k || typeof k !== 'object' || typeof k.of !== 'string' || !k.s || typeof k.s !== 'object' || Array.isArray(k.s)) return null;
  return Object.values(k.s).every((v) => ['string', 'number', 'boolean'].includes(typeof v)) ? { of: k.of, s: k.s } : null;
}
/** What stands on Mesh > 3D; everything else stands on the calculation page. */
export const MESH_KEYS = ['symmetry', 'element_order', 'h_gap_mm', 'h_solid_mm', 'n_thin', 'h_end_mm', 'h_stack_mm', 'h_winding_mm', 'layers_stack', 'layers_end', 'layers_air', 'air_radial', 'air_axial'] as const;
type Choice = 'quick' | 'final';
/** In what the two presets differ: the number of rotor angles (owner 2026-12-28: one mesh for both). */
const apart = (p: Plan): string[] => Object.keys(p.presets.quick).filter((k) => p.presets.quick[k] !== p.presets.final[k]);
/** The preset in work by what makes it one; sizes typed on Mesh > 3D do not change that.  Null: another number of angles was typed. */
export const choiceOf = (p: Plan): Choice | null => (['quick', 'final'] as const).find((c) => apart(p).every((k) => p.settings[k] === p.presets[c][k])) ?? null;
/** The other preset, and what was typed for the rest stays. */
export const withChoice = (p: Plan, c: Choice): Settings => ({ ...p.settings, ...Object.fromEntries(apart(p).map((k) => [k, p.presets[c][k]])) });
const standard = (p: Plan): Settings => Object.fromEntries(MESH_KEYS.filter((k) => k in p.presets.quick).map((k) => [k, p.presets.quick[k]]));
export const isStandardMesh = (p: Plan): boolean => Object.entries(standard(p)).every(([k, v]) => p.settings[k] === v);
export const withStandardMesh = (p: Plan): Settings => ({ ...p.settings, ...standard(p) });
/** Settings that are those of a preset are kept as that preset, so that they follow the motor. */
export const presetIn = (p: Plan, s: Settings): Choice | null => (['quick', 'final'] as const).find((c) => Object.entries(p.presets[c]).every(([k, v]) => s[k] === v)) ?? null;
export const settingsOf = (k: KeptSettings | null, motor: string): Settings | null => (k && k.of === motor ? k.s : null);
export interface Estimate { cells: number; unknowns: number; states: number; seconds: number | null; memory_gb: number | null; basis: { from: string; cells: number; seconds: number; gb: number | null; threads: number | null } | null; memory_basis: string | null; daxis_s?: number }
export interface Capabilities { name: string; solve_types: string[]; coil_models: string[]; element_orders: number[]; symmetries: string[]; unused: Record<string, string[]> }
export interface Inputs {
  die?: string; config?: string; duty?: string; current_A_rms?: number; winding_A_rms?: number; gamma_deg?: number; rpm?: number; coil_temp_c?: number; magnet_temp_c?: number; daxis_deg?: number;
  connection?: string; star_delta?: string; mode?: string; drive?: string; materials: Record<string, string>; stack_mm?: number;
  /** typed on the 2-D side: which phase lies in which slot, and a number of layers other than one */
  layout?: string; layers?: number;
}
export interface Plan {
  inputs: Inputs; settings: Settings; preset: string; presets: Record<'quick' | 'final', Settings>; capabilities: Capabilities; limits: { cells: number; memory_gb: number; process_gb?: number; hours: number };
  estimate: Estimate | null; problems: Problem[]; machine: { od_mm: number; gap_mm: number; gap_radius_mm: number; sector_deg: number; stack_mm: number }; runs: RunRow[]; two_d: { missing?: string; computed_at?: string }; coupledLimits?: Record<string, unknown>; coupledCooling?: Record<string, unknown>;
}
export type HeatingMode = 'off' | 'steady' | 'continuous';
export interface CoupledAnswer { current_A: number | null; winding_C: number | null; magnet_C: number | null; bearing_C: number | null; passes: number | null; excluded_heat_W: Record<string, number | null>; losses_W: Record<string, number | null> }
export const COUPLED_LOSS_KEYS = ['copper_dc_slot', 'copper_ac_slot', 'copper_dc_end', 'copper_ac_end', 'stator_iron', 'rotor_iron', 'magnets', 'shaft', 'sleeve', 'bolts', 'covers', 'bearing', 'air'] as const;
export interface Progress { status: 'idle' | 'queued' | 'running' | 'done' | 'error' | 'cancelled' | 'unknown'; run_id: string; stage: string; fraction: number; text: string; elapsed_s: number; left_s?: number | null; error: string | null; die: string | null; config: string | null; memory_gb: number | null; after_another?: boolean; pass?: number | null; passes?: number | null; temperatures_C?: Record<string, number> }
/** What a queued run says: it waits for its turn, or for the 3-D run in work on the server, somebody else's perhaps: there is one at a time. */
export const waitsFor = (p: Progress): string => (p.after_another ? 'progress.afterAnother' : 'progress.queued');

// ── quantities ──
export interface QuantityDef { id: string; q: VolumeQuantity; unit: string; signed: boolean; /** bands of its own (the same as in the 2-D map), each cell with its own value */ steps?: FieldSteps }
/** The maps of the 2-D page (`EM_MENU` in simulation/fieldView.ts), in its order and no others (owner 2026-12-26: «нужно точно то что у нас есть в 2d»).  A_z has no
 *  counterpart in 3-D, the field lines are the switch "Lines".  One a run does not hold stays in the menu and says that it was not calculated. */
export const QUANTITIES: readonly QuantityDef[] = [
  { id: 'Bmag', q: { field: 'B', part: 'mag', coil: 'coil_B' }, unit: 'T', signed: false },
  { id: 'J', q: { field: 'coil_J', part: 'value' }, unit: 'A/m²', signed: true },
  { id: 'Jeddy', q: { field: 'J', part: 'mag', coil: 'coil_J_eddy' }, unit: 'A/m²', signed: false },
  { id: 'Loss', q: { field: 'loss', part: 'value', coil: 'coil_p' }, unit: 'W/m³', signed: false },
  { id: 'Demag', q: { field: 'br_left_pct', part: 'value' }, unit: '% Br', signed: false, steps: DAMAGE },
];
export const quantityOf = (id: string): QuantityDef => QUANTITIES.find((x) => x.id === id) ?? QUANTITIES[0];
const fieldsOf = (d: QuantityDef): string[] => (d.q.coil ? [d.q.field, d.q.coil] : [d.q.field]);
/** Can this run show it?  The losses of the iron without those of the copper (or the other way round) are shown as they are. */
export const canShow = (d: QuantityDef, have: readonly string[]): boolean => fieldsOf(d).some((f) => have.includes(f));
/** The winding of this run has no values for the picture: `old` = the run was made before they were stored, `never` = this kind of run does not give them. */
export function windingMissing(d: QuantityDef, have: readonly string[], hasCoil: boolean): 'old' | 'never' | null {
  const f = d.q.coil ?? (d.q.field.startsWith('coil_') ? d.q.field : null); if (!hasCoil || !f || !have.length || have.includes(f)) return null;
  return have.includes('coil_B') ? 'never' : 'old';
}
/** The fields to fetch for a picture: what is painted, and a vector field for arrows and lines. */
export function fieldsNeeded(id: string, have: readonly string[], arrows: boolean, lines: boolean): string[] {
  const d = quantityOf(id), out = fieldsOf(d).filter((f) => have.includes(f));
  if ((arrows || lines) && !(d.q.field === 'B' || (d.q.field === 'J' && !lines)) && have.includes('B')) out.push('B');
  return out;
}

// ── losses as bars ──
const LOSS_PARTS: Array<[string, string[]]> = [['copper', ['loss_copper_dc_W', 'loss_copper_ac_W', 'loss_copper_circulating_W']], ['iron', ['loss_iron_stator_W', 'loss_iron_rotor_W']], ['magnets', ['loss_magnet_W']], ['shaft', ['loss_shaft_W']], ['sleeve', ['loss_sleeve_W']]];
export interface LossPart { key: string; w: number | null; more?: number; beside: number | null; rows: TableRow[]; open: string[] }
/** The table of the losses in the parts of the 2-D loss card, the largest first.  What this run did not calculate stands below, without a number: the friction of the
 *  bearings and of the air is never in a 3-D run.  `open`: rows of a part that are missing in its sum.  The 2-D number only where it is complete for the part. */
export function lossParts(rows: readonly TableRow[]): LossPart[] {
  const out = LOSS_PARTS.flatMap(([key, names]): LossPart[] => {
    const mine = rows.filter((r) => names.includes(r.key)); if (!mine.length) return [];
    const got = mine.filter((r) => r.value !== null), sum = (l: TableRow[]): number => l.reduce((a, r) => a + (r.value ?? 0), 0), ac = key === 'copper' ? sum(got.filter((r) => r.key !== 'loss_copper_dc_W')) : 0;
    return [{ key, w: got.length ? sum(got) : null, ...(ac > 0 ? { more: ac } : {}), beside: mine.every((r) => r.ref !== null) ? mine.reduce((a, r) => a + (r.ref ?? 0), 0) : null, rows: mine, open: got.length ? mine.filter((r) => r.value === null).map((r) => r.key) : [] }];
  });
  const has = out.filter((p) => p.w !== null).sort((a, b) => (b.w ?? 0) - (a.w ?? 0)), none = out.filter((p) => p.w === null);
  return has.length ? [...has, ...none, ...['bearings', 'windage'].map((key): LossPart => ({ key, w: null, beside: null, rows: [], open: [] }))] : [];
}

// ── parts ──
export const KIND_ORDER = ['stator', 'coil', 'rotor', 'magnet', 'shaft', 'sleeve', 'housing', 'other'] as const;
export function partGroups(regions: readonly Region[]): Array<{ kind: string; parts: Region[] }> {
  return KIND_ORDER.map((kind) => ({ kind, parts: regions.filter((r) => (KIND_ORDER as readonly string[]).includes(r.kind) ? r.kind === kind : kind === 'other' && r.kind !== 'air') })).filter((g) => g.parts.length > 0);
}

// ── sections ──
export type NewKind = 'x' | 'y' | 'z' | 'free' | 'cylinder' | 'sector' | 'box';
export const NEW_KINDS: readonly NewKind[] = ['x', 'y', 'z', 'free', 'cylinder', 'sector', 'box'];
export interface Reach { r: number; z0: number; z1: number }
export const MAX_SECTIONS = 8;
export function newSection(kind: NewKind, id: string, reach: Reach, gapR: number): SectionDef {
  const b = { id, on: true, cut: false };
  if (kind === 'free') return { ...b, kind, normal: [0.5, 0, 0.8660254], pos: 0 };
  if (kind === 'cylinder') return { ...b, kind, pos: gapR, flat: true };
  if (kind === 'sector') return { ...b, cut: true, kind, from: 270, to: 360 };
  if (kind === 'box') return { ...b, cut: true, kind, min: [0, -reach.r, 0], max: [reach.r, 0, reach.z1] };
  return { ...b, kind, pos: 0 };
}
/** How close the arrows stand: steps per outer radius. */
export { ARROWS_PER_RADIUS, DENSITIES, type Density } from '../../lib/bArrows.ts';
/** The field over an end face: one plane a little in front of the stack, what stands before it taken away, every other section off.  The plane is the list's own
 *  (id "face"), so choosing the other end moves it. */
export function endFace(list: readonly SectionDef[], side: 'front' | 'rear', stack: readonly [number, number], r: number): SectionDef[] {
  const gap = Math.max(0.2, 0.02 * r), front = side === 'front', plane: SectionDef = { id: 'face', kind: 'z', on: true, cut: true, flip: !front, pos: Number((front ? stack[1] + gap : stack[0] - gap).toFixed(2)) };
  return [plane, ...list.filter((s) => s.id !== 'face').slice(0, MAX_SECTIONS - 1).map((s) => ({ ...s, on: false }))];
}
/** The one section that is moved in the picture itself: a plane across the shaft that takes away what stands before it.  A plane of that kind that is already in the list is taken. */
export function pictureSection(list: readonly SectionDef[], reach: Reach, gapR: number): { list: SectionDef[]; id: string } | null {
  const old = list.find((s) => s.kind === 'z' && s.id !== 'face'); if (old) return { list: list.map((s) => (s === old ? { ...s, on: true, cut: true } as SectionDef : s)), id: old.id };
  if (list.length >= MAX_SECTIONS) return null; const s = { ...newSection('z', freeId(list), reach, gapR), cut: true } as SectionDef; return { list: [...list, s], id: s.id };
}
/** Remanence lost for good, of the whole magnet: from here a point does not hold. */
export const MAGNET_LIMIT_PCT = 2;
/** The place the line above the picture speaks of: the weakest one of a magnet, else the one with the largest value either way. */
export interface Place { value: number; p: [number, number, number]; part: number }
export function placeOf(q: QuantityDef, r: (VolumeRange & { of?: string }) | null): Place | null {
  if (!r || r.of !== q.q.field || !Number.isFinite(r.max)) return null;
  return q.steps || (q.signed && -r.min > r.max) ? { value: r.min, p: r.minAt, part: r.minReg } : { value: r.max, p: r.maxAt, part: r.maxReg };
}
/** The sections that show it: a plane across the shaft through the place, open to the front; every other one but the unrolled cylinder steps back, the end face goes.  With a full list the last one makes room. */
export function sectionsAt(list: readonly SectionDef[], p: readonly number[], reach: Reach, gapR: number): { list: SectionDef[]; id: string } {
  list = list.filter((s) => s.id !== 'face'); const got = pictureSection(list, reach, gapR) ?? { list: [...list.slice(0, -1), { ...newSection('z', list[list.length - 1].id, reach, gapR), cut: true } as SectionDef], id: list[list.length - 1].id };
  return { id: got.id, list: got.list.map((s) => (s.id === got.id ? { ...s, pos: p[2], cut: true, flip: false } as SectionDef : s.on && !('flat' in s && s.flat) ? { ...s, on: false } : s)) };
}
/** Another direction for it, in the same place of the list. */
export const PICTURE_KINDS = ['z', 'x', 'y', 'free', 'cylinder'] as const;
export const turnedInto = (s: SectionDef, kind: NewKind, reach: Reach, gapR: number): SectionDef => withMode(newSection(kind, s.id, reach, gapR), 'cut');
/** Mesh > 3D opens cut across the middle of the shaft, seen from the front: the sheet, the slots and the air gap in one face. */
export const meshSections = (reach: Reach, gapR: number): SectionDef[] => [{ ...newSection('z', 's1', reach, gapR), cut: true } as SectionDef, { ...newSection('sector', 's2', reach, gapR), on: false }];
/** Without a field there is nothing to unroll: a cylinder is shown in the machine. */
export const unflat = (list: readonly SectionDef[]): SectionDef[] => list.map((s) => (s.kind === 'cylinder' && s.flat ? { ...s, flat: false } : s));
export const freeId = (list: readonly SectionDef[]): string => { let n = 1; while (list.some((s) => s.id === `s${n}`)) n++; return `s${n}`; };
export function startSections(reach: Reach, gapR: number): SectionDef[] {
  return [newSection('sector', 's1', reach, gapR), { ...newSection('z', 's2', reach, gapR), on: false }, { ...newSection('free', 's3', reach, gapR), on: false }, newSection('cylinder', 's4', reach, gapR)];
}
/** What a section does, as one choice; the box and the sector only cut. */
export type SectionMode = 'show' | 'cut' | 'cutBack' | 'flat';
export const modesOf = (s: SectionDef): SectionMode[] => (s.kind === 'cylinder' ? ['flat', 'show', 'cut', 'cutBack'] : s.kind === 'sector' || s.kind === 'box' ? ['cut'] : ['show', 'cut', 'cutBack']);
export function modeOf(s: SectionDef): SectionMode {
  if (s.kind === 'sector' || s.kind === 'box') return 'cut';
  if (s.cut) return s.flip ? 'cutBack' : 'cut';
  return s.kind === 'cylinder' && s.flat ? 'flat' : 'show';
}
export function withMode(s: SectionDef, m: SectionMode): SectionDef {
  if (s.kind === 'sector' || s.kind === 'box') return s;
  const cut = m === 'cut' || m === 'cutBack', flip = m === 'cutBack';
  return s.kind === 'cylinder' ? { ...s, cut, flip, flat: m === 'flat' } : { ...s, cut, flip };
}
const num = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const vec = (v: unknown): v is [number, number, number] => Array.isArray(v) && v.length === 3 && v.every(num);
/** A remembered list, or null when anything in it is not a section. */
export function readSections(raw: unknown): SectionDef[] | null {
  if (!Array.isArray(raw) || raw.length > MAX_SECTIONS) return null;
  const ids = new Set<string>();
  for (const s of raw as Array<Record<string, unknown>>) {
    if (!s || typeof s !== 'object' || typeof s.id !== 'string' || ids.has(s.id) || typeof s.on !== 'boolean' || typeof s.cut !== 'boolean') return null;
    ids.add(s.id);
    const ok = s.kind === 'sector' ? num(s.from) && num(s.to) : s.kind === 'box' ? vec(s.min) && vec(s.max) : s.kind === 'free' ? vec(s.normal) && num(s.pos) : ['x', 'y', 'z', 'cylinder'].includes(String(s.kind)) && num(s.pos);
    if (!ok) return null;
  }
  return raw as SectionDef[];
}

// ── numbers ──
/** Three significant digits, no exponent between 0.001 and 10 000 000, no "-0". */
export function fmt(v: number | null | undefined, digits = 3): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '–';
  if (v === 0) return '0';
  const a = Math.abs(v); if (a >= 1e7 || a < 1e-3) return v.toExponential(digits - 1);
  const s = v.toFixed(Math.max(0, digits - 1 - Math.floor(Math.log10(a)))); return Number(s) === 0 ? '0' : s;
}
export function fmtDiff(v: number | null, unit: string): string { return v === null || !Number.isFinite(v) ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmt(Math.abs(v), Math.abs(v) < 1 ? 1 : 2)}${unit ? ` ${unit}` : ''}`; }
export type Span = { unit: 's' | 'min' | 'h'; value: string };
export function span(seconds: number): Span {
  if (seconds < 90) return { unit: 's', value: String(Math.max(1, Math.round(seconds))) };
  if (seconds < 5400) return { unit: 'min', value: String(Math.round(seconds / 60)) };
  return { unit: 'h', value: (seconds / 3600).toFixed(1) };
}
export const thousands = (n: number): string => (n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} M` : n >= 1000 ? `${Math.round(n / 1000)} k` : String(n));

// ── settings ──
type Say = (key: string, o?: Record<string, unknown>) => string;
/** A problem in the language of the page; the server's English text when this page does not know its code. */
/** Fields with a label of their own in the settings, and values of the 2-D side; a problem of the run as a whole (memory, time) names neither. */
const POINT = ['current_A_rms', 'gamma_deg', 'rpm', 'coil_temp_c', 'magnet_temp_c', 'connection', 'star_delta', 'mode'];
const SETTINGS = ['solve_type', 'n_angles', 'coil_model', 'symmetry', 'element_order', 'h_gap_mm', 'h_solid_mm', 'n_thin', 'h_end_mm', 'h_stack_mm', 'h_winding_mm', 'layers_stack', 'layers_end', 'layers_air', 'air_radial', 'air_axial', 'tol', 'max_iter'];
export function problemText(t: Say, p: Problem): string {
  if (!p.code) return p.text;
  if (p.code !== 'no_cooling' && p.field.startsWith('coupled') || (p.code === 'not_delivered' && p.text.includes('coupled'))) return p.text;
  if (['outside', 'choice', 'object', 'invalid', 'unavailable', 'missing', 'coupled_angles'].includes(p.code) && (!p.args || !Object.keys(p.args).length)) return p.text;
  const a = p.args ?? {}, k = p.field === 'tol' ? 100 : 1;   // the page shows the tolerance in percent
  const args = Object.fromEntries(Object.entries(a).map(([n, v]) => [n, typeof v === 'number' ? Number((v * k).toPrecision(6)) : v]));
  const group = SETTINGS.includes(p.field) ? 'set' : POINT.includes(p.field) ? 'change' : null, name = group ? t(`${group}.${p.field}`) : p.field;
  return t(`problem.${p.code}`, { ...args, name, part: a.part ? t(`matPart.${a.part}`) : '', defaultValue: p.text });
}
/** The duty point in the words of the 3-D side.  What a six-phase point says about its two sets goes along untouched: a 3-D run feeds both sets alike, so the server refuses such a point;
 *  lost on the way, it would be solved as another one. */
export function pointOf2d(body: object): Record<string, unknown> {
  const p = body as Record<string, unknown>, sets = ['six_phase_open_set', 'set_current_scale'].filter((k) => p[k] !== undefined && p[k] !== null).map((k) => [k, p[k]]);
  return { current_A_rms: p.I_phase_rms, gamma_deg: p.gamma_deg, rpm: p.rpm ?? null, coil_temp_c: p.coil_temp_c, magnet_temp_c: p.magnet_temp_c ?? null, daxis_deg: p.daxis_deg ?? null,
    connection: p.connection ?? '', star_delta: p.star_delta, mode: p.mode, drive: p.drive, ...Object.fromEntries(sets) };
}
/** The text of a field as a number (a decimal comma is a decimal point); text that is no number goes to the server as it is and comes back as a named problem. */
export function typed(text: string): number | string { const s = text.trim().replace(',', '.'); return s !== '' && Number.isFinite(Number(s)) ? Number(s) : text; }
/** What a solver says about its progress: a count ("5 / 24") stands beside the stage; its own sentence is English and stays under the pointer. */
export function countOf(text: string): string { return /^[\d\s/.,%]+$/.test(text) ? ` ${text.trim()}` : ''; }
export const HEATING_MODES: readonly HeatingMode[] = ['off', 'steady', 'continuous'];
export function heatingMode(value: unknown): HeatingMode { return HEATING_MODES.includes(value as HeatingMode) ? value as HeatingMode : 'off'; }
const finite = (v: unknown): number | null => typeof v === 'number' && Number.isFinite(v) ? v : null;
/** Local choice only. Server cooling and limits are recreated for every request. */
export function clean3dSettings(raw: unknown): Settings | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  return Object.fromEntries(Object.entries(raw).filter(([k, v]) => k !== 'coupled' && k !== 'heating' && (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean')));
}
export function requestSettings(settings: Settings | null, presetSettings: Settings, thermal: Record<string, string> | null): Record<string, unknown> {
  const source = settings ?? presetSettings, mode = heatingMode(source.heating), raw = clean3dSettings(source) ?? {};
  if (mode === 'off') return raw;
  return { ...raw, solve_type: 'coupled', n_angles: 48, coupled: { solve_to: mode, ...(thermal ? { thermal_settings: { ...thermal } } : {}) } };
}
/** Keep server-resolved inherited facts separate from editable, remembered 3-D settings. */
export function editablePlan(plan: Plan, preset: Choice, settings: Settings | null, heating: HeatingMode): Plan {
  const coupled = (plan.settings as Record<string, unknown>).coupled as { limits?: Record<string, unknown>; thermal_settings?: Record<string, unknown> } | undefined;
  const ordinary = settings ?? plan.presets[preset];
  return { ...plan, coupledLimits: coupled?.limits, coupledCooling: coupled?.thermal_settings,
    settings: { ...clean3dSettings(plan.settings), ...(heating !== 'off' ? { solve_type: ordinary.solve_type, n_angles: ordinary.n_angles } : {}) } };
}
/** Read-only facts use the resolved 2-D cooling block, including numeric zero. */
export function inheritedThermalFacts(plan: Plan): Array<{ key: string; value: string | number | null; unit: string; enumKey?: string }> {
  const c = plan.coupledCooling ?? {}, limits = plan.coupledLimits ?? {};
  const numeric = (v: unknown): number | null => typeof v === 'string' && v.trim() !== '' ? finite(Number(v)) : finite(v);
  const mode = typeof c.coolMode === 'string' ? c.coolMode : null, frame = typeof c.frame === 'string' ? c.frame : null;
  return [
    { key: 'cooling', value: mode, unit: '', enumKey: 'coolMode' },
    { key: 'airSpeed', value: c.airSpeedSource === 'propeller' ? 'propeller' : numeric(c.airSpeed), unit: c.airSpeedSource === 'propeller' ? '' : 'm/s', ...(c.airSpeedSource === 'propeller' ? { enumKey: 'airSource' } : {}) },
    { key: 'ambient', value: numeric(c.ambientT), unit: '°C' },
    { key: 'frame', value: frame, unit: '', enumKey: 'frameMode' },
    { key: 'windingLimit', value: finite(limits.winding_continuous_c), unit: '°C' },
    { key: 'windingPeakLimit', value: finite(limits.winding_peak_c), unit: '°C' },
    { key: 'magnetLimit', value: finite(limits.magnet_c), unit: '°C' },
  ];
}
/** Old and partial runs have no synthetic result values. */
export function coupledResult(run: RunDoc | null | undefined): CoupledAnswer | null {
  if (!run || run.solve_type !== 'coupled') return null;
  const settled = run.solver?.settled, thermal = run.thermal;
  return { current_A: finite(settled?.current_A_rms), winding_C: finite(settled?.coil_temp_c), magnet_C: finite(settled?.magnet_temp_c), bearing_C: finite(settled?.bearing_temp_c), passes: finite(settled?.passes ?? thermal?.passes), excluded_heat_W: Object.fromEntries([...new Set(['bearing', 'air', ...Object.keys(thermal?.heat_balance?.heat_not_in_the_thermal_model_W ?? {})])].map((k) => [k, finite(thermal?.heat_balance?.heat_not_in_the_thermal_model_W?.[k])])), losses_W: Object.fromEntries([...new Set([...COUPLED_LOSS_KEYS, ...Object.keys(thermal?.losses_W ?? {})])].map((k) => [k, finite(thermal?.losses_W?.[k])])) };
}
export function coupledResultRows(run: RunDoc | null | undefined): Array<{ key: string; requested: number | null; result: number | null; unit: string }> {
  const c = coupledResult(run); if (!c) return [];
  return [
    { key: 'current', requested: finite(run?.inputs?.current_A_rms), result: c.current_A, unit: 'A rms' },
    { key: 'winding', requested: finite(run?.inputs?.coil_temp_c), result: c.winding_C, unit: '°C' },
    { key: 'magnet', requested: finite(run?.inputs?.magnet_temp_c), result: c.magnet_C, unit: '°C' },
    { key: 'bearing', requested: finite(run?.inputs?.bearing_temp_c), result: c.bearing_C, unit: '°C' },
  ];
}
export function bearingRingRows(value: unknown): BearingRing[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((row): BearingRing[] => {
    if (!row || typeof row !== 'object' || (row.end !== 'A' && row.end !== 'B')) return [];
    const inner = finite(row.inner_ring_C), outer = finite(row.outer_ring_C);
    if (inner === null || outer === null) return [];
    const difference = finite(row.difference_K) ?? finite(Math.round(Math.abs(inner - outer) * 100) / 100);
    if (difference === null) return [];
    return [{ end: row.end, card: typeof row.card === 'string' ? row.card : null, inner_ring_C: inner, outer_ring_C: outer,
      balls_C: finite(row.balls_C), holder_C: finite(row.holder_C), shaft_seat_C: finite(row.shaft_seat_C), difference_K: difference }];
  });
}
export function coupledBearingRings(run: RunDoc | null | undefined): BearingRing[] {
  if (run?.solve_type !== 'coupled') return [];
  if (run.thermal?.bearing_rings != null) return bearingRingRows(run.thermal.bearing_rings);
  const ends = run.thermal?.field?.cooling?.bearing_node?.ends;
  return bearingRingRows(Array.isArray(ends) ? ends.map((row) => row && typeof row === 'object' ? {
    end: row.end, card: row.card, inner_ring_C: row.inner_ring_c, outer_ring_C: row.outer_ring_c,
    balls_C: row.balls_c, holder_C: row.holder_c, shaft_seat_C: row.shaft_seat_mean_c,
  } : null) : []);
}
export function coupledProgress(p: Pick<Progress, 'pass' | 'passes' | 'temperatures_C'>): { pass: number | null; passes: number | null; temperatures: Array<[string, number]> } {
  return { pass: finite(p.pass), passes: finite(p.passes), temperatures: Object.entries(p.temperatures_C ?? {}).filter((x): x is [string, number] => finite(x[1]) !== null) };
}
/** Why a field cannot be changed: the question asked needs no such value, or this version of the solver does not read it. */
export function idle(field: string, solveType: string, caps: Capabilities): 'question' | 'solver' | null {
  if (field === 'n_angles' && (solveType === 'no_load' || solveType === 'static')) return 'question';
  if (field === 'coil_model' && solveType === 'no_load') return 'question';
  return (caps.unused[solveType] ?? []).includes(field) ? 'solver' : null;
}
/** Settings that only one kind of solver has (it counts layers, or it grades the slabs itself): a solver that never reads them does not show them at all. */
const OWN_OF_A_SOLVER = ['element_order', 'n_thin', 'layers_stack', 'layers_end', 'layers_air', 'h_stack_mm', 'h_winding_mm'];
export function shown(field: string, caps: Capabilities): boolean {
  return !OWN_OF_A_SOLVER.includes(field) || !caps.solve_types.length || !caps.solve_types.every((s) => (caps.unused[s] ?? []).includes(field));
}
/** The run a link names.  An administrator sees the run of an agent account as <id>@<workspace>, the agent itself as <id>: a link made by one opens for the other. */
export function linkedRow(runs: readonly RunRow[], id: string): RunRow | null {
  const bare = (s: string): string => s.split('@')[0], same = runs.filter((r) => bare(r.run_id) === bare(id));
  return runs.find((r) => r.run_id === id) ?? (same.length === 1 ? same[0] : null);
}
/** The run to show: the one asked for, else the newest that still stands, else the newest. */
export function pickRun(runs: readonly RunRow[], wanted: string | null, duty = ''): string | null {
  if (wanted && runs.some((r) => r.run_id === wanted)) return wanted;
  const own = duty ? runs.filter((r) => r.duty === duty) : [];
  for (const list of [own, runs]) { const r = list.find((x) => !x.older && !x.changes?.length) ?? list[0]; if (r) return r.run_id; }
  return null;
}
/** What one point of a motor has different from another one. */
const OF_A_POINT = ['current_A_rms', 'winding_A_rms', 'gamma_deg', 'rpm', 'coil_temp_c', 'magnet_temp_c', 'mode'];
/** The run belongs to another point of the same motor and still stands for it: that is not an outdated run. */
export const ofOtherPoint = (r: Pick<RunRow, 'duty' | 'changes'>, duty: string): boolean => !!r.duty && !!duty && r.duty !== duty && (r.changes ?? []).every((c) => OF_A_POINT.includes(c.key));
/** Points of the chart: only series with one value per rotor angle. */
export function periodRows(doc: Pick<RunDoc, 'states' | 'series'>, name: string): Array<{ angle: number; value: number }> {
  const s = doc.series[name], n = doc.states.length; if (!s || n < 2 || s.length !== n) return [];
  return doc.states.map((x, i) => ({ angle: x.electrical_deg ?? x.theta_deg, value: s[i] })).sort((a, b) => a.angle - b.angle);
}
/** The curves of a run for the chart: what it stored per rotor angle, and the phase currents it was given.  `lines`: the columns of `rows`. */
export interface Curve { id: string; lines: string[]; rows: Array<Record<string, number>> }
const CURVES = ['torque_Nm', 'currents', 'emf_A_V', 'flux_linkage_A_Wb'];
export function curvesOf(doc: Pick<RunDoc, 'states' | 'series'>): Curve[] {
  const out: Curve[] = Object.keys(doc.series).filter((k) => k !== 'theta_deg' && k !== 'electrical_deg').map((id) => ({ id, lines: ['value'], rows: periodRows(doc, id).map((r) => ({ ...r })) }));
  const phases = Object.keys(doc.states[0]?.current_A ?? {}).sort();
  if (phases.length && doc.states.length > 1 && doc.states.some((s) => phases.some((k) => s.current_A[k]))) out.push({ id: 'currents', lines: phases.map((k) => `I_${k}`),
    rows: doc.states.map((s) => ({ angle: s.electrical_deg ?? s.theta_deg, ...Object.fromEntries(phases.map((k) => [`I_${k}`, s.current_A[k] ?? NaN])) })).sort((a, b) => a.angle - b.angle) });
  const at = (id: string): number => { const i = CURVES.indexOf(id); return i < 0 ? CURVES.length : i; };
  return out.filter((c) => c.rows.length > 1).sort((a, b) => at(a.id) - at(b.id));
}
/** The harmonics of a curve, only where its points are evenly spread over whole periods: otherwise there is nothing sensible to say. */
export function harmonicsOf(c: Curve): (Spectrum & { mean: number; swing: number }) | null {
  const n = c.rows.length; if (n < 6) return null;
  const step = (c.rows[n - 1].angle - c.rows[0].angle) / (n - 1), periods = (step * n) / 360;
  if (!(step > 0) || periods < 0.5 || Math.abs(periods - Math.round(periods)) > 1e-3 || c.rows.some((r, i) => Math.abs(r.angle - c.rows[0].angle - i * step) > 1e-3 * step + 1e-6)) return null;
  const waves = c.lines.map((l) => c.rows.map((r) => r[l])), s = waveSpectrum(waves, periods); if (!s) return null;
  return { ...s, mean: waves[0].reduce((a, v) => a + v, 0) / n, swing: Math.max(...waves[0]) - Math.min(...waves[0]) };
}
/** Day and time in the language of the page; `day` = the day with its year. */
export function when(iso: string | null | undefined, lang: string, day = false): string {
  const d = iso ? new Date(iso) : null; if (!d || Number.isNaN(d.getTime())) return '–';
  return d.toLocaleString(lang, day ? { day: 'numeric', month: 'short', year: 'numeric' } : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
