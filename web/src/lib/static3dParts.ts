// The static 3-D views (geometry, mesh, solved field of one sector) as parts of the shared 3-D viewer (modules/viewer3d).  The rigid copies of the
// sector (repeat round the ring, mirror through z = 0) are `instances` over ONE geometry, never copied payload; an odd copy of an anti-periodic machine has its
// magnets reversed, which is an instance colour (surfaces, solids) or a second arrow part (the arrows point the other way).
import * as THREE from 'three';
import type { ActiveMeshPart, PartTreeProps } from '../modules/viewer3d';
import { PART_COLORS } from './partColors.ts';
import { N_BANDS, bandColor, jet01 } from '../components/simulation/fieldView.ts';
import type { GeometryPayload, PolyPart, SurfacePayload, SurfaceRegion } from '../components/static3d/api';

export interface Static3DInput {
  geom: GeometryPayload | null;
  surface: SurfacePayload | null;
  /** null: colour by part; otherwise the field's range */
  scale: { vmin: number; vmax: number } | null;
  vectors: { points: number[]; vectors: number[] } | null;
  wireframe: boolean;
  showCoils: boolean;
  showEndTurns: boolean;
  showMagnetArrows: boolean;
  fullRing: boolean;
  mirrorZ: boolean;
  modelledHalfOnly: boolean;
  sectorDeg: number;
  nSectors: number;
  antiperiodic: boolean;
  radiusMm: number;
  showGrid: boolean;
  /** true: the nodal (interpolated) field of a region that has one; false: the per-element field as solved */
  smooth?: boolean;
}

/** Region name -> the project's one source of part colour; `polarity` is the magnet's OWN sign (never guessed from the index). */
export function partColor(name: string, kind: string, polarity = 1): string {
  if (kind === 'magnet') return polarity >= 0 ? PART_COLORS.magnetN : PART_COLORS.magnetS;
  if (name === 'stator') return PART_COLORS.statorIron;
  if (name === 'rotor') return PART_COLORS.rotorIron;
  if (name === 'shaft') return PART_COLORS.shaft;
  if (name === 'air') return '#5b6b80';
  return PART_COLORS.statorIron;
}

/** The copies the view draws: copy 0 is the solved sector, every other one a rigid transform of it.  `sign` is the anti-periodic sign of the copy. */
export function sectorCopies(i: Pick<Static3DInput, 'fullRing' | 'mirrorZ' | 'nSectors' | 'sectorDeg' | 'antiperiodic'>): Array<{ rotationZ: number; mirrorZ: boolean; sign: number }> {
  const n = i.fullRing ? Math.max(i.nSectors, 1) : 1;
  const out: Array<{ rotationZ: number; mirrorZ: boolean; sign: number }> = [];
  for (let k = 0; k < n; k += 1) {
    const rotationZ = (k * i.sectorDeg * Math.PI) / 180;
    const sign = i.antiperiodic && k % 2 === 1 ? -1 : 1;
    out.push({ rotationZ, mirrorZ: false, sign });
    if (i.mirrorZ) out.push({ rotationZ, mirrorZ: true, sign });          // mirroring in z does NOT reverse a magnet: M is in the plane
  }
  return out;
}

const instancesOf = (copies: ReturnType<typeof sectorCopies>, colourOf?: (sign: number) => string) =>
  copies.map((c) => ({ rotationZ: c.rotationZ, mirrorZ: c.mirrorZ, ...(colourOf ? { colour: colourOf(c.sign) } : {}) }));

// ---- surfaces (mesh and field panels) ---------------------------------------------------------------------------------

const norm = (scale: { vmin: number; vmax: number }) => (v: number) => Math.max(0, Math.min(1, (v - scale.vmin) / Math.max(scale.vmax - scale.vmin, 1e-12)));

/** The colour of a value on the banded scale: the band centre, values outside the range land in the end band (never a colour of their own). */
function bandRgb(t: number): [number, number, number] {
  const k = Math.min(N_BANDS - 1, Math.floor(t * N_BANDS));
  const [r, g, b] = bandColor(k, N_BANDS);
  return [r / 255, g / 255, b / 255];
}

