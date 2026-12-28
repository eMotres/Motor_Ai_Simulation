// What the background thread of the 3-D field view does with a request: from "draw this" to triangles.  Kept apart from the worker file so that node can test it.
//
// One request describes the WHOLE picture; the answer holds only the pieces that changed since the last answer (a piece is named by its slot and remembered by
// the key of what went into it).  So a slider that moves one section computes one face, and switching the arrows on computes the arrows.
import { packedArrays } from './fieldVolumePack.ts';
import { volumeFrom, type FieldVolume, type Quantity, type Range, type Soup, type VolumeField } from './fieldVolume.ts';
import { sectionPlan, type SectionDef, type SectionFace, type Vec } from './fieldSections.ts';
import { arrowsOn, flatMap, tubes, type FlatMap, type Mesh3 } from './fieldVolumeShapes.ts';

export interface PictureRequest {
  quantity: Quantity;
  smooth: boolean;
  /** the whole motor or only what was solved */
  whole: boolean;
  /** part numbers not drawn (of the mesh and of the winding) */
  hidden: number[];
  bodies: boolean;
  faces: boolean;
  /** air on the sections (the gap, the slots, the space over the end turns) */
  air: boolean;
  arrows: boolean;
  lines: boolean;
  outline: boolean;
  /** the borders of the solved cells on what is drawn */
  mesh?: boolean;
  sections: SectionDef[];
  /** mm between arrows; lines per level */
  arrowStep: number;
  lineCount: number;
  lineRadius: number;
}
/** `group`, `own`: the place in the clip groups (fieldSections.ts); -1 = an ordinary body, -2 = never cut */
/** `hatch`: a place without a value is shown as "not calculated", because the field on the screen belongs on this body */
export interface Piece { kind: 'soup' | 'lines'; pos: Float32Array; val?: Float32Array; reg?: Float32Array; group: number; own: number; hatch?: boolean }
export interface PictureAnswer {
  /** changed pieces by slot; a slot that is not in `slots` is gone */
  pieces: Record<string, Piece>;
  slots: string[];
  maps: Record<string, FlatMap>;
  mapSlots: string[];
  /** ends of the values, taken from the cells themselves: smoothing would hide a damaged corner; `of` = the field asked for */
  range: (Range & { of?: string }) | null;
  /** the same for the strips of the winding alone and for all the rest alone, when the picture holds both */
  ranges: { coil: Range; rest: Range } | null;
  /** what each kind of piece took, ms */
  ms: Record<string, number>;
}
export interface MeshInfo { regions: FieldVolume['regions']; airId: number; extent: ReturnType<FieldVolume['extent']>; cells: number; tets: number; copies: number; ms: number; coil: boolean; /** where the stack ends, mm */ stack: [number, number] }

/** `NaN` cannot travel through a vertex shader: "no value here" is a number no field has. */
export const NO_VALUE = -1e30;
const clean = (a: Float32Array): Float32Array => { for (let i = 0; i < a.length; i++) if (a[i] !== a[i]) a[i] = NO_VALUE; return a; };
const now = (): number => performance.now();
/** Arrows in the open air stand this much wider than those on the bodies: closer ones would hide the machine.  Never more than eight of them over the radius. */
const AIR_STEP = 1.7;
const both = (a: Float32Array, b: Float32Array): Float32Array => { const c = new Float32Array(a.length + b.length); c.set(a); c.set(b, a.length); return c; };
const joined = (a: Mesh3, b: Mesh3): Mesh3 => ({ pos: both(a.pos, b.pos), val: both(a.val, b.val), reg: both(a.reg, b.reg) });
/** Fields that live on the strips of the winding, not on the mesh. */
export const onCoil = (field: string): boolean => field.startsWith('coil_');

/** One scale for the mesh and the strips; a part without a value (NaN) does not count. */
export function widest(a: Range | null, b: Range | null): Range | null {
  if (!a || !b) return a ?? b;
  if (!Number.isFinite(a.max)) return b; if (!Number.isFinite(b.max)) return a;
  const low = a.min <= b.min ? a : b, high = a.max >= b.max ? a : b;
  return { ...high, min: low.min, minAt: low.minAt, minReg: low.minReg, lo: Math.min(a.lo, b.lo), hi: Math.max(a.hi, b.hi), count: a.count + b.count };
}

/** How far beyond the machine the air of a section is drawn. */
export const airReach = (e: { r: number; z0: number; z1: number }): { r: number; z: number } => ({ r: e.r * 1.12, z: Math.max(Math.abs(e.z0), Math.abs(e.z1)) + 0.35 * e.r });

