// THE part tree in Gears -> 3-D (owner 2026-11-30: «добавь наше стандартное дерево»): group -> stage -> part -> instance, built from the assembly answer and the gearbox's share of
// the server's tree (part ids, names and groups come from part_tree.py, never from here).  Every leaf's `sceneNames` is the key of the mesh it draws (construction.ts / mesh.ts), so the
// viewer's eyes, group eyes and tap highlight work on the shared PartTree as they do for the motor.  Pure: web tests import this file.
import type { GearboxTreeData } from '../../lib/partTree.ts';
import { nameOf } from '../../lib/partTree.ts';
import type { AssemblyResult, ConstructionMember, Placement } from './types';
import { ROLE_COLOUR as CONSTRUCTION_COLOUR, shown, type ConstructionView } from './construction.ts';
import { ROLE_COLOUR as GEAR_COLOUR } from './mesh.ts';

export interface TreeNode { key: string; label: string; colour?: string; sceneNames?: string[]; children?: TreeNode[]; defaultExpanded?: boolean; hint?: string; derived?: boolean }

const colourOf = (role: string) => CONSTRUCTION_COLOUR[role] ?? GEAR_COLOUR[role] ?? '#8a8a8a';
/** The label of a stage row: "Stage 2 (output)" when its name is only a note, the name alone when it already starts with "Stage N" (no "Stage 2 Stage 2 (output)"). */
export const NAMED_AS_STAGE = /^\s*(stage\s*\d+|第\s*\d+\s*级|级\s*\d+)/i;
const stageLabel = (i: number, stageName?: string) => `${i + 1}${stageName ? ` ${stageName}` : ''}`;
export const stageRowLabel = (i: number, stageName: string | undefined, t: (k: string, o?: Record<string, unknown>) => string): string =>
  stageName && NAMED_AS_STAGE.test(stageName) ? stageName.trim() : t('construction.tree.stage', { n: stageLabel(i, stageName) });

interface Leaf { stage: number; role: string; key: string; label: string; derived: boolean; hint?: string }

/** The leaves of the answer, one per drawn mesh, with the role the tree files them under. */
function leaves(a: AssemblyResult, view: ConstructionView, t: (k: string, o?: Record<string, unknown>) => string): Record<string, Leaf[]> {
  // key = `${stage}|${role}` -> its meshes in drawing order
  const out: Record<string, Leaf[]> = {};
  const add = (l: Leaf) => { (out[`${l.stage}|${l.role}`] ??= []).push(l); };
  const planets: Record<string, number> = {};
  for (const p of a.members as Placement[]) {
    const n = (planets[`${p.stage_index}|${p.role}`] = (planets[`${p.stage_index}|${p.role}`] ?? 0) + 1);
    add({ stage: p.stage_index, role: p.role, key: p.name, label: p.role === 'planet' || p.role === 'planet2' ? `${t(`role.${p.role}`)} ${n}` : t(`role.${p.role}`), derived: false });
  }
  for (const m of (a.construction ?? []) as ConstructionMember[]) {
    if (!shown(m, view)) continue;
    const many = m.instances > 1;
    for (let k = 0; k < Math.max(1, m.instances); k++) {
      const label = many ? `${m.name} ${k + 1}` : m.name;
      add({ stage: m.stage_index, role: m.role, key: many ? `${m.member_id}#${k}` : m.member_id, label: m.derived ? `${label} (${t('construction.derived')})` : label, derived: m.derived,
        hint: m.derived ? m.derived_fields.join('; ') : undefined });                       // a derived part keeps its mark in the row; the rule is its tooltip
    }
  }
  return out;
}

/** The nodes for the viewer.  `partLabel(role)` gives the part's name in the UI language; `stageNames[i]` the stage's own name. */
export function buildTreeNodes(a: AssemblyResult | null, tree: GearboxTreeData | null, lang: string, view: ConstructionView,
  t: (k: string, o?: Record<string, unknown>) => string, stageNames: readonly string[] = []): TreeNode[] {
  if (!a || !tree) return [];
  const byRole = leaves(a, view, t);
  const stages = [...new Set(Object.keys(byRole).map((k) => Number(k.split('|')[0])))].sort((x, y) => x - y);
  const nodes: TreeNode[] = [];
  for (const g of tree.groups) {
    const stageNodes: TreeNode[] = [];
    for (const s of stages) {
      const partNodes: TreeNode[] = [];
      for (const part of tree.parts.filter((p) => p.group === g.id)) {
        const ls = byRole[`${s}|${part.role}`];
        if (!ls || ls.length === 0) continue;
        const key = `part:${g.id}:${s}:${part.id}`;
        if (ls.length === 1) {
          partNodes.push({ key: ls[0].key, label: ls[0].label, colour: colourOf(part.role), sceneNames: [ls[0].key], derived: ls[0].derived, hint: ls[0].hint });
        } else {
          partNodes.push({ key, label: nameOf(part.names, lang), colour: colourOf(part.role), derived: ls.some((l) => l.derived), hint: ls.find((l) => l.hint)?.hint,
            children: ls.map((l) => ({ key: l.key, label: l.label, colour: colourOf(part.role), sceneNames: [l.key], derived: l.derived, hint: l.hint })) });
        }
      }
      if (partNodes.length) stageNodes.push({ key: `stg:${g.id}:${s}`, label: stageRowLabel(s, stageNames[s], t), children: partNodes, defaultExpanded: true });
    }
    if (stageNodes.length) nodes.push({ key: `grp:${g.id}`, label: nameOf(g.name, lang), children: stageNodes, defaultExpanded: true });
  }
  return nodes;
}

/** Every mesh key under a node (what hiding the node hides). */
export function meshKeys(n: TreeNode): string[] {
  return [...(n.sceneNames ?? []), ...(n.children ?? []).flatMap(meshKeys)];
}
