/**
 * LOADING A COMPARE ROW BACK AS THE MACHINE ON SCREEN.
 *
 * A row is a whole machine: geometry, materials, winding and operating point.
 * What the load did before this file:
 *   - it sent every number of the row as a dimension.  A row filed by the one-click
 *     optimiser carries its own record as `src_*` numbers, so the server refused the
 *     whole geometry (422, unknown field) and the page said "applied";
 *   - it sent every material of the row, the `air_gap`, `in_band` and `out_band`
 *     entries of the config included.  The server takes only the parts a person can
 *     assign and answered 400 at the third one, after the geometry and the stator
 *     steel were written: the magnet, the rotor steel and the operating point of the
 *     PREVIOUS motor stayed, under the words "nothing was changed";
 *   - the winding connection, star / delta, the speed and the coil temperature did
 *     not reach the Simulation tab, which is always mounted and kept its own.
 *
 * No fetch, no store and no window in here: `node --test` drives it with plain functions.
 */
import type { GeometryApplyOutcome } from './geometryApplyOutcome.ts';
import { GEOMETRY_FLAG_KEYS } from './geometryFlag.ts';
import { refusedText } from './sweepApplyLocked.ts';

/** Numbers of a row that are not dimensions: the operating point, the mesh, the display helpers. */
const NOT_GEOMETRY: ReadonlySet<string> = new Set([
  'I_phase_rms', 'gamma_deg', 'rpm', 'coil_temp_c', 'end_winding_factor', 'connection', 'star_delta',
  'steps_per_period', 'steps_per_period_requested', 'n_sectors', 'element_order',
  'mesh_size_mm', 'min_size_mm', 'gap_layers', 'frequency_hz',
  'pocket_width',   // computed for display from the wire keys
]);
/** `src_` = the record of an optimiser row, `mech_` / `therm_` = the inputs of those two tabs, `geo_sig` = the stamps. */
const NOT_GEOMETRY_PREFIX = ['src_', 'mat_', 'mech_', 'therm_', 'geo_sig'] as const;

/** The parts the server lets a person assign (api.py `_ASSIGNABLE_PARTS`); the config's air regions are not among them. */
export const ASSIGNABLE_PARTS = ['stator_core', 'slot', 'rotor_core', 'magnet', 'shaft',
  'slot_insulation', 'wire_insulation', 'sleeve'] as const;

export interface RowMachine {
  geometry: Record<string, number | boolean>;
  materials: Record<string, string>;
  /** what `PUT /api/geometry/load` writes together with the geometry; null = the row names no connection */
  winding: { connection: string; phases: 3 | 6; set1_paths?: string; set_neutrals?: string } | null;
  starDelta: 'star' | 'delta' | null;
  mode: 'motor' | 'generator' | null;
  current: number | null;
  gamma: number | null;
  rpm: number | null;
  coilTemp: number | null;
}

type Loose = Record<string, unknown>;
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() !== '' ? v.trim() : null);

/** The outer notches are a flag, stamped in `geo_sig` only when they are OFF; a numeric copy of the geometry does not show them. */
export const smoothOuterDiameter = (p: Loose): boolean =>
  p.stator_outer_notches === false || String(p.geo_sig ?? '').split('|').includes('stator_outer_notches:0');

