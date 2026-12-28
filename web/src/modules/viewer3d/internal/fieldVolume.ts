// The volume behind the 3-D field view: a mesh of tetrahedra or prisms with fields, cut and coloured in the browser.
//
// Pure arithmetic on typed arrays (no three.js, no React, no fetch): it runs in a Web Worker (fieldVolume.worker.ts) so that a mesh of millions of
// cells never holds the page, and in node for the tests.  Everything the viewer draws leaves here as plain triangles with one value per corner.
//
// Rules the pictures rest on:
//   * nodes are SPLIT by part: a node on the border of iron and magnet exists twice, so averaging a cell field to the nodes never mixes two materials;
//   * a cut is exact (marching tetrahedra), not a list of whole cells: the cut face is flat and its values are interpolated inside the cell;
//   * only one sector (and one half of the length) is solved.  A cut through the whole machine is done in the solved sector, once per copy, with the plane
//     turned into that copy's frame; vectors come back with the copy's rotation, mirror and sign (RESULT_FORMAT.md, section 2);
//   * NaN is "no value here" (a loss density in the air, a knee margin outside the magnets): the part is drawn in its own colour, never as zero.
import { packedArrays, type Packed } from './fieldVolumePack.ts';

export interface VolumeRegion { id: number; name: string; kind: string; material?: string }
export interface VolumeCopy { rot: number; mirror: boolean; sign: number }
export interface VolumeHeader {
  kind: 'tet' | 'prism' | 'hex';
  regions: VolumeRegion[];
  symmetry?: { sector_deg?: number; half_length?: boolean; copies?: Array<{ rot_deg?: number; mirror_z?: boolean; sign?: number }> };
}
/** One drawable triangle soup: x,y,z triples; one value and one part number per corner; the tetrahedron and the copy each triangle came from. */
export interface Soup { pos: Float32Array; val: Float32Array; reg: Float32Array; tet: Uint32Array; copy: Uint8Array; /** the borders of the solved cells on a section, x,y,z pairs (only when asked for) */ mesh?: Float32Array }
export interface VectorField { comps: 3; location: 'cell' | 'corner'; data: Float32Array }
export interface ScalarField { comps: 1; location: 'cell' | 'corner'; data: Float32Array }
export type VolumeField = VectorField | ScalarField;
export type Part3 = 'mag' | 'x' | 'y' | 'z' | 'r' | 't' | 'value';
/** What is painted: a stored field and which number of it. */
/** `coil`: a field of the strips drawn on the winding together with `field` on the mesh, on one scale (the losses of all parts) */
export interface Quantity { field: string; part: Part3; coil?: string }
export interface Range { min: number; max: number; lo: number; hi: number; minAt: [number, number, number]; maxAt: [number, number, number]; minReg: number; maxReg: number; count: number }

/** Tetrahedra per cell and the local corners of each (hexahedron: six around the diagonal 0-6). */
const HEX_TETS = [[0, 1, 2, 6], [0, 2, 3, 6], [0, 3, 7, 6], [0, 7, 4, 6], [0, 4, 5, 6], [0, 5, 1, 6]];
const BLOCK = 64;
const TAU = 2 * Math.PI;

/** A Float32/Uint32 buffer that grows. */
class Grow {
  n = 0;
  a: Float32Array;
  constructor(cap = 4096) { this.a = new Float32Array(cap); }
  room(k: number): void {
    if (this.n + k <= this.a.length) return;
    const b = new Float32Array(Math.max(this.a.length * 2, this.n + k)); b.set(this.a.subarray(0, this.n)); this.a = b;
  }
  take(): Float32Array { return this.a.slice(0, this.n); }
}

export class FieldVolume {
  readonly kind: VolumeHeader['kind'];
  readonly regions: VolumeRegion[];
  readonly copies: VolumeCopy[];
  readonly sector: number;                     // rad, one solved sector
  readonly half: boolean;
  /** x,y,z of every split node, mm */
  readonly pos: Float32Array;
  /** four split nodes per tetrahedron, blocks of 64 close to each other, all solid cells before the air */
  readonly tet: Uint32Array;
  readonly reg: Uint16Array;
  /** the stored cell each tetrahedron belongs to */
  readonly cell: Uint32Array;
  /** which corner of the stored cell each tetrahedron corner is */
  readonly corner: Uint8Array;
  readonly nTet: number;
  readonly nSolid: number;
  readonly nCells: number;
  readonly nCorners: number;
  readonly airId: number;
  private readonly boxes: Float32Array;        // 6 per block: min x,y,z, max x,y,z
  private readonly fields = new Map<string, VolumeField>();
  private readonly nodal = new Map<string, Float32Array>();
  private readonly scalars = new Map<string, Float32Array>();
  private surf: { node: Uint32Array; tet: Uint32Array; reg: Uint16Array; cut: Uint8Array } | null = null;
  private tree: { boxes: Float32Array; start: number[]; count: number[] } | null = null;
  private vol: Float32Array | null = null;
  /** per stored cell, which of its six sides lie on the surface (the bits in the order of CELL_FACES[8]); null = every side that no other cell shares */
  private readonly outer: Uint8Array | null;

  constructor(head: VolumeHeader, arrays: Packed['arrays']) {
    this.kind = head.kind;
    this.regions = head.regions;
    this.airId = head.regions.find((r) => r.kind === 'air')?.id ?? 0;
    const sym = head.symmetry ?? {};
    this.sector = ((sym.sector_deg ?? 360) * Math.PI) / 180;
    this.half = !!sym.half_length;
    const cs = sym.copies?.length ? sym.copies : [{}];
    this.copies = cs.map((c) => ({ rot: ((c.rot_deg ?? 0) * Math.PI) / 180, mirror: !!c.mirror_z, sign: c.sign ?? 1 }));

    const raw = this.kind === 'prism' ? fromPrisms(arrays) : this.kind === 'hex' ? fromHexes(arrays) : fromTets(arrays);
    this.nCells = raw.nCells; this.nCorners = raw.nCorners;
    this.outer = this.kind === 'hex' && arrays.faces ? Uint8Array.from(arrays.faces.data as ArrayLike<number>) : null;
    const T = raw.reg.length;
    this.nTet = T;

    // order: solid cells first, then along a space-filling curve, so that 64 neighbours in memory are neighbours in space
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    const p = raw.p;
    for (let i = 0; i < p.length; i += 3) for (let k = 0; k < 3; k++) { const v = p[i + k]; if (v < lo[k]) lo[k] = v; if (v > hi[k]) hi[k] = v; }
    const sc = [0, 1, 2].map((k) => 1023 / Math.max(1e-9, hi[k] - lo[k]));
    const key = new Uint32Array(T);
    let solid = 0;
    for (let i = 0; i < T; i++) {
      const a = 3 * raw.t[4 * i], b = 3 * raw.t[4 * i + 1], c = 3 * raw.t[4 * i + 2], d = 3 * raw.t[4 * i + 3];
      const air = raw.reg[i] === this.airId ? 0x40000000 : 0;
      if (!air) solid++;
      key[i] = air | spread((((p[a] + p[b] + p[c] + p[d]) / 4 - lo[0]) * sc[0]) | 0) | (spread((((p[a + 1] + p[b + 1] + p[c + 1] + p[d + 1]) / 4 - lo[1]) * sc[1]) | 0) << 1)
        | (spread((((p[a + 2] + p[b + 2] + p[c + 2] + p[d + 2]) / 4 - lo[2]) * sc[2]) | 0) << 2);
    }
    this.nSolid = solid;
    const order = radixOrder(key);

    // split nodes: one per (node, part)
    const N = p.length / 3;
    const firstReg = new Int32Array(N).fill(-1), firstId = new Uint32Array(N);
    const more = new Map<number, number>();
    const src: number[] = [];
    const tet = new Uint32Array(4 * T), reg = new Uint16Array(T), cell = new Uint32Array(T), corner = new Uint8Array(4 * T);
    const R = 65536;
    let n = 0;
    const origin = new Uint32Array(4 * T < 1 ? 1 : Math.min(4 * T, N * 4 + 1024));
    for (let j = 0; j < T; j++) {
      const i = order[j], r = raw.reg[i];
      reg[j] = r; cell[j] = raw.cell ? raw.cell[i] : i;
      for (let k = 0; k < 4; k++) {
        const v = raw.t[4 * i + k];
        let id: number;
        if (firstReg[v] === r) id = firstId[v];
        else if (firstReg[v] < 0) { firstReg[v] = r; id = n; firstId[v] = n; if (n < origin.length) origin[n] = v; else src.push(v); n++; }
        else {
          const h = v * R + r; const got = more.get(h);
          if (got === undefined) { id = n; more.set(h, n); if (n < origin.length) origin[n] = v; else src.push(v); n++; } else id = got;
        }
        tet[4 * j + k] = id;
        corner[4 * j + k] = raw.corner ? raw.corner[4 * i + k] : k;
      }
    }
    const pos = new Float32Array(3 * n);
    for (let i = 0; i < n; i++) { const v = i < origin.length ? origin[i] : src[i - origin.length]; pos[3 * i] = p[3 * v]; pos[3 * i + 1] = p[3 * v + 1]; pos[3 * i + 2] = p[3 * v + 2]; }
    this.pos = pos; this.tet = tet; this.reg = reg; this.cell = cell; this.corner = corner;

    const B = Math.ceil(T / BLOCK);
    const box = new Float32Array(6 * B);
    for (let b = 0; b < B; b++) {
      let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, y1 = -Infinity, z1 = -Infinity;
      for (let q = 4 * b * BLOCK, e = Math.min(4 * T, 4 * (b + 1) * BLOCK); q < e; q++) {
        const v = 3 * tet[q], x = pos[v], y = pos[v + 1], z = pos[v + 2];
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; if (z < z0) z0 = z; if (z > z1) z1 = z;
      }
      box.set([x0, y0, z0, x1, y1, z1], 6 * b);
    }
    this.boxes = box;
  }

