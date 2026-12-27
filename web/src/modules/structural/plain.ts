/** The strength page without React: the draft of a set-up, the forms, picking helpers, numbers.  Pure, imported by node --test. */
import type { CaseResult, Excitation, Face, Geometry, Joint, Load, LoadKind, Mass, Matched, Material, Pull, Result, Run, Setup, Source, Support, SupportKind, Vec } from './types';

export interface Draft {
  name: string; bodies: Array<Material | null>; supports: Support[]; joints: Joint[]; loads: Load[]; masses: Mass[]; size: string; modes: string; power: string;
  /** the engine or drive as typed; null = the card is off and nothing of it goes into the set-up */
  excitation: ExcitationDraft | null;
}
/** The engine or drive as typed: lists are numbers separated by commas or spaces (a point for decimals). */
export interface ExcitationDraft { name: string; orders: string; off: number[]; rpmMin: string; rpmMax: string; working: string; margin: string }
export const DEFAULT_ORDERS = '2, 4, 6, 8';
export const DEFAULT_MARGIN = '10';
export const newExcitation = (): ExcitationDraft => ({ name: '', orders: DEFAULT_ORDERS, off: [], rpmMin: '', rpmMax: '', working: '', margin: DEFAULT_MARGIN });

/** A typed list of numbers, "2, 4 6;8" -> [2, 4, 6, 8]; null when one of them is not a number. */
export function numberList(s: string | undefined): number[] | null {
  const parts = String(s ?? '').split(/[\s,;]+/).filter(Boolean);
  const out = parts.map((x) => Number(x));
  return out.every((x) => Number.isFinite(x)) ? out : null;
}
export const listText = (v: readonly number[]): string => v.map((x) => String(Number(x.toPrecision(6)))).join(', ');

/** The engine or drive as the set-up carries it, or the key of the first thing that is wrong (a key of `missing` in the locale). */
export function excitationOf(e: ExcitationDraft): { excitation: Excitation } | { missing: 'excOrders' | 'excOff' | 'excRange' | 'excWorking' | 'excMargin' } {
  const orders = numberList(e.orders), working = numberList(e.working), lo = num(e.rpmMin), hi = num(e.rpmMax), margin = e.margin.trim() ? num(e.margin) : Number(DEFAULT_MARGIN);
  const uniq = (v: number[]) => [...new Set(v)].sort((a, b) => a - b);
  if (!orders || !orders.length || orders.some((x) => x <= 0) || uniq(orders).length > 24) return { missing: 'excOrders' };
  const sorted = uniq(orders), off = e.off.filter((n) => sorted.includes(n));                   // a switch of an order that is no longer typed is dropped
  if (off.length >= sorted.length) return { missing: 'excOff' };
  if (lo === null || hi === null || lo <= 0 || lo >= hi) return { missing: 'excRange' };
  if (!working || !working.length || uniq(working).length > 12 || working.some((x) => x < lo || x > hi)) return { missing: 'excWorking' };
  if (margin === null || margin < 0 || margin > 50) return { missing: 'excMargin' };
  return { excitation: { name: e.name.trim() || 'Engine', orders: sorted, off, rpm_min: lo, rpm_max: hi, working: uniq(working), margin_pct: margin } };
}
/** The orders as chips: the typed ones in order, each on or off.  Words that are not numbers give no chip. */
export function orderChips(e: Pick<ExcitationDraft, 'orders' | 'off'>): Array<{ order: number; on: boolean }> {
  const list = numberList(e.orders) ?? [];
  return [...new Set(list.filter((x) => x > 0))].sort((a, b) => a - b).map((order) => ({ order, on: !e.off.includes(order) }));
}
/** Orders of cylinders that do not work alike (half orders) and of unbalance (1): not in the default list, put in or taken out with one tick. */
export const EXTRA_ORDERS: readonly number[] = [0.5, 1, 1.5, 2.5];
export function hasExtraOrders(e: Pick<ExcitationDraft, 'orders'>): boolean {
  const list = numberList(e.orders) ?? [];
  return EXTRA_ORDERS.every((n) => list.includes(n));
}
export function toggleExtraOrders(e: ExcitationDraft): ExcitationDraft {
  const list = numberList(e.orders);
  if (!list) return e;
  const left = hasExtraOrders(e) ? list.filter((n) => !EXTRA_ORDERS.includes(n)) : [...list, ...EXTRA_ORDERS];
  const orders = [...new Set(left)].sort((a, b) => a - b);
  return { ...e, orders: listText(orders), off: hasExtraOrders(e) ? e.off.filter((n) => orders.includes(n)) : e.off.filter((n) => !EXTRA_ORDERS.includes(n)) };
}
/** One chip pressed: the order goes off, or on again; the last order that is on cannot be switched off. */
export function toggleOrder(e: ExcitationDraft, order: number): ExcitationDraft {
  if (e.off.includes(order)) return { ...e, off: e.off.filter((x) => x !== order) };
  return orderChips(e).filter((c) => c.on).length <= 1 ? e : { ...e, off: [...e.off, order].sort((a, b) => a - b) };
}
export const excitationDraft = (e: Excitation): ExcitationDraft => ({ name: e.name, orders: listText(e.orders), off: [...(e.off ?? [])], rpmMin: listText([e.rpm_min]), rpmMax: listText([e.rpm_max]), working: listText(e.working), margin: listText([e.margin_pct]) });

