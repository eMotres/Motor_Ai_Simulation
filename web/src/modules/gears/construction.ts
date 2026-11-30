// The construction of a gearbox in the 3-D view (owner 2026-11-30): the server's non-toothed members (carrier plates, pins, bearings, housing, shafts - solids of revolution
// with their `instances`) become meshes for the application's viewer.  The groups the toggles act on, the pose of the instanced parts, the part list and the envelope are
// pure functions here (web tests import this file).  Viewer geometry, not manufacturing CAD: the server says so in each member's flags.
import type { AssemblyResult, ConstructionMember, PoseMember } from './types';
import type { MeshPart } from './mesh';
import { outlineOf } from './mesh.ts';

export type ConstructionGroup = 'bearings' | 'carriers' | 'housing' | 'shafts';
export const GROUPS: readonly ConstructionGroup[] = ['bearings', 'carriers', 'housing', 'shafts'];

const GROUP_OF: Record<string, ConstructionGroup> = {
  planet_bearing: 'bearings', input_bearing: 'bearings', output_bearing: 'bearings', pair_bearing: 'bearings',
  carrier_plate: 'carriers', carrier_post: 'carriers', carrier_hub: 'carriers', planet_pin: 'carriers',
  housing: 'housing', housing_cap: 'housing', flange_bolt: 'housing',
  input_shaft: 'shafts', output_shaft: 'shafts', shaft: 'shafts', spline: 'shafts', key: 'shafts', flange_pin: 'housing',
};
export const groupOf = (role: string): ConstructionGroup => GROUP_OF[role] ?? 'housing';

export const ROLE_COLOUR: Record<string, string> = {
  planet_bearing: '#c9d4de', input_bearing: '#c9d4de', output_bearing: '#c9d4de', pair_bearing: '#c9d4de',
  carrier_plate: '#6f8f6a', carrier_post: '#5d7d58', carrier_hub: '#6f8f6a', planet_pin: '#d9d9d9',
  housing: '#8c8c96', housing_cap: '#8c8c96', flange_bolt: '#b0b0b8', flange_pin: '#b0b0b8', spline: '#e0b040', key: '#e0b040', input_shaft: '#c07a3a', output_shaft: '#c07a3a', shaft: '#c07a3a',
};

const rad = (deg: number) => (deg * Math.PI) / 180;

/** A closed (r, z) polygon revolved about its z axis into a triangle mesh: `segments` steps round, the profile's own edges along. */
export function revolve(profile: ReadonlyArray<readonly [number, number]>, segments = 48): { vertices: number[]; faces: number[][] } {
  const n = profile.length;
  const vertices: number[] = [];
  for (let s = 0; s < segments; s++) {
    const a = (2 * Math.PI * s) / segments, c = Math.cos(a), sn = Math.sin(a);
    for (const [r, z] of profile) vertices.push(r * c, r * sn, z);
  }
  const faces: number[][] = [];
  for (let s = 0; s < segments; s++) {
    const s2 = (s + 1) % segments;
    for (let i = 0; i < n; i++) {
      const j = (i + 1) % n;
      const a = s * n + i, b = s * n + j, c = s2 * n + j, d = s2 * n + i;
      faces.push([a, b, c], [a, c, d]);
    }
  }
  // a profile that touches the axis (r = 0) closes by itself; the end caps of a solid disc are the profile's own horizontal edges
  return { vertices, faces };
}

/** Where instance `k` of a member is at the input angle: on its circle, carried round by the carrier. */
export function instanceCentre(m: ConstructionMember, k: number, inputAngleDeg: number): [number, number, number] {
  if (m.instances <= 1 && m.instance_orbit_mm === 0) return [m.center_mm[0], m.center_mm[1], m.center_mm[2]];
  const a = rad(m.instance_angle_ref_deg + (360 * k) / Math.max(1, m.instances) + m.carrier_speed_ratio_to_input * inputAngleDeg);
  return [m.center_mm[0] + m.instance_orbit_mm * Math.cos(a), m.center_mm[1] + m.instance_orbit_mm * Math.sin(a), m.center_mm[2]];
}

export interface ConstructionView { master: boolean; groups: ReadonlySet<ConstructionGroup>; hiddenStages: ReadonlySet<number> }
export const DEFAULT_VIEW: ConstructionView = { master: true, groups: new Set(GROUPS), hiddenStages: new Set() };

/** Does the view show this member?  The Construction toggle first, then its group, then its stage. */
export function shown(m: ConstructionMember, v: ConstructionView): boolean {
  return v.master && v.groups.has(groupOf(m.role)) && !v.hiddenStages.has(m.stage_index);
}

