/** Right-angle routes for the wires of a project diagram: around the blocks, and apart from each other where there is room.
 *  A* over a 10 px grid, one wire after the other in the order of the document.  Pure: `node --test` imports this file. */
import { SLOTS } from './projectDiagram.ts';
import type { DiagramEdge, DiagramNode, ProjectDiagram } from './projectDiagram.ts';

export type Point = [number, number];
export interface WireRoute { points: Point[]; label: Point; clear: boolean }

const CELL = 10, STUB = 16, GAP = 8, MARGIN = 120, MAX_CELLS = 250_000;
const DIR: Record<string, Point> = { l: [-1, 0], r: [1, 0], t: [0, -1], b: [0, 1] };

export function portPoint(n: DiagramNode, port: string): Point {
  const at = Number(port.slice(1)) / (SLOTS + 1);
  switch (port[0]) {
    case 'l': return [n.x, n.y + n.h * at];
    case 'r': return [n.x + n.w, n.y + n.h * at];
    case 't': return [n.x + n.w * at, n.y];
    default: return [n.x + n.w * at, n.y + n.h];
  }
}

/** The corners only (a turn repeats its cell in the grid path: repeats go first, or the corner would look straight). */
function corners(all: Point[]): Point[] {
  const p = all.filter((c, i) => i === 0 || c[0] !== all[i - 1][0] || c[1] !== all[i - 1][1]);
  return p.filter((c, i) => i === 0 || i === p.length - 1 || !((p[i - 1][0] === c[0] && c[0] === p[i + 1][0]) || (p[i - 1][1] === c[1] && c[1] === p[i + 1][1])));
}

/** Binary heap of [cost, state]. */
class Heap {
  private a: [number, number][] = [];
  get size() { return this.a.length; }
  push(v: [number, number]) {
    const a = this.a; let i = a.push(v) - 1;
    while (i > 0) { const up = (i - 1) >> 1; if (a[up][0] <= a[i][0]) break; [a[up], a[i]] = [a[i], a[up]]; i = up; }
  }
  pop(): [number, number] {
    const a = this.a; const top = a[0]; const last = a.pop()!;
    if (a.length) {
      a[0] = last; let i = 0;
      for (;;) { let k = 2 * i + 1; if (k >= a.length) break; if (k + 1 < a.length && a[k + 1][0] < a[k][0]) k += 1; if (a[i][0] <= a[k][0]) break; [a[k], a[i]] = [a[i], a[k]]; i = k; }
    }
    return top;
  }
}

