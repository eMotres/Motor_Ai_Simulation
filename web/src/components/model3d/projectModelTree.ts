// The component tree of an uploaded project model and its Frameless filter (owner 2026-11-24: one button in the 3-D view that takes
// everything a frameless customer does not get - shafts, holders, bearings, screws - out of the tree and the view).
import type { PartGroup, PartTreeProps } from '../../modules/viewer3d';
import { CAD_CATEGORIES, categoryColour, categoryOfCadName, type CadCategory } from '../../lib/cadCategories.ts';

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

/** Names of the category rows; a host passes its own language, the default is the English name. */
export type CategoryLabel = (id: CadCategory) => string;
const defaultCategoryLabel: CategoryLabel = (id) => CAD_CATEGORIES.find((c) => c.id === id)?.names.en ?? id;

/** The same tree as the Materials tab (groups Stator, Winding, Rotor, Magnets, Shaft, ... with their swatches): the bodies of a CAD file are sorted
 *  into those groups by their component names, instances of one component are counted ("Screw (8)"), a name nothing matches goes to Other.
 *  A file without names has no tree (as before).  Linear in the number of parts; per group at most `limits.rows` component rows and in the whole tree
 *  at most `limits.instanceRows` instance rows.  The assemblies a STEP nests its parts in are not rows: the category is the structure. */
export function modelTree(groups: readonly PartGroup[], frameless: boolean, otherLabel = '…', limits: TreeLimits = DEFAULT_LIMITS, categoryLabel: CategoryLabel = defaultCategoryLabel): PartTreeProps['nodes'] | null {
  if (!groups.some((g) => g.label)) return null;
  const kept = frameless ? groups.filter(isFramelessPart) : groups;
  const byCategory = new Map<CadCategory, PartGroup[]>();
  for (const g of kept) {
    const id = categoryOfCadName(g.label ?? g.name);
    const bucket = byCategory.get(id);
    if (bucket) bucket.push(g); else byCategory.set(id, [g]);
  }
  const budget = { instanceRows: 0 };
  const out: PartTreeProps['nodes'] = [];
  for (const { id } of CAD_CATEGORIES) {
    const list = byCategory.get(id);
    if (list) out.push(categoryRow(id, categoryLabel(id), list, otherLabel, limits, budget));
  }
  return out;
}

/** The budgets of a tree.  A host whose tree draws only the branches that are open (the viewer's PartTree does) may lift them: every part is then a row
 *  of its own, down to the single body. */
export interface TreeLimits { rows: number; instances: number; instanceRows: number }
export const DEFAULT_LIMITS: TreeLimits = { rows: MAX_ROWS, instances: MAX_INSTANCES, instanceRows: MAX_INSTANCE_ROWS };
export const FULL_LIMITS: TreeLimits = { rows: Infinity, instances: Infinity, instanceRows: Infinity };

/** The number an instance carries in its CAD name ("Magnet028" -> 28, "Coil_07" -> 7, "Magnet:43" -> 43), null when it has none. */
const instanceNumber = (label: string): number | null => { const m = /(\d+)$/.exec(label.trim()); return m ? Number(m[1]) : null; };

/** The instance rows of one component: "Magnet 28" (the number of the CAD name; a running number when the names repeat), the node id in the tooltip. */
function numbered(base: string, list: readonly PartGroup[]): PartTreeProps['nodes'] {
  const seen = new Set<number>();
  const own = list.map((g) => instanceNumber(g.label ?? g.name));
  const unique = own.every((n) => n !== null && !seen.has(n) && !!seen.add(n));
  return list.map((g, i) => ({ key: `part:${g.name}`, label: `${base} ${unique ? own[i] : i + 1}`, hint: `${g.label ?? g.name} · ${g.name}`, colour: g.colour, sceneNames: [g.name] }));
}

/** One category row.  A category that holds one body is that row (Stator core, Shaft: no arrow); one component with many bodies lists them under the
 *  category (Magnets (44)); several components list one row each, the repeated ones with a count and their bodies below. */
function categoryRow(id: CadCategory, label: string, list: readonly PartGroup[], otherLabel: string, limits: TreeLimits, budget: { instanceRows: number }): PartTreeProps['nodes'][number] {
  const names = new Map<string, PartGroup[]>();
  for (const g of list) {
    const key = componentName(g.label ?? g.name);
    const bucket = names.get(key);
    if (bucket) bucket.push(g); else names.set(key, [g]);
  }
  const colour = list[0].colour ?? categoryColour(id);
  const hint = [...names.keys()].slice(0, 6).join(', ');
  if (names.size === 1 && list.length === 1) return { key: `cat:${id}`, label, hint: `${hint} · ${list[0].name}`, colour: list[0].colour ?? colour, sceneNames: [list[0].name] };
  const [only] = names.keys();
  const tooMany = (n: number) => n > limits.instances || budget.instanceRows + n > limits.instanceRows;
  if (names.size === 1) {
    if (tooMany(list.length)) return { key: `cat:${id}`, label: `${label} (${list.length})`, hint, colour, sceneNames: list.map((g) => g.name) };
    budget.instanceRows += list.length;
    return { key: `cat:${id}`, label: `${label} (${list.length})`, hint, colour, sceneNames: [], children: numbered(only, list) };
  }
  const children: PartTreeProps['nodes'] = [];
  const rest: string[] = [];
  for (const [name, bodies] of names) {
    if (children.length >= limits.rows) { for (const g of bodies) rest.push(g.name); continue; }
    if (bodies.length === 1) { children.push({ key: `part:${bodies[0].name}`, label: name, hint: `${bodies[0].label ?? bodies[0].name} · ${bodies[0].name}`, colour: bodies[0].colour, sceneNames: [bodies[0].name] }); continue; }
    const row = `${name} (${bodies.length})`;
    if (tooMany(bodies.length)) { children.push({ key: `group:${id}\u0001${name}`, label: row, colour: bodies[0].colour, sceneNames: bodies.map((g) => g.name) }); continue; }
    budget.instanceRows += bodies.length;
    children.push({ key: `group:${id}\u0001${name}`, label: row, colour: bodies[0].colour, sceneNames: [], children: numbered(name, bodies) });
  }
  if (rest.length) children.push({ key: `group:${id}\u0000rest`, label: `${otherLabel} (${rest.length})`, sceneNames: rest });
  return { key: `cat:${id}`, label, hint, colour, sceneNames: [], children };
}
