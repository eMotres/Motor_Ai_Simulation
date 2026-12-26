import { Box3, BufferGeometry, DoubleSide, Float32BufferAttribute, Group, LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial, MeshStandardMaterial, ShaderMaterial, Vector3, type Object3D } from 'three';
import { BAND_FRAG, BAND_VERT } from './fieldColour';
import type { Box, PartGroup, Vec3 } from './model3d';

export interface ActiveMeshPart {
  key: string;
  family: string;
  colour: string;
  vertices: number[] | number[][] | Float32Array;
  faces?: number[][];
  /** one normal per vertex, flat, for a part given without `faces` (three vertices per triangle): smooth over a curved face, sharp at its edges */
  normals?: Float32Array;
  opacity?: number;
  /** one RGB triple (0..1) per vertex, flat: a field painted on the surface; overrides `colour` where given (a solved field, a domain map) */
  vertexColours?: number[] | Float32Array;
  /** the number of the CAD face each vertex belongs to (a part without `faces`): a click in the view reports `<key>/<number>` instead of the part, and the
   *  faces named so in `highlightNames` are painted while nothing is dimmed and nothing is built again */
  faceOf?: Float32Array;
  /** how far the exploded view moves the part (default 0.35; 0 = it stays) */
  explode?: number;
  /** unlit: the colours are shown exactly as given (a field or a mesh map, never shaded by the light) */
  flat?: boolean;
  /** draw every triangle edge as a thin line over the part; shown with the Edges control, hidden with it (default: thin black lines, 25 % opaque) */
  wire?: boolean | { colour: string; opacity: number };
  /** extra line segments (x,y,z triples, two points per segment) drawn over the part in `colour`; shown and hidden with the Edges control, as `wire` */
  outline?: { positions: number[] | Float32Array; colour: string };
  /** a value 0..1 per vertex, banded PER PIXEL by the field maps' shader (a band edge is a true iso-level of the interpolated field); overrides `colour` and `vertexColours` */
  band?: { values: number[] | Float32Array; bands: number; iso: number; /** the section plane cuts this part too */ cut?: boolean };
  /** with `band`: the largest movement of every vertex (x,y,z).  The view swings the part between + and - this movement while it is on screen (a natural mode) */
  motion?: Float32Array;
  /** lit parts only: how much of the part's own colour it gives off (0..1), so a dark part still reads in a scene with no environment light */
  emissive?: number;
  /** the part drawn once more for each entry, all sharing ONE geometry: a rigid copy turned about z (radians) and optionally mirrored through z = 0,
   *  with its own colour where given (a magnet of an anti-periodic copy has the other pole).  Absent: one copy as given.  Nothing is copied in the payload. */
  instances?: Array<{ rotationZ?: number; mirrorZ?: boolean; colour?: string }>;
  /** line segments with an optional colour per point (x,y,z and r,g,b triples): arrows of a vector field, a grid.  A part with `segments` and no triangles is just those lines. */
  segments?: { positions: number[]; colours?: number[] };
  /** the part is drawn but the view does not frame it (the air around a machine, a reference grid): Fit and Home frame the other parts */
  noFit?: boolean;
}
export interface ActiveScene { root: Object3D; groups: PartGroup[]; box: Box; key: string }

