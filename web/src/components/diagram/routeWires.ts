/** Right-angle routes for the wires of a project diagram: around the blocks, and apart from each other where there is room.
 *  A* over a 10 px grid, one wire after the other in the order of the document.  The work has a limit: what is left beyond it gets the plain
 *  elbow.  Pure: `node --test` imports this file. */
import { textWidth } from './diagramLayout.ts';
import { SLOTS, wireLabel } from './projectDiagram.ts';
import type { DiagramEdge, ProjectDiagram } from './projectDiagram.ts';

export type Point = [number, number];
export interface WireRoute { points: Point[]; label: Point; clear: boolean }

const CELL = 10, STUB = 16, GAP = 8, MARGIN = 120, MAX_CELLS = 400_000, MAX_STEPS = 1_000_000, GREED = 1.3;
type Rect = { x: number; y: number; w: number; h: number };
const DIR: Record<string, Point> = { l: [-1, 0], r: [1, 0], t: [0, -1], b: [0, 1] };

export function portPoint(n: Rect, port: string): Point {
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

/** Binary heap of (cost, state) in two flat lists: no object per entry. */
class Heap {
  private cost: number[] = []; private state: number[] = [];
  get size() { return this.cost.length; }
  clear() { this.cost.length = 0; this.state.length = 0; }
  push(f: number, s: number) {
    const { cost, state } = this; let i = cost.length; cost.push(f); state.push(s);
    while (i > 0) { const up = (i - 1) >> 1; if (cost[up] <= f) break; cost[i] = cost[up]; state[i] = state[up]; i = up; }
    cost[i] = f; state[i] = s;
  }
  /** the entry with the lowest cost: [cost, state] in `top` */
  top: [number, number] = [0, 0];
  pop() {
    const { cost, state } = this; this.top[0] = cost[0]; this.top[1] = state[0];
    const f = cost.pop()!, s = state.pop()!, n = cost.length;
    if (!n) return;
    let i = 0;
    for (;;) { let k = 2 * i + 1; if (k >= n) break; if (k + 1 < n && cost[k + 1] < cost[k]) k += 1; if (f <= cost[k]) break; cost[i] = cost[k]; state[i] = state[k]; i = k; }
    cost[i] = f; state[i] = s;
  }
}

/** Route of every wire of `edges`; a wire that finds no free way, or whose turn comes after `most` steps of work, gets a plain elbow and
 *  `clear: false`. */
export function routeWires(d: ProjectDiagram, edges: DiagramEdge[] = d.edges, most = MAX_STEPS): Map<string, WireRoute> {
  const out = new Map<string, WireRoute>();
  const byId = new Map<string, Rect>([...d.groups, ...d.nodes].map((n) => [n.id, n]));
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
  // one pair of lists for all searches: an entry counts only when it carries the number of the search
  const cost = new Float32Array(blocked.length * 2), prev = new Int32Array(blocked.length * 2), stamp = new Uint16Array(blocked.length * 2), heap = new Heap();
  let run = 0, steps = 0;
  const labels: Rect[] = [], titles: Rect[] = d.groups.map((g) => ({ x: g.x, y: g.y, w: Math.min(g.w, textWidth(g.title, 15, true) + 60), h: 28 }));
  /** what a name over a block costs: more, the more of it is covered, so a name that is too long for its gap stands in the middle of it */
  const over = (list: Rect[], b: Rect) => list.filter((n) => hits(n, b)).reduce((s, n) => s + 200 + Math.min(n.x + n.w, b.x + b.w) - Math.max(n.x, b.x), 0);
  const hits = (a: Rect, b: Rect) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

  for (const e of edges) {
    const A = byId.get(e.from), B = byId.get(e.to);
    if (!A || !B) continue;
    const leave = e.fromPort ?? 'r4', enter = e.toPort ?? 'l4';
    const p = portPoint(A, leave), q = portPoint(B, enter), dp = DIR[leave[0]], dq = DIR[enter[0]];
    const cellOf = (pt: Point, dir: Point): Point => [Math.round((pt[0] + dir[0] * STUB) / CELL) - x0, Math.round((pt[1] + dir[1] * STUB) / CELL) - y0];
    const found = roomy && steps < most ? search(cellOf(p, dp), cellOf(q, dq), dp, dq) : null;
    const elbow: Point[] = [p, [p[0] + dp[0] * STUB, p[1] + dp[1] * STUB], [q[0] + dq[0] * STUB, p[1] + dp[1] * STUB], [q[0] + dq[0] * STUB, q[1] + dq[1] * STUB], q];
    const points = corners(found ? join(p, found, q, dp, dq) : elbow);
    out.set(e.id, { points, label: placeLabel(points, wireLabel(e)), clear: !!found });
  }
  return out;

  function search(from: Point, to: Point, dp: Point, dq: Point): Point[] | null {
    const horizontal = (v: Point) => (v[0] !== 0 ? 0 : 1);
    const start = (from[1] * nx + from[0]) * 2 + horizontal(dp), goalCell = to[1] * nx + to[0], goalDir = horizontal(dq);
    run += 1; heap.clear(); cost[start] = 0; prev[start] = -1; stamp[start] = run; heap.push(0, start);
    while (heap.size && steps < most) {
      steps += 1; heap.pop(); const [f, s] = heap.top; const c = s >> 1, dir = s & 1, x = c % nx, y = (c - x) / nx;
      if (c === goalCell && dir === goalDir) {
        const path: Point[] = [];
        for (let k = s; k >= 0; k = prev[k]) { const cc = k >> 1; path.push([(cc % nx) + x0, Math.floor(cc / nx) + y0]); (k & 1 ? usedV : usedH)[cc] = 1; }
        return path.reverse().map(([i, j]) => [i * CELL, j * CELL] as Point);
      }
      const h = GREED * (Math.abs(x - to[0]) + Math.abs(y - to[1]));
      if (f > cost[s] + h + 1e-3) continue;
      const step = (nc: number, ndir: number, add: number) => {
        const k = nc * 2 + ndir, g = cost[s] + add;
        if (stamp[k] !== run || g < cost[k]) { cost[k] = g; prev[k] = s; stamp[k] = run; const i = nc % nx; heap.push(g + GREED * (Math.abs(i - to[0]) + Math.abs((nc - i) / nx - to[1])), k); }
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

  /** On a long free stretch of the wire, near its middle, away from blocks, frame names and the other labels. */
  function placeLabel(points: Point[], label: string): Point {
    if (!label) { const m = points.length >> 1, [a, b] = [points[Math.max(0, m - 1)], points[m]]; return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; }
    const w = textWidth(label, 11.5, true) + 12, h = 18; let best: Point | null = null, score = -Infinity;
    for (let i = 1; i < points.length; i += 1) {
      const [a, b] = [points[i - 1], points[i]]; const len = Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]);
      const parts = Math.max(2, Math.min(40, Math.ceil(len / 20)));
      for (let k = 0; k <= parts; k += 1) {
        const at = k / parts;
        const c: Point = [a[0] + (b[0] - a[0]) * at, a[1] + (b[1] - a[1]) * at]; const box = { x: c[0] - w / 2, y: c[1] - h / 2, w, h };
        const s = Math.min(len, a[1] === b[1] ? w * 2 : 90) - Math.abs(at - 0.5) * 20 - labels.filter((l) => hits(l, box)).length * 300
          - over(d.nodes, box) - titles.filter((n) => hits(n, box)).length * 200;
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
