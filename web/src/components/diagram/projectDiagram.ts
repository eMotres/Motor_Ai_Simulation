/** The diagram of a project: tab Schemas, and a document `<name>.diagram.json` in the project's Documents (docs/PROJECT_DIAGRAM.md).
 *
 *  Pure (no React, no imports): `node --test` imports this file.  A diagram comes from a project member or an agent, so `parseDiagram`
 *  checks every value it lets through; text is only ever drawn as text. */

export const DIAGRAM_FORMAT = 'project-diagram-1';
export const DIAGRAM_SUFFIX = '.diagram.json';
export const MAX_DIAGRAM_BYTES = 2 * 1024 * 1024;
/** connection points per side of a block, spread evenly: several wires between two blocks stay apart */
export const SLOTS = 7;

export type DiagramStatus = 'decided' | 'open' | 'gap';
export type DiagramParam = [string, string];
export type DiagramLine = 'solid' | 'dashed' | 'dotted';
/** a value of a specification: `key` gets its name in the reader's language (`schemas.fact`) */
export interface DiagramFact { key: string; text: string }
/** the two numbers of a wire that do not fit: `a` from the side it starts at; `code` gets its sentence in the reader's language */
export interface DiagramIssue { code: string; a: string; b: string }
export interface DiagramLayer { id: string; title: string; color: string; power?: boolean; line?: DiagramLine; kind?: string }
/** What a block and a frame of the tab share.  `part` and `role` are references; kind, stage and facts are filled in by the server. */
interface DiagramBox {
  id: string; title: string; x: number; y: number; w: number; h: number;
  /** false: nobody chose a place yet, the page arranges it */
  placed?: false;
  /** the frame it stands in */
  group?: string;
  /** the project whose specification describes this module */
  project?: string;
  part?: string; role?: string; kind?: string; stage?: string; facts?: DiagramFact[]; note?: string;
}
export interface DiagramGroup extends DiagramBox { closed?: boolean }
export interface DiagramNode extends DiagramBox {
  subtitle?: string; status: DiagramStatus; params: DiagramParam[]; open: string[];
  /** a frame that is shown closed (diagramLayout.closeGroups): never stored */
  frame?: true;
}
export interface DiagramEdge {
  /** a block or a frame */
  id: string; from: string; to: string;
  /** without a port the page takes the nearer side */
  fromPort?: string; toPort?: string; layer: string; label: string; both?: boolean;
  status: DiagramStatus; params: DiagramParam[]; note?: string; open: string[];
  /** the two sides of the wire state values that do not fit: one line per disagreement */
  mismatch?: string[];
  carries?: DiagramFact[]; issues?: DiagramIssue[];
}
export interface ProjectDiagram {
  format: typeof DIAGRAM_FORMAT; title: string; revision: string; note?: string;
  layers: DiagramLayer[]; groups: DiagramGroup[]; nodes: DiagramNode[]; edges: DiagramEdge[];
}

/** The kinds of links, in the colours and line styles of every new diagram (the same rows as LAYERS in development/project_schema.py). */
export const STANDARD_LAYERS: DiagramLayer[] = [
  { id: 'dc', title: 'DC power', color: '#b91c1c', power: true, line: 'solid', kind: 'dc' },
  { id: 'phases', title: 'Motor phases', color: '#7e22ce', power: true, line: 'solid', kind: 'phases' },
  { id: 'shaft', title: 'Shaft', color: '#475569', line: 'solid', kind: 'shaft' },
  { id: 'signal', title: 'CAN and signals', color: '#1d4ed8', line: 'dashed', kind: 'signal' },
  { id: 'sensor', title: 'Sensors', color: '#0e7490', line: 'dotted', kind: 'sensor' },
  { id: 'cooling', title: 'Cooling', color: '#0891b2', line: 'dashed', kind: 'cooling' },
  { id: 'fixing', title: 'Fixing', color: '#78716c', line: 'dotted', kind: 'fixing' },
];
export const emptyDiagram = (): ProjectDiagram => ({ format: DIAGRAM_FORMAT, title: '', revision: '', layers: STANDARD_LAYERS.map((l) => ({ ...l })), groups: [], nodes: [], edges: [] });

export class DiagramFormatError extends Error {}

export const isDiagramFile = (name: string): boolean => name.toLowerCase().endsWith(DIAGRAM_SUFFIX);

const ID = /^[A-Za-z0-9_-]{1,64}$/;
const PORT = new RegExp(`^[lrtb][1-${SLOTS}]$`);
const PROJECT = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;
const MAX_ITEMS = 1000;