function geometryOf(part: ActiveMeshPart, banded = false): BufferGeometry {
  const vertices = Array.isArray(part.vertices[0]) ? (part.vertices as number[][]).flat() : part.vertices as number[] | Float32Array;
  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute(vertices, 3));
  if (part.vertexColours?.length === vertices.length && !banded) geometry.setAttribute('color', new Float32BufferAttribute(part.vertexColours, 3));
  if (banded && part.band?.values.length === vertices.length / 3) geometry.setAttribute('aVal', new Float32BufferAttribute(part.band.values, 1));
  if (part.faces?.length) {
    geometry.setIndex(part.faces.flatMap((face) => [face[0], face[1], face[2]]));
    const flat = geometry.toNonIndexed(); geometry.dispose(); flat.computeVertexNormals(); return flat;
  }
  if (part.faceOf?.length === vertices.length / 3) geometry.setAttribute('aFace', new Float32BufferAttribute(part.faceOf, 1));
  if (banded && part.motion?.length === vertices.length) geometry.setAttribute('aMove', new Float32BufferAttribute(part.motion, 3));
  if (part.normals?.length === vertices.length) geometry.setAttribute('normal', new Float32BufferAttribute(part.normals, 3));
  else geometry.computeVertexNormals();
  return geometry;
}
/** The field maps' shader for a part that swings and is cut by the section plane; the colours are the shared BAND_FRAG. */
const MOVE_VERT = `
  #include <clipping_planes_pars_vertex>
  attribute float aVal;
  attribute vec3 aMove;
  uniform float uPhase;
  varying float vVal;
  void main() {
    vVal = aVal;
    vec4 mvPosition = modelViewMatrix * vec4(position + aMove * uPhase, 1.0);
    gl_Position = projectionMatrix * mvPosition;
    #include <clipping_planes_vertex>
  }
`;
const CUT_FRAG = `#include <clipping_planes_pars_fragment>\n${BAND_FRAG.replace('void main() {', 'void main() {\n    #include <clipping_planes_fragment>')}`;
/** Every triangle edge once per triangle side, as line-segment positions (a, b, b, c, c, a). */
function wireOf(geometry: BufferGeometry): Float32Array {
  const pos = geometry.getAttribute('position');
  const out = new Float32Array(pos.count * 6);          // non-indexed: 3 vertices per triangle, 3 segments of 2 points of 3 floats = 6 floats per vertex
  let o = 0;
  for (let i = 0; i + 2 < pos.count; i += 3) {
    for (const [a, b] of [[i, i + 1], [i + 1, i + 2], [i + 2, i]]) {
      out[o++] = pos.getX(a); out[o++] = pos.getY(a); out[o++] = pos.getZ(a) + 0.5;
      out[o++] = pos.getX(b); out[o++] = pos.getY(b); out[o++] = pos.getZ(b) + 0.5;
    }
  }
  return out.subarray(0, o);
}
function edgeLines(positions: Float32Array, colour: string, opacity: number, name: string): LineSegments {
  const g = new BufferGeometry();
  g.setAttribute('position', new Float32BufferAttribute(positions, 3));
  const line = new LineSegments(g, new LineBasicMaterial({ color: colour, transparent: opacity < 1, opacity }));
  line.name = name; line.userData.edgeLine = true; line.raycast = () => {};
  return line;
}
function radialDirection(key: string, center: Vector3): Vec3 {
  const r = new Vector3(center.x, center.y, 0);
  if (r.lengthSq() < 1e-8) {
    let h = 0; for (const c of key) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    const a = (h % 360) * Math.PI / 180; r.set(Math.cos(a), Math.sin(a), 0);
  }
  r.normalize(); return [r.x, r.y, r.z];
}
function materialOf(part: ActiveMeshPart, geometry: BufferGeometry, colour: string) {
  const opacity = part.opacity ?? 1;
  const transparent = opacity < 1;
  if (part.band && geometry.getAttribute('aVal') && (part.band.cut || geometry.getAttribute('aMove'))) {
    return new ShaderMaterial({ vertexShader: MOVE_VERT, fragmentShader: CUT_FRAG, side: DoubleSide, transparent, opacity, depthWrite: !transparent, clipping: true,
      uniforms: { uBands: { value: part.band.bands }, uIso: { value: part.band.iso }, uPhase: { value: 0 } } });
  }
  if (part.band && geometry.getAttribute('aVal')) {
    return new ShaderMaterial({ vertexShader: BAND_VERT, fragmentShader: BAND_FRAG, side: DoubleSide, transparent, opacity, depthWrite: !transparent,
      uniforms: { uBands: { value: part.band.bands }, uIso: { value: part.band.iso } } });
  }
  const painted = !!geometry.getAttribute('color');
  if (part.flat) return new MeshBasicMaterial({ color: painted ? '#ffffff' : colour, vertexColors: painted, side: DoubleSide, transparent, opacity, depthWrite: !transparent });
  return new MeshStandardMaterial({ color: painted ? '#ffffff' : colour, vertexColors: painted, roughness: part.emissive !== undefined ? 0.85 : 0.62, metalness: part.emissive !== undefined ? 0 : 0.12,
    emissive: painted ? '#000000' : colour, emissiveIntensity: painted ? 0 : part.emissive ?? 0, transparent, opacity, depthWrite: !transparent });
}
function segmentsOf(part: ActiveMeshPart): LineSegments | null {
  if (!part.segments?.positions.length) return null;
  const g = new BufferGeometry();
  g.setAttribute('position', new Float32BufferAttribute(part.segments.positions, 3));
  const coloured = part.segments.colours?.length === part.segments.positions.length;
  if (coloured) g.setAttribute('color', new Float32BufferAttribute(part.segments.colours!, 3));
  const line = new LineSegments(g, new LineBasicMaterial(coloured ? { vertexColors: true } : { color: part.colour }));
  line.name = `${part.key}:segments`; line.raycast = () => {};
  return line;
}
export function buildActiveScene(parts: readonly ActiveMeshPart[], key: string): ActiveScene | null {
  const root = new Group(); root.name = 'ActiveMotor';
  const groups: PartGroup[] = [];
  for (const part of parts) {
    if (!part.vertices.length && !part.segments?.positions.length) continue;
    const name = part.key.startsWith('coil_') ? `coil:${Number(part.key.slice(5))}`
      : part.key.startsWith('magnet_') ? `magnet:${Number(part.key.slice(7))}` : part.key;
    const node = new Group(); node.name = name;
    if (part.noFit) node.userData.noFit = true;
    root.add(node);
    const lines = segmentsOf(part);
    if (lines) node.add(lines);
    if (part.vertices.length) {
      const geometry = geometryOf(part, !!part.band);
      const wire = part.wire ? wireOf(geometry) : null;
      const outline = part.outline?.positions.length ? new Float32Array(part.outline.positions) : null;
      const wireStyle = typeof part.wire === 'object' ? part.wire : { colour: '#000000', opacity: 0.25 };
      // one copy as given, or one group per instance over the SAME geometry
      const copies = part.instances?.length ? part.instances : [{} as NonNullable<ActiveMeshPart['instances']>[number]];
      copies.forEach((copy, i) => {
        const holder = part.instances?.length ? new Group() : node;
        if (holder !== node) {
          holder.name = `${name}#${i}`; holder.rotation.z = copy.rotationZ ?? 0; holder.scale.set(1, 1, copy.mirrorZ ? -1 : 1); node.add(holder);
        }
        const mesh = new Mesh(geometry, materialOf(part, geometry, copy.colour ?? part.colour));
        mesh.name = part.key; holder.add(mesh);
        // the part's own lines: the viewer's automatic feature outlines are skipped for it (they would double these) and the Edges control shows / hides them
        if (part.wire || part.outline || part.motion) mesh.userData.ownEdges = true;
        if (wire) holder.add(edgeLines(wire, wireStyle.colour, wireStyle.opacity, `${part.key}:wire`));
        if (outline) holder.add(edgeLines(outline, part.outline!.colour, 1, `${part.key}:outline`));
      });
    }
    const box = new Box3().setFromObject(node);
    groups.push({ name, family: part.family, explode: part.explode ?? 0.35, explodeDirection: radialDirection(part.key, box.getCenter(new Vector3())), children: [part.key], colour: part.colour });
  }
  const box = new Box3().setFromObject(root);
  if (box.isEmpty()) return null;
  const bounds: Box = { min:[box.min.x,box.min.y,box.min.z], max:[box.max.x,box.max.y,box.max.z] };
  return { root, groups, box: bounds, key };
}