  get nNodes(): number { return this.pos.length / 3; }

  /** Where the stack ends, mm: the lowest and the highest place of the stator core (of the solid parts where there is none), all copies. */
  stack(): [number, number] {
    const ids = new Set(this.regions.filter((r) => r.kind === 'stator').map((r) => r.id)); let a = Infinity, b = -Infinity;
    for (let i = 0; i < this.nSolid; i++) if (ids.has(this.reg[i])) for (let k = 0; k < 4; k++) { const z = this.pos[3 * this.tet[4 * i + k] + 2]; if (z < a) a = z; if (z > b) b = z; }
    if (!Number.isFinite(a)) { const e = this.extent(); return [e.z0, e.z1]; }
    if (this.copies.some((c) => c.mirror)) { const m = Math.max(Math.abs(a), Math.abs(b)); return [-m, m]; }
    return [a, b];
  }

  /** The box of the solid parts (all copies), and the largest radius: what the sliders run over. */
  extent(): { r: number; rMin: number; z0: number; z1: number } {
    let r = 0, rMin = Infinity, z0 = Infinity, z1 = -Infinity;
    for (let q = 0; q < 4 * this.nSolid; q++) {
      const v = 3 * this.tet[q], h = Math.hypot(this.pos[v], this.pos[v + 1]), z = this.pos[v + 2];
      if (h > r) r = h; if (h < rMin) rMin = h; if (z < z0) z0 = z; if (z > z1) z1 = z;
    }
    if (!Number.isFinite(z0)) return { r: 0, rMin: 0, z0: 0, z1: 0 };
    if (this.copies.some((c) => c.mirror)) { const m = Math.max(Math.abs(z0), Math.abs(z1)); z0 = -m; z1 = m; }
    return { r, rMin, z0, z1 };
  }

  // ── fields ────────────────────────────────────────────────────────────────
  setField(name: string, f: VolumeField): void {
    this.fields.set(name, f);
    for (const m of [this.nodal, this.scalars]) for (const k of [...m.keys()]) if (k === name || k.startsWith(`${name}|`)) m.delete(k);
  }
  hasField(name: string): boolean { return this.fields.has(name); }
  clearFields(): void { this.fields.clear(); this.nodal.clear(); this.scalars.clear(); }

  private volumes(): Float32Array {
    if (this.vol) return this.vol;
    const v = new Float32Array(this.nTet), { pos, tet } = this;
    for (let i = 0; i < this.nTet; i++) v[i] = Math.abs(det(pos, tet, i)) / 6;
    return (this.vol = v);
  }

  /** The field at the split nodes: mean of the cells round the node inside ONE part, weighted by volume.  NaN cells do not count. */
  private atNodes(name: string): Float32Array {
    const got = this.nodal.get(name); if (got) return got;
    const f = this.fields.get(name)!; const C = f.comps, n = this.nNodes, E = this.nCells, K = this.nCorners;
    const out = new Float32Array(C * n), w = new Float32Array(n), vol = this.volumes(), d = f.data;
    for (let i = 0; i < this.nTet; i++) {
      const c = this.cell[i], v = vol[i] + 1e-30;
      if (f.location === 'cell') {
        const x = d[c]; if (x !== x) continue;
        for (let k = 0; k < 4; k++) { const id = this.tet[4 * i + k]; w[id] += v; for (let j = 0; j < C; j++) out[C * id + j] += v * d[j * E + c]; }
      } else {
        for (let k = 0; k < 4; k++) {
          const q = c * K + this.corner[4 * i + k]; if (d[q] !== d[q]) continue;
          const id = this.tet[4 * i + k]; w[id] += v; for (let j = 0; j < C; j++) out[C * id + j] += v * d[j * E * K + q];
        }
      }
    }
    for (let i = 0; i < n; i++) { const q = w[i] > 0 ? 1 / w[i] : NaN; for (let j = 0; j < C; j++) out[C * i + j] *= q; }
    this.nodal.set(name, out);
    return out;
  }

  /** The three factors of a copy: how x,y,z of a stored vector come back (B and H as axial vectors, a current density as a polar one). */
  private factors(field: string, c: VolumeCopy): { co: number; si: number; xy: number; z: number } {
    const polar = field === 'J';
    return { co: Math.cos(c.rot), si: Math.sin(c.rot), xy: c.sign * (c.mirror && polar ? -1 : 1), z: c.sign * (c.mirror && !polar ? -1 : 1) };
  }

  /** One number per split node (smooth) or per tetrahedron (value of the cell as solved), as seen in copy `ci`. */
  scalar(q: Quantity, ci: number, smooth: boolean): Float32Array {
    const f = this.fields.get(q.field);
    if (!f) throw new Error(`field ${q.field} is not loaded`);
    const c = this.copies[ci], m = this.factors(q.field, c);
    const flip = f.comps === 1 && ALONG_WIRE.has(q.field) && q.part !== 'mag' ? c.sign : 1;       // a current along the wire turns round in every other sector
    const tag = f.comps === 1 ? `f${flip}` : q.part === 'mag' ? 'a' : q.part === 'r' || q.part === 't' ? `s${m.xy}` : q.part === 'z' ? `s${m.z}` : `c${ci}`;
    const key = `${q.field}|${q.part}|${smooth ? 1 : 0}|${tag}`;
    const got = this.scalars.get(key); if (got) return got;
    if (this.scalars.size > 14) this.scalars.delete(this.scalars.keys().next().value!);
    const nd = smooth ? this.atNodes(q.field) : null, E = this.nCells, d = f.data;
    const n = smooth ? this.nNodes : this.nTet, out = new Float32Array(n);
    const cen = !smooth && (q.part === 'r' || q.part === 't') ? this.cellCentres() : null;
    for (let i = 0; i < n; i++) {
      let x: number, y = 0, z = 0;
      const e = smooth ? 0 : this.cell[i];
      if (nd) { x = nd[f.comps * i]; if (f.comps === 3) { y = nd[3 * i + 1]; z = nd[3 * i + 2]; } }
      else if (f.location === 'cell') { x = d[e]; if (f.comps === 3) { y = d[E + e]; z = d[2 * E + e]; } }
      else { const K = this.nCorners; x = 0; for (let k = 0; k < K; k++) { x += d[e * K + k] / K; if (f.comps === 3) { y += d[E * K + e * K + k] / K; z += d[2 * E * K + e * K + k] / K; } } }
      if (f.comps === 1) { out[i] = q.part === 'mag' ? Math.abs(x) : flip * x; continue; }
      switch (q.part) {
        case 'mag': case 'value': out[i] = Math.sqrt(x * x + y * y + z * z); break;
        case 'z': out[i] = m.z * z; break;
        case 'x': out[i] = m.xy * (m.co * x - m.si * y); break;
        case 'y': out[i] = m.xy * (m.si * x + m.co * y); break;
        default: {
          const px = cen ? cen[2 * e] : this.pos[3 * i], py = cen ? cen[2 * e + 1] : this.pos[3 * i + 1], h = Math.hypot(px, py);
          out[i] = h < 1e-9 ? 0 : (m.xy * (q.part === 'r' ? x * px + y * py : y * px - x * py)) / h;
        }
      }
    }
    this.scalars.set(key, out);
    return out;
  }

