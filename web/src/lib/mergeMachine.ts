/**
 * A geometry write applied to the copy a browser keeps (an account that does not write the server's machine): the rule of the server's
 * `merge_machine` (src/motor_ai_sim/geometry/motor_geometry.py), so that both hold the same machine after the same load.
 *
 * A stored machine does not carry an option it does not use, so a load SILENT on one of the keys below means "without it".  A plain spread
 * kept the value of the motor loaded before, and `?geo=` sent it with every solve: a motor without chamfers was solved with the magnets, the
 * pocket corners or the smooth outer diameter of the previous one.  Pure.
 */

/** `_WHOLE_LAMINATION_KEYS`: a patch that states all of them is a whole machine, not an edit. */
export const WHOLE_LAMINATION_KEYS = ['stator_diameter', 'core_thickness', 'slot_height', 'tooth_width', 'tooth2_width', 'cut_width'] as const;
/** The registry entries with `reset_on_whole_load`, and the notch flag (its own rule on the server, the same effect). */
export const WHOLE_LOAD_ABSENT_KEYS = ['wire_bore_margin', 'magnet_width', 'magnet_chamfer', 'pocket_corner_r', 'pocket_follows_chamfer',
  'magnet_heel', 'magnet_chamfer_bottom', 'rotor_rib_root_fillet_r', 'stator_outer_notches'] as const;

/** `whole`: true = the caller loads a machine (a sparse one too); left out = a patch with a whole lamination is one. */
export function mergeMachine<T extends object>(base: T | null | undefined, patch: object, whole?: boolean): T {
  // an empty value says nothing: the one that is there stands
  const said = Object.fromEntries(Object.entries(patch).filter(([, v]) => v !== null && v !== undefined));
  const merged: Record<string, unknown> = { ...(base ?? {}), ...said };
  if (whole ?? WHOLE_LAMINATION_KEYS.every((k) => k in said)) {
    for (const k of WHOLE_LOAD_ABSENT_KEYS) if (!(k in said)) delete merged[k];
  }
  return merged as T;
}
