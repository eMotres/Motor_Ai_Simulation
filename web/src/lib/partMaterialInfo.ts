// The material of the part clicked in the 3-D tree (owner 2026-12-17: «Когда мы нажимаем на дерево в модели, нужно выводить информацию о
// материале, из которого эта деталь изготовлена»).  Catalog models, full view only: the rows come from GET part_materials (the NDA +
// verification gate).  Only KNOWN materials are shown (server `material_known`: assigned by the configuration or chosen on the die) - never a
// shipped or documented default, never an unidentified BOM row.  A mesh two parts share (e.g. the coil and its enamel) lists both.
import type { AssemblyRow } from './assemblyTree.ts';

export interface PartMaterialRow {
  key: string;
  id?: string;
  name: string;
  names?: { en: string; zh: string };
  glb?: string[];
  material_id: string;
  material_known?: boolean;
}
export interface MaterialChoiceName { id: string; name?: string }
export interface MaterialLine { part: string; material: string }

export function findRow(rows: readonly AssemblyRow[] | null | undefined, key: string): AssemblyRow | null {
  for (const row of rows ?? []) {
    if (row.key === key) return row;
    const hit = findRow(row.children, key);
    if (hit) return hit;
  }
  return null;
}

/** The known materials of what `key` selects: a part row or one instance (coil, magnet); a group row selects nothing here. */
export function materialsForSelection(key: string | null, tree: readonly AssemblyRow[] | null, parts: readonly PartMaterialRow[] | null,
  choices: readonly MaterialChoiceName[] | null, lang: string): MaterialLine[] {
  if (!key || key.startsWith('g:') || !parts?.length) return [];
  const row = findRow(tree, key);
  const scene = new Set(row?.sceneNames ?? []);
  const names = new Map((choices ?? []).map((c) => [c.id, c.name || c.id]));
  const zh = lang.toLowerCase().startsWith('zh');
  const seen = new Set<string>();
  const out: MaterialLine[] = [];
  for (const p of parts) {
    const id = p.id ?? p.key;
    if (seen.has(id) || p.material_known !== true || !p.material_id) continue;
    if (id !== key && !(p.glb ?? []).some((g) => scene.has(g))) continue;
    seen.add(id);
    out.push({ part: (zh ? p.names?.zh : p.names?.en) || p.name, material: names.get(p.material_id) ?? p.material_id.replace(/_/g, ' ') });
  }
  return out;
}