  private centres: Float32Array | null = null;
  private cellCentres(): Float32Array {
    if (this.centres) return this.centres;
    const c = new Float32Array(2 * this.nCells), w = new Float32Array(this.nCells);
    for (let i = 0; i < this.nTet; i++) for (let k = 0; k < 4; k++) { const v = 3 * this.tet[4 * i + k], e = this.cell[i]; c[2 * e] += this.pos[v]; c[2 * e + 1] += this.pos[v + 1]; w[e]++; }
    for (let e = 0; e < this.nCells; e++) { c[2 * e] /= w[e]; c[2 * e + 1] /= w[e]; }
    return (this.centres = c);
  }

  /** The vector of the cell a tetrahedron belongs to, as seen in copy `ci`. */
  vectorOf(field: string, tet: number, ci: number, out: Float64Array | number[]): void {
    const f = this.fields.get(field)!, d = f.data, e = this.cell[tet], E = this.nCells, K = this.nCorners;
    let x = 0, y = 0, z = 0;
    if (f.location === 'cell') { x = d[e]; y = d[E + e]; z = d[2 * E + e]; }
    else for (let k = 0; k < K; k++) { x += d[e * K + k] / K; y += d[(E + e) * K + k] / K; z += d[(2 * E + e) * K + k] / K; }
    const m = this.factors(field, this.copies[ci]);
    out[0] = m.xy * (m.co * x - m.si * y); out[1] = m.xy * (m.si * x + m.co * y); out[2] = m.z * z;
  }

  /** Smallest and largest value over the chosen parts with their places, and the 1 % / 99 % values the automatic scale uses. */
  range(q: Quantity, smooth: boolean, shown: (reg: number) => boolean, whole: boolean): Range {
    const R: Range = { min: Infinity, max: -Infinity, lo: 0, hi: 1, minAt: [0, 0, 0], maxAt: [0, 0, 0], minReg: 0, maxReg: 0, count: 0 };
    const signed = this.fields.get(q.field)!.comps === 3 && q.part !== 'mag' && q.part !== 'value';
    const turned = ALONG_WIRE.has(q.field) && q.part !== 'mag' ? this.copies.findIndex((c) => c.sign < 0) : -1;
    const cs = !whole ? [0] : signed ? this.copies.map((_, i) => i) : turned > 0 ? [0, turned] : [0];
    const at = (i: number, k: number, ci: number): [number, number, number] => {
      let x = 0, y = 0, z = 0;
      if (k >= 0) { const v = 3 * this.tet[4 * i + k]; x = this.pos[v]; y = this.pos[v + 1]; z = this.pos[v + 2]; }
      else for (let j = 0; j < 4; j++) { const v = 3 * this.tet[4 * i + j]; x += this.pos[v] / 4; y += this.pos[v + 1] / 4; z += this.pos[v + 2] / 4; }
      return this.toWorld(ci, x, y, z);
    };
    const keep = new Uint8Array(65536); for (const r of this.regions) keep[r.id] = shown(r.id) ? 1 : 0;
    const vol = this.volumes();
    for (const ci of cs) {
      const s = this.scalar(q, ci, smooth);
      for (let i = 0; i < this.nTet; i++) {
        if (!keep[this.reg[i]]) continue;
        if (smooth) for (let k = 0; k < 4; k++) {
          const v = s[this.tet[4 * i + k]];
          if (v < R.min) { R.min = v; R.minAt = [i, k, ci]; R.minReg = this.reg[i]; } if (v > R.max) { R.max = v; R.maxAt = [i, k, ci]; R.maxReg = this.reg[i]; }
          if (v === v) R.count++;
        } else { const v = s[i]; if (v < R.min) { R.min = v; R.minAt = [i, -1, ci]; R.minReg = this.reg[i]; } if (v > R.max) { R.max = v; R.maxAt = [i, -1, ci]; R.maxReg = this.reg[i]; } if (v === v) R.count++; }
      }
    }
    if (!(R.max >= R.min)) { R.min = NaN; R.max = NaN; R.lo = NaN; R.hi = NaN; return R; }
    // percentiles by volume from a fine histogram (a sort of millions of values would cost a second)
    const H = 4096, bins = new Float64Array(H), span = R.max - R.min || 1; let sum = 0;
    for (const ci of cs) {
      const s = this.scalar(q, ci, smooth);
      for (let i = 0; i < this.nTet; i++) {
        if (!keep[this.reg[i]]) continue;
        const v = smooth ? (s[this.tet[4 * i]] + s[this.tet[4 * i + 1]] + s[this.tet[4 * i + 2]] + s[this.tet[4 * i + 3]]) / 4 : s[i];
        if (v !== v) continue;
        const w = vol[i]; bins[Math.min(H - 1, Math.max(0, (((v - R.min) / span) * H) | 0))] += w; sum += w;
      }
    }
    const cut = (f: number) => { let a = 0; for (let i = 0; i < H; i++) { a += bins[i]; if (a >= f * sum) return R.min + ((i + 0.5) / H) * span; } return R.max; };
    R.lo = cut(0.01); R.hi = cut(0.99);
    if (!(R.hi > R.lo)) { R.lo = R.min; R.hi = R.max; }
    R.minAt = at(R.minAt[0], R.minAt[1], R.minAt[2]); R.maxAt = at(R.maxAt[0], R.maxAt[1], R.maxAt[2]);
    return R;
  }

  toWorld(ci: number, x: number, y: number, z: number): [number, number, number] {
    const c = this.copies[ci], co = Math.cos(c.rot), si = Math.sin(c.rot);
    return [co * x - si * y, si * x + co * y, c.mirror ? -z : z];
  }

  // ── cuts ──────────────────────────────────────────────────────────────────
  /** The section with the plane n·x = d, through the copies named (all when absent).  `use` says which parts are cut. */
  cutPlane(n: readonly [number, number, number], d: number, q: Quantity | null, o: CutOptions): Soup {
    return this.cut(o, q, (c) => {
      // the plane as the solved sector sees it: x' = Rz D x, so n·x' = (D Rz(-rot) n)·x
      const co = Math.cos(c.rot), si = Math.sin(c.rot);
      const a = co * n[0] + si * n[1], b = -si * n[0] + co * n[1], e = c.mirror ? -n[2] : n[2];
      const fa = Math.abs(a), fb = Math.abs(b), fe = Math.abs(e);
      return {
        level: (x, y, z) => a * x + b * y + e * z - d,
        skip: (B, i, tol) => Math.abs((a * (B[i] + B[i + 3]) + b * (B[i + 1] + B[i + 4]) + e * (B[i + 2] + B[i + 5])) / 2 - d)
          > (fa * (B[i + 3] - B[i]) + fb * (B[i + 4] - B[i + 1]) + fe * (B[i + 5] - B[i + 2])) / 2 + tol,
      };
    });
  }

  /** The section with the cylinder r = R about the motor axis; the points are put exactly on the cylinder. */
  cutCylinder(R: number, q: Quantity | null, o: CutOptions): Soup {
    const s = this.cut(o, q, () => ({
      level: (x, y) => Math.hypot(x, y) - R,
      skip: (B, i, tol) => {
        const ax = Math.max(Math.abs(B[i]), Math.abs(B[i + 3])), ay = Math.max(Math.abs(B[i + 1]), Math.abs(B[i + 4]));
        const nx = B[i] > 0 ? B[i] : B[i + 3] < 0 ? -B[i + 3] : 0, ny = B[i + 1] > 0 ? B[i + 1] : B[i + 4] < 0 ? -B[i + 4] : 0;
        return Math.hypot(ax, ay) < R - tol || Math.hypot(nx, ny) > R + tol;
      },
    }));
    for (const p of [s.pos, s.mesh ?? new Float32Array(0)]) for (let i = 0; i < p.length; i += 3) { const f = R / Math.max(1e-9, Math.hypot(p[i], p[i + 1])); p[i] *= f; p[i + 1] *= f; }
    return s;
  }

