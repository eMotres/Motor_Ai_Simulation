// The filled cut face of a section (owner 2026-11-30: "закраска нужна").  Stencil capping, one global recipe: for every visible mesh two
// copies that write only the stencil buffer - the back faces count +1, the front faces -1 (wrapping, so overlapping bodies still count as
// inside) - both clipped by the section plane, so a pixel whose count is not 0 looks into a body through the cut.  A plane the size of the
// model, placed ON the section plane, is then drawn only where the count is not 0 and sets it back to 0.  Bodies are grouped by their
// colour (at most MAX_BUCKETS groups): one plane per group, drawn in turn, so the cut faces carry the colours of their bodies and
// neighbours of different colours stay apart.  The copies live in their own group (never under a body), so picking, outlines and highlights
// do not see them; while the section is off nothing is drawn, and a model that is never cut pays nothing.
import {
  AlwaysStencilFunc, BackSide, Color, DecrementWrapStencilOp, DoubleSide, FrontSide, Group, IncrementWrapStencilOp, Material, Mesh,
  MeshBasicMaterial, NotEqualStencilFunc, Object3D, PlaneGeometry, ReplaceStencilOp, Vector3, type Plane, type StencilOp,
} from 'three';

export const MAX_BUCKETS = 24;

/** The bucket (0 .. MAX_BUCKETS-1) of each colour: the first MAX_BUCKETS distinct colours get their own, the rest share the last. */
export function colourBuckets(colours: readonly number[]): Map<number, number> {
  const out = new Map<number, number>();
  for (const c of colours) if (!out.has(c)) out.set(c, Math.min(out.size, MAX_BUCKETS - 1));
  return out;
}

/** Where the cap plane sits: a point on the section plane and the way it faces (the kept side, where the camera looks at the cut). */
export function capPose(plane: Plane): { point: Vector3; target: Vector3 } {
  const point = plane.normal.clone().multiplyScalar(-plane.constant);
  return { point, target: point.clone().add(plane.normal) };
}

interface Bucket { colour: number; back: MeshBasicMaterial; front: MeshBasicMaterial; capMat: MeshBasicMaterial; cap: Mesh; copies: Array<{ copy: Mesh; src: Mesh }>; }

const stencilMaterial = (side: typeof BackSide | typeof FrontSide, op: StencilOp, plane: Plane): MeshBasicMaterial => new MeshBasicMaterial({
  side, colorWrite: false, depthWrite: false, depthTest: false, clippingPlanes: [plane],
  stencilWrite: true, stencilFunc: AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op,
});

export class SectionCap {
  readonly group = new Group();
  private buckets: Bucket[] = [];
  private builtFor: Object3D | null = null;
  private size = 1000;

  private readonly plane: Plane;

  constructor(plane: Plane) { this.plane = plane; this.group.visible = false; this.group.name = 'section-cap'; }

  /** Show / hide the caps for the current plane; builds them on the first use for a model.  Call after the bodies' matrices are current. */
  update(root: Object3D | null, on: boolean, diagonal: number): void {
    if (!on || !root) { this.group.visible = false; return; }
    if (this.builtFor !== root) this.build(root, diagonal);
    this.group.visible = true;
    const pose = capPose(this.plane);
    for (const b of this.buckets) {
      b.cap.position.copy(pose.point);
      b.cap.lookAt(pose.target);
      b.cap.updateMatrix();
      for (const { copy, src } of b.copies) {
        copy.matrix.copy(src.matrixWorld);
        copy.matrixWorldNeedsUpdate = true;
        let shown = true;
        for (let n: Object3D | null = src; n; n = n.parent) if (!n.visible) { shown = false; break; }
        copy.visible = shown;
      }
    }
  }

  reset(): void {
    for (const b of this.buckets) { b.back.dispose(); b.front.dispose(); b.capMat.dispose(); b.cap.geometry.dispose(); }
    this.buckets = [];
    this.group.clear();
    this.builtFor = null;
  }

  private build(root: Object3D, diagonal: number): void {
    this.reset();
    this.builtFor = root;
    this.size = Math.max(10, diagonal * 3);
    const meshes: Array<{ mesh: Mesh; colour: number }> = [];
    root.traverse((o) => {
      const m = o as Mesh;
      if (!m.isMesh || m.userData?.edge || m.userData?.cap) return;
      const mat = (Array.isArray(m.material) ? m.material[0] : m.material) as Material & { color?: Color };
      meshes.push({ mesh: m, colour: mat?.color ? mat.color.getHex() : 0xb0b4ba });
    });
    const index = colourBuckets(meshes.map((m) => m.colour));
    const geometry = new PlaneGeometry(this.size, this.size);
    this.buckets = [...new Set(index.values())].sort((a, b) => a - b).map((k) => {
      const colour = [...index.entries()].find(([, v]) => v === k)![0];
      const capMat = new MeshBasicMaterial({
        color: new Color(colour).multiplyScalar(0.92), side: DoubleSide,
        stencilWrite: true, stencilRef: 0, stencilFunc: NotEqualStencilFunc, stencilFail: ReplaceStencilOp, stencilZFail: ReplaceStencilOp, stencilZPass: ReplaceStencilOp,
      });
      const cap = new Mesh(geometry.clone(), capMat);
      cap.renderOrder = 10 * (k + 1) + 2;
      cap.frustumCulled = false;
      cap.matrixAutoUpdate = false;
      cap.userData.cap = true;
      cap.raycast = () => {};
      return { colour, back: stencilMaterial(BackSide, IncrementWrapStencilOp, this.plane), front: stencilMaterial(FrontSide, DecrementWrapStencilOp, this.plane),
        capMat, cap, copies: [] } as Bucket;
    });
    geometry.dispose();
    const bucketOf = (colour: number) => this.buckets[Math.min(index.get(colour) ?? 0, this.buckets.length - 1)];
    for (const { mesh, colour } of meshes) {
      const b = bucketOf(colour);
      for (const [mat, op] of [[b.back, 1], [b.front, 2]] as const) {
        const copy = new Mesh(mesh.geometry, mat);
        copy.matrixAutoUpdate = false;
        copy.renderOrder = 10 * (this.buckets.indexOf(b) + 1) + op - 1;
        copy.userData.cap = true;
        copy.raycast = () => {};
        b.copies.push({ copy, src: mesh });
        this.group.add(copy);
      }
    }
    for (const b of this.buckets) this.group.add(b.cap);
  }
}