export type FormKind = SupportKind | LoadKind | 'mass' | 'joint';
/** What is being added: the kind and its fields as typed. */
export interface Form { kind: FormKind; v: Record<string, string> }

export const SUPPORT_KINDS: readonly SupportKind[] = ['fixed', 'bolts', 'roller', 'slide'];
export const LOAD_KINDS: readonly LoadKind[] = ['force', 'torque', 'pressure', 'g', 'temperature'];
/** The colour of every kind in the view and in the lists. */
export const COLOUR: Readonly<Record<FormKind, string>> = {
  fixed: '#2563eb', bolts: '#2563eb', roller: '#0891b2', slide: '#0891b2', force: '#059669', torque: '#dc2626', pressure: '#be185d', g: '#7c3aed', temperature: '#ea580c', mass: '#f59e0b', joint: '#64748b',
};
const PICKS: Readonly<Record<FormKind, boolean>> = {
  fixed: true, bolts: true, roller: true, slide: true, force: true, torque: true, pressure: true, g: false, temperature: false, mass: true, joint: false,
};
export const needsFaces = (k: FormKind): boolean => PICKS[k];
export const isSupport = (k: FormKind): k is SupportKind => (SUPPORT_KINDS as readonly string[]).includes(k);
export const isLoad = (k: FormKind): k is LoadKind => (LOAD_KINDS as readonly string[]).includes(k);

/** A typed number, a decimal comma allowed; null = not a number. */
export function num(s: string | undefined): number | null {
  const t = String(s ?? '').trim().replace(',', '.');
  if (!t) return null;
  const v = Number(t);
  return Number.isFinite(v) ? v : null;
}

export function emptyDraft(g: Geometry): Draft {
  return { name: '', bodies: g.bodies.map(() => null), supports: [], joints: [], loads: [], masses: [], size: String(g.size), modes: '6', power: '', excitation: null };
}

export function newForm(kind: FormKind, g: Geometry, picked: readonly number[]): Form {
  const v: Record<string, string> = { name: '' };
  if (isSupport(kind)) {
    v.stiff = 'rigid'; v.kx = ''; v.ky = ''; v.kz = ''; v.sx = ''; v.sy = ''; v.sz = '';
    if (kind === 'bolts') { v.seat = ''; v.hold = 'seat'; v.end = 'both'; }
    if (kind === 'slide') { v.x = '0'; v.y = '0'; v.z = '1'; }
  } else if (kind === 'joint') {
    v.a = '0'; v.b = '1'; v.kx = '0'; v.ky = '0'; v.kz = '0';
  } else if (kind === 'mass') {
    const c = middle(g, picked);
    v.kg = ''; v.link = 'rigid'; v.x = c ? trim(c[0]) : ''; v.y = c ? trim(c[1]) : ''; v.z = c ? trim(c[2]) : ''; v.ix = '0'; v.iy = '0'; v.iz = '0';
  } else {
    v.case = '';
    if (kind === 'pressure') v.mpa = '';
    else if (kind === 'temperature') v.dT = '';
    else { v.x = '0'; v.y = '0'; v.z = kind === 'g' ? '-1' : '0'; }
  }
  return { kind, v };
}

