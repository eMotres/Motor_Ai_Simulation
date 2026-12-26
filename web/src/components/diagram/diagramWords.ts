/** The words of a project diagram in the reader's language: names of standard blocks and links, values that are choices of the specification,
 *  and the sentence for two sides that do not fit.  Pure: `node --test` imports this file. */
import { STANDARD_LAYERS } from './projectDiagram.ts';
import type { DiagramFact, DiagramIssue, DiagramLayer, ProjectDiagram } from './projectDiagram.ts';

export type Translate = (key: string, opts?: Record<string, unknown>) => string;

/** values that are an option of the specification: the stored word -> its text (every other value is shown as it was entered) */
const OPTIONS: Record<string, (v: string) => string> = { medium: (v) => `schemas.medium.${v}`, load_type: (v) => `load.types.${v}` };
const ENGLISH = new Map(STANDARD_LAYERS.map((l) => [l.kind, l.title]));

export interface DiagramWords {
  kind: (kind: string) => string;
  stage: (stage: string) => string;
  fact: (f: DiagramFact) => string;
  value: (f: DiagramFact) => string;
  layer: (l: DiagramLayer) => string;
  issue: (i: DiagramIssue, a: string, b: string) => string;
}

export function diagramWords(t: Translate): DiagramWords {
  const word = (key: string, other: string) => { const s = t(key); return s && s !== key ? s : other; };
  const value = (f: DiagramFact) => (OPTIONS[f.key] && /^[a-z_]+$/.test(f.text) ? word(OPTIONS[f.key](f.text), f.text) : f.text);
  return {
    kind: (k) => word(`schemas.kind.${k}`, k),
    stage: (s) => word(`status.${s}`, s),
    fact: (f) => word(`schemas.fact.${f.key}`, f.key),
    value,
    layer: (l) => (l.kind && (!l.title || l.title === ENGLISH.get(l.kind)) ? word(`schemas.link.${l.kind}`, l.title) : l.title),
    issue: (i, a, b) => { const key = `schemas.issue.${i.code}`, s = t(key, { a, b, x: i.a, y: i.b }); return s && s !== key ? s : `${a}: ${i.a}, ${b}: ${i.b}`; },
  };
}

/** The diagram with its words in the reader's language: for the drawing only, what is stored keeps the references. */
export function worded(d: ProjectDiagram, words: DiagramWords): ProjectDiagram {
  const facts = (rows?: DiagramFact[]) => (rows ? { facts: rows.map((f) => ({ ...f, text: words.value(f) })) } : {});
  const name = <T extends { title: string; role?: string }>(r: T): T => (r.title || !r.role ? r : { ...r, title: words.kind(r.role) });
  return { ...d, layers: d.layers.map((l) => ({ ...l, title: words.layer(l) })), groups: d.groups.map((g) => ({ ...name(g), ...facts(g.facts) })),
    nodes: d.nodes.map((n) => ({ ...name(n), ...facts(n.facts) })), edges: d.edges.map((e) => (e.carries ? { ...e, carries: e.carries.map((f) => ({ ...f, text: words.value(f) })) } : e)) };
}
