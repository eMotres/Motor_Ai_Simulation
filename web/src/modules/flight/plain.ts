// The editor state of the Flight page and its translation to the request body.  Numbers are kept as the user typed them;
// ``toBody`` parses and names the field of every refusal (the server checks again).  Pure: tests import this file.
import type { FlightOptions, FrameKey, FrameSource } from './types';

export type Layout = 'quad_x' | 'hex' | 'octo';
export type TrajKind = 'hover' | 'goto' | 'helix';

export interface FlightEditor {
  die: string; config: string; cardId: string; motorKind: string; vRef: string; propId: string;
  layout: Layout; arm: string; mass: string; ixx: string; iyy: string; izz: string; cda: string; jr: string;
  src: Record<FrameKey, FrameSource>;
  chemistry: string; cells: string; ah: string; iBw: string; avionics: string;
  kind: TrajKind; duration: string; dt: string; tilt: string; z: string; gx: string; gy: string; gz: string; gT: string;
  radius: string; period: string; climb: string; headingRate: string;
}

/** Every number below is a PLACEHOLDER (a small generic multirotor); the page marks each frame value with its source. */
export const defaultEditor = (): FlightEditor => ({
  die: '', config: '', cardId: '', motorKind: '', vRef: '', propId: '',
  layout: 'quad_x', arm: '0.12', mass: '0.5', ixx: '0.004', iyy: '0.004', izz: '0.007', cda: '0.01', jr: '2e-6',
  src: { mass_kg: 'placeholder', inertia_kgm2: 'placeholder', arm_m: 'placeholder', drag_area_m2: 'placeholder', rotor_inertia_kgm2: 'placeholder' },
  chemistry: 'lipo', cells: '4', ah: '2', iBw: '1000', avionics: '5',
  kind: 'hover', duration: '5', dt: '0.002', tilt: '0', z: '1', gx: '1', gy: '0', gz: '1', gT: '2',
  radius: '0.5', period: '6', climb: '0', headingRate: '0',
});

export const SOURCES: readonly FrameSource[] = ['placeholder', 'measured', 'cad'];

export type MotorOption = FlightOptions['motors'][number];

export const motorKey = (die: string | null, config: string | null, card: string | null, kind: string | null): string =>
  [die ?? '', config ?? '', card ?? '', kind ?? ''].join('\u0001');

export function chooseMotor(ed: FlightEditor, m: MotorOption): FlightEditor {
  return { ...ed, die: m.die ?? '', config: m.config ?? '', cardId: m.card_id ?? '', motorKind: m.kind,
    vRef: m.kind === 's1' && m.map_bus_v != null ? String(m.map_bus_v) : '' };
}

export function reconcileOptions(ed: FlightEditor, opts: FlightOptions): FlightEditor {
  const m = opts.motors.find((x) => motorKey(x.die, x.config, x.card_id, x.kind) === motorKey(ed.die, ed.config, ed.cardId, ed.motorKind));
  const badMotor = (ed.die || ed.config || ed.cardId) && (!m || !!m.unusable);
  const badProp = ed.propId && !opts.propellers.some((p) => p.id === ed.propId);
  if (badMotor) return { ...ed, die: '', config: '', cardId: '', motorKind: '', vRef: '', propId: badProp ? '' : ed.propId };
  return { ...ed, propId: badProp ? '' : ed.propId,
    vRef: m?.kind === 's1' && ed.vRef.trim() === '' && m.map_bus_v != null ? String(m.map_bus_v) : ed.vRef };
}

export function validateEditor(raw: unknown): FlightEditor | null {
  if (!raw || typeof raw !== 'object') return null;
  const d = defaultEditor();
  const r = raw as Record<string, unknown>;
  for (const k of Object.keys(d) as (keyof FlightEditor)[]) {
    if (k === 'src') continue;
    if (typeof r[k] !== typeof d[k]) return null;
  }
  const src = (r.src ?? {}) as Record<string, unknown>;
  for (const k of Object.keys(d.src) as FrameKey[]) if (!SOURCES.includes(src[k] as FrameSource)) return null;
  if (!['quad_x', 'hex', 'octo'].includes(r.layout as string) || !['hover', 'goto', 'helix'].includes(r.kind as string)) return null;
  return raw as FlightEditor;
}

