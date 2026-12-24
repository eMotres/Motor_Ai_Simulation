// The editor's state and how it becomes the plain body of POST /api/gears/template (pure; web/src/modules/gears/__tests__).
import type { FieldError, GearRole, Operation, PlainBin, PlainBody, PlainGear, PlainStage, StageKind } from './types';

export interface SpectrumState { bins: PlainBin[]; peak_torque_out_Nm: number; peak_events: number; peak_speed_out_rpm: number }
export interface EditorState {
  name: string; preset_name: string; lubricant: string;
  input_speed_rpm: number; torque_Nm: number; torque_at: 'input' | 'output'; power_direction: 'forward' | 'reverse'; temp_C: number;
  stages: PlainStage[]; spectrum: SpectrumState;
  /** the request id of an opened record (the hash covers it); absent = the page's own */
  request_id?: string;
  /** the top-level request fields the editor does not edit (housing_area_m2, h_conv_W_m2K, input_shaft_mm, output_shaft_mm) of an opened record, sent back unchanged */
  extra?: Record<string, unknown>;
}

export const ROLES: Record<StageKind, GearRole[]> = {
  planetary: ['sun', 'planet', 'ring'],
  compound_planetary: ['sun', 'planet', 'planet2', 'ring'],
  pair: ['gear1', 'gear2'],
};
export const BEARING_SLOTS: Record<StageKind, string[]> = {
  planetary: ['input_bearing', 'planet_bearing', 'output_bearing'],
  compound_planetary: ['input_bearing', 'planet_bearing', 'output_bearing'],
  pair: ['bearing_1a', 'bearing_1b', 'bearing_2a', 'bearing_2b'],
};
/** the optional misalignment inputs of each stage kind (micrometres); absent = the core's estimate */
export const F_MA_KEYS: Record<StageKind, Array<'f_ma_um' | 'sun_planet_f_ma_um' | 'planet_ring_f_ma_um'>> = {
  planetary: ['sun_planet_f_ma_um', 'planet_ring_f_ma_um'],
  compound_planetary: ['sun_planet_f_ma_um', 'planet_ring_f_ma_um'],
  pair: ['f_ma_um'],
};
/** the optional shaft / pin deflection inputs of each stage kind (micrometres); absent = the core's placeholder estimate */
export const F_SH_KEYS: Record<StageKind, Array<'f_sh_um' | 'sun_planet_f_sh_um' | 'planet_ring_f_sh_um'>> = {
  planetary: ['sun_planet_f_sh_um', 'planet_ring_f_sh_um'],
  compound_planetary: ['sun_planet_f_sh_um', 'planet_ring_f_sh_um'],
  pair: ['f_sh_um'],
};
export const FIXED_MEMBERS = ['ring', 'sun', 'carrier'] as const;
export const GEAR_FIELDS = ['z', 'm_n_mm', 'b_mm', 'x', 'beta_deg', 'tooth_thickness_allowance_mm'] as const;
export type GearField = typeof GEAR_FIELDS[number];

let counter = 0;
export const newUid = (): string => `stage_${Date.now().toString(36)}${(counter++).toString(36)}${Math.random().toString(36).slice(2, 6)}`;

const gear = (z: number, b: number, m = 0.5): PlainGear => ({ z, m_n_mm: m, b_mm: b, tooth_thickness_allowance_mm: 0.02 });

export function defaultStage(kind: StageKind, name: string): PlainStage {
  if (kind === 'pair') return { uid: newUid(), kind, name, gears: { gear1: gear(20, 12, 1), gear2: gear(40, 12, 1) }, bearings: {} };
  if (kind === 'compound_planetary') {
    return { uid: newUid(), kind, name, n_planets: 3, fixed_member: 'ring',
      gears: { sun: gear(30, 12, 1), planet: gear(40, 12, 1), planet2: gear(30, 12, 1), ring: gear(100, 12, 1) }, bearings: {} };
  }
  return { uid: newUid(), kind, name, n_planets: 3, fixed_member: 'ring', gears: { sun: gear(40, 10), planet: gear(32, 10), ring: gear(104, 10) }, bearings: {} };
}

