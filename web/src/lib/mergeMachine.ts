// SPDX-License-Identifier: Apache-2.0
// Copyright (C) MOTRES d.o.o. and contributors
/**
 * The browser's copy of the server's ONE machine merge, `geometry.motor_geometry.merge_machine` (identity refactor
 * step 4): the machine that results when `patch` is applied over `base`, with the optional geometry keys decided the
 * way the server decides them.  The local store (an ordinary user's own copy, `?geo=` carries it) and the server
 * then hold the same machine after the same apply.
 *
 * The key lists below are a MIRROR of the Python registry; `tests/test_web_merge_machine_pin.py` reads this file and
 * fails when they drift.  A new optional key is one entry there AND one entry here.
 */

/** A geometry dict carrying ALL of these (non-null) is a whole MACHINE (`describes_whole_machine`). */
export const WHOLE_MACHINE_KEYS = [
  'stator_diameter', 'core_thickness', 'slot_height', 'tooth_width', 'tooth2_width', 'cut_width',
  'air_gap', 'magnet_height', 'rotor_house_height', 'shaft_height',
  'num_seg', 'num_slots_per_segment', 'num_poles_per_segment',
  'motor_length', 'num_wires_per_slot', 'wire_width', 'wire_height', 'insulation_thickness',
] as const;

/** A geometry dict carrying ALL of these states a whole LAMINATION (`describes_whole_lamination`, the notch-flag rule). */
export const WHOLE_LAMINATION_KEYS = [
  'stator_diameter', 'core_thickness', 'slot_height', 'tooth_width', 'tooth2_width', 'cut_width',
] as const;

/** The OD-notch flag: absent = on, stored only when off; its own six-field rule (`merge_outer_notches`). */
export const STATOR_OUTER_NOTCHES = 'stator_outer_notches';

export type MergeReset = 'load' | 'preset' | 'builder' | null;

export interface OptionalKeyEntry {
  name: string;
  scope: 'die' | 'config' | 'flag';
  resetOnWholeLoad: boolean;
  resetOnWholePreset: boolean;
  resetOnWholeBuilder: boolean;
  /** Off is stored ABSENT (only a NEW key may set it).  Such an entry also gives `absent` and `read`. */
  canonicaliseOff: boolean;
  absent?: unknown;
  read?: (g: Record<string, unknown>) => unknown;
}

/** The rotor rib-root fillet radius [mm] (`motor_geometry.RIB_ROOT_FILLET`): off = absent. */
export const RIB_ROOT_FILLET = 'rotor_rib_root_fillet_r';

/** `motor_geometry._read_rib_root_fillet_r`: absent / null / bool / word / non-finite / <= 1e-4 = 0; a numeric string is its number. */
export function readRibRootFilletR(g: Record<string, unknown> | null | undefined): number {
  const raw = g?.[RIB_ROOT_FILLET];
  if (raw === null || raw === undefined || typeof raw === 'boolean') return 0;
  let f: number;
  if (typeof raw === 'number') f = raw;
  else if (typeof raw === 'string') {
    const t = raw.trim();
    // a decimal / exponent spelling is its number (Python float()); '', a word, inf and nan are off
    if (!/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(t)) return 0;
    f = Number(t);
  } else return 0;
  return Number.isFinite(f) && f > 1e-4 ? f : 0;
}

/** Python `float(raw)` for a stored spelling: a number, or a decimal / exponent string; null for anything else (bool, word, ''). */
function pyFloat(raw: unknown): number | null {
  if (raw === null || raw === undefined || typeof raw === 'boolean') return null;
  if (typeof raw === 'number') return raw;
  if (typeof raw !== 'string') return null;
  const t = raw.trim();
  if (/^[+-]?(inf|infinity)$/i.test(t)) return t.startsWith('-') ? -Infinity : Infinity;
  if (/^[+-]?nan$/i.test(t)) return NaN;
  return /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(t) ? Number(t) : null;
}

/** `motor_geometry._read_positive_mm` (magnet_width, magnet_chamfer): absent / null / '' / bool / <= 0 / non-finite / a word = 0. */
function readPositiveMm(key: string) {
  return (g: Record<string, unknown> | null | undefined): number => {
    const f = pyFloat(g?.[key]);
    return f !== null && Number.isFinite(f) && f > 0 ? f : 0;
  };
}

/** `motor_geometry._read_pocket_corner_r`: absent / null / '' / bool / NaN / negative / a word = null (the builder's 0.5); 0 is a value. */
export function readPocketCornerR(g: Record<string, unknown> | null | undefined): number | null {
  const f = pyFloat(g?.['pocket_corner_r']);
  return f !== null && Number.isFinite(f) && f >= 0 ? f : null;
}