  private cut(o: CutOptions, q: Quantity | null, make: (c: VolumeCopy) => { level: (x: number, y: number, z: number) => number; skip: (B: Float32Array, i: number, tol: number) => boolean }): Soup {
    const { pos, tet, reg, boxes } = this;
    const P = new Grow(1 << 16), V = new Grow(1 << 14), G = new Grow(1 << 14), Q = new Grow(1 << 13), C = new Grow(1 << 13), M = o.mesh ? new Grow(1 << 15) : null, sides = CELL_FACES[this.nCorners];
    const keep = new Uint8Array(65536); for (const r of this.regions) keep[r.id] = o.use(r.id) ? 1 : 0;
    const L = new Float32Array(this.nNodes), seen = new Int32Array(this.nNodes).fill(-1);
    const list = o.copies ?? this.copies.map((_, i) => i);
    const lim = o.airWithin ?? null;
    const vx = new Float64Array(12), vv = new Float64Array(4);
    // a corner on the surface itself is exactly ON it: the plane of a cut sector often is the border of the solved sector, and there the last digits of the corners
    // would otherwise decide cell by cell whether its face is drawn
    const on = 1e-5 * this.extent().r;
    // A surface that lies exactly on the border of two cells takes the cell in front of it.  Where nothing is drawn in front (an end face of the stack with the air left
    // out) it takes the one just behind instead of staying empty: `front` = the faces already drawn there, by their middle, `back` = those that may stand in for them.
    const g = 4 * on, front = new Set<string>(), back: Array<{ i: number; ci: number; p: number[]; v: number[]; m: [number, number, number] }> = [];
    const nameOf = (m: readonly number[], dx = 0, dy = 0, dz = 0): string => `${Math.floor(m[0] / g + dx)},${Math.floor(m[1] / g + dy)},${Math.floor(m[2] / g + dz)}`;
    for (const ci of list) {
      const c = this.copies[ci], { level, skip } = make(c);
      const s = q && this.fields.has(q.field) ? this.scalar(q, ci, o.smooth) : null;
      const co = Math.cos(c.rot), si = Math.sin(c.rot), mz = c.mirror ? -1 : 1;
      const at = (id: number): number => { if (seen[id] !== ci) { seen[id] = ci; const l = level(pos[3 * id], pos[3 * id + 1], pos[3 * id + 2]); L[id] = Math.abs(l) < on ? 0 : l; } return L[id]; };
      const B = boxes.length / 6, last = o.air ? B : Math.ceil(this.nSolid / BLOCK);
      for (let b = 0; b < last; b++) {
        if (skip(boxes, 6 * b, on)) continue;
        for (let i = b * BLOCK, e = Math.min(this.nTet, i + BLOCK); i < e; i++) {
          if (!keep[reg[i]]) continue;
          const a0 = tet[4 * i], a1 = tet[4 * i + 1], a2 = tet[4 * i + 2], a3 = tet[4 * i + 3];
          const d0 = at(a0), d1 = at(a1), d2 = at(a2), d3 = at(a3);
          const m = (d0 > 0 ? 1 : 0) | (d1 > 0 ? 2 : 0) | (d2 > 0 ? 4 : 0) | (d3 > 0 ? 8 : 0);
          const flat = (d0 === 0 ? 1 : 0) + (d1 === 0 ? 1 : 0) + (d2 === 0 ? 1 : 0) + (d3 === 0 ? 1 : 0) === 3;       // one side lies on the surface
          if (m === 15 || (m === 0 && !flat)) continue;
          if (lim && reg[i] === this.airId) {
            // whole cells that reach inside; the drawing cuts them on the limit itself
            let r2 = Infinity, z = Infinity; for (let k = 0; k < 4; k++) { const v = 3 * tet[4 * i + k]; r2 = Math.min(r2, pos[v] * pos[v] + pos[v + 1] * pos[v + 1]); z = Math.min(z, Math.abs(pos[v + 2])); }
            if (r2 > lim.r * lim.r || z > lim.z) continue;
          }
          if (flat) {
            const p: number[] = [], v: number[] = [], q3: [number, number, number] = [0, 0, 0];
            for (let k = 0; k < 4; k++) {
              const id = tet[4 * i + k]; if (L[id] !== 0) continue; const x = pos[3 * id], y = pos[3 * id + 1], w = [co * x - si * y, si * x + co * y, mz * pos[3 * id + 2]];
              p.push(...w); v.push(!s ? NaN : o.smooth ? s[id] : s[i]); for (let d = 0; d < 3; d++) q3[d] += w[d] / 3;
            }
            if (m === 0) { back.push({ i, ci, p, v, m: q3 }); continue; }
            front.add(nameOf(q3));
          }
          const E = CASES[m], k = E.length / 2;
          for (let j = 0; j < k; j++) {
            const A = tet[4 * i + E[2 * j]], Z = tet[4 * i + E[2 * j + 1]], da = L[A], dz = L[Z], t = da / (da - dz);
            const x = pos[3 * A] + t * (pos[3 * Z] - pos[3 * A]), y = pos[3 * A + 1] + t * (pos[3 * Z + 1] - pos[3 * A + 1]);
            vx[3 * j] = co * x - si * y; vx[3 * j + 1] = si * x + co * y; vx[3 * j + 2] = mz * (pos[3 * A + 2] + t * (pos[3 * Z + 2] - pos[3 * A + 2]));
            vv[j] = !s ? NaN : o.smooth ? s[A] + t * (s[Z] - s[A]) : s[i];
          }
          if (M && M.n < 6 * MESH_LINES) for (let j = 0; j < k; j++) {
            const w = (j + 1) % k, on3 = (1 << this.corner[4 * i + E[2 * j]]) | (1 << this.corner[4 * i + E[2 * j + 1]]) | (1 << this.corner[4 * i + E[2 * w]]) | (1 << this.corner[4 * i + E[2 * w + 1]]);
            if (sides && !sides.some((f) => (on3 & ~f) === 0)) continue;
            if (Math.abs(vx[3 * j] - vx[3 * w]) + Math.abs(vx[3 * j + 1] - vx[3 * w + 1]) + Math.abs(vx[3 * j + 2] - vx[3 * w + 2]) < 1e-6) continue;
            M.room(6); for (const u of [j, w]) for (let d = 0; d < 3; d++) M.a[M.n++] = vx[3 * u + d];
          }
          P.room(18); V.room(6); G.room(6); Q.room(2); C.room(2);
          for (let tr = 0; tr < k - 2; tr++) {
            for (const j of tr === 0 ? T0 : T1) {
              const w = P.n; P.a[w] = vx[3 * j]; P.a[w + 1] = vx[3 * j + 1]; P.a[w + 2] = vx[3 * j + 2]; P.n += 3;
              V.a[V.n++] = vv[j]; G.a[G.n++] = reg[i];
            }
            Q.a[Q.n++] = i; C.a[C.n++] = ci;
          }
        }
      }
    }
    for (const t of back) {
      let there = false; for (let k = 0; k < 27 && !there; k++) there = front.has(nameOf(t.m, (k % 3) - 1, (Math.floor(k / 3) % 3) - 1, Math.floor(k / 9) - 1));
      if (there) continue;
      P.room(9); V.room(3); G.room(3); Q.room(1); C.room(1);
      for (let k = 0; k < 9; k++) P.a[P.n++] = t.p[k];
      for (let k = 0; k < 3; k++) { V.a[V.n++] = t.v[k]; G.a[G.n++] = reg[t.i]; }
      Q.a[Q.n++] = t.i; C.a[C.n++] = t.ci;
    }
    return { pos: P.take(), val: V.take(), reg: G.take(), tet: Uint32Array.from(Q.a.subarray(0, Q.n)), copy: Uint8Array.from(C.a.subarray(0, C.n)), ...(M ? { mesh: M.take() } : {}) };
  }

