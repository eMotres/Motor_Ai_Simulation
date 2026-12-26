// What a field view draws besides the cut faces: arrows, tubes along field lines, and a section laid flat as a map.  Pure arithmetic.
import type { FieldVolume, Soup } from './fieldVolume.ts';
import { visibleAt, type ClipGroup, type SectionFace, type Vec } from './fieldSections.ts';

export interface Mesh3 { pos: Float32Array; val: Float32Array; reg: Float32Array }
/** A map: row 0 at the bottom, NaN where nothing was cut.  `u`, `v` = value at the left / bottom edge and per pixel. */
export interface FlatMap { w: number; h: number; u0: number; v0: number; du: number; dv: number; data: Float32Array; reg: Uint16Array }

/** Arrows of a vector field on the triangles of a section: about one per `step` mm (the triangle whose middle is nearest to a grid point), pointing along the
 *  field of its cell, length after the magnitude.  Returned as triangles; the value of every corner is the magnitude. */
export function arrowsOn(vol: FieldVolume, soups: Array<{ soup: Soup; face: SectionFace | null }>, field: string, o: { step: number; top: number; groups: ClipGroup[]; max?: number }): Mesh3 & { shown: number } {
  const best = new Map<string, { d: number; p: Vec; tet: number; ci: number; off: Vec }>(), s = o.step;
  soups.forEach(({ soup, face }, fi) => {
    const n = soup.tet.length, a = soup.pos;
    for (let i = 0; i < n; i++) {
      const q = 9 * i, x = (a[q] + a[q + 3] + a[q + 6]) / 3, y = (a[q + 1] + a[q + 4] + a[q + 7]) / 3, z = (a[q + 2] + a[q + 5] + a[q + 8]) / 3;
      const gx = Math.round(x / s), gy = Math.round(y / s), gz = Math.round(z / s), d = (x - gx * s) ** 2 + (y - gy * s) ** 2 + (z - gz * s) ** 2, key = `${fi},${gx},${gy},${gz}`;
      const old = best.get(key); if (old && old.d <= d) continue;
      if (!visibleAt(o.groups, [x, y, z], face?.group ?? -1, face?.own ?? -1)) continue;
      best.set(key, { d, p: [x, y, z], tet: soup.tet[i], ci: soup.copy[i], off: [0, 0, 0] });
    }
  });
  let list = [...best.values()]; const max = o.max ?? 6000;
  if (list.length > max) { const k = list.length / max; list = Array.from({ length: max }, (_, i) => list[Math.floor(i * k)]); }
  const N = 6, tris = N * 2 + N * 2, pos = new Float32Array(list.length * tris * 9), val = new Float32Array(list.length * tris * 3), reg = new Float32Array(list.length * tris * 3);
  let w = 0, q = 0, shown = 0; const f = [0, 0, 0];
  for (const e of list) {
    vol.vectorOf(field, e.tet, e.ci, f); const m = Math.hypot(f[0], f[1], f[2]); if (!(m > 1e-3 * o.top)) continue;
    const d: Vec = [f[0] / m, f[1] / m, f[2] / m], len = s * (0.35 + 0.75 * Math.min(1, m / o.top)), r = 0.045 * s, R = 0.15 * s, head = Math.min(0.45 * len, 0.42 * s);
    const h: Vec = Math.abs(d[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
    let a: Vec = [d[1] * h[2] - d[2] * h[1], d[2] * h[0] - d[0] * h[2], d[0] * h[1] - d[1] * h[0]]; const l = Math.hypot(...a); a = [a[0] / l, a[1] / l, a[2] / l];
    const b: Vec = [d[1] * a[2] - d[2] * a[1], d[2] * a[0] - d[0] * a[2], d[0] * a[1] - d[1] * a[0]];
    const at = (along: number, rad: number, k: number): void => { const c = Math.cos((k * 2 * Math.PI) / N) * rad, g = Math.sin((k * 2 * Math.PI) / N) * rad, t = along - len / 2; for (let j = 0; j < 3; j++) pos[w++] = e.p[j] + d[j] * t + a[j] * c + b[j] * g; };
    const v0 = q;
    for (let k = 0; k < N; k++) {
      at(0, r, k); at(0, r, k + 1); at(len - head, r, k); at(0, r, k + 1); at(len - head, r, k + 1); at(len - head, r, k);
      at(len - head, R, k); at(len - head, R, k + 1); at(len, 0, k); at(len - head, R, k + 1); at(len - head, R, k); at(len - head, 0, k); q += 12;
    }
    val.fill(m, v0, q); reg.fill(vol.reg[e.tet], v0, q); shown++;
  }
  return { pos: pos.slice(0, w), val: val.slice(0, q), reg: reg.slice(0, q), shown };
}

/** Thin tubes along field lines (a line one pixel wide disappears on a dense screen and cannot be clipped and coloured like the rest). */
export function tubes(lines: { pos: Float32Array; val: Float32Array; start: Uint32Array }, radius: number, sides = 5): Mesh3 {
  const pos: number[] = [], val: number[] = [];
  for (let l = 0; l + 1 < lines.start.length; l++) {
    const i0 = lines.start[l], i1 = lines.start[l + 1]; if (i1 - i0 < 2) continue;
    // every third point is enough for the eye; the last one always
    const idx: number[] = []; for (let i = i0; i < i1; i += 3) idx.push(i); if (idx[idx.length - 1] !== i1 - 1) idx.push(i1 - 1);
    let ring: number[] | null = null, last = 0, side: Vec = [0, 0, 0];
    for (let k = 0; k < idx.length; k++) {
      const a = 3 * idx[Math.max(0, k - 1)], b = 3 * idx[Math.min(idx.length - 1, k + 1)], c = 3 * idx[k], p = lines.pos;
      let t: Vec = [p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]]; const h = Math.hypot(...t) || 1; t = [t[0] / h, t[1] / h, t[2] / h];
      // carry the side vector along so that the tube does not twist
      if (k === 0) side = Math.abs(t[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
      const dot = side[0] * t[0] + side[1] * t[1] + side[2] * t[2]; side = [side[0] - dot * t[0], side[1] - dot * t[1], side[2] - dot * t[2]];
      const g = Math.hypot(...side) || 1; side = [side[0] / g, side[1] / g, side[2] / g];
      const o: Vec = [t[1] * side[2] - t[2] * side[1], t[2] * side[0] - t[0] * side[2], t[0] * side[1] - t[1] * side[0]], r: number[] = [];
      for (let s = 0; s < sides; s++) { const x = Math.cos((s * 2 * Math.PI) / sides) * radius, y = Math.sin((s * 2 * Math.PI) / sides) * radius; r.push(p[c] + side[0] * x + o[0] * y, p[c + 1] + side[1] * x + o[1] * y, p[c + 2] + side[2] * x + o[2] * y); }
      const v = lines.val[idx[k]];
      if (ring) for (let s = 0; s < sides; s++) {
        const u = 3 * s, w = 3 * ((s + 1) % sides);
        pos.push(ring[u], ring[u + 1], ring[u + 2], ring[w], ring[w + 1], ring[w + 2], r[u], r[u + 1], r[u + 2], ring[w], ring[w + 1], ring[w + 2], r[w], r[w + 1], r[w + 2], r[u], r[u + 1], r[u + 2]);
        val.push(last, last, v, last, v, v);
      }
      ring = r; last = v;
    }
  }
  return { pos: Float32Array.from(pos), val: Float32Array.from(val), reg: new Float32Array(val.length).fill(-1) };
}

/** A section laid flat.  Cylinder: u = angle in degrees 0..360, v = z.  Plane: u, v along the two axes given.  Solid parts are painted over the air. */
export function flatMap(soup: Soup, surface: { r: number } | { axes: [Vec, Vec] }, o: { width: number; maxHeight?: number; airId: number; box?: [number, number, number, number]; vMax?: number }): FlatMap {
  const n = soup.tet.length, uv = new Float32Array(6 * n), p = soup.pos; let u0 = Infinity, u1 = -Infinity, v0 = Infinity, v1 = -Infinity;
  for (let i = 0; i < n; i++) {
    const q = 9 * i;
    if ('r' in surface) {
      const mx = p[q] + p[q + 3] + p[q + 6], my = p[q + 1] + p[q + 4] + p[q + 7]; let mid = Math.atan2(my, mx); if (mid < 0) mid += 2 * Math.PI;
      for (let k = 0; k < 3; k++) { let a = Math.atan2(p[q + 3 * k + 1], p[q + 3 * k]); a += 2 * Math.PI * Math.round((mid - a) / (2 * Math.PI)); uv[6 * i + 2 * k] = (a * 180) / Math.PI; uv[6 * i + 2 * k + 1] = p[q + 3 * k + 2]; }
    } else {
      const [a, b] = surface.axes;
      for (let k = 0; k < 3; k++) { const x = p[q + 3 * k], y = p[q + 3 * k + 1], z = p[q + 3 * k + 2]; uv[6 * i + 2 * k] = x * a[0] + y * a[1] + z * a[2]; uv[6 * i + 2 * k + 1] = x * b[0] + y * b[1] + z * b[2]; }
    }
    for (let k = 0; k < 3; k++) { const u = uv[6 * i + 2 * k], v = uv[6 * i + 2 * k + 1]; if (u < u0) u0 = u; if (u > u1) u1 = u; if (v < v0) v0 = v; if (v > v1) v1 = v; }
  }
  if ('r' in surface) { u0 = 0; u1 = 360; }
  if (o.box) [u0, u1, v0, v1] = o.box;
  if (o.vMax) { v0 = Math.max(v0, -o.vMax); v1 = Math.min(v1, o.vMax); }
  if (!(u1 > u0) || !(v1 > v0)) return { w: 0, h: 0, u0: 0, v0: 0, du: 1, dv: 1, data: new Float32Array(0), reg: new Uint16Array(0) };
  const W = o.width, true1 = 'r' in surface ? (2 * Math.PI * surface.r) / 360 : 1, H = Math.max(24, Math.min(o.maxHeight ?? 2000, Math.round((W * (v1 - v0)) / ((u1 - u0) * true1))));
  const du = (u1 - u0) / W, dv = (v1 - v0) / H, data = new Float32Array(W * H).fill(NaN), reg = new Uint16Array(W * H).fill(65535);
  for (const solid of [false, true]) for (let i = 0; i < n; i++) {
    const r = soup.reg[3 * i]; if ((r !== o.airId) !== solid) continue;
    const ax = (uv[6 * i] - u0) / du, ay = (uv[6 * i + 1] - v0) / dv, bx = (uv[6 * i + 2] - u0) / du, by = (uv[6 * i + 3] - v0) / dv, cx = (uv[6 * i + 4] - u0) / du, cy = (uv[6 * i + 5] - v0) / dv;
    const D = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay); if (Math.abs(D) < 1e-12) continue;
    const x0 = Math.max(0, Math.ceil(Math.min(ax, bx, cx) - 0.5)), x1 = Math.min(W - 1, Math.floor(Math.max(ax, bx, cx) - 0.5)), y0 = Math.max(0, Math.ceil(Math.min(ay, by, cy) - 0.5)), y1 = Math.min(H - 1, Math.floor(Math.max(ay, by, cy) - 0.5));
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
      const px = x + 0.5 - ax, py = y + 0.5 - ay, s = (px * (cy - ay) - (cx - ax) * py) / D, t = ((bx - ax) * py - px * (by - ay)) / D;
      if (s < -1e-6 || t < -1e-6 || s + t > 1 + 1e-6) continue;
      const k = y * W + x; data[k] = soup.val[3 * i] + s * (soup.val[3 * i + 1] - soup.val[3 * i]) + t * (soup.val[3 * i + 2] - soup.val[3 * i]); reg[k] = r;
    }
  }
  return { w: W, h: H, u0, v0, du, dv, data, reg };
}