/** Root depth of the gear's own rack in modules; an opened record may have another one than the usual 1.25. */
export const rackDepth = (g: PlainGear): number => { const h = Number(g.extra?.hf_star ?? 1.25); return Number.isFinite(h) && h > 0 ? h : 1.25; };

/** Planet bearing fit (owner 2026-11-26): OD <= planet root diameter - 3 module (1.5 module of rim on each side). */
/** Pitch circle: the transverse module of a helical gear is the normal one over cos(beta). */
export const pitchDiameter = (g: PlainGear): number => g.m_n_mm * g.z / Math.cos(((g.beta_deg ?? 0) * Math.PI) / 180);
export function planetRootDiameter(g: PlainGear): number { return pitchDiameter(g) + 2 * g.m_n_mm * ((g.x ?? 0) - rackDepth(g)); }
export const maxPlanetBearingOd = (g: PlainGear): number => planetRootDiameter(g) - 3 * g.m_n_mm;
/** null when the bearing fits (or none is chosen); else the numbers for the red field message. */
export function planetBearingMisfit(stage: PlainStage, od: number | null | undefined): { od: number; max: number } | null {
  const planet = stage.gears.planet;
  if (!planet || od === null || od === undefined) return null;
  const max = maxPlanetBearingOd(planet);
  return od > max + 1e-9 ? { od, max } : null;
}

/** The humanoid-joint preset: two planetary stages, 12.884:1 (9.8 N*m at 247 rpm out).  Mirrors the template route's default. */
export function humanoidJoint(): EditorState {
  const s1: PlainStage = defaultStage('planetary', 's1');
  const s2: PlainStage = { ...defaultStage('planetary', 's2'), n_planets: 4,
    gears: { sun: gear(38, 12), planet: gear(30, 12), ring: gear(98, 12) } };
  return {
    name: 'joint', preset_name: 'humanoid_robot_joint', lubricant: 'ROBOT_GREASE_NLGI1_PAO',
    input_speed_rpm: 3182, torque_Nm: 9.8, torque_at: 'output', power_direction: 'forward', temp_C: 70,
    stages: [s1, s2],
    spectrum: {
      bins: [
        { torque_out_Nm: 9.8, speed_out_rpm: 247, duration_h: 6000, ambient_temp_C: 25, label: '' },
        { torque_out_Nm: 4.9, speed_out_rpm: 300, duration_h: 4000, ambient_temp_C: 25, label: '' },
      ],
      peak_torque_out_Nm: 24, peak_events: 1000, peak_speed_out_rpm: 20,
    },
  };
}

const stageBody = (s: PlainStage): Record<string, unknown> => {
  const out: Record<string, unknown> = { ...(s.extra ?? {}), kind: s.kind, name: s.name, stage_id: s.uid, gears: {}, bearings: {} };
  for (const role of ROLES[s.kind]) {
    const g = s.gears[role];
    if (!g) continue;
    const clean: Record<string, unknown> = {};
    for (const [k, v] of Object.entries({ ...(g.extra ?? {}), ...g, extra: undefined })) if (v !== undefined && v !== '' && !(typeof v === 'number' && Number.isNaN(v))) clean[k] = v;
    (out.gears as Record<string, unknown>)[role] = clean;
  }
  for (const slot of BEARING_SLOTS[s.kind]) {
    const raw = s.rawBearings?.[slot];
    if (raw && s.bearings[slot] === raw.as) out[slot] = raw.spec;                       // not a catalogue card and not changed: exactly as it was saved
    else if (s.bearings[slot]) (out.bearings as Record<string, string>)[slot] = s.bearings[slot];
  }
  if (s.kind !== 'pair') { out.n_planets = s.n_planets ?? 3; out.fixed_member = s.fixed_member ?? 'ring'; }
  for (const k of [...F_MA_KEYS[s.kind], ...F_SH_KEYS[s.kind]]) { const v = s[k]; if (typeof v === 'number' && Number.isFinite(v)) out[k] = v; }   // absent stays absent; a negative value is sent, the server names the field
  return out;
};