  // ── the surfaces of the parts ─────────────────────────────────────────────
  /** Every face of a solid part that no other cell of the same part shares.  `cut` = 1 on the planes that bound the solved sector / half: inside the machine. */
  surface(): { node: Uint32Array; tet: Uint32Array; reg: Uint16Array; cut: Uint8Array } {
    if (this.surf) return this.surf;
    const S = this.nSolid, F = 4 * S;
    let cap = 1024; while (cap < 1.5 * F) cap *= 2;
    const table = new Int32Array(cap), mask = cap - 1, dead = new Uint8Array(F), t = this.tet;
    const key = new Uint32Array(3);
    const nodes = (f: number): void => {
      const i = f >> 2, k = f & 3; let a = t[4 * i + FACES[k][0]], b = t[4 * i + FACES[k][1]], c = t[4 * i + FACES[k][2]], h: number;
      if (a > b) { h = a; a = b; b = h; } if (b > c) { h = b; b = c; c = h; } if (a > b) { h = a; a = b; b = h; }
      key[0] = a; key[1] = b; key[2] = c;
    };
    for (let f = 0; f < F; f++) {
      nodes(f); const a = key[0], b = key[1], c = key[2];
      let h = (Math.imul(a, 73856093) ^ Math.imul(b, 19349663) ^ Math.imul(c, 83492791)) & mask;
      for (;;) {
        const g = table[h];
        if (g === 0) { table[h] = f + 1; break; }
        nodes(g - 1);
        if (key[0] === a && key[1] === b && key[2] === c) { dead[f] = 1; dead[g - 1] = 1; break; }
        h = (h + 1) & mask;
      }
    }
    if (this.outer) for (let f = 0; f < F; f++) if (!dead[f]) {
      const i = f >> 2; let on = 0; for (const q of FACES[f & 3]) on |= 1 << this.corner[4 * i + q];
      const side = CELL_FACES[8].findIndex((m) => (on & ~m) === 0); if (side < 0 || !((this.outer[this.cell[i]] >> side) & 1)) dead[f] = 1;
    }
    let n = 0; for (let f = 0; f < F; f++) if (!dead[f]) n++;
    const node = new Uint32Array(3 * n), tt = new Uint32Array(n), rr = new Uint16Array(n), cut = new Uint8Array(n);
    const full = this.sector > TAU - 1e-6, co = Math.cos(this.sector), si = Math.sin(this.sector), eps = 1e-3, p = this.pos;
    let j = 0;
    for (let f = 0; f < F; f++) {
      if (dead[f]) continue;
      const i = f >> 2, k = f & 3; let onZ = this.half, onA = !full, onB = !full;
      for (let q = 0; q < 3; q++) {
        const v = t[4 * i + FACES[k][q]]; node[3 * j + q] = v;
        const x = p[3 * v], y = p[3 * v + 1], z = p[3 * v + 2];
        if (Math.abs(z) > eps) onZ = false; if (Math.abs(y) > eps || x < -eps) onA = false; if (Math.abs(si * x - co * y) > eps || co * x + si * y < -eps) onB = false;
      }
      tt[j] = i; rr[j] = this.reg[i]; cut[j] = onZ || onA || onB ? 1 : 0; j++;
    }
    return (this.surf = { node, tet: tt, reg: rr, cut });
  }

  /** The faces of the parts as triangles, for the copies named; inner planes of symmetry only when a single copy is shown (`closed`). */
  surfaceSoup(q: Quantity | null, o: { use: (r: number) => boolean; smooth: boolean; copies: number[]; closed: boolean }): Soup {
    const s = this.surface(), n = s.reg.length, keep = new Uint8Array(65536); for (const r of this.regions) keep[r.id] = o.use(r.id) ? 1 : 0;
    let m = 0; for (let i = 0; i < n; i++) if (keep[s.reg[i]] && (o.closed || !s.cut[i])) m++;
    m *= o.copies.length;
    const pos = new Float32Array(9 * m), val = new Float32Array(3 * m), reg = new Float32Array(3 * m), tet = new Uint32Array(m), copy = new Uint8Array(m);
    let j = 0;
    for (const ci of o.copies) {
      const c = this.copies[ci], co = Math.cos(c.rot), si = Math.sin(c.rot), mz = c.mirror ? -1 : 1;
      const v = q && this.fields.has(q.field) ? this.scalar(q, ci, o.smooth) : null;
      for (let i = 0; i < n; i++) {
        if (!keep[s.reg[i]] || (!o.closed && s.cut[i])) continue;
        for (let k = 0; k < 3; k++) {
          const a = s.node[3 * i + k], x = this.pos[3 * a], y = this.pos[3 * a + 1], w = 9 * j + 3 * k;
          pos[w] = co * x - si * y; pos[w + 1] = si * x + co * y; pos[w + 2] = mz * this.pos[3 * a + 2];
          val[3 * j + k] = !v ? NaN : o.smooth ? v[a] : v[s.tet[i]]; reg[3 * j + k] = s.reg[i];
        }
        tet[j] = s.tet[i]; copy[j] = ci; j++;
      }
    }
    return { pos, val, reg, tet, copy };
  }

  private edges: { ab: Uint32Array; reg: Uint16Array; cut: Uint8Array } | null = null;
  /** The outlines of the parts: edges where two faces of a part meet at more than 25 degrees. */
  private outline(): { ab: Uint32Array; reg: Uint16Array; cut: Uint8Array } {
    if (this.edges) return this.edges;
    const s = this.surface(), F = s.reg.length, N = this.nNodes, p = this.pos, open = new Map<number, number>(), ab: number[] = [], reg: number[] = [], cut: number[] = [];
    const nrm = new Float32Array(3 * F);
    for (let f = 0; f < F; f++) {
      const a = 3 * s.node[3 * f], b = 3 * s.node[3 * f + 1], c = 3 * s.node[3 * f + 2];
      const ux = p[b] - p[a], uy = p[b + 1] - p[a + 1], uz = p[b + 2] - p[a + 2], wx = p[c] - p[a], wy = p[c + 1] - p[a + 1], wz = p[c + 2] - p[a + 2];
      const x = uy * wz - uz * wy, y = uz * wx - ux * wz, z = ux * wy - uy * wx, h = Math.hypot(x, y, z) || 1;
      nrm[3 * f] = x / h; nrm[3 * f + 1] = y / h; nrm[3 * f + 2] = z / h;
    }
    const add = (a: number, b: number, f: number, g: number): void => { ab.push(a, b); reg.push(s.reg[f]); cut.push(s.cut[f] && (g < 0 || s.cut[g]) ? 1 : 0); };
    for (let f = 0; f < F; f++) for (let k = 0; k < 3; k++) {
      let a = s.node[3 * f + k], b = s.node[3 * f + ((k + 1) % 3)]; if (a > b) { const h = a; a = b; b = h; }
      const key = a * N + b, g = open.get(key);
      if (g === undefined) { open.set(key, f); continue; }
      open.delete(key);
      if (Math.abs(nrm[3 * f] * nrm[3 * g] + nrm[3 * f + 1] * nrm[3 * g + 1] + nrm[3 * f + 2] * nrm[3 * g + 2]) < 0.906) {
        ab.push(a, b); reg.push(s.reg[f]); cut.push(s.cut[f] || s.cut[g] ? 1 : 0);
      }
    }
    for (const [key, f] of open) add(Math.floor(key / N), key % N, f, -1);
    return (this.edges = { ab: Uint32Array.from(ab), reg: Uint16Array.from(reg), cut: Uint8Array.from(cut) });
  }

  /** Outline segments of the parts shown, x,y,z pairs. */
  outlineSegments(o: { use: (r: number) => boolean; copies: number[]; closed: boolean }): Float32Array {
    if (this.surface().reg.length > 1_500_000) return new Float32Array(0);
    return this.segments(this.outline(), o);
  }
  private segments(e: { ab: Uint32Array; reg: Uint16Array; cut: Uint8Array }, o: { use: (r: number) => boolean; copies: number[]; closed: boolean }): Float32Array {
    const g = new Grow(1 << 15), p = this.pos;
    for (const ci of o.copies) {
      const c = this.copies[ci], co = Math.cos(c.rot), si = Math.sin(c.rot), mz = c.mirror ? -1 : 1;
      for (let i = 0; i < e.reg.length; i++) {
        if (!o.use(e.reg[i]) || (!o.closed && e.cut[i])) continue;
        g.room(6);
        for (let k = 0; k < 2; k++) { const v = 3 * e.ab[2 * i + k], x = p[v], y = p[v + 1]; g.a[g.n++] = co * x - si * y; g.a[g.n++] = si * x + co * y; g.a[g.n++] = mz * p[v + 2]; }
      }
    }
    return g.take();
  }