function surfacePart(r: SurfaceRegion, i: Static3DInput, copies: ReturnType<typeof sectorCopies>): ActiveMeshPart {
  const colourOf = (sign: number) => partColor(r.name, r.kind, (r.polarity ?? 1) * sign);
  const isAir = r.name === 'air';
  const base = { key: `region:${r.name}`, family: 'region', colour: colourOf(1), opacity: isAir ? 0.25 : 1, ...(isAir ? { noFit: true } : {}),
    wire: i.wireframe ? { colour: '#e2e8f0', opacity: 0.22 } : undefined, instances: instancesOf(copies, scale0(i) ? undefined : colourOf) };
  const scale = i.scale;
  if (!scale) return { ...base, vertices: r.positions, faces: indexTriples(r.indices), emissive: 0.35 };
  const normalise = norm(scale);
  if ((i.smooth ?? true) && r.values_node) {
    // NODAL: one value per shared vertex, banded per PIXEL by the field maps' shader (a band edge is a true iso-level of the interpolated field)
    return { ...base, vertices: r.positions, faces: indexTriples(r.indices), band: { values: r.values_node.map((v) => (Number.isFinite(v) ? normalise(v) : 0)), bands: N_BANDS, iso: 0.55 } };
  }
  // ELEMENT: non-indexed, one flat colour per triangle - the field as solved; painting shared vertices would average two elements into a gradient neither solve computed
  const values = r.values ?? [];
  const vertices: number[] = [];
  const colours: number[] = [];
  for (let t = 0; t < values.length; t += 1) {
    const [cr, cg, cb] = bandRgb(normalise(values[t]));
    for (let k = 0; k < 3; k += 1) {
      const v = r.indices[t * 3 + k];
      vertices.push(r.positions[v * 3], r.positions[v * 3 + 1], r.positions[v * 3 + 2]);
      colours.push(cr, cg, cb);
    }
  }
  return { ...base, vertices, vertexColours: colours, emissive: 0 };
}
const scale0 = (i: Static3DInput) => !!i.scale;
function indexTriples(indices: number[]): number[][] {
  const out: number[][] = [];
  for (let k = 0; k + 2 < indices.length; k += 3) out.push([indices[k], indices[k + 1], indices[k + 2]]);
  return out;
}

// ---- solids (geometry panel): the CAD rings extruded ------------------------------------------------------------------

function shapeOf(part: PolyPart): THREE.Shape {
  const s = new THREE.Shape();
  part.outer.forEach(([x, y], i) => (i === 0 ? s.moveTo(x, y) : s.lineTo(x, y)));
  s.closePath();
  part.holes.forEach((h) => {
    const p = new THREE.Path();
    h.forEach(([x, y], i) => (i === 0 ? p.moveTo(x, y) : p.lineTo(x, y)));
    p.closePath();
    s.holes.push(p);
  });
  return s;
}

/** An annulus SECTOR as a shape: the end-turn band covers the slots over the same angular span as the iron beneath it and no more. */
function annulusSector(rIn: number, rOut: number, spanDeg: number): THREE.Shape {
  const n = Math.max(Math.round(spanDeg / 3), 8);
  const a = (spanDeg * Math.PI) / 180;
  const s = new THREE.Shape();
  for (let i = 0; i <= n; i += 1) { const t = (a * i) / n; const x = rOut * Math.cos(t); const y = rOut * Math.sin(t); if (i === 0) s.moveTo(x, y); else s.lineTo(x, y); }
  for (let i = n; i >= 0; i -= 1) { const t = (a * i) / n; s.lineTo(rIn * Math.cos(t), rIn * Math.sin(t)); }
  s.closePath();
  return s;
}

/** The triangle soup of some geometries (already placed), as flat positions. */
function soup(geometries: THREE.BufferGeometry[]): number[] {
  const out: number[] = [];
  for (const g of geometries) {
    const flat = g.index ? g.toNonIndexed() : g;
    out.push(...Array.from(flat.getAttribute('position').array as ArrayLike<number>));
    if (flat !== g) flat.dispose();
    g.dispose();
  }
  return out;
}