const trim = (x: number): string => String(Math.round(x * 100) / 100);

/** The area-weighted middle of faces. */
export function middle(g: Geometry, ids: readonly number[]): Vec | null {
  let w = 0; const c: Vec = [0, 0, 0];
  for (const i of ids) { const f = g.faces[i]; if (!f) continue; w += f.area; for (let k = 0; k < 3; k += 1) c[k] += f.area * f.centre[k]; }
  return w > 0 ? [c[0] / w, c[1] / w, c[2] / w] : null;
}

export type Row = { into: 'supports'; row: Support } | { into: 'loads'; row: Load } | { into: 'masses'; row: Mass } | { into: 'joints'; row: Joint };

/** The form as an entry of the set-up, or the names of the fields that are wrong (`faces` = nothing picked). */
export function toRow(form: Form, picked: readonly number[], g: Geometry, fallbackName: string): Row | { bad: string[] } {
  const bad: string[] = [];
  const need = (k: string, ok: (x: number) => boolean = () => true): number => { const x = num(form.v[k]); if (x === null || !ok(x)) { bad.push(k); return 0; } return x; };
  const vec = (keys: [string, string, string], zeroOk = false): Vec => {
    const x: Vec = [need(keys[0]), need(keys[1]), need(keys[2])];
    if (!zeroOk && !bad.some((b) => keys.includes(b)) && x.every((q) => q === 0)) bad.push(...keys);
    return x;
  };
  const pos = (x: number) => x >= 0;
  const name = form.v.name?.trim() || fallbackName;
  const faces = [...picked];
  const kind = form.kind;
  if (needsFaces(kind) && !faces.length) bad.push('faces');
  let out: Row;
  if (isSupport(kind)) {
    const row: Support = { kind, name, faces };
    if ((kind === 'fixed' || kind === 'bolts') && form.v.stiff === 'spring') {
      const k: Vec = [need('kx', pos), need('ky', pos), need('kz', pos)];
      if (!bad.length && k.every((q) => q === 0)) bad.push('kx', 'ky', 'kz');
      row.k = [k[0] * 1000, k[1] * 1000, k[2] * 1000];                       // kN/mm on the page, N/mm in the set-up
    }
    if ((kind === 'fixed' || kind === 'bolts') && ['sx', 'sy', 'sz'].some((q) => form.v[q]?.trim())) {          // the soft stiffness of an engine or drive
      const soft: Vec = [need('sx', pos), need('sy', pos), need('sz', pos)];
      if (!bad.some((q) => ['sx', 'sy', 'sz'].includes(q))) {
        if (soft.every((q) => q === 0)) bad.push('sx', 'sy', 'sz');
        else if (row.k && (soft.some((q, i) => q * 1000 > row.k![i]) || soft.every((q, i) => q * 1000 === row.k![i]))) bad.push('sx', 'sy', 'sz');   // never above the stiffness, and not the same
        else row.k_soft = [soft[0] * 1000, soft[1] * 1000, soft[2] * 1000];
      }
    }
    if (kind === 'slide') row.free = vec(['x', 'y', 'z']);
    if (kind === 'bolts') {
      if (faces.some((i) => g.faces[i]?.type !== 'cylinder')) bad.push('faces');
      row.hold = form.v.hold === 'wall' || form.v.hold === 'both' ? form.v.hold : 'seat';
      row.end = form.v.end === '0' ? 0 : form.v.end === '1' ? 1 : 'both';
      if (row.hold !== 'wall') { const widest = Math.max(0, ...faces.map((i) => 2 * (g.faces[i]?.radius ?? 0))); row.seat_d = need('seat', (x) => x > widest); }
    }
    out = { into: 'supports', row };
  } else if (kind === 'joint') {
    const a = Number(form.v.a), b = Number(form.v.b);
    if (a === b) bad.push('b');
    const k: Vec = [need('kx', pos), need('ky', pos), need('kz', pos)];
    out = { into: 'joints', row: { name, a, b, k: [k[0] * 1000, k[1] * 1000, k[2] * 1000] } };
  } else if (kind === 'mass') {
    out = { into: 'masses', row: { name, faces, kg: need('kg', (x) => x > 0), centre: vec(['x', 'y', 'z'], true), inertia: [need('ix', pos), need('iy', pos), need('iz', pos)], link: form.v.link === 'spread' ? 'spread' : 'rigid' } };
  } else {
    const row: Load = { kind, name, case: form.v.case?.trim() ?? '' };
    if (needsFaces(kind)) row.faces = faces;
    if (kind === 'pressure') row.mpa = need('mpa', (x) => x !== 0);
    else if (kind === 'temperature') row.dT = need('dT', (x) => x !== 0);
    else row.vector = vec(['x', 'y', 'z']);
    out = { into: 'loads', row };
  }
  return bad.length ? { bad: [...new Set(bad)] } : out;
}

