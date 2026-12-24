/**
 * THE PARAMETERS OF A COMPARE ROW: the machine and the settings of the RUN whose results the row carries.
 *
 * Every field the run states is taken from the run; the Simulation and Mesh tabs are asked only for what it does not state.
 * Before this file the winding connection, star / delta, the steps per period and the frequency were the tabs' present values: change
 * one of them after a run, press "+ Compare", and the row named a winding or a resolution that was not solved.  The materials were the
 * machine's own, not the ones of the loaded duty the solve had used.
 *
 * Pure: no fetch, no storage, no window (`node --test` drives it).
 */
import { GEOMETRY_FLAG_KEYS } from '../../lib/geometryFlag.ts';

type Loose = Record<string, unknown>;

export interface RowSources {
  /** the EM run the row is about; `{}` = none of this machine on screen */
  summary: Loose;
  sim: Loose;
  mesh: Loose;
  /** `GET /api/config?geo=<this browser's geometry>`: the machine the solver resolves for this browser; null = no answer */
  config: { geometry?: Loose | null; materials?: Loose | null } | null;
  /** the assignment the next solve would send (`assignmentSignature` of `?mat=`) */
  materialsNow: string;
  geoSig: string;
}

const num = (v: unknown): number | null =>
  ((typeof v === 'number' || (typeof v === 'string' && v.trim() !== '')) && Number.isFinite(Number(v)) ? Number(v) : null);
const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() !== '' ? v : null);

/** "part=name|part=name" (lib/dutyMaterials.assignmentSignature) back into a map. */
export function assignmentOf(sig: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  for (const pair of String(sig ?? '').split('|')) {
    const i = pair.indexOf('=');
    const name = i > 0 ? pair.slice(i + 1) : '';
    if (name && name !== 'undefined' && name !== 'null') out[pair.slice(0, i)] = name;
  }
  return out;
}

/** The numbers of a geometry, plus a flag that is OFF (absent = on). */
function dimensions(g: Loose | null | undefined): Record<string, number | boolean> {
  const out: Record<string, number | boolean> = {};
  for (const [k, v] of Object.entries(g ?? {})) {
    if ((GEOMETRY_FLAG_KEYS as readonly string[]).includes(k)) { if (v === false) out[k] = false; }
    else if (typeof v === 'number') out[k] = v;
  }
  return out;
}

export function rowParams({ summary: s, sim, mesh, config, materialsNow, geoSig }: RowSources): Loose {
  const geometry = dimensions(config?.geometry);
  // MATERIALS are part of the design: the same geometry with another magnet or steel is another machine.  The run's own list wins, then
  // what a solve would use now, then the machine's assignment.  Prefixed, so they never collide with a geometry key.
  const materials: Loose = {};
  for (const [part, name] of Object.entries({ ...(config?.materials ?? {}), ...assignmentOf(materialsNow), ...assignmentOf(s._matSig) })) {
    if (text(name)) materials[`mat_${part}`] = name;
  }
  const rpm = num(s.rpm) ?? sim.rpm;
  const poles = num(geometry.num_poles);
  const steps = num(s.n_steps_per_period);
  return {
    ...materials,
    // The machine stamp rides WITH the point: `geo_sig` is the machine on screen, `geo_sig_solved` the stamp of the RUN whose results the
    // row carries.  They differ when the machine was edited and not solved again, which is the row that must not be believed.
    geo_sig: geoSig,
    geo_sig_solved: text(s._geoSig) ?? '',
    // operating point
    I_phase_rms: num(s.I_phase_rms_A) ?? sim.max_current,
    gamma_deg: num(s.gamma_deg) ?? sim.phase_offset_deg,
    rpm,
    frequency_hz: num(rpm) !== null && poles ? +((Number(rpm) * poles) / 120).toFixed(3) : sim.frequency,
    coil_temp_c: num(s.coil_temp_C) ?? sim.coil_temp_c,
    end_winding_factor: num(s.end_winding_factor) ?? sim.end_winding_factor,
    connection: text(s.connection) ?? sim.connection,
    star_delta: text(s.star_delta) ?? sim.star_delta ?? 'star',
    steps_per_period: steps ? steps : sim.steps_per_period,
    // mesh
    n_sectors: mesh.n_sectors,
    mesh_size_mm: mesh.mesh_size_mm,
    min_size_mm: mesh.min_size_mm,
    ...geometry,
  };
}