  private lattice: { ab: Uint32Array; reg: Uint16Array; cut: Uint8Array } | null = null;
  /** The borders of the solved cells on the surfaces of the parts, each once. */
  private cellEdges(): { ab: Uint32Array; reg: Uint16Array; cut: Uint8Array } {
    if (this.lattice) return this.lattice;
    const s = this.surface(), F = s.reg.length, N = this.nNodes, sides = CELL_FACES[this.nCorners], at = new Map<number, number>(), ab: number[] = [], reg: number[] = [], cut: number[] = [];
    const cornerOf = (i: number, v: number): number => { for (let k = 0; k < 4; k++) if (this.tet[4 * i + k] === v) return this.corner[4 * i + k]; return 0; };
    for (let f = 0; f < F; f++) for (let k = 0; k < 3; k++) {
      let a = s.node[3 * f + k], b = s.node[3 * f + ((k + 1) % 3)];
      if (sides) { const two = (1 << cornerOf(s.tet[f], a)) | (1 << cornerOf(s.tet[f], b)); if (sides.filter((x) => (two & ~x) === 0).length < 2) continue; }
      if (a > b) { const h = a; a = b; b = h; }
      const key = a * N + b, got = at.get(key);
      if (got !== undefined) { if (!s.cut[f]) cut[got] = 0; continue; }          // on the border of the solved part and on a real surface: drawn with the surface
      at.set(key, reg.length); ab.push(a, b); reg.push(s.reg[f]); cut.push(s.cut[f]);
    }
    return (this.lattice = { ab: Uint32Array.from(ab), reg: Uint16Array.from(reg), cut: Uint8Array.from(cut) });
  }
  /** The mesh on the surfaces of the parts shown, x,y,z pairs.  A mesh too fine for all copies is drawn on the first ones. */
  meshSegments(o: { use: (r: number) => boolean; copies: number[]; closed: boolean }): Float32Array {
    const e = this.cellEdges(); return this.segments(e, { ...o, copies: o.copies.slice(0, Math.max(1, Math.floor(MESH_LINES / Math.max(1, e.reg.length)))) });
  }

  /** The outlines of the parts on a section: where a plane or a cylinder crosses their faces. */
  sectionOutline(o: { use: (r: number) => boolean; copies: number[] }, sec: { n: readonly [number, number, number]; d: number } | { r: number }): Float32Array {
    const s = this.surface(), g = new Grow(1 << 14), p = this.pos, F = s.reg.length, keep = new Uint8Array(65536); for (const r of this.regions) keep[r.id] = o.use(r.id) ? 1 : 0;
    const pt = new Float64Array(6);
    for (const ci of o.copies) {
      const c = this.copies[ci], co = Math.cos(c.rot), si = Math.sin(c.rot), mz = c.mirror ? -1 : 1;
      let a = 0, b = 0, e = 0, d = 0; const cyl = 'r' in sec;
      if (!cyl) { a = co * sec.n[0] + si * sec.n[1]; b = -si * sec.n[0] + co * sec.n[1]; e = mz * sec.n[2]; d = sec.d; }
      const f = (v: number): number => (cyl ? Math.hypot(p[v], p[v + 1]) - (sec as { r: number }).r : a * p[v] + b * p[v + 1] + e * p[v + 2] - d);
      for (let i = 0; i < F; i++) {
        if (!keep[s.reg[i]] || s.cut[i]) continue;
        const A = 3 * s.node[3 * i], B = 3 * s.node[3 * i + 1], C = 3 * s.node[3 * i + 2], da = f(A), db = f(B), dc = f(C);
        const m = (da > 0 ? 1 : 0) + (db > 0 ? 1 : 0) + (dc > 0 ? 1 : 0); if (m === 0 || m === 3) continue;
        let k = 0;
        for (const [U, W, du, dw] of [[A, B, da, db], [B, C, db, dc], [C, A, dc, da]]) if (du > 0 !== dw > 0) {
          const t = du / (du - dw), x = p[U] + t * (p[W] - p[U]), y = p[U + 1] + t * (p[W + 1] - p[U + 1]);
          pt[k] = co * x - si * y; pt[k + 1] = si * x + co * y; pt[k + 2] = mz * (p[U + 2] + t * (p[W + 2] - p[U + 2])); k += 3;
        }
        if (k === 6) { g.room(6); for (let q = 0; q < 6; q++) g.a[g.n++] = pt[q]; }
      }
    }
    return g.take();
  }

  // ── finding a point ───────────────────────────────────────────────────────
  private bvh(): NonNullable<FieldVolume['tree']> {
    if (this.tree) return this.tree;
    // the blocks lie along a space-filling curve: joining them two by two gives a tree of boxes without any sorting
    const levels: Float32Array[] = [this.boxes];
    while (levels[levels.length - 1].length > 6) {
      const a = levels[levels.length - 1], n = Math.ceil(a.length / 12), b = new Float32Array(6 * n);
      for (let i = 0; i < n; i++) for (let k = 0; k < 6; k++) { const u = a[12 * i + k], w = 12 * i + 6 + k < a.length ? a[12 * i + 6 + k] : u; b[6 * i + k] = k < 3 ? Math.min(u, w) : Math.max(u, w); }
      levels.push(b);
    }
    levels.reverse();
    const total = levels.reduce((s, l) => s + l.length, 0), boxes = new Float32Array(total), start: number[] = [], count: number[] = [];
    let o = 0; for (const l of levels) { boxes.set(l, o); start.push(o / 6); count.push(l.length / 6); o += l.length; }
    return (this.tree = { boxes, start, count });
  }