type Raw = Record<string, unknown>;
const fail = (what: string): never => { throw new DiagramFormatError(what); };
const obj = (v: unknown, what: string): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? v as Raw : fail(what));
const list = (v: unknown, what: string): unknown[] => {
  if (v === undefined) return [];
  if (!Array.isArray(v) || v.length > MAX_ITEMS) return fail(what);
  return v;
};
const text = (v: unknown, what: string, max = 2000): string => {
  if (v === undefined || v === null) return '';
  return typeof v === 'string' && v.length <= max ? v : fail(what);
};
const num = (v: unknown, what: string): number => (typeof v === 'number' && Number.isFinite(v) && Math.abs(v) < 1e6 ? v : fail(what));
const id = (v: unknown, what: string): string => (typeof v === 'string' && ID.test(v) ? v : fail(what));
const status = (v: unknown, what: string): DiagramStatus => (v === undefined ? 'open' : v === 'decided' || v === 'open' || v === 'gap' ? v : fail(what));
const params = (v: unknown, what: string): DiagramParam[] => list(v, what).map((p) => (
  Array.isArray(p) && p.length === 2 ? [text(p[0], what, 200), text(p[1], what)] as DiagramParam : fail(what)));
const project = (v: unknown, what: string): string | undefined => (
  v === undefined || v === '' ? undefined : typeof v === 'string' && v.length <= 64 && PROJECT.test(v) ? v : fail(what));
const optional = (key: string, v: string | undefined): Raw => (v ? { [key]: v } : {});
const WORD = /^[a-z][a-z0-9_]{0,40}$/;
const word = (v: unknown, what: string): string | undefined => (v === undefined || v === '' ? undefined : typeof v === 'string' && WORD.test(v) ? v : fail(what));
const facts = (v: unknown, what: string): Raw => {
  const rows = list(v, what).map((f) => { const o = obj(f, what); return { key: word(o.key, what) ?? fail(what), text: text(o.text, what, 400) }; });
  return rows.length ? { facts: rows } : {};
};
const box = (b: Raw, at: string): Raw => ({
  ...(b.placed === false ? { placed: false } : {}), ...(b.group === undefined ? {} : { group: id(b.group, `${at}.group`) }), ...optional('project', project(b.project, `${at}.project`)),
  ...optional('part', project(b.part, `${at}.part`)), ...optional('role', word(b.role, `${at}.role`)), ...optional('kind', word(b.kind, `${at}.kind`)), ...optional('stage', word(b.stage, `${at}.stage`)),
  ...facts(b.facts, `${at}.facts`), ...optional('note', text(b.note, `${at}.note`)),
});

function unique(rows: { id: string }[], what: string): void {
  if (new Set(rows.map((r) => r.id)).size !== rows.length) fail(`${what}: duplicate id`);
}

/** Checked copy of a diagram document; throws DiagramFormatError with the place of the first fault. */
export function parseDiagram(raw: unknown): ProjectDiagram {
  const d = obj(raw, 'document');
  if (d.format !== DIAGRAM_FORMAT) fail('format');
  const layers = list(d.layers, 'layers').map((v, i) => {
    const l = obj(v, `layers[${i}]`);
    return { id: id(l.id, `layers[${i}].id`), title: text(l.title, `layers[${i}].title`, 100),
      color: typeof l.color === 'string' && COLOR.test(l.color) ? l.color : fail(`layers[${i}].color`), ...(l.power === true ? { power: true } : {}),
      ...(l.line === undefined ? {} : l.line === 'solid' || l.line === 'dashed' || l.line === 'dotted' ? { line: l.line } : fail(`layers[${i}].line`)), ...optional('kind', word(l.kind, `layers[${i}].kind`)) } as DiagramLayer;
  });
  const groups = list(d.groups, 'groups').map((v, i) => {
    const at = `groups[${i}]`; const g = obj(v, at);
    return { id: id(g.id, `${at}.id`), title: text(g.title, `${at}.title`, 200), x: num(g.x, `${at}.x`), y: num(g.y, `${at}.y`), w: num(g.w, `${at}.w`), h: num(g.h, `${at}.h`),
      ...box(g, at), ...(g.closed === true ? { closed: true } : {}) } as DiagramGroup;
  });
  const nodes = list(d.nodes, 'nodes').map((v, i) => {
    const at = `nodes[${i}]`; const n = obj(v, at);
    return { id: id(n.id, `${at}.id`), title: text(n.title, `${at}.title`, 200), ...optional('subtitle', text(n.subtitle, `${at}.subtitle`, 200)),
      x: num(n.x, `${at}.x`), y: num(n.y, `${at}.y`), w: num(n.w ?? 190, `${at}.w`), h: num(n.h ?? 64, `${at}.h`), status: status(n.status, `${at}.status`),
      ...box(n, at), params: params(n.params, `${at}.params`),
      open: list(n.open, `${at}.open`).map((o) => text(o, `${at}.open`)) } as DiagramNode;
  });
  unique(layers, 'layers'); unique(groups, 'groups'); unique(nodes, 'nodes');
  const frames = new Map(groups.map((g) => [g.id, g]));
  for (const b of [...groups, ...nodes]) {
    const above = new Set([b.id]);
    for (let g = b.group; g !== undefined; g = frames.get(g)!.group) { if (!frames.has(g) || above.has(g)) fail(`${b.id}.group`); above.add(g); }
  }
  const known = new Set([...nodes, ...groups].map((n) => n.id)); const inLayers = new Set(layers.map((l) => l.id));
  const edges = list(d.edges, 'edges').map((v, i) => {
    const at = `edges[${i}]`; const e = obj(v, at);
    const from = id(e.from, `${at}.from`), to = id(e.to, `${at}.to`), layer = id(e.layer, `${at}.layer`);
    if (!known.has(from)) fail(`${at}.from`);
    if (!known.has(to)) fail(`${at}.to`);
    if (!inLayers.has(layer)) fail(`${at}.layer`);
    const port = (key: 'fromPort' | 'toPort'): Raw => { const p = e[key]; return p === undefined ? {} : typeof p === 'string' && PORT.test(p) ? { [key]: p } : fail(`${at}.${key}`); };
    return { id: id(e.id ?? `w${i + 1}`, `${at}.id`), from, to, ...port('fromPort'), ...port('toPort'), layer,
      label: text(e.label, `${at}.label`, 200), ...(e.both === true ? { both: true } : {}), status: status(e.status, `${at}.status`),
      params: params(e.params, `${at}.params`), ...optional('note', text(e.note, `${at}.note`)), open: list(e.open, `${at}.open`).map((o) => text(o, `${at}.open`)),
      ...(list(e.mismatch, `${at}.mismatch`).length ? { mismatch: list(e.mismatch, `${at}.mismatch`).map((o) => text(o, `${at}.mismatch`)) } : {}),
      ...(list(e.carries, `${at}.carries`).length ? { carries: facts(e.carries, `${at}.carries`).facts } : {}),
      ...(list(e.issues, `${at}.issues`).length ? { issues: list(e.issues, `${at}.issues`).map((o) => { const r = obj(o, `${at}.issues`); return { code: word(r.code, `${at}.issues`) ?? fail(`${at}.issues`), a: text(r.a, `${at}.issues`, 200), b: text(r.b, `${at}.issues`, 200) }; }) } : {}) } as DiagramEdge;
  });
  unique(edges, 'edges');
  return { format: DIAGRAM_FORMAT, title: text(d.title, 'title', 200), revision: text(d.revision, 'revision', 40), ...optional('note', text(d.note, 'note')), layers, groups, nodes, edges } as ProjectDiagram;
}

