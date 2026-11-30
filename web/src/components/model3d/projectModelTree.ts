// The component tree of an uploaded project model and its Frameless filter (owner 2026-11-24: one button in the 3-D view that takes
// everything a frameless customer does not get - shafts, holders, bearings, screws - out of the tree and the view).
import type { PartGroup, PartTreeProps } from '../../modules/viewer3d';

/** The component name without its instance number: "Magnet:43", "Coil_07", "Ring 2" -> "Magnet", "Coil", "Ring". */
export const componentName = (label: string): string => label.replace(/[\s:_-]*\d+$/, '').replace(/[_\s]+/g, ' ').trim() || label;

/** What a frameless motor consists of, by component name.  Exact names, so "Stator holder" or "Sealing ring" is not one of them. */
const FRAMELESS = new Set(['stator', 'stator core', 'core', 'lamination', 'stator lamination', 'rotor lamination', 'winding', 'coil',
  'coil end', 'lead', 'rotor', 'rotor core', 'magnet', 'ring', 'coil ring', 'sleeve', 'rotor sleeve']);

export const isFramelessPart = (g: PartGroup): boolean => !!g.label && FRAMELESS.has(componentName(g.label).toLowerCase());

/** The button is offered only when it changes something: the model has frameless parts AND something else. */
export function hasFrameless(groups: readonly PartGroup[]): boolean {
  return groups.some(isFramelessPart) && groups.some((g) => !isFramelessPart(g));
}

/** Scene nodes the Frameless view hides. */
export const notFrameless = (groups: readonly PartGroup[]): Set<string> => new Set(groups.filter((g) => !isFramelessPart(g)).map((g) => g.name));

/** Budgets of the tree (Astra on #856): component rows, instance rows under one component, instance rows in the whole tree.  Nothing
 *  is lost above them: the row over the budget switches all its parts at once. */
export const MAX_ROWS = 300;
export const MAX_INSTANCES = 200;
export const MAX_INSTANCE_ROWS = 2000;

/** One row per component name in file order, its instances below it; a file without names has no tree (as before).  Linear in the
 *  number of parts; at most MAX_ROWS + 1 component rows and MAX_INSTANCE_ROWS instance rows.  When the parts know the assemblies they sit
 *  in (`path`, an imported STEP), the rows follow that structure: an assembly row holds its sub-assemblies and its own parts. */
export function modelTree(groups: readonly PartGroup[], frameless: boolean, otherLabel = '…', limits: TreeLimits = DEFAULT_LIMITS): PartTreeProps['nodes'] | null {
  if (!groups.some((g) => g.label)) return null;
  const kept = frameless ? groups.filter(isFramelessPart) : groups;
  if (!kept.some((g) => g.path?.length)) return rowsOf(kept, otherLabel, '', limits);
  return nestedRows(kept, otherLabel, [], limits);
}

/** The budgets of a tree.  A host whose tree draws only the branches that are open (the viewer's PartTree does) may lift them: every part is then a row
 *  of its own, down to the single body. */
export interface TreeLimits { rows: number; instances: number; instanceRows: number }
export const DEFAULT_LIMITS: TreeLimits = { rows: MAX_ROWS, instances: MAX_INSTANCES, instanceRows: MAX_INSTANCE_ROWS };
export const FULL_LIMITS: TreeLimits = { rows: Infinity, instances: Infinity, instanceRows: Infinity };

interface AssemblyNode { assemblies: Map<string, AssemblyNode>; parts: PartGroup[] }

function nestedRows(groups: readonly PartGroup[], otherLabel: string, prefix: string[], limits: TreeLimits): PartTreeProps['nodes'] {
  const root: AssemblyNode = { assemblies: new Map(), parts: [] };
  for (const g of groups) {
    let node = root;
    for (const name of g.path ?? []) {
      let next = node.assemblies.get(name);
      if (!next) { next = { assemblies: new Map(), parts: [] }; node.assemblies.set(name, next); }
      node = next;
    }
    node.parts.push(g);
  }
  const build = (node: AssemblyNode, trail: string[]): PartTreeProps['nodes'] => {
    const rows: PartTreeProps['nodes'] = [];
    for (const [name, child] of node.assemblies) {
      const here = [...trail, name];
      const kids = build(child, here);
      const count = countParts(child);
      rows.push({ key: `asm:${here.join('\u0001')}`, label: `${name} (${count})`, sceneNames: [], children: kids });
    }
    return [...rows, ...rowsOf(node.parts, otherLabel, trail.join('\u0001'), limits)];
  };
  return build(root, prefix);
}

const countParts = (n: AssemblyNode): number => n.parts.length + [...n.assemblies.values()].reduce((a, c) => a + countParts(c), 0);

/** The instance rows of one group.  Bodies that carry the SAME component name (a STEP often names every coil alike) get a running number, the
 *  order in the model, so a row can be found again; the tooltip carries the node id. */
function numbered(list: readonly PartGroup[]): PartTreeProps['nodes'] {
  const counts = new Map<string, number>();
  for (const g of list) { const k = g.label ?? g.name; counts.set(k, (counts.get(k) ?? 0) + 1); }
  return list.map((g, i) => {
    const base = g.label ?? g.name;
    return { key: `part:${g.name}`, label: (counts.get(base) ?? 0) > 1 ? `${base} #${i + 1}` : base, hint: `${base} · ${g.name}`, colour: g.colour, sceneNames: [g.name] };
  });
}

function rowsOf(groups: readonly PartGroup[], otherLabel: string, scope: string, limits: TreeLimits): PartTreeProps['nodes'] {
  const rows = new Map<string, PartGroup[]>();
  for (const g of groups) {
    const key = componentName(g.label ?? g.name);
    const bucket = rows.get(key);
    if (bucket) bucket.push(g); else rows.set(key, [g]);
  }
  const out: PartTreeProps['nodes'] = [];
  const rest: string[] = [];
  let instanceRows = 0;
  const at = scope ? `${scope}\u0001` : '';
  for (const [name, list] of rows) {
    if (out.length >= limits.rows) { for (const g of list) rest.push(g.name); continue; }
    if (list.length === 1) { out.push({ key: `part:${list[0].name}`, label: name, colour: list[0].colour, sceneNames: [list[0].name] }); continue; }
    const label = `${name} (${list.length})`;
    if (list.length > limits.instances || instanceRows + list.length > limits.instanceRows) {
      out.push({ key: `group:${at}${name}`, label, colour: list[0].colour, sceneNames: list.map((g) => g.name) });
      continue;
    }
    instanceRows += list.length;
    out.push({ key: `group:${at}${name}`, label, colour: list[0].colour, sceneNames: [],
      children: numbered(list) });
  }
  if (rest.length) out.push({ key: `group:${at}\u0000rest`, label: `${otherLabel} (${rest.length})`, sceneNames: rest });
  return out;
}