/** THE registry mirror (same order as `motor_geometry.OPTIONAL_KEYS`). */
export const OPTIONAL_KEYS: readonly OptionalKeyEntry[] = [
  { name: 'magnet_flat', scope: 'die', resetOnWholeLoad: false, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: false },
  { name: 'magnet_pocket_clearance', scope: 'die', resetOnWholeLoad: false, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: false },
  { name: 'sleeve_thickness', scope: 'die', resetOnWholeLoad: false, resetOnWholePreset: false, resetOnWholeBuilder: false, canonicaliseOff: false },
  { name: 'wire_bore_margin', scope: 'die', resetOnWholeLoad: true, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: false },
  { name: 'wire_omit', scope: 'config', resetOnWholeLoad: false, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: false },
  { name: 'k_end_by_turns', scope: 'config', resetOnWholeLoad: false, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: false },
  { name: STATOR_OUTER_NOTCHES, scope: 'flag', resetOnWholeLoad: false, resetOnWholePreset: false, resetOnWholeBuilder: false, canonicaliseOff: false },
  // the rectangular block magnet (2026-12-14, #1159): off is stored ABSENT
  { name: 'magnet_width', scope: 'die', resetOnWholeLoad: true, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: true,
    absent: 0, read: readPositiveMm('magnet_width') },
  { name: 'magnet_chamfer', scope: 'die', resetOnWholeLoad: true, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: true,
    absent: 0, read: readPositiveMm('magnet_chamfer') },
  { name: 'pocket_corner_r', scope: 'die', resetOnWholeLoad: true, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: true,
    absent: null, read: readPocketCornerR },
  { name: 'rotor_rib_root_fillet_r', scope: 'die', resetOnWholeLoad: true, resetOnWholePreset: true, resetOnWholeBuilder: true, canonicaliseOff: true,
    absent: 0, read: readRibRootFilletR },
];

const RESET_FLAG: Record<string, keyof OptionalKeyEntry> = {
  load: 'resetOnWholeLoad', preset: 'resetOnWholePreset', builder: 'resetOnWholeBuilder',
};

type Geo = Record<string, unknown>;

const has = (g: Geo, k: string) => Object.prototype.hasOwnProperty.call(g, k);
const isNone = (v: unknown) => v === null || v === undefined;

/** `describes_whole_machine`: every builder input present and not null. */
export function describesWholeMachine(g: Geo | null | undefined): boolean {
  const d = g ?? {};
  return WHOLE_MACHINE_KEYS.every((k) => !isNone(d[k]));
}

/** `describes_whole_lamination`: the six stator fields present and not null. */
export function describesWholeLamination(g: Geo | null | undefined): boolean {
  const d = g ?? {};
  return WHOLE_LAMINATION_KEYS.every((k) => !isNone(d[k]));
}

/** The registry keys a whole patch silent on them drops, for one reset mode (`reset_keys`). */
export function resetKeys(reset: MergeReset = 'load'): string[] {
  if (reset === null) return [];
  const flag = RESET_FLAG[reset];
  if (!flag) throw new Error(`unknown merge reset mode ${String(reset)}`);
  return OPTIONAL_KEYS.filter((e) => e[flag] === true).map((e) => e.name);
}

function isOff(e: OptionalKeyEntry, g: Geo): boolean {
  return e.read ? e.read(g) === e.absent : false;
}

/** `canonical_optional`: off of a canonicalised key is ABSENT, an on value is what its reader returns.  IN PLACE. */
export function canonicalOptional(g: Geo): Geo {
  for (const e of OPTIONAL_KEYS) {
    if (!e.canonicaliseOff || !has(g, e.name)) continue;
    if (isOff(e, g)) delete g[e.name];
    else if (e.read) g[e.name] = e.read(g);
  }
  return g;
}

export interface MergeOptions {
  /** true = the caller KNOWS the patch is a whole machine; false = never; null/undefined = infer (`describesWholeMachine` or `describesWholeLamination`). */
  whole?: boolean | null;
  /** false (default, the server's PUT): a null value says nothing.  true: a null value replaces (`merge_geo_override`). */
  keepNone?: boolean;
  /** Which registry keys a whole patch resets (default 'load', the server's PUT and /load). */
  reset?: MergeReset;
  /** Whether an explicit null notch flag NAMES the flag for the notch rule (default = keepNone). */
  nullNamesNotch?: boolean;
}

/**
 * `merge_machine(base, patch, whole=, keep_none=, reset=, null_names_notch=)`: a NEW dict, the inputs are not mutated.
 * An `undefined` value is absent (it never crosses JSON).  Derived fields are not recomputed (the server does that).
 */
export function mergeMachine<T extends object>(base: T | null | undefined, patch: object | null | undefined,
                                               opts: MergeOptions = {}): T {
  const keepNone = opts.keepNone ?? false;
  const reset: MergeReset = opts.reset === undefined ? 'load' : opts.reset;
  const whole = opts.whole ?? null;
  const b: Geo = { ...((base ?? {}) as Geo) };
  const raw: Geo = {};
  for (const [k, v] of Object.entries((patch ?? {}) as Geo)) if (v !== undefined) raw[k] = v;
  const eff: Geo = {};
  for (const [k, v] of Object.entries(raw)) if (keepNone || v !== null) eff[k] = v;
  const merged: Geo = { ...b, ...eff };
  if (Object.keys(raw).length === 0 && whole !== true) return canonicalOptional(merged) as T;
  // null = the legacy rule (held F12, review of #1144): the six stator fields or all 18 builder inputs = a whole machine
  const isWhole = whole === null ? (describesWholeMachine(raw) || describesWholeLamination(raw)) : whole;
  const resets = resetKeys(reset);
  for (const e of OPTIONAL_KEYS) {
    if (e.name === STATOR_OUTER_NOTCHES) continue;
    if (resets.includes(e.name) && isWhole && !has(eff, e.name)) delete merged[e.name];
    if (e.canonicaliseOff && has(raw, e.name) && isOff(e, raw)) delete merged[e.name];
  }
  if (whole !== false) {
    const notchPatch = (opts.nullNamesNotch ?? keepNone) ? raw : eff;
    if (Object.keys(notchPatch).length > 0 && !has(notchPatch, STATOR_OUTER_NOTCHES)
        && (whole === true || describesWholeLamination(notchPatch))) {
      delete merged[STATOR_OUTER_NOTCHES];
    }
  }
  return canonicalOptional(merged) as T;
}