/** The set-up of a draft, or the first thing that is missing (a key of the locale's `missing` block). */
export function toSetup(d: Draft, g: Geometry): { setup: Setup } | { missing: string; what?: string } {
  const i = d.bodies.findIndex((b) => !b);
  if (i >= 0) return { missing: 'material', what: g.bodies[i]?.name };
  if (!d.supports.length) return { missing: 'support' };
  const size = num(d.size), modes = num(d.modes), power = d.power.trim() ? num(d.power) : 0;
  if (size === null || size <= 0) return { missing: 'size' };
  if (modes === null || !Number.isInteger(modes) || modes < 0 || modes > 20) return { missing: 'modes' };
  if (power === null || power < 0) return { missing: 'power' };
  if (!d.loads.length && !modes) return { missing: 'load' };
  const exc = d.excitation ? excitationOf(d.excitation) : null;
  if (exc && 'missing' in exc) return { missing: exc.missing };
  if (exc && !modes) return { missing: 'excModes' };
  const supports = exc ? d.supports : d.supports.map(({ k_soft: _soft, ...rest }) => rest);                    // a soft stiffness belongs to an engine or drive
  return { setup: { bodies: d.bodies.map((material) => ({ material })), supports, joints: d.joints, loads: d.loads, masses: d.masses, modes, mesh: { size }, power_w: power > 0 ? power * 1000 : null,
    ...(exc ? { excitation: exc.excitation } : {}) } };
}

/** The set-up of a stored run as the left column shows it. */
export const draftOf = (name: string, s: Setup): Draft => ({ name, bodies: s.bodies.map((b) => b.material), supports: s.supports, joints: s.joints, loads: s.loads, masses: s.masses, size: String(s.mesh.size), modes: String(s.modes), power: s.power_w ? String(s.power_w / 1000) : '',
  excitation: s.excitation ? excitationDraft(s.excitation) : null });

/** A stored run as a draft on `g`.  With `m` (the faces found again on another revision) a lost face is left out; `changed` and `lost` name the
 *  entries somebody has to look at.  An entry that lost every face is dropped and named as lost. */
