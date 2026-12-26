/** The diagrams of a project (tab Schemas): the answers of /api/projects/{id}/schemas and what the page works out from them.
 *  Pure: `node --test` imports this file. */
import { DIAGRAM_SUFFIX } from '../../components/diagram/projectDiagram.ts';

export const MAIN = 'main';
export interface SchemaHead { /** read by MOTRES staff only */ internal?: boolean; revision: number; at?: string | null; by?: string; note?: string }
export interface SchemaRow extends SchemaHead { id: string; name: string; automatic: boolean }
export interface SchemaList { schemas: SchemaRow[]; first: string | null; can_edit: boolean; staff?: boolean; archived: { id: string; name: string }[]; documents: { id: string; name: string; internal?: boolean }[] }
export interface SchemaAnswer extends SchemaRow { can_edit: boolean; diagram: unknown; versions: SchemaHead[] }
export interface SchemaVersion extends SchemaHead { id: string; diagram: unknown }
export type SchemaSave = { revision: number; name?: string; note?: string; internal?: boolean } & ({ diagram: unknown } | { document: string } | { version: number });

/** The id a new diagram gets from its name: small letters, digits and hyphens, not one of `taken`. */
export function schemaId(name: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  const base = name.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 34).replace(/-+$/, '') || 'diagram';
  if (!used.has(base) && base !== MAIN) return base;
  for (let n = 2; ; n += 1) if (!used.has(`${base}-${n}`)) return `${base}-${n}`;
}

/** The name a diagram gets from the document it is taken from: "Rig_system.diagram.json" -> "Rig system". */
export const documentTitle = (file: string): string => (file.toLowerCase().endsWith(DIAGRAM_SUFFIX) ? file.slice(0, -DIAGRAM_SUFFIX.length) : file).replace(/_+/g, ' ').trim().slice(0, 80);

/** The diagram to show: the one asked for while it is there, else the one that is shown first. */
export const shownSchema = (list: SchemaList, wanted: string | null): string | null => (wanted && list.schemas.some((s) => s.id === wanted) ? wanted : list.first ?? list.schemas[0]?.id ?? null);

/** The parts of the project that stand on a diagram (its blocks and its frames), for the menu that adds one to another diagram. */
export function partsOf(diagram: unknown, self: string): { id: string; title: string; kind?: string }[] {
  const d = diagram as { groups?: Record<string, unknown>[]; nodes?: Record<string, unknown>[] } | null;
  return [...(d?.groups ?? []), ...(d?.nodes ?? [])].flatMap((r) => (typeof r.part === 'string' && r.part && r.part !== self
    ? [{ id: r.part, title: String(r.title || r.part), ...(typeof r.kind === 'string' ? { kind: r.kind } : {}) }] : []));
}