export interface Built { vehicle?: Record<string, unknown>; mission?: Record<string, unknown>; errors: Record<string, string> }

const num = (s: string): number => (s.trim() === '' ? NaN : Number(s));

export function toBody(e: FlightEditor): Built {
  const errors: Record<string, string> = {};
  const get = (k: keyof FlightEditor, lo?: number): number => {
    const v = num(String(e[k]));
    if (!Number.isFinite(v) || (lo !== undefined && v < lo)) errors[k] = 'bad';
    return v;
  };
  if (!(e.die && e.config) && !e.cardId) errors.motor = 'missing';
  if (!e.propId) errors.propId = 'missing';
  const mass = get('mass', 1e-6); const arm = get('arm', 1e-3); const ixx = get('ixx', 1e-9); const iyy = get('iyy', 1e-9); const izz = get('izz', 1e-9);
  const cda = get('cda', 0); const jr = get('jr', 1e-12); const cells = get('cells', 1); const ah = get('ah', 1e-3);
  const iBw = get('iBw', 1); const av = get('avionics', 0); const dur = get('duration', 1e-3); const dt = get('dt', 1e-4); const tilt = get('tilt');
  const z = get('z');
  const traj: Record<string, unknown> = { kind: e.kind };
  if (e.kind === 'hover') traj.position = [0, 0, z];
  if (e.kind === 'goto') { traj.from = [0, 0, z]; traj.to = [get('gx'), get('gy'), get('gz')]; traj.duration_s = get('gT', 1e-3); }
  if (e.kind === 'helix') {
    traj.center = [0, 0, z]; traj.radius_x_m = get('radius', 0); traj.radius_y_m = get('radius', 0); traj.period_s = get('period', 1e-3);
    traj.climb_rate_ms = get('climb'); traj.heading_rate_deg_s = get('headingRate');
  }
  if (e.vRef.trim() !== '' && !(num(e.vRef) > 0)) errors.vRef = 'bad';
  if (Object.keys(errors).length) return { errors };
  // the server resolves it exactly as the Mission tab does: a stored S1 model, an estimate from the card, or one from the stored duties
  const motor: Record<string, unknown> = { kind: 'mission', die: e.die, config: e.config, motor_kind: e.motorKind };
  if (e.cardId) motor.card_id = e.cardId;
  if (e.vRef.trim() !== '') motor.v_ref = num(e.vRef);
  return {
    errors,
    vehicle: {
      schema: 'flight-vehicle-1', name: 'page',
      frame: { layout: e.layout, arm_m: arm, mass_kg: mass, inertia_kgm2: [ixx, iyy, izz], drag_area_m2: cda, rotor_inertia_kgm2: jr },
      frame_source: e.src, motor, propeller: { id: e.propId },
      battery: { chemistry: e.chemistry, cells_s: cells, capacity_ah: ah }, controller: { i_bw_hz: iBw, avionics_W: av },
    },
    mission: { schema: 'flight-mission-1', duration_s: dur, dt_s: dt, trajectory: traj, initial: { tilt_deg: tilt, position: [0, 0, z] } },
  };
}

/** The spans [t0, t1] where any rotor sat at its torque limit (margin <= 0), from the logged series. */
export function saturationSpans(t: number[], margin: number[][]): [number, number][] {
  const out: [number, number][] = [];
  let start: number | null = null;
  for (let i = 0; i < t.length; i++) {
    const hit = margin[i].some((m) => m <= 0.001);
    if (hit && start === null) start = t[i];
    if (!hit && start !== null) { out.push([start, t[i]]); start = null; }
  }
  if (start !== null && t.length) out.push([start, t[t.length - 1]]);
  return out;
}

export const placeholderKeys = (e: FlightEditor): FrameKey[] => (Object.keys(e.src) as FrameKey[]).filter((k) => e.src[k] === 'placeholder');
