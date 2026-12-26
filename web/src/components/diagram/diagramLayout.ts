/** Where the blocks and frames of a project diagram stand: sizes, the automatic arrangement, frames that are shown closed, the nearer side for a
 *  wire without a port.  Pure: `node --test` imports this file. */
import dagre from '@dagrejs/dagre';
import { SLOTS, wireLabel } from './projectDiagram.ts';
import type { DiagramEdge, DiagramGroup, DiagramNode, ProjectDiagram } from './projectDiagram.ts';

export const BLOCK_W = 220;
const PAD = 26, HEAD = 40, ROW_GAP = 34, ROOM = 60;
/** A row up to this length is read on the screen; a longer one is folded (a frame: sooner, it stands beside others). */
const LONG = 2600, LONG_FRAME = 1300;

// -- text and the size of a block -------------------------------------------------------------------------------------------------------------

/** Width of a text in px, near enough for wrapping: a Chinese character is as wide as it is high. */
export function textWidth(s: string, size: number, bold = false): number {
  let w = 0;
  for (const c of s) w += c.codePointAt(0)! > 0x2e7f ? 1 : /[ilj.,:;'|!()[\]]/.test(c) ? 0.31 : /[A-ZMWm@%]/.test(c) ? 0.72 : 0.56;
  return w * size * (bold ? 1.06 : 1);
}

export function wrapText(s: string, width: number, size: number, bold = false, most = 3): string[] {
  const lines: string[] = [];
  let at = '';
  for (const word of s.split(/\s+/).flatMap((w) => (textWidth(w, size, bold) > width ? w.match(/.{1,12}/gu) ?? [w] : [w]))) {
    const next = at ? `${at} ${word}` : word;
    if (at && textWidth(next, size, bold) > width) { lines.push(at); at = word; } else at = next;
  }
  if (at) lines.push(at);
  return lines.length > most ? [...lines.slice(0, most - 1), `${lines[most - 1]}…`] : lines;
}

/** Room for the words of a block beside its picture. */
export const titleWidth = (n: DiagramNode): number => n.w - 24 - (n.kind ? 22 : 0);
/** What a block needs: its name, stage and second line, and one line for every value of its specification. */
export function neededHeight(n: DiagramNode): number {
  const title = wrapText(n.title, titleWidth(n), 13, true).length || 1, second = n.subtitle ? wrapText(n.subtitle, n.w - 24, 12).length : 0;
  return 14 + title * 16 + second * 15 + (n.stage ? 15 : 0) + (n.facts?.length ?? 0) * 16;
}

const sized = (n: DiagramNode): DiagramNode => {
  const w = n.w > 0 ? n.w : BLOCK_W, m = { ...n, w };
  return { ...m, h: n.h > 0 && !n.facts?.length ? n.h : Math.max(n.h, neededHeight(m), 52) };
};

// -- frames -----------------------------------------------------------------------------------------------------------------------------------

type Row = DiagramNode | DiagramGroup;
type Rect = { x: number; y: number; w: number; h: number };
const bounds = (rows: Rect[]): Rect => {
  const x = Math.min(...rows.map((r) => r.x)), y = Math.min(...rows.map((r) => r.y));
  return { x, y, w: Math.max(...rows.map((r) => r.x + r.w)) - x, h: Math.max(...rows.map((r) => r.y + r.h)) - y };
};

/** Every frame's own blocks and frames; '' = what stands on the sheet itself. */
function members(rows: Row[]): Map<string, Row[]> {
  const out = new Map<string, Row[]>();
  for (const r of rows) out.set(r.group ?? '', [...(out.get(r.group ?? '') ?? []), r]);
  return out;
}
/** The ids of everything inside a frame. */
export function inside(d: ProjectDiagram, groupId: string): Set<string> {
  const kids = members([...d.groups, ...d.nodes]), out = new Set<string>(), queue = [groupId];
  while (queue.length) for (const r of kids.get(queue.pop()!) ?? []) if (!out.has(r.id)) { out.add(r.id); queue.push(r.id); }
  return out;
}

/** Can this frame be shown closed?  A document may use one name for a frame and for a block: that frame stays open. */
export const closable = (d: ProjectDiagram, groupId: string): boolean => !d.nodes.some((n) => n.id === groupId) && [...d.nodes, ...d.groups].some((r) => r.group === groupId);

/** A document that was drawn by hand says nothing about who stands in which frame: the smallest frame around a block, or around a frame. */
export function adopt(d: ProjectDiagram): ProjectDiagram {
  const around = (r: Rect, self: string, whole: boolean) => d.groups.filter((g) => g.id !== self && g.w > 0 && (whole
    ? g.x <= r.x && g.y <= r.y && g.x + g.w >= r.x + r.w && g.y + g.h >= r.y + r.h && g.w * g.h > r.w * r.h
    : r.x + r.w / 2 > g.x && r.x + r.w / 2 < g.x + g.w && r.y + r.h / 2 > g.y && r.y + r.h / 2 < g.y + g.h)).sort((a, b) => a.w * a.h - b.w * b.h)[0]?.id;
  const give = <T extends Row>(r: T, whole: boolean): T => { if (r.group || r.placed === false) return r; const g = around(r, r.id, whole); return g && !isUnder(g, r.id) ? { ...r, group: g } : r; };
  /** is frame `g` itself somewhere inside frame `id`? */
  const isUnder = (g: string, id: string): boolean => { for (let at: string | undefined = g; at; at = d.groups.find((x) => x.id === at)?.group) if (at === id) return true; return false; };
  return { ...d, groups: d.groups.map((g) => give(g, true)), nodes: d.nodes.map((n) => give(n, false)) };
}

// -- the arrangement --------------------------------------------------------------------------------------------------------------------------

/** The blocks without a place get one (all: every block does).  A frame holds what stands in it; blocks that came later stand under the ones
 *  somebody placed, and the neighbours make room.  `room` is the screen (width by height): a diagram nobody placed runs from left to right or
 *  downwards, whichever is shown larger there. */
export function arrange(d: ProjectDiagram, all = false, room = 1.7): ProjectDiagram {
  const across = arrangeTo(d, all, 'LR', room);
  if (!all && [...d.nodes, ...d.groups].some((r) => r.placed !== false)) return across;
  const size = (x: ProjectDiagram) => { const v = closeGroups(x, new Set(x.groups.filter((g) => g.closed).map((g) => g.id))), b = bounds([...v.groups, ...v.nodes]); return Math.max(b.w, b.h * room); };
  const down = arrangeTo(d, all, 'TB', room, size(across) > LONG);                                // one readable row is not folded into columns
  return size(down) < size(across) * 0.9 ? down : across;
}

/** A long row of steps goes on in a next row under it, as a text does (steps downwards: in a next column), with as many rows as show it largest. */
function fold(rows: Row[], down: boolean, room: number, long: number, gap: number, shift: (r: Row, dx: number, dy: number) => void): void {
  const [at, size, side, high] = down ? (['y', 'h', 'x', 'w'] as const) : (['x', 'w', 'y', 'h'] as const);
  const whole = bounds(rows), shown = (l: number, h: number) => (down ? Math.max(h, l * room) : Math.max(l, h * room));
  if (shown(whole[size], whole[high]) <= long) return;
  const steps: Row[][] = [];
  for (const r of [...rows].sort((a, b) => a[at] + a[size] / 2 - b[at] - b[size] / 2)) {        // the blocks of one step stand on one line
    const last = steps[steps.length - 1]?.[0];
    if (last && Math.abs(last[at] + last[size] / 2 - r[at] - r[size] / 2) < 3) steps[steps.length - 1].push(r); else steps.push([r]);
  }
  const length = steps.map((s) => Math.max(...s.map((r) => r[size])));
  const lines = (most: number): number[][] => {
    const out: number[][] = [[]];
    let sum = 0;
    length.forEach((l, i) => { if (out[out.length - 1].length && sum + l > most) { out.push([]); sum = 0; } out[out.length - 1].push(i); sum += l + gap; });
    return out;
  };
  const height = (line: number[]) => bounds(line.flatMap((i) => steps[i]))[high], extent = (line: number[]) => line.reduce((s, i) => s + length[i] + gap, -gap);
  const cost = (l: number[][]) => shown(Math.max(...l.map(extent)), l.reduce((s, x) => s + height(x) + ROOM, -ROOM));
  let best = lines(Infinity);
  for (let i = 0; i < length.length; i++) for (let j = i, sum = 0; j < length.length; j++) {     // a row is as long as some run of steps
    sum += length[j] + (j > i ? gap : 0);
    const next = lines(sum);
    if (cost(next) < cost(best) * 0.98) best = next;
  }
  if (cost(best) > shown(whole[size], whole[high]) * 0.8) return;
  let y = whole[side];
  for (const line of best) {
    const top = bounds(line.flatMap((i) => steps[i]))[side], h = height(line);
    let x = whole[at];
    for (const i of line) {
      for (const r of steps[i]) { const l = Math.round(x + (length[i] - r[size]) / 2 - r[at]), a = Math.round(y - top); shift(r, down ? a : l, down ? l : a); }
      x += length[i] + gap;
    }
    y += h + ROOM;
  }
}

function arrangeTo(d: ProjectDiagram, all: boolean, rankdir: 'LR' | 'TB', room: number, folding = true): ProjectDiagram {
  const nodes = d.nodes.map(sized), groups = d.groups.map((g) => ({ ...g }));
  const rows: Row[] = [...groups, ...nodes], kids = members(rows), frames = new Map(groups.map((g) => [g.id, g]));
  const stored = new Map(d.nodes.map((n) => [n.id, n]));
  const free = new Set(rows.filter((r) => all || r.placed === false).map((r) => r.id));
  const byId = new Map<string, Row>(rows.map((r) => [r.id, r]));
  for (const n of nodes) byId.set(n.id, n);

  const shift = (r: Row, dx: number, dy: number) => { r.x += dx; r.y += dy; if (frames.get(r.id) === r) for (const k of kids.get(r.id) ?? []) shift(k, dx, dy); };
  /** `r` grew from `old`: what stood under it or right of it moves by as much. */
  const makeRoom = (r: Row, old: Rect, placed: Row[]) => {
    const dy = r.y + r.h - old.y - old.h, dx = r.x + r.w - old.x - old.w;
    for (const o of placed) {
      if (o === r) continue;
      if (dy > 0 && o.y >= old.y + old.h - 1) shift(o, 0, dy);
      else if (dx > 0 && o.x >= old.x + old.w - 1) shift(o, dx, 0);
    }
  };
  const memberOf = (id: string, at: string): Row | undefined => { let r = byId.get(id); while (r && (r.group ?? '') !== at) r = r.group ? frames.get(r.group) : undefined; return r; };

  const spread = (list: Row[], at: string): void => {
    const g = new dagre.graphlib.Graph({ multigraph: true });
    const mine = new Set(list), linked = new Set<Row>(), power = new Set(d.layers.filter((l) => l.power || l.kind === 'shaft').map((l) => l.id));
    const fixing = new Set(d.layers.filter((l) => l.kind === 'fixing').map((l) => l.id)), rest = d.edges.filter((e) => !fixing.has(e.layer));
    const ends = (e: DiagramEdge) => [memberOf(e.from, at), memberOf(e.to, at)], here = (e: DiagramEdge) => { const [a, b] = ends(e); return !!a && !!b && a !== b && mine.has(a) && mine.has(b); };
    const words = Math.max(0, ...d.edges.filter(here).map((e) => textWidth(wireLabel(e), 11.5, true))), ranksep = rankdir === 'TB' ? 70 : Math.min(220, Math.max(90, words + 50));
    g.setGraph({ rankdir, nodesep: ROW_GAP, edgesep: 14, ranksep, marginx: 0, marginy: 0 });
    g.setDefaultEdgeLabel(() => ({}));
    // what only carries the others does not stand in the row of what flows, unless there is nothing else
    for (const e of rest.some(here) ? rest : d.edges) {
      if (!here(e)) continue;
      const [a, b] = ends(e) as [Row, Row];
      for (const r of [a, b]) if (!linked.has(r)) { linked.add(r); g.setNode(r.id, { width: r.w, height: r.h }); }
      g.setEdge(a.id, b.id, { weight: power.has(e.layer) ? 4 : 1 }, e.id);
    }
    if (linked.size) dagre.layout(g);
    for (const r of linked) { const p = g.node(r.id); shift(r, Math.round(p.x - r.w / 2) - r.x, Math.round(p.y - r.h / 2) - r.y); }
    if (folding && linked.size) fold([...linked], rankdir === 'TB', at ? 1.7 : room, at ? LONG_FRAME : LONG, ranksep, shift);
    // a block without any wire stands in rows under the rest
    const alone = list.filter((r) => !linked.has(r));
    const area = alone.reduce((s, r) => s + (r.w + ROW_GAP) * (r.h + ROW_GAP), 0);
    const width = Math.max(linked.size ? bounds([...linked]).w : 0, Math.sqrt(area * 1.8), ...alone.map((r) => r.w));
    let x = 0, y = linked.size ? bounds([...linked]).h + ROOM : 0, high = 0;
    for (const r of alone) {
      if (x > 0 && x + r.w > width) { x = 0; y += high + ROW_GAP; high = 0; }
      shift(r, x - r.x, y - r.y); x += r.w + ROW_GAP; high = Math.max(high, r.h);
    }
  };

  const place = (at: string): void => {
    const list = kids.get(at) ?? [], frame = frames.get(at);
    const before = new Map(list.map((r) => { const n = stored.get(r.id); return [r, frames.get(r.id) !== r && n ? { x: n.x, y: n.y, w: n.w, h: n.h } : { x: r.x, y: r.y, w: r.w, h: r.h }]; }));
    for (const r of list) if (frames.get(r.id) === r) place(r.id);
    const settled = list.filter((r) => !free.has(r.id)), loose = list.filter((r) => free.has(r.id));
    for (const r of settled) if (r.w > before.get(r)!.w || r.h > before.get(r)!.h) makeRoom(r, before.get(r)!, settled);
    if (loose.length) {
      spread(loose, at);
      const box = bounds(loose), room = settled.length ? bounds(settled) : null;
      const x = room ? room.x : frame ? frame.x + PAD : 0, y = room ? room.y + room.h + ROOM : frame ? frame.y + HEAD : 0;
      for (const r of loose) shift(r, x - box.x, y - box.y);
    }
    if (frame) enclose(frame, list, free.has(frame.id));
  };
  place('');
  const done = <T extends Row>(r: T): T => { const { placed: _, ...rest } = r; return rest as T; };
  return { ...d, groups: groups.map(done), nodes: nodes.map(done), edges: all ? d.edges.map(({ fromPort: _f, toPort: _t, ...e }) => e) : d.edges };
}

/** A frame around its blocks: it grows as far as they need, and takes exactly their size when nobody gave it one. */
function enclose(frame: DiagramGroup, list: Row[], exactly: boolean): void {
  const need = list.length ? bounds(list) : { x: frame.x + PAD, y: frame.y + HEAD, w: BLOCK_W, h: 52 };
  const wide = textWidth(frame.title, 15, true) + 90;
  const want = { x: need.x - PAD, y: need.y - HEAD, w: Math.max(need.w + 2 * PAD, wide), h: need.h + HEAD + PAD };
  if (exactly || !(frame.w > 0 && frame.h > 0)) { Object.assign(frame, want); return; }
  const slack = 12;                                            // a frame somebody drew may stand closer around its blocks than ours
  const x = Math.min(frame.x, need.x - slack), y = Math.min(frame.y, need.y - slack);
  const right = Math.max(frame.x + frame.w, need.x + need.w + slack), low = Math.max(frame.y + frame.h, need.y + need.h + slack);
  Object.assign(frame, { x, y, w: right - x, h: low - y });
}

/** Block or frame `id` moved: a frame takes everything in it along. */
export function moveRow(d: ProjectDiagram, id: string, dx: number, dy: number): ProjectDiagram {
  const isFrame = !d.nodes.some((n) => n.id === id), all = isFrame ? inside(d, id).add(id) : new Set([id]);
  const move = <T extends Row>(r: T): T => (all.has(r.id) ? { ...r, x: r.x + dx, y: r.y + dy } : r);
  return { ...d, groups: d.groups.map((g) => (isFrame || g.id !== id ? move(g) : g)), nodes: d.nodes.map(move) };
}

/** After a drag: a plain box belongs to the smallest frame it was dropped into, a part of the project stays in its group; the frames above grow. */
export function settle(d: ProjectDiagram, id: string): ProjectDiagram {
  const groups = d.groups.map((g) => ({ ...g })), nodes = d.nodes.map((n) => ({ ...n }));
  const n = nodes.find((r) => r.id === id);
  if (n && !n.part && !n.role) {
    const cx = n.x + n.w / 2, cy = n.y + n.h / 2;
    const over = groups.filter((g) => cx > g.x && cx < g.x + g.w && cy > g.y && cy < g.y + g.h).sort((a, b) => a.w * a.h - b.w * b.h)[0];
    if (over) n.group = over.id; else delete n.group;
  }
  const kids = members([...groups, ...nodes]), frames = new Map(groups.map((g) => [g.id, g]));
  for (let g = (n ?? frames.get(id))?.group; g; g = frames.get(g)!.group) enclose(frames.get(g)!, kids.get(g) ?? [], false);
  return { ...d, groups, nodes };
}

// -- closed frames ----------------------------------------------------------------------------------------------------------------------------

/** The stretches of [from, to] that are free of `rows` along one axis. */
function gaps(rows: Rect[], axis: 'x' | 'y', from: number, to: number): [number, number][] {
  const size = axis === 'x' ? 'w' : 'h', out: [number, number][] = [];
  let at = from;
  for (const r of [...rows].sort((a, b) => a[axis] - b[axis])) { if (r[axis] > at) out.push([at, r[axis]]); at = Math.max(at, r[axis] + r[size]); }
  if (to > at) out.push([at, to]);
  return out;
}
const overlap = (a: [number, number], b: [number, number]): [number, number] | null => (Math.min(a[1], b[1]) > Math.max(a[0], b[0]) ? [Math.max(a[0], b[0]), Math.min(a[1], b[1])] : null);

/** The drawing with these frames shown as one block each: what is inside is left out, the wires go to the block, and the room it frees is
 *  taken out of the drawing.  The diagram itself is not changed. */
export function closeGroups(d: ProjectDiagram, closed: ReadonlySet<string>): ProjectDiagram {
  const shut = d.groups.filter((g) => closed.has(g.id) && closable(d, g.id));
  if (!shut.length) return d;
  const frames = new Map(d.groups.map((g) => [g.id, g])), isShut = new Set(shut.map((g) => g.id));
  /** the outermost closed frame around a block, or the block itself */
  const shown = (id: string): string => {
    let out = id;
    const own = d.nodes.find((n) => n.id === id);
    for (let g: string | undefined = own ? own.group : id; g; g = frames.get(g)?.group) if (isShut.has(g)) out = g;
    return out;
  };
  const groups = d.groups.filter((g) => shown(g.id) === g.id && !isShut.has(g.id)).map((g) => ({ ...g }));
  const nodes: DiagramNode[] = d.nodes.filter((n) => shown(n.id) === n.id).map((n) => ({ ...n }));
  const full = new Map<Row, Rect>([...groups, ...nodes].map((r) => [r, { x: r.x, y: r.y, w: r.w, h: r.h }]));
  for (const g of shut) {
    if (shown(g.id) !== g.id) continue;
    const { closed: _, ...rest } = g;
    const n = sized({ ...rest, w: Math.min(BLOCK_W, g.w), h: 0, status: 'open', params: [], open: [], frame: true } as DiagramNode);
    nodes.push(n); full.set(n, { x: g.x, y: g.y, w: g.w, h: g.h });
  }
  const kids = members([...groups, ...nodes]), left = new Map(groups.map((g) => [g.id, g]));
  const shift = (r: Row, dx: number, dy: number) => { r.x -= dx; r.y -= dy; if (left.get(r.id) === r) for (const k of kids.get(r.id) ?? []) shift(k, dx, dy); };
  const squeeze = (at: string): void => {
    const list = kids.get(at) ?? [], frame = left.get(at);
    for (const r of list) if (left.get(r.id) === r) squeeze(r.id);
    if (!list.length) return;
    const was = list.map((r) => full.get(r)!), all = bounds(was);
    for (const [axis, size] of [['x', 'w'], ['y', 'h']] as const) {
      const from = all[axis], to = from + all[size];
      const free = gaps(was, axis, from, to), now = gaps(list, axis, from, to);
      // what is empty now and was not before
      const cut = now.flatMap((s) => { let rest: [number, number][] = [s]; for (const f of free) rest = rest.flatMap((q) => { const o = overlap(q, f); return o ? ([[q[0], o[0]], [o[1], q[1]]] as [number, number][]).filter((p) => p[1] > p[0]) : [q]; }); return rest; });
      const gone = (v: number) => cut.reduce((s, [a, b]) => s + (v >= b ? b - a : 0), 0);
      const moves = list.map((r) => gone(r[axis]));
      list.forEach((r, i) => shift(r, axis === 'x' ? moves[i] : 0, axis === 'y' ? moves[i] : 0));
      if (frame) frame[size] -= cut.reduce((s, [a, b]) => s + b - a, 0);
    }
  };
  squeeze('');
  const edges = new Map<string, DiagramEdge>();
  for (const e of d.edges) {
    const from = shown(e.from), to = shown(e.to);
    if (from === to) continue;
    if (from === e.from && to === e.to && !isShut.has(from) && !isShut.has(to)) { edges.set(e.id, e); continue; }
    const key = `${from}>${to}>${e.layer}`, one = edges.get(key);                                          // wires of one kind to one block are one wire
    const { fromPort, toPort, ...rest } = e;
    const ports = { ...(from === e.from && !isShut.has(from) && fromPort ? { fromPort } : {}), ...(to === e.to && !isShut.has(to) && toPort ? { toPort } : {}) };
    if (!one) { edges.set(key, { ...rest, ...ports, from, to }); continue; }
    const join = <T,>(a: T[] | undefined, b: T[] | undefined): T[] => { const seen = new Set((a ?? []).map((v) => JSON.stringify(v))); return [...(a ?? []), ...(b ?? []).filter((v) => !seen.has(JSON.stringify(v)))]; };
    const more = { mismatch: join(one.mismatch, e.mismatch), issues: join(one.issues, e.issues) };
    edges.set(key, { ...one, label: wireLabel(one) === wireLabel(e) ? one.label : '', ...(wireLabel(one) === wireLabel(e) ? {} : { carries: undefined }), both: one.both || e.both,
      status: one.status === 'gap' || e.status === 'gap' ? 'gap' : one.status === 'open' || e.status === 'open' ? 'open' : 'decided', params: join(one.params, e.params), open: join(one.open, e.open),
      ...(more.mismatch.length ? { mismatch: more.mismatch } : {}), ...(more.issues.length ? { issues: more.issues } : {}) });
  }
  return { ...d, groups, nodes, edges: [...edges.values()] };
}

// -- ports ------------------------------------------------------------------------------------------------------------------------------------

/** Every wire with a port at both ends: one that has none leaves on the side that faces the other block, and the wires of a side are spread. */
export function withPorts(d: ProjectDiagram): ProjectDiagram {
  if (d.edges.every((e) => e.fromPort && e.toPort)) return d;
  const byId = new Map<string, Rect>([...d.groups, ...d.nodes].map((r) => [r.id, r]));
  const ends: { edge: string; end: 'fromPort' | 'toPort'; block: string; side: string; other: number }[] = [], taken = new Map<string, Set<number>>();
  const ports = new Map(d.edges.map((e) => [e.id, { fromPort: e.fromPort, toPort: e.toPort }]));
  const use = (block: string, port: string) => { const k = `${block}:${port[0]}`; if (!taken.has(k)) taken.set(k, new Set()); taken.get(k)!.add(Number(port.slice(1))); };
  for (const e of d.edges) {
    const a = byId.get(e.from), b = byId.get(e.to);
    if (!a || !b) continue;
    if (e.fromPort) use(e.from, e.fromPort);
    if (e.toPort) use(e.to, e.toPort);
    const across = Math.max(b.x - a.x - a.w, a.x - b.x - b.w), along = Math.max(b.y - a.y - a.h, a.y - b.y - b.h);
    const level = across >= 30 || across >= along;
    const [sa, sb] = level ? (a.x + a.w / 2 <= b.x + b.w / 2 ? 'rl' : 'lr') : (a.y + a.h / 2 <= b.y + b.h / 2 ? 'bt' : 'tb');
    const centre = (r: Rect) => (level ? r.y + r.h / 2 : r.x + r.w / 2);
    if (!e.fromPort) ends.push({ edge: e.id, end: 'fromPort', block: e.from, side: sa, other: centre(b) });
    if (!e.toPort) ends.push({ edge: e.id, end: 'toPort', block: e.to, side: sb, other: centre(a) });
  }
  const sides = new Map<string, typeof ends>();
  for (const p of ends) { const k = `${p.block}:${p.side}`; sides.set(k, [...(sides.get(k) ?? []), p]); }
  for (const [k, list] of sides) {
    const free = Array.from({ length: SLOTS }, (_, i) => i + 1).filter((s) => !taken.get(k)?.has(s)), slots = free.length ? free : [4];
    list.sort((p, q) => p.other - q.other);
    list.forEach((p, i) => { ports.get(p.edge)![p.end] = `${p.side}${slots[Math.min(slots.length - 1, Math.floor(((i + 0.5) * slots.length) / list.length))]}`; });
  }
  return { ...d, edges: d.edges.map((e) => ({ ...e, ...ports.get(e.id) })) };
}