  /** Barycentric coordinates of the last found point. */
  readonly bary = new Float64Array(4);
  private inside(i: number, x: number, y: number, z: number, tol: number): number {
    const p = this.pos, t = this.tet, a = 3 * t[4 * i], b = 3 * t[4 * i + 1], c = 3 * t[4 * i + 2], d = 3 * t[4 * i + 3];
    const ax = p[a] - p[d], ay = p[a + 1] - p[d + 1], az = p[a + 2] - p[d + 2], bx = p[b] - p[d], by = p[b + 1] - p[d + 1], bz = p[b + 2] - p[d + 2];
    const cx = p[c] - p[d], cy = p[c + 1] - p[d + 1], cz = p[c + 2] - p[d + 2], qx = x - p[d], qy = y - p[d + 1], qz = z - p[d + 2];
    const D = ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx); if (D === 0) return -1;
    const u = (qx * (by * cz - bz * cy) - qy * (bx * cz - bz * cx) + qz * (bx * cy - by * cx)) / D;
    const v = (ax * (qy * cz - qz * cy) - ay * (qx * cz - qz * cx) + az * (qx * cy - qy * cx)) / D;
    const w = (ax * (by * qz - bz * qy) - ay * (bx * qz - bz * qx) + az * (bx * qy - by * qx)) / D, s = 1 - u - v - w;
    const m = Math.min(u, v, w, s);
    if (m >= tol) { this.bary[0] = u; this.bary[1] = v; this.bary[2] = w; this.bary[3] = s; }
    return m;
  }

  /** The tetrahedron of the solved sector that holds the point (its own frame), or -1.  `hint`: the one found last. */
  locate(x: number, y: number, z: number, hint = -1): number {
    if (hint >= 0) {
      if (this.inside(hint, x, y, z, -1e-6) >= -1e-6) return hint;
      const b = hint - (hint % BLOCK); for (let i = b, e = Math.min(this.nTet, b + BLOCK); i < e; i++) if (this.inside(i, x, y, z, -1e-6) >= -1e-6) return i;
    }
    const { boxes, start, count } = this.bvh(), deep = start.length - 1, eps = 1e-4;
    const stack = [0, 0]; let best = -1, bestM = -2e-3; const keep = [0, 0, 0, 0];
    while (stack.length) {
      const i = stack.pop()!, l = stack.pop()!, q = 6 * (start[l] + i);
      if (x < boxes[q] - eps || y < boxes[q + 1] - eps || z < boxes[q + 2] - eps || x > boxes[q + 3] + eps || y > boxes[q + 4] + eps || z > boxes[q + 5] + eps) continue;
      if (l < deep) { if (2 * i + 1 < count[l + 1]) stack.push(l + 1, 2 * i + 1); stack.push(l + 1, 2 * i); continue; }
      for (let k = i * BLOCK, e = Math.min(this.nTet, k + BLOCK); k < e; k++) {
        const m = this.inside(k, x, y, z, -2e-3);
        if (m >= -1e-6) return k;
        if (m > bestM) { bestM = m; best = k; for (let j = 0; j < 4; j++) keep[j] = this.bary[j]; }
      }
    }
    if (best >= 0) for (let j = 0; j < 4; j++) this.bary[j] = keep[j];
    return best;
  }

  /** A point of the machine in the frame of the solved sector, and the copy it lies in (-1: no copy covers it). */
  toBase(x: number, y: number, z: number, out: number[] | Float64Array): number {
    const m = this.half && z < 0, full = this.sector > TAU - 1e-6;
    let a = Math.atan2(y, x); if (a < 0) a += TAU;
    const want = full ? 0 : Math.floor(a / this.sector + 1e-9) * this.sector;
    let ci = -1;
    for (let i = 0; i < this.copies.length; i++) { const c = this.copies[i]; const d = Math.abs(((((c.rot - want) % TAU) + TAU + Math.PI) % TAU) - Math.PI); if (c.mirror === m && (full || d < 1e-4)) { ci = i; break; } }
    if (ci < 0) return -1;
    const c = this.copies[ci], co = Math.cos(c.rot), si = Math.sin(c.rot);
    out[0] = co * x + si * y; out[1] = -si * x + co * y; out[2] = m ? -z : z;
    return ci;
  }

  /** The value of a quantity at a point of the machine, with the part it lies in; null outside the mesh. */
  probe(q: Quantity, smooth: boolean, x: number, y: number, z: number): { value: number; reg: number } | null {
    const b = [0, 0, 0], ci = this.toBase(x, y, z, b); if (ci < 0) return null;
    const i = this.locate(b[0], b[1], b[2]); if (i < 0) return null;
    const s = this.scalar(q, ci, smooth); let v = 0;
    if (smooth) for (let k = 0; k < 4; k++) v += this.bary[k] * s[this.tet[4 * i + k]]; else v = s[i];
    return { value: v, reg: this.reg[i] };
  }

  // ── field lines ───────────────────────────────────────────────────────────
  /** Lines of a vector field, seeded on the cylinder r = R with a density that follows |radial component| (equal flux between neighbours), both ways from the
   *  seed, once round: in 3-D a line hardly ever meets its own start, so it ends where it comes through that cylinder for the second time.  `base` keeps them in the solved sector.  Points x,y,z and the magnitude there; `start` holds the first point of every line. */
  fieldLines(field: string, o: { r: number; count: number; levels: number[]; base?: boolean; maxPoints?: number }): { pos: Float32Array; val: Float32Array; start: Uint32Array } {
    const nd = this.atNodes(field), P = new Grow(1 << 15), V = new Grow(1 << 13), start: number[] = [], b = [0, 0, 0], f = [0, 0, 0];
    const m = this.copies.map((c) => this.factors(field, c)), vol = this.volumes();
    let hint = -1, size = 1, copy = 0;
    const at = (x: number, y: number, z: number): number => {
      copy = this.toBase(x, y, z, b); if (copy < 0 || (o.base && copy !== 0)) return -1;
      const i = this.locate(b[0], b[1], b[2], hint); if (i < 0) return -1; hint = i;
      let u = 0, v = 0, w = 0; for (let k = 0; k < 4; k++) { const a = 3 * this.tet[4 * i + k], q = this.bary[k]; u += q * nd[a]; v += q * nd[a + 1]; w += q * nd[a + 2]; }
      const g = m[copy]; f[0] = g.xy * (g.co * u - g.si * v); f[1] = g.xy * (g.si * u + g.co * v); f[2] = g.z * w;
      size = Math.cbrt(6 * vol[i]); return Math.hypot(f[0], f[1], f[2]);
    };
    const ext = this.extent(), far = 2.2 * Math.max(ext.r, ext.z1), span = o.base ? this.sector : TAU, many = 720, max = o.maxPoints ?? 900;
    for (const z0 of o.levels) {
      const w = new Float64Array(many + 1);
      for (let i = 0; i < many; i++) { const a = ((i + 0.5) / many) * span, h = at(o.r * Math.cos(a), o.r * Math.sin(a), z0); w[i + 1] = w[i] + (h < 0 ? 0 : Math.abs(f[0] * Math.cos(a) + f[1] * Math.sin(a))); }
      const total = w[many]; if (!(total > 0)) continue;
      const top = total / many;
      for (let s = 0; s < o.count; s++) {
        const want = ((s + 0.5) / o.count) * total; let i = 0; while (i < many - 1 && w[i + 1] < want) i++;
        const a = ((i + (want - w[i]) / Math.max(1e-30, w[i + 1] - w[i])) / many) * span;
        const seed = [o.r * Math.cos(a), o.r * Math.sin(a), z0], side: number[][] = [[], []];
        for (const dir of [1, -1]) {
          let x = seed[0], y = seed[1], z = seed[2], way = 0, outside = 0, passed = 0; const out = side[dir > 0 ? 0 : 1];
          for (let n = 0; n < max; n++) {
            const h = at(x, y, z); if (h < 1e-3 * top || h <= 0) break;
            out.push(x, y, z, h);
            const ds = Math.min(0.6, Math.max(0.03, 0.45 * size)) * dir, ux = f[0] / h, uy = f[1] / h, uz = f[2] / h;
            const h2 = at(x + 0.5 * ds * ux, y + 0.5 * ds * uy, z + 0.5 * ds * uz); if (h2 <= 0) break;
            x += (ds * f[0]) / h2; y += (ds * f[1]) / h2; z += (ds * f[2]) / h2; way += Math.abs(ds);
            if (Math.hypot(x, y) > far || Math.abs(z) > far) break;
            const now = Math.hypot(x, y) > o.r ? 1 : -1; if (outside && now !== outside) passed++; outside = now;
            if (passed === 2) { way = -1; break; }
            if (dir > 0 && way > 3 && Math.hypot(x - seed[0], y - seed[1], z - seed[2]) < 0.6 * Math.abs(ds)) { out.push(seed[0], seed[1], seed[2], h); way = -1; break; }
          }
          if (way === -1) break;                      // once round: the other direction is the same line
        }
        const back = side[1], fwd = side[0], n = (back.length + fwd.length) / 4; if (n < 3) continue;
        start.push(P.n / 3); P.room(3 * n); V.room(n);
        for (let i = back.length - 4; i > 0; i -= 4) { P.a[P.n++] = back[i]; P.a[P.n++] = back[i + 1]; P.a[P.n++] = back[i + 2]; V.a[V.n++] = back[i + 3]; }
        for (let i = 0; i < fwd.length; i += 4) { P.a[P.n++] = fwd[i]; P.a[P.n++] = fwd[i + 1]; P.a[P.n++] = fwd[i + 2]; V.a[V.n++] = fwd[i + 3]; }
      }
    }
    start.push(P.n / 3);
    return { pos: P.take(), val: V.take(), start: Uint32Array.from(start) };
  }
}

export interface CutOptions {
  use: (reg: number) => boolean;
  smooth: boolean;
  air?: boolean;
  /** air cells only within this radius and half length, mm (the far field says nothing and hides the machine) */
  airWithin?: { r: number; z: number } | null;
  copies?: number[];
  /** the borders of the cells too */
  mesh?: boolean;
}

/** Numbers that stand for a direction along the wire: they change their sign with the current of a sector. */
const ALONG_WIRE = new Set(['coil_J', 'coil_J_eddy']);
const FACES = [[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]];
const T0 = [0, 1, 2], T1 = [0, 2, 3];
/** The faces of a stored cell as sets of its corners, by the number of corners: a prism and a hexahedron are cut into tetrahedra, and the borders between those are not
 *  borders of the solved mesh.  A tetrahedron has no such borders. */