/** PURE.  The machine and the operating point a Compare row describes. */
export function machineOfRow(params: Loose | null | undefined, results?: Loose | null): RowMachine {
  const p = params ?? {};
  const r = results ?? {};
  const geometry: Record<string, number | boolean> = {};
  const materials: Record<string, string> = {};
  for (const [k, v] of Object.entries(p)) {
    if (k.startsWith('mat_')) {
      const part = k.slice(4);
      if ((ASSIGNABLE_PARTS as readonly string[]).includes(part) && text(v)) materials[part] = text(v)!;
      continue;
    }
    if (NOT_GEOMETRY.has(k) || NOT_GEOMETRY_PREFIX.some((x) => k.startsWith(x))) continue;
    if (num(v) !== null) geometry[k] = v as number;
    else if (typeof v === 'boolean' && (GEOMETRY_FLAG_KEYS as readonly string[]).includes(k)) geometry[k] = v;
  }
  if (Object.keys(geometry).length && !('stator_outer_notches' in geometry) && smoothOuterDiameter(p)) geometry.stator_outer_notches = false;
  const connection = text(p.connection) ?? text(r.connection);
  const six = (r.six_phase && typeof r.six_phase === 'object') ? r.six_phase as Loose : null;
  const sd = text(p.star_delta) ?? text(r.star_delta);
  const mode = text(r.op_mode_requested) ?? text(r.op_mode);
  return {
    geometry, materials,
    winding: connection ? {
      connection,
      phases: six ? 6 : 3,
      ...(six ? {
        set1_paths: Array.isArray(six.set1_paths) ? six.set1_paths.join(',') : '',
        set_neutrals: text(six.neutrals) ?? 'isolated',
      } : {}),
    } : null,
    starDelta: sd ? (sd.toLowerCase().startsWith('d') ? 'delta' : 'star') : null,
    mode: mode === 'motor' || mode === 'generator' ? mode : null,
    current: num(p.I_phase_rms), gamma: num(p.gamma_deg), rpm: num(p.rpm), coilTemp: num(p.coil_temp_c),
  };
}

/** PURE.  The machine of a load payload (`GET /api/family/payload`, and the snapshot a private copy keeps of it). */
export function machineOfPayload(payload: Loose | null | undefined): RowMachine {
  const p = payload ?? {};
  const obj = (v: unknown): Loose => (v && typeof v === 'object' ? v as Loose : {});
  const sim = obj(p.sim), w = obj(p.winding), duty = obj(p.duty);
  const six = Number(w.phases) === 6;
  const connection = text(sim.connection);
  const sd = text(duty.star_delta) ?? text(sim.star_delta);
  const m = machineOfRow(obj(p.geometry));
  return { ...m,
    materials: Object.fromEntries(Object.entries(obj(p.materials))
      .filter(([k, v]) => (ASSIGNABLE_PARTS as readonly string[]).includes(k) && text(v))) as Record<string, string>,
    winding: connection ? { connection, phases: six ? 6 : 3,
      ...(six ? { set1_paths: String(w.set1_paths ?? ''), set_neutrals: text(w.set_neutrals) ?? 'isolated' } : {}) } : null,
    starDelta: (sd ?? 'star').toLowerCase().startsWith('d') ? 'delta' : 'star',
    mode: sim.mode === 'motor' || sim.mode === 'generator' ? sim.mode : null,
    current: num(sim.current_a), gamma: num(sim.gamma_deg), rpm: num(sim.rpm),
    coilTemp: num(obj(duty.mesh)['sim.coilTemp']) };
}

export interface CompareLoadDeps {
  /** may this session write the shared machine?  false = the row lands in this browser's own copy */
  canWrite: boolean;
  /** drop the active die / configuration / duty; throws when the server refuses */
  release: () => Promise<void>;
  writeGeometry: (geometry: Record<string, number | boolean>, winding: Loose | null) => Promise<GeometryApplyOutcome>;
  /** PATCH; resolves to null when it was written, else to the reason */
  patch: (path: string, body: Loose) => Promise<string | null>;
  /** this browser's own materials (an ordinary user) */
  localMaterials: (materials: Record<string, string>) => void;
  /** a persisted field of the Simulation tab (`sim.<key>`) */
  setSim: (key: string, value: unknown) => void;
  announce: (event: string, detail?: Loose) => void;
}

export type CompareLoadResult =
  | { ok: false; error: string }
  /** `incomplete`: what the server refused after the geometry was in; `notStored`: what the row never carried */
  | { ok: true; incomplete: string[]; notStored: string[] };

const why = (e: unknown): string => String((e as Error)?.message ?? e);

