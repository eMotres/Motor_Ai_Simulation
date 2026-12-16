// The solver's 2-D triangle mesh as parts of the shared 3-D viewer (modules/viewer3d): one flat-coloured part per domain, its triangle edges and the
// smooth boundary outlines as the part's own lines.  Pure data in, neutral parts out; the picture is what FemMeshViewer3D drew (same colours,
// same compaction of vertices per domain, mm, z = 0 fill, 0.5 wire, 0.8 outline).
import type { ActiveMeshPart, PartTreeProps } from '../modules/viewer3d';

export interface FemMeshPayload {
  n_vertices: number;
  n_triangles: number;
  vertices: [number, number][];          // metres
  triangles: [number, number, number][];
  domain_per_tri: number[];
  extent: [number, number, number, number]; // xmin xmax ymin ymax in metres
  outlines?: { domain: number; loops: [number, number][][] }[];
}

/** Domain id -> fill (linear RGB 0..1, as the old viewer gave it to THREE.Color), outline colour (sRGB hex) and the name key. */
export const MESH_DOMAINS: Readonly<Record<number, { rgb: [number, number, number]; stroke: string; name: string }>> = {
  0:  { rgb: [0.55, 0.65, 0.78], stroke: '#1e293b', name: 'air' },          // air (light blue-gray, distinguishable from stator/rotor steel)
  1:  { rgb: [0.34, 0.40, 0.48], stroke: '#0f172a', name: 'stator' },
  2:  { rgb: [0.98, 0.75, 0.14], stroke: '#b45309', name: 'winding' },
  3:  { rgb: [0.22, 0.74, 0.97], stroke: '#0284c7', name: 'airGap' },
  4:  { rgb: [0.23, 0.51, 0.96], stroke: '#1d4ed8', name: 'magnetN' },
  5:  { rgb: [0.22, 0.27, 0.32], stroke: '#0b1220', name: 'rotor' },
  6:  { rgb: [0.71, 0.71, 0.75], stroke: '#475569', name: 'shaft' },
  7:  { rgb: [0.45, 0.85, 0.80], stroke: '#0d9488', name: 'motionBand' },     // slip surface, distinct from the air gap
  8:  { rgb: [0.55, 0.65, 0.78], stroke: '#1e293b', name: 'outerAir' },      // the SAME as air: one substance, one colour
  44: { rgb: [0.94, 0.27, 0.27], stroke: '#991b1b', name: 'magnetS' },
};
const FALLBACK = { rgb: [0.5, 0.5, 0.5] as [number, number, number], stroke: '#000000', name: 'other' };
const MM = 1000;                          // m -> mm
const OUTLINE_Z = 0.8;                    // above the fill (z = 0) and the wire (z = 0.5)

/** The sRGB hex a linear 0..1 triple shows as: what the old viewer's `new THREE.Color(r, g, b)` ended up on screen. */
export function linearToHex(rgb: readonly [number, number, number]): string {
  const enc = (c: number) => { const v = c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055; return Math.round(Math.max(0, Math.min(1, v)) * 255); };
  return `#${rgb.map((c) => enc(c).toString(16).padStart(2, '0')).join('')}`;
}

/** One part per domain (ids ascending), `key` = `domain:<id>`. */
export function femMeshParts(payload: FemMeshPayload): ActiveMeshPart[] {
  const byDomain = new Map<number, number[]>();
  payload.triangles.forEach((_t, i) => { const d = payload.domain_per_tri[i]; const l = byDomain.get(d); if (l) l.push(i); else byDomain.set(d, [i]); });
  const outlines = new Map<number, number[]>();
  for (const entry of payload.outlines ?? []) {
    const arr = outlines.get(entry.domain) ?? [];
    for (const loop of entry.loops) {
      if (loop.length < 2) continue;
      for (let i = 0; i < loop.length; i += 1) {
        const a = loop[i]; const b = loop[(i + 1) % loop.length];
        arr.push(a[0] * MM, a[1] * MM, OUTLINE_Z, b[0] * MM, b[1] * MM, OUTLINE_Z);
      }
    }
    outlines.set(entry.domain, arr);
  }
  return [...byDomain.keys()].sort((a, z) => a - z).map((domain) => {
    const remap = new Map<number, number>();
    const vertices: number[] = [];
    const faces: number[][] = [];
    for (const ti of byDomain.get(domain)!) {
      const face: number[] = [];
      for (const vid of payload.triangles[ti]) {
        let local = remap.get(vid);
        if (local === undefined) { local = vertices.length / 3; remap.set(vid, local); vertices.push(payload.vertices[vid][0] * MM, payload.vertices[vid][1] * MM, 0); }
        face.push(local);
      }
      faces.push(face);
    }
    const info = MESH_DOMAINS[domain] ?? FALLBACK;
    const lines = outlines.get(domain);
    return { key: `domain:${domain}`, family: 'mesh', colour: linearToHex(info.rgb), vertices, faces, flat: true, wire: true,
      ...(lines?.length ? { outline: { positions: lines, colour: info.stroke } } : {}) };
  });
}

/** The tree rows of a mesh: one per domain present, named by `label(nameKey)`; the scene node of a row is its part's key. */
export function femMeshTree(parts: readonly ActiveMeshPart[], label: (name: string) => string): PartTreeProps['nodes'] {
  return parts.map((p) => {
    const info = MESH_DOMAINS[Number(p.key.slice('domain:'.length))] ?? FALLBACK;
    return { key: p.key, label: label(info.name), colour: p.colour, sceneNames: [p.key] };
  });
}