/** What stands on a wire: the words somebody wrote, else what passes through it by the specification of the side that gives it. */
export function wireLabel(e: DiagramEdge): string {
  if (e.label || !e.carries) return e.label;
  const by = new Map(e.carries.map((f) => [f.key, f.text]));
  const low = by.get('voltage_empty'), high = by.get('voltage_full');
  const range = low && high ? [`${low.replace(/ V$/, '')}-${high}`] : [];
  return [...range, ...e.carries.filter((f) => !(range.length && f.key.startsWith('voltage_'))).map((f) => f.text)].slice(0, 2).join(', ');
}

/** What is lit when a module is chosen: its own wires, and its power supply all the way back to the source. */
export function traceNode(d: ProjectDiagram, nodeId: string): { nodes: Set<string>; edges: Set<string> } {
  const power = new Set(d.layers.filter((l) => l.power).map((l) => l.id));
  const nodes = new Set([nodeId]); const edges = new Set<string>();
  for (const e of d.edges) if (e.from === nodeId || e.to === nodeId) { edges.add(e.id); nodes.add(e.from); nodes.add(e.to); }
  const queue = [nodeId]; const seen = new Set(queue);
  while (queue.length) {
    const at = queue.shift()!;
    for (const e of d.edges) {
      if (e.to !== at || !power.has(e.layer)) continue;
      edges.add(e.id); nodes.add(e.from);
      if (!seen.has(e.from)) { seen.add(e.from); queue.push(e.from); }
    }
  }
  return { nodes, edges };
}

/** A free id for a new block or wire. */
export function freshId(prefix: string, taken: Iterable<string>): string {
  const used = new Set(taken); let n = 1;
  while (used.has(`${prefix}_${n}`)) n += 1;
  return `${prefix}_${n}`;
}

/** Without a block, and without the wires that ended at it.  What stood in a frame that goes stands in the frame around it. */
export function withoutNode(d: ProjectDiagram, nodeId: string): ProjectDiagram {
  const edges = d.edges.filter((e) => e.from !== nodeId && e.to !== nodeId);
  if (d.nodes.some((n) => n.id === nodeId)) return { ...d, nodes: d.nodes.filter((n) => n.id !== nodeId), edges };
  const above = d.groups.find((g) => g.id === nodeId)?.group;
  const lift = <T extends DiagramBox>(r: T): T => { if (r.group !== nodeId) return r; const { group: _, ...rest } = r; return { ...rest, ...(above ? { group: above } : {}) } as T; };
  return { ...d, groups: d.groups.filter((g) => g.id !== nodeId).map(lift), nodes: d.nodes.map(lift), edges };
}

/** "name: value" lines <-> the parameter list of a block or wire (the editor's text box). */
export const paramsToText = (p: DiagramParam[]): string => p.map(([k, v]) => `${k}: ${v}`).join('\n');
export function textToParams(s: string): DiagramParam[] {
  return s.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
    const i = l.indexOf(':');
    return (i < 0 ? [l, ''] : [l.slice(0, i).trim(), l.slice(i + 1).trim()]) as DiagramParam;
  });
}
