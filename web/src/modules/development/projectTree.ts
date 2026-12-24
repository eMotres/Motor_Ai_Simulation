// The tree of projects (owner 2026-12-24: "a tree with several levels": a main project, its subprojects, their own subprojects).  The server
// sends `parent_project` only when the caller may open the parent.  A project whose parent is not in the given list stands at the top, so a
// filter never hides it, and a loop in the data never hides a project either.
export interface ProjectNode<P> { project: P; children: ProjectNode<P>[] }
type Row = { id: string };

export function parentIdOf(project: object | null | undefined): string {
  const v = (project as { parent_project?: unknown } | null | undefined)?.parent_project;
  return typeof v === 'string' ? v : '';
}

/** The rows as trees, every level in the order given. */
export function projectTree<P extends Row>(projects: readonly P[]): ProjectNode<P>[] {
  const nodes = new Map(projects.map((p) => [p.id, { project: p, children: [] } as ProjectNode<P>]));
  const roots: ProjectNode<P>[] = [];
  for (const p of projects) {
    const path = new Set([p.id]);
    let up = parentIdOf(p);
    while (up && nodes.has(up) && !path.has(up)) { path.add(up); up = parentIdOf(nodes.get(up)!.project); }
    const loop = !!up && path.has(up);
    const parent = loop ? undefined : nodes.get(parentIdOf(p));
    (parent ? parent.children : roots).push(nodes.get(p.id)!);
  }
  return roots;
}

/** Every project below a node (the node itself not included). */
export function partsOf<P>(node: ProjectNode<P>): P[] {
  return node.children.flatMap((c) => [c.project, ...partsOf(c)]);
}

/** The parents of a project, the main project first. */
export function ancestorsOf<P extends Row>(projects: readonly P[], project: P): P[] {
  const by = new Map(projects.map((p) => [p.id, p]));
  const out: P[] = []; const seen = new Set([project.id]);
  let at = by.get(parentIdOf(project));
  while (at && !seen.has(at.id)) { seen.add(at.id); out.unshift(at); at = by.get(parentIdOf(at)); }
  return out;
}

/** The projects a project may become a part of: every one but itself and its own parts. */
export function possibleParents<P extends Row>(projects: readonly P[], id: string): P[] {
  const below = new Set([id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const p of projects) if (!below.has(p.id) && below.has(parentIdOf(p))) { below.add(p.id); grew = true; }
  }
  return projects.filter((p) => !below.has(p.id));
}

/** Our own company as the "customer" of a project says nothing, so the list neither prints it nor groups by it (owner 2026-12-24). */
export function customerShown(org: string | null | undefined): string {
  const s = (org ?? '').trim();
  return /^motres\b/i.test(s) ? '' : s;
}