export class PictureMaker {
  mesh: FieldVolume | null = null;
  coil: FieldVolume | null = null;
  private keys = new Map<string, string>();
  private mapKeys = new Map<string, string>();
  private rangeKey = '';
  private range: PictureAnswer['range'] = null;
  private ranges: PictureAnswer['ranges'] = null;
  private stamp = 0;

  load(mesh: ArrayBuffer, coil: ArrayBuffer | null): MeshInfo {
    const t = now();
    this.mesh = volumeFrom(mesh); this.coil = coil ? volumeFrom(coil) : null; this.forget();
    const e = this.mesh.extent();
    if (this.coil) { const c = this.coil.extent(); e.r = Math.max(e.r, c.r); e.z0 = Math.min(e.z0, c.z0); e.z1 = Math.max(e.z1, c.z1); }
    return { regions: [...this.mesh.regions, ...(this.coil?.regions ?? [])], airId: this.mesh.airId, extent: e, cells: this.mesh.nCells, tets: this.mesh.nTet, copies: this.mesh.copies.length, ms: now() - t, coil: !!this.coil, stack: this.mesh.stack() };
  }
  forget(): void { this.keys.clear(); this.mapKeys.clear(); this.rangeKey = ''; this.stamp++; }

  field(name: string, buffer: ArrayBuffer): void {
    const { head, arrays } = packedArrays(buffer), d = arrays.data;
    if (!d || !(d.data instanceof Float32Array)) throw new Error(`field ${name}: no data`);
    const vol = onCoil(name) ? this.coil : this.mesh; if (!vol) throw new Error(`field ${name}: nothing to put it on`);
    vol.setField(name, { comps: head.comps === 3 ? 3 : 1, location: head.location === 'corner' ? 'corner' : 'cell', data: d.data } as VolumeField);
    this.forget();
  }
  /** Another rotor angle: the old values must not stay on the screen under the new name. */
  dropFields(): void { this.mesh?.clearFields(); this.coil?.clearFields(); this.forget(); }

  has(field: string): boolean { return !!(onCoil(field) ? this.coil : this.mesh)?.hasField(field); }

