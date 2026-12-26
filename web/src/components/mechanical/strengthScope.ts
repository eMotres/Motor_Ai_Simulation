/** What the safety factor on the Mechanical tab covers, as message keys.
 *
 * The solver says which failure modes it did not evaluate, which parts are
 * hotter than their material allows and how the hub joint was idealised
 * (`strength_scope`, `hub_joint`).  This turns that into the lines the panel
 * prints; the wording is in the `mechanical` namespace.  An answer stored before
 * these blocks existed produces only the line about the static load.
 */
export interface StrengthMode { part: string; mode: string; checked: boolean; why?: string }
export interface StrengthScope {
  static_only: boolean;
  not_computed: string[];
  modes: StrengthMode[];
  missing: StrengthMode[];
  strength_temp_c: number;
  hotter_than_card: Array<{ part: string; temp_c: number }>;
  over_temperature: Array<{ part: string; temp_c: number; limit_c: number }>;
  complete: boolean;
}
export interface HubJoint {
  type: string;
  assumed_glued: boolean;
  /** the solved speed the pull is quoted at, rpm */
  rpm: number;
  tension_max_mpa: number;
  tension_mean_mpa: number;
  open_fraction?: number | null;
  /** a keyed hub: its radial fit at the solved temperatures, mm, + interference */
  fit_effective_mm?: number | null;
  /** false: nobody gave the fit; the joint was taken line to line and heat was not counted in it */
  fit_given?: boolean;
}

export interface ScopeLine {
  key: 'noFriction' | 'limitNoFriction' | 'static' | 'missing' | 'overTemp' | 'hubGlued' | 'hubGluedIdle' | 'hubKeyed' | 'hubKeyedNoFit';
  tone: 'note' | 'warn' | 'bad';
  part?: string;
  /** mode names of the `missing` line, translated by the caller */
  modes?: string[];
  mpa?: number;
  /** speeds of the limit-speed search solved without friction, of all it solved */
  n?: number;
  total?: number;
  rpm?: number;
  tempC?: number;
  limitC?: number;
  fitMm?: number;
}

export function scopeLines(
  res: { strength_scope?: StrengthScope; hub_joint?: HubJoint | null;
    cases?: Record<string, { contact?: { friction_note?: string | null } }>;
    limit_speed?: { n_solves: number; without_friction_rpm?: number[] } | null } | null | undefined,
): ScopeLine[] {
  if (!res) return [];
  const out: ScopeLine[] = [];
  const sc = res.strength_scope;
  for (const o of sc?.over_temperature ?? []) {
    out.push({ key: 'overTemp', tone: 'bad', part: o.part, tempC: o.temp_c, limitC: o.limit_c });
  }
  if (Object.values(res.cases ?? {}).some((c) => c.contact?.friction_note)) out.push({ key: 'noFriction', tone: 'warn' });
  const loose = res.limit_speed?.without_friction_rpm?.length;
  if (res.limit_speed && loose) out.push({ key: 'limitNoFriction', tone: 'warn', n: loose, total: res.limit_speed.n_solves + 1 });
  for (const part of Array.from(new Set((sc?.missing ?? []).map((m) => m.part)))) {
    out.push({ key: 'missing', tone: 'warn', part,
      modes: (sc?.missing ?? []).filter((m) => m.part === part).map((m) => m.mode) });
  }
  const hub = res.hub_joint;
  if (hub?.assumed_glued) {
    out.push(hub.tension_mean_mpa > 0
      ? { key: 'hubGlued', tone: 'warn', mpa: hub.tension_mean_mpa, rpm: hub.rpm }
      : { key: 'hubGluedIdle', tone: 'warn' });
  } else if (hub?.type === 'keyed') {
    out.push(hub.fit_given === false ? { key: 'hubKeyedNoFit', tone: 'warn' }
      : { key: 'hubKeyed', tone: 'note', fitMm: hub.fit_effective_mm ?? 0 });
  }
  out.push({ key: 'static', tone: 'note' });
  return out;
}

/** Stored contact settings without the old default of the hub (bonded, written by every page before 2026-12-24).
 *  A hub joint somebody picked carries `chosen` and stays. */
export function savedContacts<T extends object>(saved: T | null | undefined): Partial<T> {
  const out = { ...(saved ?? {}) } as Record<string, { type?: string; chosen?: boolean } | undefined>;
  if (out.shaft_rotor?.type === 'bonded' && !out.shaft_rotor.chosen) delete out.shaft_rotor;
  return out as Partial<T>;
}
