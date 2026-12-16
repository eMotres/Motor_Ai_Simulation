import type { PartTreeProps } from './PartTree';
type Nodes = PartTreeProps['nodes'];
export const hiddenKeysByDefault = (rows: Nodes): Set<string> => new Set(rows.flatMap((r) => [
  ...(r.defaultVisible === false ? [r.key] : []), ...(r.children ? [...hiddenKeysByDefault(r.children)] : []),
]));
export function hiddenSceneNames(rows: Nodes, hidden: ReadonlySet<string>, hiddenAncestor = false): Set<string> {
  const out = new Set<string>();
  for (const row of rows) {
    const concealed = hiddenAncestor || hidden.has(row.key);
    if (concealed) for (const name of row.sceneNames ?? []) out.add(name);
    if (row.children) for (const name of hiddenSceneNames(row.children, hidden, concealed)) out.add(name);
  }
  return out;
}
function everySceneName(rows: Nodes): Set<string> {
  return new Set(rows.flatMap((r) => [...(r.sceneNames ?? []), ...(r.children ? [...everySceneName(r.children)] : [])]));
}
export function selectedSceneNames(rows: Nodes, key: string | null): Set<string> {
  if (!key) return new Set();
  const visit = (nodes: Nodes): Set<string> | null => {
    for (const row of nodes) {
      const nested = row.children ? visit(row.children) : null;
      if (nested) return nested;
      if (row.key === key) return new Set([...(row.sceneNames ?? []), ...(row.children ? [...everySceneName(row.children)] : [])]);
    }
    return null;
  };
  return visit(rows) ?? new Set();
}
export function selectedKeyForScene(rows: Nodes, sceneName: string): string | null {
  for (const row of rows) {
    const nested = row.children ? selectedKeyForScene(row.children, sceneName) : null;
    if (nested) return nested;
    if (row.sceneNames?.includes(sceneName)) return row.key;
  }
  return null;
}

/** The keys to hide so that only the row `key` (with everything inside it) and the rows it sits in are shown; `null` when the row is unknown. */
export function isolateHiddenKeys(rows: Nodes, key: string): Set<string> | null {
  const all = new Set<string>();
  const keep = new Set<string>();
  let found = false;
  const walk = (nodes: Nodes, ancestors: string[], inside: boolean) => {
    for (const row of nodes) {
      all.add(row.key);
      const here = inside || row.key === key;
      if (row.key === key) { found = true; for (const a of ancestors) keep.add(a); }
      if (here) keep.add(row.key);
      if (row.children) walk(row.children, [...ancestors, row.key], here);
    }
  };
  walk(rows, [], false);
  return found ? new Set([...all].filter((k) => !keep.has(k))) : null;
}

/** The keys of the rows on the way to the row that holds scene node `sceneName`: its ancestors first, the row itself last; `null` when no row holds it.
 *  The deepest row wins, like `selectedKeyForScene`. */
export function pathToScene(rows: Nodes, sceneName: string): string[] | null {
  for (const row of rows) {
    const nested = row.children ? pathToScene(row.children, sceneName) : null;
    if (nested) return [row.key, ...nested];
    if (row.sceneNames?.includes(sceneName)) return [row.key];
  }
  return null;
}

/** The ancestors of the row `key` (outermost first, the row itself not included), `null` when the row is unknown. */
export function ancestorKeys(rows: Nodes, key: string): string[] | null {
  for (const row of rows) {
    if (row.key === key) return [];
    const nested = row.children ? ancestorKeys(row.children, key) : null;
    if (nested) return [row.key, ...nested];
  }
  return null;
}