export function fromRun(name: string, s: Setup, g: Geometry, m: Matched | null): { draft: Draft; changed: string[]; lost: string[] } {
  const changed = new Set<string>(), lost = new Set<string>();
  const one = (of: string) => (id: number): number[] => {
    if (!m) return [id];
    const r = m.faces[String(id)];
    if (!r || r.face === null) lost.add(of); else if (r.state === 'changed') changed.add(of);
    return r && r.face !== null ? [r.face] : [];
  };
  const body = (b: number): number | null => (m ? m.bodies[b] ?? null : b);
  const keep = <T extends { name: string; faces: number[] }>(rows: T[]): T[] => rows.map((r) => ({ ...r, faces: r.faces.flatMap(one(r.name)) })).filter((r) => r.faces.length);
  const bodies: Array<Material | null> = g.bodies.map(() => null);
  s.bodies.forEach((b, i) => { const to = body(i); if (to !== null && to < bodies.length) bodies[to] = b.material; });
  return {
    draft: {
      name, bodies, supports: keep(s.supports), masses: keep(s.masses),
      loads: s.loads.map((l) => ({ ...l, ...(l.faces ? { faces: l.faces.flatMap(one(l.name)) } : {}), ...(l.bodies ? { bodies: l.bodies.map(body).filter((b): b is number => b !== null) } : {}) }))
        .filter((l, i) => (!needsFaces(l.kind) || (l.faces?.length ?? 0) > 0) && !(s.loads[i].bodies?.length && !l.bodies?.length)),
      joints: s.joints.flatMap((j) => { const a = body(j.a), b = body(j.b); return a !== null && b !== null ? [{ ...j, a, b }] : []; }),
      size: String(s.mesh.size), modes: String(s.modes), power: s.power_w ? String(s.power_w / 1000) : '', excitation: s.excitation ? excitationDraft(s.excitation) : null,
    }, changed: [...changed].filter((n) => !lost.has(n)), lost: [...lost],
  };
}

// ── picking ────────────────────────────────────────────────────────────────────────────────────────────────────

const dot = (a: readonly number[], b: readonly number[]) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/** The other half cylinders of the same hole (many programs write one hole as two faces), the face itself first. */
export function wholeHole(g: Geometry, id: number): number[] {
  const f = g.faces[id];
  if (!f || f.type !== 'cylinder' || !f.axis || !f.point || f.radius === undefined) return [id];
  const axis = f.axis, point = f.point, radius = f.radius;
  const span = (q: Face): [number, number] => { const lo = Math.min(...corners(q).map((c) => dot(c, axis))), hi = Math.max(...corners(q).map((c) => dot(c, axis))); return [lo, hi]; };
  const mine = span(f);
  return [id, ...g.faces.filter((q) => {
    if (q.id === id || q.body !== f.body || q.type !== 'cylinder' || !q.axis || !q.point || q.hole !== f.hole || Math.abs((q.radius ?? 0) - radius) > 1e-3) return false;
    if (Math.abs(dot(q.axis, axis)) < 1 - 1e-6) return false;
    const d = [q.point[0] - point[0], q.point[1] - point[1], q.point[2] - point[2]];
    const along = dot(d, axis);
    if (Math.sqrt(Math.max(dot(d, d) - along * along, 0)) > 1e-2) return false;
    const other = span(q);
    return Math.min(mine[1], other[1]) - Math.max(mine[0], other[0]) > 1e-3;
  }).map((q) => q.id)];
}
const corners = (f: Face): number[][] => [0, 3].flatMap((x) => [1, 4].flatMap((y) => [2, 5].map((z) => [f.box[x], f.box[y], f.box[z]])));

/** Every face of the same body that is the same as one of `ids`: holes of one radius and length with parallel axes, flats of one size and direction. */
export function equalFaces(g: Geometry, ids: readonly number[]): number[] {
  const out = new Set<number>(ids);
  for (const id of ids) {
    const f = g.faces[id];
    if (!f) continue;
    for (const q of g.faces) {
      if (out.has(q.id) || q.body !== f.body || q.type !== f.type || q.hole !== f.hole) continue;
      if (Math.abs(q.area - f.area) > 0.01 * f.area) continue;
      if (f.radius !== undefined && Math.abs((q.radius ?? 0) - f.radius) > 1e-3) continue;
      if (f.axis && (!q.axis || Math.abs(dot(f.axis, q.axis)) < 1 - 1e-6)) continue;
      if (f.normal && (!q.normal || dot(f.normal, q.normal) < 1 - 1e-6)) continue;
      out.add(q.id);
    }
  }
  return [...out];
}