/** The meshes of the shown members at `inputAngleDeg` (`pose` is accepted for symmetry with the gears; revolved solids turn on their own axis without showing it). */
export function buildConstructionParts(assembly: AssemblyResult, _pose: Record<string, PoseMember> | null, v: ConstructionView, inputAngleDeg = 0): MeshPart[] {
  const parts: MeshPart[] = [];
  for (const m of assembly.construction ?? []) {
    if (!shown(m, v)) continue;
    const solid = revolve(m.profile_mm);
    for (let k = 0; k < Math.max(1, m.instances); k++) {
      const c = instanceCentre(m, k, inputAngleDeg);
      const vertices = solid.vertices.slice();
      for (let i = 0; i < vertices.length; i += 3) { vertices[i] += c[0]; vertices[i + 1] += c[1]; vertices[i + 2] += c[2]; }
      parts.push({ key: m.instances > 1 ? `${m.member_id}#${k}` : m.member_id, family: groupOf(m.role), colour: ROLE_COLOUR[m.role] ?? '#8a8a8a', vertices, faces: solid.faces });
    }
  }
  return parts;
}

/** The member a viewer key names (`<member_id>` or `<member_id>#<k>`), or null. */
export function memberOfKey(assembly: AssemblyResult | null, key: string | null): ConstructionMember | null {
  if (!assembly || !key) return null;
  const id = key.split('#')[0];
  return (assembly.construction ?? []).find((m) => m.member_id === id) ?? null;
}

/** One line per member for the part list: name, role, what it measures, mass (all instances), count, whether a rule gave a value. */
export function partList(assembly: AssemblyResult | null, v: ConstructionView): Array<{ member: ConstructionMember; dims: string; count: number }> {
  return (assembly?.construction ?? []).filter((m) => shown(m, v)).map((m) => ({ member: m, dims: dimsText(m), count: Math.max(1, m.instances) }));
}

const f = (x: number) => String(Math.round(x * 100) / 100);
export function dimsText(m: Pick<ConstructionMember, 'dims_mm'>): string {
  const d = m.dims_mm;
  const parts: string[] = [];
  if (d.od !== undefined && d.id !== undefined) parts.push(`${f(d.id)} x ${f(d.od)}`);
  else if (d.od !== undefined) parts.push(`Ø${f(d.od)}`);
  const along = d.width ?? d.thickness ?? d.length;
  if (along !== undefined) parts.push(`${f(along)}`);
  return parts.join(' x ');
}

/** Outer diameter x length of everything the view shows (the toothed members too: they are the gearbox). */
export function envelope(assembly: AssemblyResult | null, v: ConstructionView): { od_mm: number; length_mm: number } | null {
  if (!assembly) return null;
  let rmax = 0, zmin = Infinity, zmax = -Infinity;
  for (const p of assembly.members) {
    const o = p.outline;
    const r = o ? (o.is_internal && o.outer_diameter_mm ? o.outer_diameter_mm / 2 : Math.max(...o.outline_mm.map(([x, y]) => Math.hypot(x, y)))) : 0;
    rmax = Math.max(rmax, (p.orbital_radius_mm > 0 ? p.orbital_radius_mm : Math.hypot(p.center_mm[0], p.center_mm[1])) + r);
    zmin = Math.min(zmin, p.center_mm[2]); zmax = Math.max(zmax, p.center_mm[2] + p.face_width_mm);
  }
  for (const m of assembly.construction ?? []) {
    if (!shown(m, v)) continue;
    const rr = Math.max(...m.profile_mm.map(([r]) => r));
    const zs = m.profile_mm.map(([, z]) => m.center_mm[2] + z);
    rmax = Math.max(rmax, (m.instances > 1 || m.instance_orbit_mm > 0 ? m.instance_orbit_mm : Math.hypot(m.center_mm[0], m.center_mm[1])) + rr);
    zmin = Math.min(zmin, ...zs); zmax = Math.max(zmax, ...zs);
  }
  return Number.isFinite(zmin) ? { od_mm: 2 * rmax, length_mm: zmax - zmin } : null;
}

export const totalMassKg = (assembly: AssemblyResult | null, v: ConstructionView): number => (assembly?.construction ?? []).filter((m) => shown(m, v)).reduce((n, m) => n + m.mass_kg, 0);

/** The blank of a toothed member as a solid of revolution on the MEAN of the tip and root diameters (an internal gear: the ring between that circle and its blank diameter),
 *  minus the through bore, times the face width and the steel density: an estimate, said as one. */
export function gearBlankMassKg(o: { d_a_mm?: number; d_f_mm?: number; outer_diameter_mm?: number | null; is_internal?: boolean }, faceMm: number, boreMm = 0): number {
  const dm = ((o.d_a_mm ?? 0) + (o.d_f_mm ?? 0)) / 2;
  const area = o.is_internal && o.outer_diameter_mm ? (Math.PI / 4) * (o.outer_diameter_mm ** 2 - dm ** 2) : (Math.PI / 4) * (dm ** 2 - boreMm ** 2);
  return Math.max(0, area) * faceMm * 7850e-9;                                    // mm3 -> m3 x kg/m3
}