const CELL_FACES: Record<number, number[]> = { 6: [0b000111, 0b111000, 0b011011, 0b110110, 0b101101], 8: [0x0f, 0xf0, 0x33, 0x66, 0xcc, 0x99] };
/** More lines than this say nothing on a screen and fill the memory of the graphics card. */
const MESH_LINES = 2_000_000;
/** Per pattern of corners in front of the plane: the crossed edges in the order of a convex polygon (3 or 4 corners). */
const CASES: number[][] = Array.from({ length: 16 }, (_, m) => {
  const inn = [0, 1, 2, 3].filter((k) => m & (1 << k)), out = [0, 1, 2, 3].filter((k) => !(m & (1 << k)));
  if (inn.length === 0 || out.length === 0) return [];
  if (inn.length === 1) return out.flatMap((k) => [inn[0], k]);
  if (out.length === 1) return inn.flatMap((k) => [k, out[0]]);
  return [inn[0], out[0], inn[0], out[1], inn[1], out[1], inn[1], out[0]];
});

/** Ten bits spread to every third bit. */
function spread(v: number): number {
  let x = v < 0 ? 0 : v > 1023 ? 1023 : v;
  x = (x | (x << 16)) & 0x030000ff; x = (x | (x << 8)) & 0x0300f00f; x = (x | (x << 4)) & 0x030c30c3; x = (x | (x << 2)) & 0x09249249;
  return x;
}
function radixOrder(key: Uint32Array): Uint32Array {
  const n = key.length; let a = new Uint32Array(n), b = new Uint32Array(n); for (let i = 0; i < n; i++) a[i] = i;
  const cnt = new Uint32Array(2049);
  for (const sh of [0, 11, 22]) {
    cnt.fill(0); for (let i = 0; i < n; i++) cnt[((key[i] >>> sh) & 2047) + 1]++;
    for (let i = 0; i < 2048; i++) cnt[i + 1] += cnt[i];
    for (let i = 0; i < n; i++) { const k = a[i]; b[cnt[(key[k] >>> sh) & 2047]++] = k; }
    const h = a; a = b; b = h;
  }
  return a;
}
function det(p: Float32Array, t: Uint32Array, i: number): number {
  const a = 3 * t[4 * i], b = 3 * t[4 * i + 1], c = 3 * t[4 * i + 2], d = 3 * t[4 * i + 3];
  const ax = p[b] - p[a], ay = p[b + 1] - p[a + 1], az = p[b + 2] - p[a + 2], bx = p[c] - p[a], by = p[c + 1] - p[a + 1], bz = p[c + 2] - p[a + 2];
  const cx = p[d] - p[a], cy = p[d + 1] - p[a + 1], cz = p[d + 2] - p[a + 2];
  return ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx);
}

interface RawTets { p: Float32Array; t: Uint32Array; reg: Uint16Array; cell: Uint32Array | null; corner: Uint8Array | null; nCells: number; nCorners: number }
const need = (a: Packed['arrays'], name: string): Packed['arrays'][string] => { const x = a[name]; if (!x) throw new Error(`the mesh has no array ${name}`); return x; };

function fromTets(a: Packed['arrays']): RawTets {
  const p = need(a, 'p'), t = need(a, 't'), r = need(a, 'cell_region'), N = p.shape[1], E = t.shape[1];
  const q = new Float32Array(3 * N), u = new Uint32Array(4 * E);
  for (let k = 0; k < 3; k++) for (let i = 0; i < N; i++) q[3 * i + k] = p.data[k * N + i];
  for (let k = 0; k < 4; k++) for (let i = 0; i < E; i++) u[4 * i + k] = t.data[k * E + i];
  return { p: q, t: u, reg: Uint16Array.from(r.data), cell: null, corner: null, nCells: E, nCorners: 4 };
}

/** Triangles of the section times levels along the shaft.  Every prism becomes three tetrahedra; the diagonal of a side face always starts at the node with the
 *  smaller number, so neighbours cut their common face the same way. */
function fromPrisms(a: Packed['arrays']): RawTets {
  const p2 = need(a, 'p2'), t2 = need(a, 't2'), z = need(a, 'z').data, mat = need(a, 'material'), V = p2.shape[1], T = t2.shape[1], S = z.length - 1, E = S * T;
  const p = new Float32Array(3 * V * (S + 1));
  for (let s = 0; s <= S; s++) for (let i = 0; i < V; i++) { const q = 3 * (s * V + i); p[q] = p2.data[i]; p[q + 1] = p2.data[V + i]; p[q + 2] = z[s]; }
  const t = new Uint32Array(12 * E), reg = new Uint16Array(3 * E), cell = new Uint32Array(3 * E), corner = new Uint8Array(12 * E);
  for (let j = 0; j < T; j++) {
    const v = [t2.data[j], t2.data[T + j], t2.data[2 * T + j]], k = [0, 1, 2].sort((x, y) => v[x] - v[y]);
    const loc = [[k[0], k[1], k[2], 3 + k[2]], [k[0], k[1], 3 + k[1], 3 + k[2]], [k[0], 3 + k[0], 3 + k[1], 3 + k[2]]];
    for (let s = 0; s < S; s++) {
      const e = s * T + j;
      for (let m = 0; m < 3; m++) {
        const q = 3 * e + m; reg[q] = mat.data[e]; cell[q] = e;
        for (let c = 0; c < 4; c++) { const l = loc[m][c]; corner[4 * q + c] = l; t[4 * q + c] = (l < 3 ? s : s + 1) * V + v[l % 3]; }
      }
    }
  }
  return { p, t, reg, cell, corner, nCells: E, nCorners: 6 };
}

/** Six-sided pieces that share no nodes (the strips of the winding): x (3, 8, K) and one part number per piece. */
function fromHexes(a: Packed['arrays']): RawTets {
  const x = need(a, 'x'), r = need(a, 'cell_region'), K = r.data.length, p = new Float32Array(24 * K), t = new Uint32Array(24 * K);
  const reg = new Uint16Array(6 * K), cell = new Uint32Array(6 * K), corner = new Uint8Array(24 * K);
  for (let i = 0; i < K; i++) {
    for (let c = 0; c < 8; c++) for (let d = 0; d < 3; d++) p[3 * (8 * i + c) + d] = x.data[d * 8 * K + c * K + i];
    for (let m = 0; m < 6; m++) { const q = 6 * i + m; reg[q] = r.data[i]; cell[q] = i; for (let c = 0; c < 4; c++) { corner[4 * q + c] = HEX_TETS[m][c]; t[4 * q + c] = 8 * i + HEX_TETS[m][c]; } }
  }
  // pieces that say which of their sides lie on the surface of the strip share no nodes: put them together again, or every piece is drawn as a box of its own and
  // no value can be smoothed from one to the next
  return a.faces ? { ...welded(p, t), reg, cell, corner, nCells: K, nCorners: 8 } : { p, t, reg, cell, corner, nCells: K, nCorners: 8 };
}
/** One node for corners at the same place (to a thousandth of a millimetre). */
function welded(p: Float32Array, t: Uint32Array): { p: Float32Array; t: Uint32Array } {
  const n = p.length / 3; let cap = 1024; while (cap < 2 * n) cap *= 2;
  const table = new Int32Array(cap), mask = cap - 1, id = new Uint32Array(n), q = new Int32Array(3 * n), first = new Uint32Array(n); let m = 0;
  for (let i = 0; i < n; i++) {
    const x = (q[3 * i] = Math.round(p[3 * i] * 1000)), y = (q[3 * i + 1] = Math.round(p[3 * i + 1] * 1000)), z = (q[3 * i + 2] = Math.round(p[3 * i + 2] * 1000));
    let h = (Math.imul(x, 73856093) ^ Math.imul(y, 19349663) ^ Math.imul(z, 83492791)) & mask;
    for (;;) {
      const g = table[h] - 1;
      if (g < 0) { table[h] = i + 1; first[m] = i; id[i] = m++; break; }
      if (q[3 * g] === x && q[3 * g + 1] === y && q[3 * g + 2] === z) { id[i] = id[g]; break; }
      h = (h + 1) & mask;
    }
  }
  const out = new Float32Array(3 * m); for (let i = 0; i < m; i++) for (let k = 0; k < 3; k++) out[3 * i + k] = p[3 * first[i] + k];
  return { p: out, t: t.map((v) => id[v]) };
}

/** A mesh as the server sends it (fieldVolumePack.ts). */
export function volumeFrom(buffer: ArrayBuffer): FieldVolume {
  const { head, arrays } = packedArrays(buffer);
  return new FieldVolume(head as unknown as VolumeHeader, arrays);
}