/** A click on a face: it is picked, or put back when it was picked; a hole is always taken whole. */
export function togglePick(g: Geometry, picked: readonly number[], id: number): number[] {
  const all = wholeHole(g, id);
  return picked.includes(id) ? picked.filter((i) => !all.includes(i)) : [...picked, ...all.filter((i) => !picked.includes(i))];
}

/** The two ends of the picked holes by the direction they look in ("+Z"), for the choice of the side the bolt heads are on. */
export function holeSides(g: Geometry, picked: readonly number[]): [string, string] | null {
  const ends = picked.map((i) => g.faces[i]?.ends).find((e) => e && e.length === 2);
  return ends ? [side(ends[0].normal), side(ends[1].normal)] : null;
}
export function side(n: readonly number[]): string {
  const k = [0, 1, 2].reduce((a, b) => (Math.abs(n[b]) > Math.abs(n[a]) ? b : a), 0);
  return `${n[k] < 0 ? '−' : '+'}${'XYZ'[k]}`;
}

/** The number of bolts: holes, not faces (a hole of two halves is one). */
export function countHoles(g: Geometry, ids: readonly number[]): number {
  const left = new Set(ids); let n = 0;
  for (const i of ids) { if (!left.has(i)) continue; n += 1; for (const q of wholeHole(g, i)) left.delete(q); }
  return n;
}

/** The colour of every face that carries a support, a load or a mass. */
export function faceColours(d: Pick<Draft, 'supports' | 'loads' | 'masses'>): Map<number, string> {
  const out = new Map<number, string>();
  for (const l of d.loads) for (const i of l.faces ?? []) out.set(i, COLOUR[l.kind]);
  for (const m of d.masses) for (const i of m.faces) out.set(i, COLOUR.mass);
  for (const s of d.supports) for (const i of s.faces) out.set(i, COLOUR[s.kind]);
  return out;
}

// ── materials ──────────────────────────────────────────────────────────────────────────────────────────────────

