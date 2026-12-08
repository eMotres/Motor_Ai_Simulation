// The categories of a CAD assembly: the SAME groups, order, names and swatches as the Materials part tree (server: part_tree.py GROUPS), so an uploaded
// STEP reads like the motor's own tree.  A CAD component name is mapped to one category; a name nothing matches goes to "Other", never to a flat list.
import { nameOf, type PartNames } from './partTree.ts';
import { GROUP_COLOURS } from './assemblyTree.ts';

export type CadCategory = 'stator' | 'winding' | 'rotor' | 'magnets' | 'shaft' | 'housing' | 'bearings' | 'electronics' | 'fasteners' | 'other';

/** Display order and names; the names are the server's group names (part_tree.py GROUPS). */
export const CAD_CATEGORIES: ReadonlyArray<{ id: CadCategory; names: PartNames }> = [
  { id: 'stator', names: { en: 'Stator', zh: '定子' } },
  { id: 'winding', names: { en: 'Winding', zh: '绕组' } },
  { id: 'rotor', names: { en: 'Rotor', zh: '转子' } },
  { id: 'magnets', names: { en: 'Magnets', zh: '磁钢' } },
  { id: 'shaft', names: { en: 'Shaft', zh: '轴' } },
  { id: 'housing', names: { en: 'Housing & holders', zh: '外壳与支架' } },
  { id: 'bearings', names: { en: 'Bearings', zh: '轴承' } },
  { id: 'electronics', names: { en: 'Electronics', zh: '电子部件' } },
  { id: 'fasteners', names: { en: 'Fasteners', zh: '紧固件' } },
  { id: 'other', names: { en: 'Other', zh: '其他' } },
];

export const categoryColour = (id: CadCategory): string => GROUP_COLOURS[id] ?? GROUP_COLOURS.other;

// first match wins, so the specific words come before the general ones ("coil ring" is a winding part, "phase board" an electronics part)
const RULES: ReadonlyArray<[CadCategory, RegExp]> = [
  ['fasteners', /\b(screw|bolt|nut|washer|rivet|hexagon|hex|dowel|circlip|din ?\d+|iso ?\d+)\b/],
  ['electronics', /\b(board|pcb|phase pins?|sensor|hall|connector|terminal|cable|encoder)\b/],
  ['bearings', /\b(bearing|bearings|balls?|seals?|sealing ring|2rs\d?|zz)\b|^w? ?\d{3,5}( |$)/],
  ['winding', /\b(coil|coils|winding|windings|wire|copper|lead|leads|coil end|coil ring|insulation|enamel|liner)\b/],
  ['magnets', /\bmagnets?\b/],
  ['shaft', /\bshaft\b/],
  ['rotor', /\b(rotor|sleeve|rotor core|rotor lamination)\b/],
  ['stator', /\b(stator|core|lamination|yoke|teeth|tooth)\b/],
  ['housing', /\b(housing|holder|cover|cap|flange|plate|ring|fan|fitting|fittings|frame|case|mount|bracket|base|prop)\b/],
];

/** The category of a CAD component name ("Core:1", "Magnet028", "Hexagon Socket Head Cap Screw DIN 912 ..."). */
export function categoryOfCadName(label: string): CadCategory {
  // "Stator_holder:1" -> "stator holder"; the instance number never decides
  const name = label.replace(/[:_\-.]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/([a-z]{3,})(\d)/gi, '$1 $2').replace(/\s+/g, ' ').trim().toLowerCase();
  // a holder / housing of the stator stays in "Housing & holders": the words that name the part itself win over the machine part it holds
  if (/\b(holder|housing|cover|flange)\b/.test(name) && !/\b(coil|magnet|rotor core|screw|bolt|bearing)\b/.test(name)) return 'housing';
  for (const [id, re] of RULES) if (re.test(name)) return id;
  return 'other';
}

/** The category names in the UI language (zh-CN gets the Chinese names, every other language the English ones). */
export const categoryLabeller = (lang: string | undefined) => (id: CadCategory): string => nameOf(CAD_CATEGORIES.find((c) => c.id === id)?.names, lang) || id;