function solidParts(i: Static3DInput, geom: GeometryPayload, copies: ReturnType<typeof sectorCopies>): ActiveMeshPart[] {
  const coilsOnly = !!i.surface;
  // WHAT IS ON SCREEN DECIDES THE EXTENT: beside a mesh the drawn machine is the modelled half (0..stack/2); in the geometry view the switch rules
  const halfOnly = coilsOnly || i.modelledHalfOnly;
  const zLo = halfOnly ? geom.extrusion.modelled_z_lo_mm : geom.extrusion.z_lo_mm;
  const zHi = halfOnly ? geom.extrusion.modelled_z_hi_mm : geom.extrusion.z_hi_mm;
  const depth = Math.max(zHi - zLo, 1e-6);
  const extrude = (p: PolyPart) => { const g = new THREE.ExtrudeGeometry(shapeOf(p), { depth, bevelEnabled: false }); g.translate(0, 0, zLo); return g; };
  const parts: ActiveMeshPart[] = [];
  if (!coilsOnly) {
    for (const r of geom.regions) {
      const colourOf = (sign: number) => partColor(r.name, r.kind, (r.polarity ?? 1) * sign);
      const vertices = soup(r.parts.map(extrude));
      if (vertices.length) parts.push({ key: `region:${r.name}`, family: 'region', colour: colourOf(1), vertices, instances: instancesOf(copies, colourOf) });
    }
  }
  if (i.showCoils) {
    // Translucent beside a field map: the copper is NOT in the mesh (the scalar-potential model carries the current as a source field)
    const vertices = soup(geom.coils.sides.flatMap((c) => c.parts.map(extrude)));
    if (vertices.length) parts.push({ key: 'coils', family: 'copper', colour: PART_COLORS.copper, vertices, opacity: coilsOnly ? 0.45 : 0.95, instances: instancesOf(copies) });
  }
  // the end-turn BAND: a translucent slab of the height the model gives the end winding, not a bundle of bent wires the model does not have
  const hEw = geom.coils.end_turn_band_mm;
  if (i.showEndTurns && hEw > 0) {
    const make = () => new THREE.ExtrudeGeometry(annulusSector(geom.machine.stator_bore_mm / 2, geom.machine.stator_od_mm / 2, i.sectorDeg), { depth: hEw, bevelEnabled: false });
    const placed = [1, -1].filter((s) => !(i.modelledHalfOnly && s < 0)).map((s) => { const g = make(); g.translate(0, 0, s > 0 ? zHi : zLo - hEw); return g; });
    parts.push({ key: 'endTurns', family: 'copper', colour: PART_COLORS.copper, vertices: soup(placed), opacity: 0.22, instances: instancesOf(copies) });
  }
  if (i.showMagnetArrows) parts.push(...arrowParts(i, geom, copies, zHi));
  return parts;
}

/** Each magnet's own M vector; the arrows of an odd anti-periodic copy point the other way, so those copies are a part of their own. */
function arrowParts(i: Static3DInput, geom: GeometryPayload, copies: ReturnType<typeof sectorCopies>, zHi: number): ActiveMeshPart[] {
  const rOut = geom.machine.stator_od_mm / 2;
  const rIn = geom.machine.rotor_od_mm / 2;
  const out: ActiveMeshPart[] = [];
  for (const sign of [1, -1]) {
    const mine = copies.filter((c) => c.sign === sign);
    if (!mine.length) continue;
    const vertices: number[] = [];
    const segments: number[] = [];
    for (const r of geom.regions.filter((x) => x.kind === 'magnet')) {
      if (!r.centroid_mm || r.M_dir_deg === null) continue;
      const [cx, cy] = r.centroid_mm;
      const L = Math.max((rOut - rIn) * 0.45, 1.5);
      const a = (r.M_dir_deg * Math.PI) / 180 + (sign < 0 ? Math.PI : 0);
      const dir = new THREE.Vector3(Math.cos(a), Math.sin(a), 0);
      const origin = new THREE.Vector3(cx - dir.x * L * 0.5, cy - dir.y * L * 0.5, zHi + 0.05);
      const head = L * 0.35;
      const tip = origin.clone().addScaledVector(dir, L);
      const neck = origin.clone().addScaledVector(dir, L - head);
      segments.push(origin.x, origin.y, origin.z, neck.x, neck.y, neck.z);
      const cone = new THREE.ConeGeometry((L * 0.22) / 2, head, 8);                      // ArrowHelper's head: height `head`, width `headWidth`
      cone.rotateZ(a - Math.PI / 2);                                                     // the cone's axis is +y: turn it onto the arrow direction
      const centre = tip.clone().addScaledVector(dir, -head / 2);
      cone.translate(centre.x, centre.y, centre.z);
      vertices.push(...soup([cone]));
    }
    if (vertices.length) out.push({ key: sign > 0 ? 'arrows' : 'arrowsReversed', family: 'arrows', colour: '#ffe066', vertices, flat: true, segments: { positions: segments }, instances: instancesOf(mine) });
  }
  return out;
}

// ---- B vectors and the grid -----------------------------------------------------------------------------------------------