/** The cards of the material library a strength run can use: isotropic, with modulus, Poisson ratio and density. */
export function usableMaterials(library: object | null | undefined): Material[] {
  const out: Material[] = [];
  for (const cards of Object.values(library ?? {})) {
    if (!cards || typeof cards !== 'object') continue;
    for (const [key, raw] of Object.entries(cards as Record<string, Record<string, unknown>>)) {
      const n = (k: string) => (typeof raw?.[k] === 'number' && Number.isFinite(raw[k]) ? raw[k] as number : null);
      const E = n('youngs_modulus_gpa'), nu = n('poisson_ratio'), rho = n('density'), cte = n('cte_ppm_k');
      if (!E || nu === null || !rho || n('youngs_modulus_transverse_gpa') !== null) continue;
      out.push({ name: key.replace(/_/g, ' '), E: E * 1000, nu, rho, yield_mpa: n('yield_strength_mpa'), alpha: cte === null ? null : cte * 1e-6 });
    }
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

// ── numbers and results ────────────────────────────────────────────────────────────────────────────────────────

/** Three figures, no exponent for the values a drawing would show. */
export function fmt(v: number | null | undefined, digits = 3): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '–';
  if (v === 0) return '0';
  const a = Math.abs(v);
  if (a < 1e-4 || a >= 1e7) return v.toExponential(digits - 1);
  const d = Math.max(0, digits - 1 - Math.floor(Math.log10(a)));
  return d ? v.toFixed(d) : Number(v.toPrecision(digits)).toLocaleString('en-US').replace(/,/g, ' ');
}

/** A number somebody typed, as he typed it: no figures added, six at most. */
export const typed = (v: number | null | undefined): string => (v === null || v === undefined ? '–' : String(Number(v.toPrecision(6))));

/** The joined faces of a case that are pulled, the strongest first: a real contact opens there. */
export const opened = (c: Pick<CaseResult, 'pulls'> | undefined): Pull[] => (c?.pulls ?? []).filter((q) => q.opens).sort((a, b) => b.pull_n - a.pull_n);

/** The joined faces as names, three at most: a bonded joint is stiffer than a real one, so the frequencies are upper bounds. */
export function bondNames(r: Pick<Result, 'bonded'>, names: readonly string[]): string[] {
  const all = (r.bonded ?? []).map(([a, b]) => `${names[a] ?? ''} / ${names[b] ?? ''}`);
  return all.length > 3 ? [...all.slice(0, 3), `+${all.length - 3}`] : all;
}

/** The result of a run that can be shown; null for none, and for a damaged one without the lists of its fine mesh. */
export const usableResult = <R extends Pick<Result, 'fine'>>(r: R | null | undefined): R | null =>
  (r && Array.isArray((r.fine as Result['fine'] | null | undefined)?.cases) && Array.isArray(r.fine.modes) ? r : null);
/** A finished run whose stored result cannot be shown or is missing (the server then sends no `result`): the page says so and offers nothing to read from it. */
export const damagedRun = (run: Pick<Run, 'status' | 'result'> | null | undefined): boolean => run?.status === 'done' && !usableResult(run.result);
/** A run from before 26 December 2026: its stress left out the zone beside rollers and the hottest place of small radii, so its safety factor may be too high. */
export const computedBefore = (r: Pick<Result, 'schema'>): boolean => r.schema !== 'structural-result-2';

/** The load case a run opens with: the lowest safety factor, without yield strengths the highest stress. */
export function worstCase(cases: ReadonlyArray<{ safety: number | null; stress: number | null; nodal: number }>): number {
  let best = 0;
  cases.forEach((c, i) => {
    const b = cases[best];
    if (c.safety !== null && b.safety !== null ? c.safety < b.safety : (c.stress ?? c.nodal) > (b.stress ?? b.nodal)) best = i;
  });
  return best;
}

/** The top of a colour scale: 1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6 or 8 times a power of ten, not below `v`. */
export function niceTop(v: number): number {
  if (!(v > 0)) return 1;
  const e = 10 ** Math.floor(Math.log10(v));
  for (const q of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (q * e >= v * (1 - 1e-9)) return Number((q * e).toPrecision(3));
  return 10 * e;
}

/** How many times the movement is drawn larger: 1, 2 or 5 times a power of ten, about 6 % of the part; never less than the true movement. */
export function drawnTimes(u: number, diagonal: number): number {
  const x = u > 0 ? 0.06 * diagonal / u : 1;
  if (!Number.isFinite(x) || x <= 1) return 1;
  const e = 10 ** Math.floor(Math.log10(x));
  return [5, 2, 1].map((q) => q * e).find((q) => q <= x * (1 + 1e-9)) ?? 1;
}

/** How a natural mode moves, from the shares of the mass that go along X, Y, Z and turn about X, Y, Z: the key of the text and the axis. */
export function modeMoves(share: readonly number[] | undefined): { key: 'along' | 'turns' | 'tilts' | 'local'; axis: string } {
  const s = share ?? [];
  const top = (from: number) => [0, 1, 2].reduce((a, b) => ((s[from + b] ?? 0) > (s[from + a] ?? 0) ? b : a), 0);
  const t = top(0), r = top(3), vt = s[t] ?? 0, vr = s[3 + r] ?? 0;
  if (Math.max(vt, vr) < 0.1) return { key: 'local', axis: '' };
  if (vt >= 0.1 && vr >= 0.1 && t !== r) return { key: 'tilts', axis: 'XYZ'[r] };
  return vt >= vr ? { key: 'along', axis: 'XYZ'[t] } : { key: 'turns', axis: 'XYZ'[r] };
}

export const pct = (x: number): string => `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(100 * x).toFixed(1)} %`;

const SOURCES: readonly string[] = ['model3d', 'document', 'upload', 'motor'];
export interface RememberedView { project: string; source: Pick<Source, 'kind' | 'id'> | null; run: string | null }
export function validView(raw: unknown): RememberedView | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const s = r.source as Record<string, unknown> | null | undefined;
  if (typeof r.project !== 'string') return null;
  return { project: r.project, run: typeof r.run === 'string' ? r.run : null, source: s && SOURCES.includes(String(s.kind)) && typeof s.id === 'string' ? { kind: s.kind as Source['kind'], id: s.id } : null };
}