/** Load the row.  The geometry goes first and nothing follows a refusal; after it, every other part is tried and what failed is named. */
export async function loadCompareRow(name: string, m: RowMachine, d: CompareLoadDeps): Promise<CompareLoadResult> {
  if (!Object.keys(m.geometry).length) return { ok: false, error: `"${name}" carries no geometry to load` };
  // The row does not know which die it came from.  Release the context BEFORE the geometry write, or the die sync files this
  // machine into whatever die was active (2026-09-01: one motor was written over another one's die).
  try { await d.release(); } catch (e) { return { ok: false, error: `"${name}" was not loaded: ${why(e)}` }; }
  let wrote: GeometryApplyOutcome;
  try { wrote = await d.writeGeometry(m.geometry, m.winding); } catch (e) { wrote = { ok: false, refused: [{ field: '(geometry)', reason: why(e) }] }; }
  if (!wrote.ok) {
    return { ok: false, error: `"${name}" was not loaded, the server refused it: ${refusedText(wrote.refused) || 'no reason given'}. `
      + 'The motor on screen is unchanged, but no die is active any more: load it again from Motors to work on it.' };
  }
  const incomplete: string[] = [];
  const mats = Object.entries(m.materials);
  if (d.canWrite) {
    for (const [part, material] of mats) {
      const no = await d.patch('/api/materials', { part, material });
      if (no) incomplete.push(`material ${part} = ${material} (${no})`);
    }
  } else if (mats.length) d.localMaterials(m.materials);
  // The broadcast tells the solver's own copy of the assignment; without it the next run uses the previous motor's materials.
  if (mats.length) d.announce(d.canWrite ? 'mat-assign-changed' : 'mat-assign-local-changed');
  if (d.canWrite) {
    const no = await d.patch('/api/simulation/config', {
      ...(m.current !== null ? { max_current: m.current } : {}),
      ...(m.gamma !== null ? { phase_offset_deg: m.gamma } : {}),
      ...(m.rpm !== null ? { rpm: m.rpm } : {}),
      ...(m.coilTemp !== null ? { coil_temp_c: m.coilTemp } : {}),
      ...(m.mode ? { mode: m.mode } : {}),
      ...(m.winding ? { connection: m.winding.connection } : {}),
      ...(m.starDelta ? { star_delta: m.starDelta } : {}),
      // the d-axis pin belongs to the topology it was measured on: blank = measure it on this machine
      daxis_deg: '',
    });
    if (no) incomplete.push(`operating point (${no})`);
  }
  // The Simulation tab is always mounted: the stored fields first, then the events that make it read them.
  const sim: Array<[string, unknown]> = [
    ['current', m.current], ['gamma', m.gamma], ['rpm', m.rpm], ['coilTemp', m.coilTemp], ['opMode', m.mode],
    ['connection', m.winding?.connection ?? null], ['starDelta', m.starDelta],
  ];
  for (const [k, v] of sim) if (v !== null) d.setSim(k, v);
  d.setSim('daxisDeg', '');
  d.setSim('magnetTempC', '');   // the previous motor's typed magnet temperature; blank = the card's own
  d.announce('sim-operating-point', {
    ...(m.current !== null ? { current: m.current } : {}), ...(m.gamma !== null ? { gamma: m.gamma } : {}),
    ...(m.rpm !== null ? { rpm: m.rpm } : {}), ...(m.coilTemp !== null ? { coilTemp: m.coilTemp } : {}),
    ...(m.mode ? { mode: m.mode } : {}), ...(m.winding ? { connection: m.winding.connection } : {}),
    ...(m.starDelta ? { star_delta: m.starDelta } : {}),
  });
  return { ok: true, incomplete, notStored: [
    ...(mats.length ? [] : ['materials']), ...(m.winding ? [] : ['winding connection']), ...(m.starDelta ? [] : ['star / delta']),
    ...(m.rpm === null ? ['speed'] : []), ...(m.current === null ? ['current'] : []),
  ] };
}
