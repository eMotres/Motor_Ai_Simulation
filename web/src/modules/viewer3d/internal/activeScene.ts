import { Box3, BufferGeometry, DoubleSide, Float32BufferAttribute, Group, LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial, MeshStandardMaterial, Vector3, type Object3D } from 'three';
import type { Box, PartGroup, Vec3 } from './model3d';

export interface ActiveMeshPart {
  key: string;
  family: string;
  colour: string;
  vertices: number[] | number[][];
  faces?: number[][];
  opacity?: number;
  /** one RGB triple (0..1) per vertex, flat: a field painted on the surface; overrides `colour` where given (a solved field, a domain map) */
  vertexColours?: number[];
  /** unlit: the colours are shown exactly as given (a field or a mesh map, never shaded by the light) */
  flat?: boolean;
  /** draw every triangle edge as a thin line over the part; shown with the Edges control, hidden with it */
  wire?: boolean;
  /** extra line segments (x,y,z triples, two points per segment) drawn over the part in `colour`; shown and hidden with the Edges control, as `wire` */
  outline?: { positions: number[]; colour: string };
}
export interface ActiveScene { root: Object3D; groups: PartGroup[]; box: Box; key: string }

function geometryOf(part: ActiveMeshPart): BufferGeometry {
  const vertices = Array.isArray(part.vertices[0]) ? (part.vertices as number[][]).flat() : part.vertices as number[];
  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute(vertices, 3));
  if (part.vertexColours?.length === vertices.length) geometry.setAttribute('color', new Float32BufferAttribute(part.vertexColours, 3));
  if (part.faces?.length) {
    geometry.setIndex(part.faces.flatMap((face) => [face[0], face[1], face[2]]));
    const flat = geometry.toNonIndexed(); geometry.dispose(); flat.computeVertexNormals(); return flat;
  }
  geometry.computeVertexNormals(); return geometry;
}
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
export function buildActiveScene(parts: readonly ActiveMeshPart[], key: string): ActiveScene | null {
  const root = new Group(); root.name = 'ActiveMotor';
  const groups: PartGroup[] = [];
  for (const part of parts) {
    if (!part.vertices.length) continue;
    const name = part.key.startsWith('coil_') ? `coil:${Number(part.key.slice(5))}`
      : part.key.startsWith('magnet_') ? `magnet:${Number(part.key.slice(7))}` : part.key;
    const node = new Group(); node.name = name;
    const opacity = part.opacity ?? 1;
    const geometry = geometryOf(part);
    const painted = !!geometry.getAttribute('color');
    const material = part.flat
      ? new MeshBasicMaterial({ color: painted ? '#ffffff' : part.colour, vertexColors: painted, side: DoubleSide, transparent: opacity < 1, opacity, depthWrite: opacity >= 1 })
      : new MeshStandardMaterial({ color: painted ? '#ffffff' : part.colour, vertexColors: painted, roughness: 0.62, metalness: 0.12, transparent: opacity < 1, opacity, depthWrite: opacity >= 1 });
    const mesh = new Mesh(geometry, material);
    mesh.name = part.key; node.add(mesh); root.add(node);
    // the part's own lines: the viewer's automatic feature outlines are skipped for it (they would double these) and the Edges control shows / hides them
    if (part.wire || part.outline) mesh.userData.ownEdges = true;
    if (part.wire) node.add(edgeLines(wireOf(geometry), '#000000', 0.25, `${part.key}:wire`));
    if (part.outline?.positions.length) node.add(edgeLines(new Float32Array(part.outline.positions), part.outline.colour, 1, `${part.key}:outline`));
    const box = new Box3().setFromObject(node);
    groups.push({ name, family: part.family, explode: 0.35, explodeDirection: radialDirection(part.key, box.getCenter(new Vector3())), children: [part.key], colour: part.colour });
  }
  const box = new Box3().setFromObject(root);
  if (box.isEmpty()) return null;
  const bounds: Box = { min:[box.min.x,box.min.y,box.min.z], max:[box.max.x,box.max.y,box.max.z] };
  return { root, groups, box: bounds, key };
}
