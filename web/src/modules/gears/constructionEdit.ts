// The editor's Construction block (owner 2026-11-30): the request fields the stage specs carry for the pin, the carrier, the ring fixation, the shafts and the torque joints,
// and the gearbox's through bore - as plain objects in `stage.extra` (kept and sent back by plain.ts).  Pure functions here; the screen is components/ConstructionBlock.tsx.
import type { PlainStage } from './types';
import { pitchDiameter, rackDepth } from './plain.ts';

export type PartKey = 'planet_pin' | 'carrier' | 'ring_rim_fixation' | 'input_shaft_section' | 'output_shaft_section';
export interface FieldDef { key: string; kind: 'number' | 'select'; options?: readonly string[]; step?: number }

/** The fields each part shows (the server's own names: a 422 path /stages/i/<part>/<key> lands on its field). */
export const PART_FIELDS: Record<PartKey, FieldDef[]> = {
  planet_pin: [{ key: 'diameter_mm', kind: 'number' }, { key: 'span_mm', kind: 'number' }, { key: 'seat_length_mm', kind: 'number' }, { key: 'mounting', kind: 'select', options: ['straddle', 'cantilever'] }],
  carrier: [{ key: 'n_plates', kind: 'select', options: ['1', '2'] }, { key: 'plate_thickness_mm', kind: 'number' }, { key: 'pin_diameter_mm', kind: 'number' }, { key: 'n_posts', kind: 'number', step: 1 },
    { key: 'arm_width_mm', kind: 'number' }, { key: 'arm_thickness_mm', kind: 'number' }, { key: 'arm_length_mm', kind: 'number' }],
  ring_rim_fixation: [{ key: 'rim_thickness_mm', kind: 'number' }, { key: 'fixation_kind', kind: 'select', options: ['bolts', 'pins'] }, { key: 'n_fasteners', kind: 'number', step: 1 },
    { key: 'fastener_diameter_mm', kind: 'number' }, { key: 'bolt_circle_diameter_mm', kind: 'number' }, { key: 'flange_thickness_mm', kind: 'number' }],
  input_shaft_section: [{ key: 'diameter_mm', kind: 'number' }],
  output_shaft_section: [{ key: 'diameter_mm', kind: 'number' }],
};

export type Obj = Record<string, unknown>;
export const getPart = (s: PlainStage, key: string): Obj | null => {
  const v = s.extra?.[key];
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : null;
};

/** The stage with `key` set to `value` (an object), or removed (`null`).  Everything else of the stage's extras stays. */
export function setPart(s: PlainStage, key: string, value: Obj | null): PlainStage {
  const extra = { ...(s.extra ?? {}) };
  if (value === null) delete extra[key]; else extra[key] = value;
  return { ...s, extra: Object.keys(extra).length ? extra : undefined };
}

export const setField = (s: PlainStage, part: string, field: string, v: number | string): PlainStage => {
  const cur = getPart(s, part);
  return cur ? setPart(s, part, { ...cur, [field]: v }) : s;
};

const ringRoot = (s: PlainStage): number => {
  const g = s.gears.ring;
  return g ? pitchDiameter(g) + 2 * g.m_n_mm * (rackDepth(g) - (g.x ?? 0)) : 0;       // an internal gear's root circle lies outside its pitch circle; positive x moves its teeth inward
};

/** A first value for a part someone adds: from the stage's own gears, so the form opens valid (the server still checks every field). */
export function defaultPart(key: PartKey, s: PlainStage): Obj {
  const planet = s.gears.planet;
  const ring = s.gears.ring;
  const pinD = Number(getPart(s, 'planet_pin')?.diameter_mm ?? 4);
  switch (key) {
    case 'planet_pin': return { diameter_mm: 4, span_mm: (planet?.b_mm ?? 10) + 2, seat_length_mm: 3, mounting: 'straddle' };
    case 'carrier': return { pin_diameter_mm: pinD, plate_thickness_mm: 1.5, n_plates: 2, n_posts: s.n_planets ?? 3, arm_width_mm: pinD, arm_thickness_mm: pinD, arm_length_mm: planet?.b_mm ?? 10 };
    case 'ring_rim_fixation': {
      const root = Math.round(ringRoot(s) * 100) / 100;
      return { d_f_ring_mm: root, rim_thickness_mm: 3, b_ring_mm: ring?.b_mm ?? 10, m_n_mm: ring?.m_n_mm ?? 1, fixation_kind: 'bolts', n_fasteners: 6, fastener_diameter_mm: 3,
        bolt_circle_diameter_mm: Math.round((root + 2 * 3 + 6) * 100) / 100, flange_thickness_mm: 4 };
    }
    case 'input_shaft_section': return { name: 'input shaft', diameter_mm: 6 };
    case 'output_shaft_section': return { name: 'output shaft', diameter_mm: 8 };
  }
}

// ── the torque joints: one choice per joint ──────────────────────────────────────────────────────────────────────────────────────
export type JointSide = 'in' | 'out';
export type JointChoice = '' | 'integral' | 'key' | 'spline';
const SPEC = (side: JointSide) => (side === 'in' ? 'key_or_spline_in' : 'key_or_spline_out');
const FLAG = (side: JointSide) => (side === 'in' ? 'input_joint' : 'output_joint');

/** What the joint is now: not set, integral (one part, no joint), a key or a spline. */
export function jointChoice(s: PlainStage, side: JointSide): JointChoice {
  if (s.extra?.[FLAG(side)] === 'integral') return 'integral';
  const spec = getPart(s, SPEC(side));
  return spec?.kind === 'spline' ? 'spline' : spec?.kind === 'key' ? 'key' : '';
}

/** Choose a joint: integral removes any key or spline (they exclude each other); a key / spline removes the integral mark; '' removes both. */
export function setJoint(s: PlainStage, side: JointSide, choice: JointChoice, shaftDiameter = 6): PlainStage {
  const extra = { ...(s.extra ?? {}) };
  delete extra[FLAG(side)];
  const prev = getPart(s, SPEC(side));
  if (choice === 'integral') { delete extra[SPEC(side)]; extra[FLAG(side)] = 'integral'; }
  else if (choice === '') delete extra[SPEC(side)];
  else extra[SPEC(side)] = { ...(prev ?? {}), name: String(prev?.name ?? (side === 'in' ? 'input joint' : 'output joint')), kind: choice, pitch_or_shaft_diameter_mm: Number(prev?.pitch_or_shaft_diameter_mm ?? shaftDiameter),
    effective_length_mm: Number(prev?.effective_length_mm ?? 8), ...(choice === 'key' ? { key_width_mm: Number(prev?.key_width_mm ?? 2), key_height_mm: Number(prev?.key_height_mm ?? 2), n_keys: Number(prev?.n_keys ?? 1) } : { tooth_contact_height_mm: Number(prev?.tooth_contact_height_mm ?? 0.5) }) };
  return { ...s, extra: Object.keys(extra).length ? extra : undefined };
}

export const JOINT_FIELDS: Record<'key' | 'spline', FieldDef[]> = {
  key: [{ key: 'pitch_or_shaft_diameter_mm', kind: 'number' }, { key: 'effective_length_mm', kind: 'number' }, { key: 'key_width_mm', kind: 'number' }, { key: 'key_height_mm', kind: 'number' }, { key: 'n_keys', kind: 'number', step: 1 }],
  spline: [{ key: 'pitch_or_shaft_diameter_mm', kind: 'number' }, { key: 'effective_length_mm', kind: 'number' }, { key: 'tooth_contact_height_mm', kind: 'number' }],
};