  picture(r: PictureRequest): PictureAnswer {
    const mesh = this.mesh; if (!mesh) throw new Error('no mesh');
    const out: PictureAnswer = { pieces: {}, slots: [], maps: {}, mapSlots: [], range: null, ranges: null, ms: {} };
    const has = this.has(r.quantity.field), strips = r.quantity.coil, hidden = new Set(r.hidden);
    const mq = has && !onCoil(r.quantity.field) ? r.quantity : null;
    const cq: Quantity | null = has && onCoil(r.quantity.field) ? r.quantity : strips && this.has(strips) ? { field: strips, part: r.quantity.part } : null, hatch = !!strips || onCoil(r.quantity.field);
    const use = (id: number): boolean => id !== mesh.airId && !hidden.has(id);
    const copies = r.whole ? mesh.copies.map((_, i) => i) : [0], coilCopies = !this.coil ? [] : r.whole ? this.coil.copies.map((_, i) => i) : [0];
    const base = JSON.stringify([this.stamp, r.quantity, r.smooth, r.whole, r.hidden, !!mq, !!cq]);
    const put = (slot: string, key: string, make: () => Piece | null, name: string): void => {
      out.slots.push(slot); if (this.keys.get(slot) === key) return;
      const t = now(), p = make(); this.keys.set(slot, key); if (p) out.pieces[slot] = p; out.ms[name] = (out.ms[name] ?? 0) + now() - t;
    };
    const soup = (s: Soup, group = -1, own = -1): Piece => ({ kind: 'soup', pos: s.pos.slice(), val: clean(s.val.slice()), reg: s.reg.slice(), group, own });

    if (r.bodies) {
      put('body', base, () => soup(mesh.surfaceSoup(mq, { use, smooth: r.smooth, copies, closed: !r.whole })), 'surfaces');
      if (this.coil) put('coil', base, () => ({ ...soup(this.coil!.surfaceSoup(cq, { use, smooth: r.smooth, copies: coilCopies, closed: true })), hatch }), 'surfaces');
    }
    if (r.outline && r.bodies) {
      const k = JSON.stringify([this.stamp, r.whole, r.hidden]);
      put('edge', k, () => ({ kind: 'lines', pos: mesh.outlineSegments({ use, copies, closed: !r.whole }), group: -1, own: -1 }), 'outlines');
      if (this.coil) put('coiledge', k, () => ({ kind: 'lines', pos: this.coil!.outlineSegments({ use, copies: coilCopies, closed: true }), group: -1, own: -1 }), 'outlines');
    }

    // the mesh the field was solved on; the strips of the winding are bodies beside it, not a part of it
    if (r.mesh && r.bodies) put('mesh', JSON.stringify([this.stamp, r.whole, r.hidden]), () => ({ kind: 'lines', pos: mesh.meshSegments({ use, copies, closed: !r.whole }), group: -1, own: -1 }), 'mesh');

    // the sections: one soup per face, used for the picture, the arrows and the flat maps
    const { groups, faces } = sectionPlan(r.sections), e = mesh.extent(), soups = new Map<string, Soup>();
    // a mesh without any field (quantity '') is looked at for its own sake: its air is drawn like a part, the winding over it
    const bare = !r.quantity.field, withAir = r.air && (!!mq || bare), limit = airReach(e);
    const cut = (f: SectionFace, vol: FieldVolume, qq: Quantity | null, cs: number[], air: boolean): Soup => {
      const slot = `${vol === mesh ? 'm' : 'c'}${air ? 'a' : ''}${f.id}:${f.index}`; const got = soups.get(slot); if (got) return got;
      const o = { use: (id: number) => (vol === mesh && id === mesh.airId ? air : use(id)), smooth: r.smooth, air, airWithin: limit, copies: cs, mesh: !!r.mesh && vol === mesh };
      const s = 'n' in f.surface ? vol.cutPlane(f.surface.n, f.surface.d, qq, o) : vol.cutCylinder(f.surface.r, qq, o);
      soups.set(slot, s); return s;
    };
    // an unrolled cylinder is a picture of its own; in the machine it would hide what lies inside
    const flat = new Set(r.sections.filter((s) => s.kind === 'cylinder' && s.flat && !s.cut).map((s) => s.id)), inScene = faces.filter((f) => !flat.has(f.id));
    if (r.faces) for (const f of inScene) {
      const k = JSON.stringify([base, f, withAir]), slot = `${f.id}:${f.index}`;
      put(`face:${slot}`, k, () => soup(cut(f, mesh, mq, copies, withAir), f.group, f.own), 'sections');
      if (r.mesh) put(`facemesh:${slot}`, JSON.stringify([this.stamp, r.whole, r.hidden, f, withAir]), () => ({ kind: 'lines', pos: cut(f, mesh, mq, copies, withAir).mesh ?? new Float32Array(0), group: f.group, own: f.own }), 'mesh');
      // copper over the air of the same section would hide the field in the slot: there only its outline is drawn
      if (this.coil && !(withAir && !cq && !bare)) put(`coilface:${slot}`, k, () => ({ ...soup(cut(f, this.coil!, cq, coilCopies, false), f.group, f.own), hatch }), 'sections');
      const line = 'n' in f.surface ? { n: f.surface.n, d: f.surface.d } : { r: f.surface.r }, lk = JSON.stringify([this.stamp, r.whole, r.hidden, f]);
      put(`faceedge:${slot}`, lk, () => ({ kind: 'lines', pos: mesh.sectionOutline({ use, copies }, line), group: f.group, own: f.own }), 'sections');
      if (this.coil) put(`coiledge:${slot}`, lk, () => ({ kind: 'lines', pos: this.coil!.sectionOutline({ use, copies: coilCopies }, line), group: f.group, own: f.own }), 'sections');
    }

    const vector = ['B', 'H', 'J'].includes(r.quantity.field) && this.has(r.quantity.field) ? r.quantity.field : this.has('B') ? 'B' : null;
    if (r.arrows && vector) {
      const key = JSON.stringify([base, inScene, groups, withAir, r.air, r.arrowStep, r.bodies || r.faces]);
      put('arrows', key, () => {
        const src = inScene.length ? inScene.map((f) => ({ soup: cut(f, mesh, mq, copies, true), face: f as SectionFace | null }))        // the air always: the field between and in front of the parts is what arrows are for
          : [{ soup: mesh.surfaceSoup(null, { use, smooth: true, copies, closed: !r.whole }), face: null }];
        const top = mesh.range({ field: vector, part: 'mag' }, false, (id) => id !== mesh.airId, false).hi || 1;
        const at = arrowsOn(mesh, src, vector, { step: r.arrowStep, top, groups, gapR: r.lineRadius, within: limit });
        // no section to stand on: with the air switched on they stand in it, round and in front of the machine, in layers across the shaft (owner 2026-12-28)
        const wide = Math.max(AIR_STEP * r.arrowStep, limit.r / 8), layers = r.air && !inScene.length ? Math.floor(limit.z / wide) : -1;
        const cloud = Array.from({ length: 2 * layers + 1 }, (_, i): { soup: Soup; face: SectionFace } => { const surface = { n: [0, 0, 1] as Vec, d: (i - layers + 0.01) * wide };
          return { soup: mesh.cutPlane(surface.n, surface.d, null, { use: (id: number) => id === mesh.airId, smooth: true, air: true, airWithin: limit, copies }), face: { id: 'air', index: i, surface, group: -1, own: -1 } as SectionFace }; });
        const a = cloud.length ? joined(at, arrowsOn(mesh, cloud, vector, { step: wide, top, groups, max: 8000, within: limit })) : at;
        // colour = magnitude.  Over a face painted with the same colours an arrow could not be seen, and beside another quantity its colour would be read on the wrong
        // scale: there it is drawn in ink, its length says the size
        const same = !!mq && r.quantity.field === vector && r.quantity.part === 'mag', painted = (id: number): boolean => (inScene.length ? r.faces && (id !== mesh.airId || withAir) : r.bodies && id !== mesh.airId);
        for (let i = 0; i < a.val.length; i++) if (!same || painted(a.reg[i])) { a.val[i] = NO_VALUE; a.reg[i] = -1; }
        return { kind: 'soup', pos: a.pos, val: a.val, reg: a.reg, group: -2, own: -1 };
      }, 'arrows');
    }
    if (r.lines && vector && vector !== 'J') {
      const z1 = Math.max(Math.abs(e.z0), Math.abs(e.z1)), levels = mesh.half || e.z0 < -0.2 * z1 ? [0.02 * z1, 0.9 * z1] : [0.5 * (e.z0 + e.z1), e.z1 * 0.98];
      put('lines', JSON.stringify([this.stamp, vector, r.whole, r.lineCount, r.lineRadius]), () => {
        const t = tubes(mesh.fieldLines(vector, { r: r.lineRadius, count: r.lineCount, levels, base: !r.whole }), Math.max(0.03, 0.005 * e.r));
        return { kind: 'soup', ...t, group: -2, own: -1 };
      }, 'lines');
    }

    for (const s of r.sections) {
      if (!s.on || !('flat' in s) || !s.flat || s.kind !== 'cylinder' || !mq) continue;
      const f = faces.find((x) => x.id === s.id); if (!f || !('r' in f.surface)) continue;
      out.mapSlots.push(s.id); const k = JSON.stringify([base, f.surface, r.hidden]); if (this.mapKeys.get(s.id) === k) continue;
      this.mapKeys.set(s.id, k); const t = now();
      const full = mesh.cutCylinder(f.surface.r, mq, { use: (id) => id === mesh.airId || use(id), smooth: r.smooth, air: true, airWithin: limit, copies });
      out.maps[s.id] = flatMap(full, { r: f.surface.r }, { width: 1440, maxHeight: 360, airId: mesh.airId, vMax: limit.z }); out.ms.maps = (out.ms.maps ?? 0) + now() - t;
    }

    if (mq || cq) {
      if (base !== this.rangeKey) {
        const t = now(); this.rangeKey = base; const rest = mq && mesh.range(mq, false, use, r.whole), coil = cq && this.coil!.range(cq, false, use, r.whole), both = widest(rest, coil);
        this.range = both && { ...both, of: r.quantity?.field }; this.ranges = rest && coil && Number.isFinite(rest.max) && Number.isFinite(coil.max) ? { rest, coil } : null; out.ms.range = now() - t;
      }
      out.range = this.range; out.ranges = this.ranges;
    }
    for (const k of [...this.keys.keys()]) if (!out.slots.includes(k)) this.keys.delete(k);
    for (const k of [...this.mapKeys.keys()]) if (!out.mapSlots.includes(k)) this.mapKeys.delete(k);
    return out;
  }
}
/** The buffers of an answer that can be handed over instead of copied. */
export function buffersOf(a: PictureAnswer): ArrayBuffer[] {
  const s = new Set<ArrayBuffer>();
  for (const p of Object.values(a.pieces)) for (const x of [p.pos, p.val, p.reg]) if (x) s.add(x.buffer as ArrayBuffer);
  for (const m of Object.values(a.maps)) { s.add(m.data.buffer as ArrayBuffer); s.add(m.reg.buffer as ArrayBuffer); }
  return [...s];
}