/** Route of every wire of `edges`; a wire that finds no free way gets a plain elbow and `clear: false`. */
export function routeWires(d: ProjectDiagram, edges: DiagramEdge[] = d.edges): Map<string, WireRoute> {
  const out = new Map<string, WireRoute>();
  const byId = new Map(d.nodes.map((n) => [n.id, n]));
  const boxes = [...d.nodes, ...d.groups];
  if (!boxes.length) return out;
  const x0 = Math.floor((Math.min(...boxes.map((b) => b.x)) - MARGIN) / CELL), y0 = Math.floor((Math.min(...boxes.map((b) => b.y)) - MARGIN) / CELL);
  const nx = Math.ceil((Math.max(...boxes.map((b) => b.x + b.w)) + MARGIN) / CELL) - x0 + 1, ny = Math.ceil((Math.max(...boxes.map((b) => b.y + b.h)) + MARGIN) / CELL) - y0 + 1;
  const roomy = nx * ny <= MAX_CELLS;
  const blocked = new Uint8Array(roomy ? nx * ny : 0), costly = new Uint8Array(blocked.length), usedH = new Uint8Array(blocked.length), usedV = new Uint8Array(blocked.length);
  const mark = (grid: Uint8Array, x: number, y: number, w: number, h: number, pad: number) => {
    for (let j = Math.max(0, Math.ceil((y - pad) / CELL) - y0); j <= Math.min(ny - 1, Math.floor((y + h + pad) / CELL) - y0); j += 1)
      for (let i = Math.max(0, Math.ceil((x - pad) / CELL) - x0); i <= Math.min(nx - 1, Math.floor((x + w + pad) / CELL) - x0); i += 1) grid[j * nx + i] = 1;
  };
  if (roomy) { for (const n of d.nodes) mark(blocked, n.x, n.y, n.w, n.h, GAP); for (const g of d.groups) mark(costly, g.x, g.y, g.w, 34, 0); }
  const labels: { x: number; y: number; w: number; h: number }[] = [];
  const hits = (a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

  for (const e of edges) {
    const A = byId.get(e.from), B = byId.get(e.to);
    if (!A || !B) continue;
    const p = portPoint(A, e.fromPort), q = portPoint(B, e.toPort), dp = DIR[e.fromPort[0]], dq = DIR[e.toPort[0]];
    const cellOf = (pt: Point, dir: Point): Point => [Math.round((pt[0] + dir[0] * STUB) / CELL) - x0, Math.round((pt[1] + dir[1] * STUB) / CELL) - y0];
    const found = roomy ? search(cellOf(p, dp), cellOf(q, dq), dp, dq) : null;
    const elbow: Point[] = [p, [p[0] + dp[0] * STUB, p[1] + dp[1] * STUB], [q[0] + dq[0] * STUB, p[1] + dp[1] * STUB], [q[0] + dq[0] * STUB, q[1] + dq[1] * STUB], q];
    const points = corners(found ? join(p, found, q, dp, dq) : elbow);
    out.set(e.id, { points, label: placeLabel(points, e.label), clear: !!found });
  }
  return out;

  function search(from: Point, to: Point, dp: Point, dq: Point): Point[] | null {
    const horizontal = (v: Point) => (v[0] !== 0 ? 0 : 1);
    const start = (from[1] * nx + from[0]) * 2 + horizontal(dp), goalCell = to[1] * nx + to[0], goalDir = horizontal(dq);
    const cost = new Float32Array(nx * ny * 2).fill(Infinity), prev = new Int32Array(nx * ny * 2).fill(-1);
    const heap = new Heap(); cost[start] = 0; heap.push([0, start]);
    while (heap.size) {
      const [f, s] = heap.pop(); const c = s >> 1, dir = s & 1, x = c % nx, y = (c - x) / nx;
      if (c === goalCell && dir === goalDir) {
        const path: Point[] = [];
        for (let k = s; k >= 0; k = prev[k]) { const cc = k >> 1; path.push([(cc % nx) + x0, Math.floor(cc / nx) + y0]); (k & 1 ? usedV : usedH)[cc] = 1; }
        return path.reverse().map(([i, j]) => [i * CELL, j * CELL] as Point);
      }
      const h = Math.abs(x - to[0]) + Math.abs(y - to[1]);
      if (f > cost[s] + h + 1e-3) continue;
      const step = (nc: number, ndir: number, add: number) => {
        const k = nc * 2 + ndir, g = cost[s] + add;
        if (g < cost[k]) { cost[k] = g; prev[k] = s; const i = nc % nx; heap.push([g + Math.abs(i - to[0]) + Math.abs((nc - i) / nx - to[1]), k]); }
      };
      step(c, 1 - dir, 4);
      for (const w of [-1, 1]) {
        const i = dir ? x : x + w, j = dir ? y + w : y;
        if (i < 0 || j < 0 || i >= nx || j >= ny) continue;
        const nc = j * nx + i;
        if (blocked[nc] && nc !== goalCell) continue;
        step(nc, dir, 1 + ((dir ? usedV : usedH)[nc] ? 12 : 0) + ((dir ? usedH : usedV)[nc] ? 1.5 : 0) + costly[nc] * 2);
      }
    }
    return null;
  }

  /** The grid path moved onto the exact heights of the two ports. */
  function join(p: Point, path: Point[], q: Point, dp: Point, dq: Point): Point[] {
    const c = corners(path).map((x) => [...x] as Point);
    const ap = dp[0] ? 1 : 0, aq = dq[0] ? 1 : 0;       // the coordinate that the port fixes
    const straight = c.length === 1 || (c.length === 2 && c[0][ap] === c[1][ap]);
    if (straight && ap === aq) {
      if (Math.abs(p[ap] - q[ap]) < 0.5) return [p, q];
      const other = 1 - ap, mid = (p[other] + q[other]) / 2; const a: Point = [0, 0], b: Point = [0, 0];
      a[ap] = p[ap]; a[other] = mid; b[ap] = q[ap]; b[other] = mid;
      return [p, a, b, q];
    }
    const first = c[0][ap]; for (const pt of c) { if (pt[ap] !== first) break; pt[ap] = p[ap]; }
    const last = c[c.length - 1][aq]; for (let i = c.length - 1; i >= 0; i -= 1) { if (c[i][aq] !== last) break; c[i][aq] = q[aq]; }
    return [p, ...c, q];
  }

  /** On the longest free stretch of the wire, away from blocks and from the other labels. */
  function placeLabel(points: Point[], label: string): Point {
    const w = label.length * 7 + 10, h = 18; let best: Point | null = null, score = -Infinity;
    for (let i = 1; i < points.length; i += 1) {
      const [a, b] = [points[i - 1], points[i]]; const len = Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]);
      for (const at of [0.5, 0.35, 0.65, 0.2, 0.8]) {
        const c: Point = [a[0] + (b[0] - a[0]) * at, a[1] + (b[1] - a[1]) * at]; const box = { x: c[0] - w / 2, y: c[1] - h / 2, w, h };
        const s = Math.min(len, a[1] === b[1] ? w * 2 : 90) - Math.abs(at - 0.5) * 20 - labels.filter((l) => hits(l, box)).length * 300 - d.nodes.filter((n) => hits(n, box)).length * 200;
        if (s > score) { score = s; best = c; }
      }
    }
    const c = best ?? points[0]; labels.push({ x: c[0] - w / 2, y: c[1] - h / 2, w, h });
    return c;
  }
}

/** SVG path with rounded corners. */
export function routePath(points: Point[], radius = 6): string {
  let s = `M ${points[0][0]} ${points[0][1]}`;
  for (let i = 1; i < points.length - 1; i += 1) {
    const [a, b, c] = [points[i - 1], points[i], points[i + 1]];
    const la = Math.hypot(b[0] - a[0], b[1] - a[1]), lc = Math.hypot(c[0] - b[0], c[1] - b[1]), r = Math.min(radius, la / 2, lc / 2);
    if (!(r > 0)) continue;
    s += ` L ${b[0] - ((b[0] - a[0]) / la) * r} ${b[1] - ((b[1] - a[1]) / la) * r} Q ${b[0]} ${b[1]} ${b[0] + ((c[0] - b[0]) / lc) * r} ${b[1] + ((c[1] - b[1]) / lc) * r}`;
  }
  const end = points[points.length - 1];
  return `${s} L ${end[0]} ${end[1]}`;
}