// ── the part table under the viewer (owner 2026-11-30: the tree panel is off for now; the table carries the eyes) ──────────────────────────────
export interface TableRowData {
  id: string;
  kind: 'gear' | 'construction';
  stage: number;
  role: string;
  /** construction rows: the member's own name; gear rows: '' (the screen names them by role and stage) */
  name: string;
  dims: string;
  count: number;
  mass_kg: number | null;
  /** the mass is an estimate from the tooth blank, not the core's number (the assembly answer carries none) */
  mass_estimate?: boolean;
  derived: boolean;
  derived_fields: string[];
  flags: string[];
  bearing_name: string | null;
  /** the keys of every mesh this row draws: hiding the row hides them all (every instance) */
  keys: string[];
  /** what a tap on the row selects in the viewer (the first mesh) */
  selectKey: string;
}

/** One row per part: the toothed members grouped by stage and role (the 3 planets of a stage are ONE row), then the construction members as the server lists them. */
export function tableRows(assembly: AssemblyResult | null, v: ConstructionView): TableRowData[] {
  if (!assembly) return [];
  const rows: TableRowData[] = [];
  const byGear = new Map<string, typeof assembly.members>();
  for (const p of assembly.members) {
    const k = `${p.stage_index}|${p.role}`;
    byGear.set(k, [...(byGear.get(k) ?? []), p]);
  }
  for (const [k, ps] of byGear) {
    const o = outlineOf(ps[0], assembly.outlines) as unknown as { z?: number; m_n_mm?: number; d_a_mm?: number; d_f_mm?: number; outer_diameter_mm?: number | null; is_internal?: boolean } | null;
    const dims = o ? [`z${o.z ?? '?'}`, o.m_n_mm !== undefined ? `m${f(o.m_n_mm)}` : '', `b${f(ps[0].face_width_mm)}`].join(' ') : '';
    rows.push({ id: `g:${k}`, kind: 'gear', stage: ps[0].stage_index, role: ps[0].role, name: '', dims, count: ps.length,
      mass_kg: o ? gearBlankMassKg(o, ps[0].face_width_mm, ps[0].bore_mm ?? 0) * ps.length : null, mass_estimate: true, derived: false, derived_fields: [], flags: ps[0].flags ?? [],
      bearing_name: null, keys: ps.map((p) => p.name), selectKey: ps[0].name });
  }
  for (const m of assembly.construction ?? []) {
    if (!shown(m, v)) continue;
    const n = Math.max(1, m.instances);
    rows.push({ id: `c:${m.member_id}`, kind: 'construction', stage: m.stage_index, role: m.role, name: m.name, dims: dimsText(m), count: n, mass_kg: m.mass_kg, derived: m.derived, derived_fields: m.derived_fields,
      flags: m.flags, bearing_name: m.bearing_name, keys: n > 1 ? Array.from({ length: n }, (_, k) => `${m.member_id}#${k}`) : [m.member_id], selectKey: n > 1 ? `${m.member_id}#0` : m.member_id });
  }
  return rows;
}

/** The mesh keys the view hides when these rows are hidden (what `UnifiedViewer`'s `hiddenNames` takes). */
export function hiddenKeysOf(rows: readonly TableRowData[], hiddenRows: ReadonlySet<string>): Set<string> {
  return new Set(rows.filter((r) => hiddenRows.has(r.id)).flatMap((r) => r.keys));
}

/** The eye of a row: hidden -> shown and shown -> hidden (a new set; the old one is untouched). */
export function toggleRow(hidden: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(hidden);
  if (next.has(id)) next.delete(id); else next.add(id);
  return next;
}

// ── a row picked in the table, or a part picked in the view ───────────────────────────────────────────────────────────────────────────────────
/** A click on a row: lights it; a second click on the same row clears it. */
export const pickRow = (current: string | null, id: string): string | null => (current === id ? null : id);

/** The row that draws the mesh a view click named (every instance of a part is one row), or null. */
export const rowOfKey = (rows: readonly TableRowData[], name: string | null): TableRowData | null => (name ? rows.find((r) => r.keys.includes(name)) ?? null : null);

/** Every mesh of the picked row: all three planets, all three pins - what the viewer lights (the rest is dimmed). */
export const highlightKeys = (rows: readonly TableRowData[], pickedId: string | null): Set<string> => new Set(pickedId ? rows.find((r) => r.id === pickedId)?.keys ?? [] : []);