/** The plain body for /template.  `requestId` is stable per editor session so the request hash changes only with the inputs. */
export function toPlainBody(state: EditorState, operation: Operation, extra: Partial<PlainBody> = {}): PlainBody {
  const body: PlainBody = {
    ...(state.extra ?? {}), operation, request_id: state.request_id ?? 'gears_page', name: state.name, lubricant: state.lubricant, preset_name: state.preset_name,
    input_speed_rpm: state.input_speed_rpm, torque_Nm: state.torque_Nm, torque_at: state.torque_at,
    power_direction: state.power_direction, temp_C: state.temp_C,
    stages: state.stages.map(stageBody), ...extra,
  };
  if (operation === 'spectrum') {
    body.spectrum = { bins: state.spectrum.bins.map((b) => ({ ...b })), peak_torque_out_Nm: state.spectrum.peak_torque_out_Nm,
      peak_events: state.spectrum.peak_events, peak_speed_out_rpm: state.spectrum.peak_speed_out_rpm };
  }
  return body;
}

/** Core and template paths -> one form: /stages/0/sun/z (core) and /stages/0/gears/sun/z (template) both land on the second. */
export function normalisePath(path: string): string {
  return path.replace(/^\/stages\/(\d+)\/(sun|planet2|planet|ring|gear1|gear2)(\/|$)/, '/stages/$1/gears/$2$3')
    .replace(/^\/spectrum\/bins\/(\d+)\/(.*)$/, '/spectrum/bins/$1/$2');
}
export function errorMap(errors: readonly FieldError[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const e of errors) { const p = normalisePath(e.path); if (!(p in out)) out[p] = e.message; }
  return out;
}
export const gearPath = (stage: number, role: GearRole, field: GearField): string => `/stages/${stage}/gears/${role}/${field}`;
/** Errors that belong to no visible field (shown once, loud, above the results). */
export function unplacedErrors(errors: readonly FieldError[], known: (p: string) => boolean): FieldError[] {
  return errors.filter((e) => !known(normalisePath(e.path)));
}

/** Validator for the remembered editor state: anything malformed gives null and the page opens on the preset. */
export function validateEditor(raw: unknown): EditorState | null {
  try {
    const r = raw as EditorState;
    if (!r || typeof r !== 'object' || !Array.isArray(r.stages) || r.stages.length === 0 || r.stages.length > 6) return null;
    if (typeof r.preset_name !== 'string' || typeof r.lubricant !== 'string' || typeof r.name !== 'string') return null;
    for (const k of ['input_speed_rpm', 'torque_Nm', 'temp_C'] as const) if (typeof r[k] !== 'number' || !Number.isFinite(r[k])) return null;
    if (r.torque_at !== 'input' && r.torque_at !== 'output') return null;
    if (r.power_direction !== 'forward' && r.power_direction !== 'reverse') return null;
    const seen = new Set<string>();
    for (const s of r.stages) {
      if (!s || !(s.kind in ROLES) || typeof s.uid !== 'string' || typeof s.name !== 'string' || seen.has(s.uid)) return null;
      seen.add(s.uid);
      for (const role of ROLES[s.kind]) {
        const g = s.gears?.[role];
        if (!g || typeof g.z !== 'number' || typeof g.m_n_mm !== 'number' || typeof g.b_mm !== 'number') return null;
      }
      if (typeof s.bearings !== 'object' || s.bearings === null) return null;
    }
    const sp = r.spectrum;
    if (!sp || !Array.isArray(sp.bins) || sp.bins.length === 0 || sp.bins.length > 20) return null;
    for (const b of sp.bins) for (const k of ['torque_out_Nm', 'speed_out_rpm', 'duration_h', 'ambient_temp_C'] as const) if (typeof b?.[k] !== 'number') return null;
    for (const k of ['peak_torque_out_Nm', 'peak_events', 'peak_speed_out_rpm'] as const) if (typeof sp[k] !== 'number') return null;
    return r;
  } catch { return null; }
}