function vectorPart(data: { points: number[]; vectors: number[] }, vmax: number, len: number, copies: ReturnType<typeof sectorCopies>): ActiveMeshPart {
  const n = Math.floor(data.points.length / 3);
  const pos = new Array<number>(n * 6);
  const col = new Array<number>(n * 6);
  for (let i = 0; i < n; i += 1) {
    const [px, py, pz] = [data.points[i * 3], data.points[i * 3 + 1], data.points[i * 3 + 2]];
    const [bx, by, bz] = [data.vectors[i * 3], data.vectors[i * 3 + 1], data.vectors[i * 3 + 2]];
    const m = Math.hypot(bx, by, bz) || 1e-12;
    const s = len / m;
    pos.splice(i * 6, 6, px, py, pz, px + bx * s, py + by * s, pz + bz * s);
    const [r, g, b] = jet01(Math.max(0, Math.min(1, m / Math.max(vmax, 1e-12))));
    col.splice(i * 6, 6, r / 255, g / 255, b / 255, r / 255, g / 255, b / 255);
  }
  return { key: 'vectors', family: 'vectors', colour: '#ffffff', vertices: [], segments: { positions: pos, colours: col }, instances: instancesOf(copies) };
}

/** A reference grid in the XY plane under the machine, a cell every 5 mm and a stronger line every 25 mm, out to what the view frames. */
function gridPart(radiusMm: number): ActiveMeshPart {
  const half = Math.ceil((Math.max(radiusMm, 1) * 1.35) / 25) * 25;
  const z = -radiusMm;
  const positions: number[] = [];
  const colours: number[] = [];
  const cell = new THREE.Color('#33415a');
  const section = new THREE.Color('#475569');
  for (let v = -half; v <= half; v += 5) {
    const c = v % 25 === 0 ? section : cell;
    positions.push(v, -half, z, v, half, z, -half, v, z, half, v, z);
    for (let k = 0; k < 4; k += 1) colours.push(c.r, c.g, c.b);
  }
  return { key: 'grid', family: 'grid', colour: '#33415a', vertices: [], segments: { positions, colours }, noFit: true };
}

// ---- the whole scene -------------------------------------------------------------------------------------------------------

export function static3dParts(i: Static3DInput): ActiveMeshPart[] {
  const copies = sectorCopies(i);
  const parts: ActiveMeshPart[] = [];
  if (i.geom) parts.push(...solidParts(i, i.geom, copies));
  if (i.surface) parts.push(...i.surface.regions.map((r) => surfacePart(r, i, copies)));
  if (i.vectors && i.vectors.points.length > 0) parts.push(vectorPart(i.vectors, i.scale ? i.scale.vmax : 1, Math.max(i.radiusMm * 0.05, 0.4), copies));
  if (i.showGrid) parts.push(gridPart(i.radiusMm));
  return parts;
}

/** The tree of the static views in the Materials tree's names and order: Stator core, Winding (the conductors), Rotor core, Magnets > Magnet n N|S, Shaft; what
 *  only this view draws (air, end-turn band, magnetisation arrows, B vectors, grid) follows.  `name(id, vars)` is the host's translation. */
export function static3dTree(parts: readonly ActiveMeshPart[], name: (id: string, vars?: Record<string, string | number>) => string): PartTreeProps['nodes'] {
  const row = (p: ActiveMeshPart, label: string): PartTreeProps['nodes'][number] => ({ key: p.key, label, colour: p.colour, sceneNames: [p.key] });
  const region = (p: ActiveMeshPart) => p.key.slice('region:'.length);
  const regions = parts.filter((p) => p.key.startsWith('region:'));
  const magnets = regions.filter((p) => /^magnet/.test(region(p)));
  const out: PartTreeProps['nodes'] = [];
  const known = (names: string[], id: string) => regions.filter((p) => names.includes(region(p))).map((p) => row(p, name(id)));
  out.push(...known(['stator'], 'stator'));
  const coils = parts.find((p) => p.key === 'coils');
  if (coils) out.push(row(coils, name('winding')));
  out.push(...known(['rotor'], 'rotor'));
  if (magnets.length) {
    const children = magnets.map((p, i) => ({ ...row(p, name('magnet', { n: Number(/(\d+)$/.exec(region(p))?.[1] ?? i) + 1, pole: p.colour === PART_COLORS.magnetN ? 'N' : 'S' })) }));
    out.push({ key: 'group:magnets', label: name('magnets'), colour: children[0].colour, sceneNames: [], children });
  }
  out.push(...known(['shaft'], 'shaft'));
  const named = new Set(['stator', 'rotor', 'shaft']);
  for (const p of regions) if (!named.has(region(p)) && !/^magnet/.test(region(p))) out.push(row(p, region(p) === 'air' ? name('air') : region(p)));
  for (const p of parts.filter((x) => !x.key.startsWith('region:') && x.key !== 'coils')) out.push(row(p, name(p.key)));
  return out;
}
