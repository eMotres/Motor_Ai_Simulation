// three.js viewer for the "3D model" tab: orbit / zoom, a section plane, an exploded view, part toggles, a point-to-point
// measure tool.  Plain three (not react-three-fiber): the panel needs an imperative handle and renders on demand.
//
// The GLB is in the CAD frame (mm, +Z = motor axis, +Z = propeller side); the camera is Z-up.  The GLB nodes are one
// group per part with `extras` {family, explode} (cad/fc_scripts/glb_writer.py); the viewer never shows more than the file
// contains - what a caller may see is decided on the server.
import {
  AmbientLight, Box3, BufferGeometry, Color, DataTexture, DirectionalLight, DoubleSide, Float32BufferAttribute, Group,
  EdgesGeometry, HemisphereLight, Line, LineBasicMaterial, LineSegments, LinearMipmapLinearFilter, LinearFilter, Material, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, Object3D, PerspectiveCamera, OrthographicCamera, Plane, Raycaster, RepeatWrapping, RGBAFormat, Scene, SphereGeometry,
  UnsignedByteType, Vector2, Vector3, WebGLRenderer, type ShaderMaterial,
} from 'three';
import { makeGltfLoader } from './gltfLoader';
import {
  distance, explodeShift, sectionPlane, sectionRange, type Axis, type Box, type PartGroup, type Vec3, type StandardView, standardViewDirection,
} from './model3d';
import {
  buildThreadNormalMap, normalScaleFor, parseThread, resolveAxis, threadLabel, threadUVs, type ThreadInfo,
} from './threadTexture';
import { FreeOrbitControls } from './freeOrbit';
import { runSliced } from './slicedWork';
import { SectionCap } from './sectionCap';

const THREAD_MAP_SIZE = 128;

export interface ViewerState {
  hidden: ReadonlySet<string>;
  /** GLB node names hidden individually (a part switched off in THE part tree) */
  hiddenNodes?: ReadonlySet<string>;
  /** GLB node names to highlight (a part selected in THE part tree); the rest is dimmed.  Empty / absent = no highlight. */
  highlight?: ReadonlySet<string>;
  explode: number;             // 0..1
  section: { on: boolean; axis: Axis; position: number };
  measure: boolean;
  /** show part hints (the thread size under the pointer); the NDA view only */
  hints?: boolean;
  /** dark outlines on the model's feature edges, like a CAD viewer (owner 2026-10-18); default on */
  edges?: boolean;
}

/** Faces meeting at more than this angle draw an outline; tessellated cylinders (a few degrees per facet) stay smooth. */
const EDGE_ANGLE_DEG = 25;
const PICKED: Vec3 = [0.85, 0.02, 0.42];               // a CAD face named in the highlight (linear RGB): magenta, no support or load has it
const SWING_S = 1.6;                                   // one full swing of a part with a movement, seconds
const EDGE_SLICE_MS = 12;                              // outline work per slice; the rest waits for the next tick

export interface CameraPose {
  projection: 'perspective' | 'orthographic'; position: Vec3; up: Vec3; target: Vec3; zoom: number; halfH: number | null; near: number; far: number;
}

export class ModelViewer {
  readonly renderer: WebGLRenderer;
  readonly scene = new Scene();
  camera: PerspectiveCamera | OrthographicCamera;
  controls: FreeOrbitControls;
  projection: 'perspective' | 'orthographic' = 'orthographic';
  private root: Object3D | null = null;
  private groups: Array<{ node: Object3D; part: PartGroup; base: Vector3 }> = [];
  private plane = new Plane(new Vector3(0, 0, -1), 0);
  private edgesOn = true;
  private edgeLines: LineSegments[] = [];
  private edgeJob: (() => void) | null = null;      // cancels the outline build still running in slices
  private edgeMat: LineBasicMaterial | null = null;
  private edgeMatDim: LineBasicMaterial | null = null;
  private cap!: SectionCap;
  private ray = new Raycaster();
  private marks = new Group();
  private picks: Vector3[] = [];
  private frame = 0;
  private dirty = true;
  private ro: ResizeObserver;
  private disposed = false;
  private loadToken = 0;
  private threadMap: DataTexture | null = null;       // ONE shared normal map for every thread of the model
  private threadMeshes: Array<{ mesh: Mesh; info: ThreadInfo }> = [];
  private swinging: ShaderMaterial[] = [];            // parts drawn with a movement (ActiveMeshPart.motion): the view moves them while they are shown
  private hints = false;
  private hoverText = '';
  private measurementSceneSignature = '';
  private down = new Vector2();
  box: Box = { min: [-1, -1, -1], max: [1, 1, 1] };
  motorLength = 12;
  onMeasure: (mm: number | null) => void = () => {};
  onCameraDirection: (direction: Vec3) => void = () => {};
  onCameraUp: (up: Vec3) => void = () => {};
  onSelect: (name: string | null) => void = () => {};
  onContextLost: () => void = () => {};

  private host: HTMLElement;

  constructor(host: HTMLElement) {
    this.host = host;
    this.renderer = new WebGLRenderer({ antialias: true, alpha: true, stencil: true, powerPreference: 'default' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.localClippingEnabled = true;
    host.appendChild(this.renderer.domElement);
    this.renderer.domElement.style.display = 'block';
    this.camera = new OrthographicCamera(-100, 100, 100, -100, 0.1, 5000);
    this.camera.up.set(0, 0, 1);
    this.controls = this.makeControls(this.camera);
    this.scene.add(new HemisphereLight(0xffffff, 0x445066, 1.15), new AmbientLight(0xffffff, 0.35));
    const key = new DirectionalLight(0xffffff, 1.6); key.position.set(60, -80, 90);
    const fill = new DirectionalLight(0xffffff, 0.6); fill.position.set(-70, 60, -40);
    this.scene.add(key, fill, this.marks);
    this.cap = new SectionCap(this.plane);
    this.scene.add(this.cap.group);
    const el = this.renderer.domElement;
    el.addEventListener('pointerdown', (e) => this.down.set(e.clientX, e.clientY));
    el.addEventListener('pointerup', (e) => this.onPointerUp(e));
    el.addEventListener('pointermove', (e) => this.onPointerMove(e));
    el.addEventListener('webglcontextlost', (e) => { e.preventDefault(); this.onContextLost(); });
    el.addEventListener('webglcontextrestored', () => this.invalidate());
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.resize();
    this.loop();
  }

  // ---------------------------------------------------------------- loading

  /** Parse a GLB and show it.  Returns the part groups in file order. */
  async load(buffer: ArrayBuffer): Promise<{ groups: PartGroup[]; box: Box }> {
    const token = ++this.loadToken;
    this.clear();
    const gltf = await makeGltfLoader().parseAsync(buffer, '');
    if (token !== this.loadToken || this.disposed) {
      gltf.scene.traverse((o) => { const m = o as Mesh; if (m.isMesh) { m.geometry.dispose(); for (const mt of Array.isArray(m.material) ? m.material : [m.material]) mt.dispose(); } });
      return { groups: [], box: this.box };
    }
    const model = gltf.scene.getObjectByName('Model') ?? gltf.scene;
    const groups: PartGroup[] = [];
    for (const node of model.children) {
      const ex = (node.userData ?? {}) as { family?: string; explode?: number; label?: string; path?: unknown };
      groups.push({ name: node.name, family: ex.family ?? node.name, explode: Number(ex.explode ?? 0), ...(ex.label ? { label: String(ex.label) } : {}),
        ...(Array.isArray(ex.path) && ex.path.length ? { path: ex.path.map(String).slice(0, 64) } : {}),
        children: node.children.map((c) => c.name), colour: this.colourOf(node) });
    }
    this.setObject(gltf.scene, groups, model);
    return { groups: this.groups.map((g) => g.part), box: this.box };
  }

  /** Install locally-built active geometry into this same scene engine. */
  setObject(root: Object3D, parts: readonly PartGroup[], groupRoot: Object3D = root): void {
    this.loadToken++;
    this.clear();
    const ownedRoot = root.clone(true);
    const copies = new Map<BufferGeometry, BufferGeometry>();           // parts over one body (the coils of a machine) stay over one copy of it
    ownedRoot.traverse((o) => {
      const m = o as Mesh;
      if (!m.isMesh) return;
      const copy = copies.get(m.geometry) ?? m.geometry.clone();
      if (m.geometry.userData.shared) copies.set(m.geometry, copy);
      m.geometry = copy;
      m.material = Array.isArray(m.material) ? m.material.map((mt) => mt.clone()) : m.material.clone();
    });
    this.root = ownedRoot;
    this.scene.add(ownedRoot);
    const index = new Map<string, Object3D>();
    groupRoot = ownedRoot.getObjectByName(groupRoot.name) ?? ownedRoot;
    for (const child of groupRoot.children) index.set(child.name, child);
    this.groups = parts.flatMap((part) => {
      const node = index.get(part.name);
      return node ? [{ node, part, base: node.position.clone() }] : [];
    });
    this.applyThreads(ownedRoot);
    ownedRoot.traverse((o) => {
      const m = o as Mesh;
      if (m.isMesh && m.geometry.getAttribute('aMove')) this.swinging.push(m.material as ShaderMaterial);
      if (m.isMesh) for (const mt of Array.isArray(m.material) ? m.material : [m.material]) {
        (mt as Material).side = DoubleSide;
        (mt as Material).clippingPlanes = [this.plane];
        (mt as Material).polygonOffset = true;
        (mt as Material).polygonOffsetFactor = 1;
        (mt as Material).polygonOffsetUnits = 1;
      }
    });
    if (this.edgesOn) this.buildEdges();
    const b = new Box3().setFromObject(ownedRoot);
    this.box = { min: [b.min.x, b.min.y, b.min.z], max: [b.max.x, b.max.y, b.max.z] };
    const core = this.groups.find((g) => g.part.name === 'Core' || g.part.name === 'Housing' || g.part.name === 'stator_core');
    const cb = core ? new Box3().setFromObject(core.node) : b;
    this.motorLength = Math.max(1, cb.max.z - cb.min.z);
    this.home();
  }

  private owned = false;

  /** Show a group its caller builds, keeps and disposes (the flow picture, which changes with every move of a cut): nothing is copied, outlined or clipped
   *  here, and the camera stays where it is unless `frame`; then it looks from above, or from the direction `from`. */
  setOwned(root: Object3D, frame: boolean, from?: readonly [number, number, number] | null): void {
    this.loadToken++;
    this.clear();
    this.root = root; this.owned = true;
    this.scene.add(root);
    if (frame) {
      const b = new Box3().setFromObject(root);
      if (!b.isEmpty()) { this.box = { min: [b.min.x, b.min.y, b.min.z], max: [b.max.x, b.max.y, b.max.z] }; this.motorLength = Math.max(1, b.max.z - b.min.z); }
      if (from) this.look(from); else this.view('top');
      this.fit();
    }
    this.invalidate();
  }

  /** The #rrggbb colour of the first mesh of a node (its tree swatch), or undefined. */
  private colourOf(node: Object3D): string | undefined {
    let hex: string | undefined;
    node.traverse((o) => {
      const m = o as Mesh;
      if (hex || !m.isMesh) return;
      const mt = (Array.isArray(m.material) ? m.material[0] : m.material) as Material & { color?: Color };
      if (mt?.color) hex = '#' + mt.color.getHexString();
    });
    return hex;
  }

  private clear(): void {
    this.cap?.reset();
    if (this.root && this.owned) { this.scene.remove(this.root); this.root = null; this.owned = false; }
    if (this.root) {
      this.scene.remove(this.root);
      this.root.traverse((o) => {
        const m = o as Mesh;
        if (m.isMesh) {
          m.geometry.dispose();
          for (const mt of Array.isArray(m.material) ? m.material : [m.material]) (mt as Material).dispose();
        }
      });
    }
    this.edgeJob?.();
    this.edgeJob = null;
    for (const l of this.edgeLines ?? []) l.geometry.dispose();
    this.edgeLines = [];
    this.root = null;
    this.groups = [];
    this.threadMeshes = [];
    this.swinging = [];
    this.clearMarks();
  }

  // Free orbit (owner 2026-10-16: turn in every direction, over the poles; 2026-10-17: the trackball felt erratic, so a
  // CAD-style screen-axis orbit, see freeOrbit.ts).  Moves only on input, so rendering stays on demand.
  private makeControls(camera: PerspectiveCamera | OrthographicCamera): FreeOrbitControls {
    const c = new FreeOrbitControls(camera, this.renderer.domElement);
    c.addEventListener('change', () => { this.invalidate(); this.reportCameraDirection(); });
    c.addEventListener('start', () => { this.pristine = false; });
    return c;
  }

  private reportCameraDirection(): void {
    this.camera.updateMatrixWorld();
    const d = this.camera.position.clone().sub(this.controls.target).normalize();
    this.onCameraDirection([d.x, d.y, d.z]);
    const e = this.camera.matrixWorld.elements;
    this.onCameraUp([e[4], e[5], e[6]]);
  }

  setProjection(mode: 'perspective' | 'orthographic'): void {
    if (mode === this.projection) return;
    const position = this.camera.position.clone();
    const target = this.controls.target.clone();
    this.controls.dispose();
    const aspect = Math.max(0.01, this.host.clientWidth / Math.max(1, this.host.clientHeight));
    this.camera = mode === 'perspective'
      ? new PerspectiveCamera(35, aspect, 0.1, 5000)
      : new OrthographicCamera(-100 * aspect, 100 * aspect, 100, -100, 0.1, 5000);
    this.camera.up.set(0, 0, 1);
    this.camera.position.copy(position);
    this.controls = this.makeControls(this.camera);
    this.controls.target.copy(target);
    this.projection = mode;
    this.fit();
  }

  clearModel(): void {
    this.loadToken++;
    this.clear();
    this.box = { min: [-1, -1, -1], max: [1, 1, 1] };
    this.motorLength = 12;
    this.invalidate();
  }

  cancelPendingLoad(): void { this.loadToken++; }

  // ---------------------------------------------------------------- threads

  /** Meshes whose node carries `extras.thread` (cad/fc_scripts/threads.py) get cylindrical texture coordinates along the thread
   *  axis and the shared helical normal map; the colour and the other material settings stay those of the file.  A GLB without
   *  the extras renders exactly as before. */
  private applyThreads(root: Object3D): void {
    this.threadMeshes = [];
    root.traverse((o) => {
      const m = o as Mesh;
      if (!m.isMesh || m.userData?.thread === undefined) return;
      const info = parseThread(m.userData);
      const base = Array.isArray(m.material) ? m.material[0] : m.material;
      if (!info || !(base as MeshStandardMaterial).isMeshStandardMaterial) return;
      const flat = m.geometry.index ? m.geometry.toNonIndexed() : m.geometry;
      const pos = flat.getAttribute('position');
      if (!pos || pos.count % 3 !== 0) return;
      const { axis, origin } = resolveAxis(info, pos.array);
      flat.setAttribute('uv', new Float32BufferAttribute(threadUVs(pos.array, axis, origin, info.pitch_mm, info.hand), 2));
      if (flat !== m.geometry) m.geometry.dispose();
      m.geometry = flat;
      if (!this.threadMap) {
        const t = new DataTexture(buildThreadNormalMap(THREAD_MAP_SIZE), THREAD_MAP_SIZE, THREAD_MAP_SIZE, RGBAFormat, UnsignedByteType);
        t.wrapS = t.wrapT = RepeatWrapping;
        t.magFilter = LinearFilter;
        t.minFilter = LinearMipmapLinearFilter;
        t.generateMipmaps = true;
        t.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
        t.needsUpdate = true;
        this.threadMap = t;
      }
      const mat = (base as MeshStandardMaterial).clone();
      mat.normalMap = this.threadMap;
      const r = info.radius_mm ?? info.d_mm / 2;
      const [sx, sy] = normalScaleFor(r, info.pitch_mm, info.hand);
      mat.normalScale.set(sx, sy);
      m.material = mat;
      this.threadMeshes.push({ mesh: m, info });
    });
  }

  private onPointerMove(e: PointerEvent): void {
    if (!this.hints || !this.threadMeshes.length || e.buttons) return;
    const r = this.renderer.domElement.getBoundingClientRect();
    this.ray.setFromCamera(new Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), this.camera);
    const hits = this.ray.intersectObjects(this.threadMeshes.map((t) => t.mesh), false).filter((h) => {
      let o: Object3D | null = h.object;
      while (o) { if (!o.visible) return false; o = o.parent; }
      return this.plane.distanceToPoint(h.point) >= 0 || this.plane.constant > 1e8;
    });
    const hit = hits.length ? this.threadMeshes.find((t) => t.mesh === hits[0].object) : undefined;
    const text = hit ? threadLabel(hit.info) : '';
    if (text !== this.hoverText) {
      this.hoverText = text;
      if (text) this.renderer.domElement.title = text; else this.renderer.domElement.removeAttribute('title');
    }
  }

  // ---------------------------------------------------------------- state

  apply(s: ViewerState): void {
    const signature = JSON.stringify([ [...s.hidden].sort(), [...(s.hiddenNodes ?? [])].sort(), s.explode,
      s.section.on ? [s.section.axis, s.section.position] : null ]);
    if (this.measurementSceneSignature && signature !== this.measurementSceneSignature) this.clearMarks();
    this.measurementSceneSignature = signature;
    for (const g of this.groups) {
      g.node.visible = !s.hidden.has(g.part.family) && !s.hiddenNodes?.has(g.part.name);
      for (const c of g.node.children) c.visible = !s.hiddenNodes?.has(c.name);          // one instance (Coil 3, Screw 2 ...)
      const shift = g.part.explodeMm === undefined ? explodeShift(g.part.explode, this.motorLength, s.explode) : explodeShift(1, g.part.explodeMm, s.explode);
      if (g.part.explodeDirection) g.node.position.copy(g.base).add(new Vector3(...g.part.explodeDirection).multiplyScalar(shift));
      else g.node.position.copy(g.base).add(new Vector3(0, 0, shift));
    }
    this.setEdges(s.edges ?? true);
    this.applyHighlight(s.highlight);
    const p = sectionPlane(s.section.axis, s.section.position);
    this.plane.normal.set(...p.normal);
    this.plane.constant = s.section.on ? p.constant : 1e9;      // a plane far outside the model clips nothing
    this.root?.updateMatrixWorld(true);
    this.cap.update(this.root, s.section.on, Math.hypot(this.box.max[0] - this.box.min[0], this.box.max[1] - this.box.min[1], this.box.max[2] - this.box.min[2]));   // the filled cut face
    if (!s.measure) this.clearMarks();
    this.measuring = s.measure;
    this.hints = !!s.hints;
    if (!this.hints && this.hoverText) { this.hoverText = ''; this.renderer.domElement.removeAttribute('title'); }
    this.invalidate();
  }

  private measuring = false;

  /** The outline materials (shared by every line; the dimmed one for parts outside a highlight), clipped like the faces. */
  private edgeMaterials(): [LineBasicMaterial, LineBasicMaterial] {
    this.edgeMat ??= new LineBasicMaterial({ color: 0x1f2937, transparent: true, opacity: 0.55, clippingPlanes: [this.plane] });
    this.edgeMatDim ??= new LineBasicMaterial({ color: 0x1f2937, transparent: true, opacity: 0.06, depthWrite: false, clippingPlanes: [this.plane] });
    return [this.edgeMat, this.edgeMatDim];
  }

  /** One LineSegments child per mesh, built once per loaded model (on first use, so a viewer with outlines off pays nothing).
   *  In slices of a few ms AFTER the model is shown: a STEP assembly of hundreds of bodies and millions of triangles held the first
   *  frame behind the spinner for many seconds (owner 2026-11-23, an uploaded board).  A new model stops the old job. */
  private buildEdges(): void {
    if (!this.root || this.edgeLines?.length || this.edgeJob) return;
    this.edgeLines ??= [];
    const [mat] = this.edgeMaterials();
    const meshes: Mesh[] = [];
    this.root.traverse((o) => { if ((o as Mesh).isMesh && !o.userData.ownEdges) meshes.push(o as Mesh); });
    const root = this.root;
    this.edgeJob = runSliced(meshes, (m) => {
      const own = m.children.find((c) => c.userData.ownEdge) as LineSegments | undefined;      // the edges the part brought itself, else those found by angle
      const line = own ?? new LineSegments(new EdgesGeometry(m.geometry, EDGE_ANGLE_DEG));
      line.material = this.edgeMatFor(m, mat);
      line.name = '';
      line.userData.edge = true;
      line.raycast = () => {};            // picking and measuring hit the faces, never the outlines
      line.visible = this.edgesOn;
      if (!own) m.add(line);
      this.edgeLines.push(line);
    }, { sliceMs: EDGE_SLICE_MS, alive: () => !this.disposed && this.root === root, afterSlice: () => this.invalidate() });
  }

  /** The outline material of a mesh built while a highlight is on: dimmed when its part is not highlighted (as applyHighlight sets). */
  private edgeMatFor(m: Mesh, mat: LineBasicMaterial): LineBasicMaterial {
    const lit = m.material && !Array.isArray(m.material) ? (m.material as Material).opacity : 1;
    return lit < 0.5 && this.edgeMatDim ? this.edgeMatDim : mat;
  }

  private setEdges(on: boolean): void {
    this.edgesOn = on;
    if (on) this.buildEdges();
    for (const l of this.edgeLines ?? []) l.visible = on;
    this.root?.traverse((o) => { if (o.userData.edgeLine) o.visible = on; });      // the lines a scene brings itself (a mesh's triangle edges and outlines)
  }

  /** Highlight the nodes in `names` (selected part): they glow, every other node is dimmed; an empty set restores the model. */
  private applyHighlight(names: ReadonlySet<string> | undefined): void {
    const on = !!names && names.size > 0;
    for (const g of this.groups) {
      if (this.paintFaces(g.node, g.part.name, names)) continue;
      const groupHit = on && names!.has(g.part.name);
      g.node.traverse((o) => {
        const m = o as Mesh;
        if (!m.isMesh) return;
        // a mesh is highlighted when its group or any node between it and the group (a single Coil, a single Screw) is named
        let hit = groupHit;
        for (let n: Object3D | null = m; on && !hit && n && n !== g.node.parent; n = n.parent) hit = names!.has(n.name);
        if (this.edgeMat) for (const c of m.children) if ((c as LineSegments).isLineSegments) {
          (c as LineSegments).material = on && !hit ? this.edgeMatDim! : this.edgeMat;
        }
        for (const mt of Array.isArray(m.material) ? m.material : [m.material]) {
          const mm = mt as Material & { emissive?: Color; emissiveIntensity?: number };
          const keep = (mm.userData ??= {}) as { orig?: { transparent: boolean; opacity: number; depthWrite: boolean; emissive?: number; intensity?: number } };
          keep.orig ??= { transparent: mm.transparent, opacity: mm.opacity, depthWrite: mm.depthWrite,
            emissive: mm.emissive?.getHex(), intensity: mm.emissiveIntensity };
          const o0 = keep.orig;
          mm.transparent = on && !hit ? true : o0.transparent;
          mm.opacity = on && !hit ? 0.14 : o0.opacity;
          mm.depthWrite = on && !hit ? false : o0.depthWrite;
          if (mm.emissive) {
            if (on && hit) { mm.emissive.setHex(0x2563eb); mm.emissiveIntensity = 0.55; }
            else { mm.emissive.setHex(o0.emissive ?? 0x000000); mm.emissiveIntensity = o0.intensity ?? 1; }
          }
          mm.needsUpdate = true;
        }
      });
    }
  }

  /** A part that knows its CAD faces (ActiveMeshPart.faceOf): the named faces are painted, the rest stays as it is.  false = an ordinary part. */
  private paintFaces(node: Object3D, name: string, names: ReadonlySet<string> | undefined): boolean {
    let found = false;
    node.traverse((o) => {
      const m = o as Mesh;
      const face = m.isMesh ? m.geometry.getAttribute('aFace') : undefined;
      const colour = face && m.geometry.getAttribute('color');
      if (!face || !colour) return;
      found = true;
      const lit = new Set<number>();
      for (const n of names ?? []) if (n.startsWith(name + '/')) lit.add(Number(n.slice(name.length + 1)));
      const keep = m.geometry.getAttribute('aColour') ?? m.geometry.setAttribute('aColour', colour.clone()).getAttribute('aColour');
      for (let i = 0; i < face.count; i += 1) {
        if (lit.has(face.getX(i))) colour.setXYZ(i, PICKED[0], PICKED[1], PICKED[2]);
        else colour.setXYZ(i, keep.getX(i), keep.getY(i), keep.getZ(i));
      }
      colour.needsUpdate = true;
    });
    return found;
  }

  sectionRange(axis: Axis): { min: number; max: number } { return sectionRange(this.box, axis); }

  /** true from a fit until the user moves the camera; the size the last fit was made for */
  private pristine = false;
  private fitW = 1;
  private fitH = 1;

  fit(): void {
    this.pristine = true; this.fitW = Math.max(1, this.host.clientWidth); this.fitH = Math.max(1, this.host.clientHeight);
    const visible = new Box3();
    const framed = new Box3();                 // the same without the parts that are not framed (the air round a machine, a grid)
    this.root?.updateMatrixWorld(true);
    this.root?.traverse((o) => {
      const m = o as Mesh;
      if (!m.isMesh) return;
      let skipped = false;
      for (let n: Object3D | null = m; n; n = n.parent) { if (!n.visible) return; if (n.userData.noFit) skipped = true; }
      visible.expandByObject(m);
      if (!skipped) framed.expandByObject(m);
    });
    if (!framed.isEmpty()) visible.copy(framed);
    const b = visible.isEmpty() ? new Box3(new Vector3(...this.box.min), new Vector3(...this.box.max)) : visible;
    const c = b.getCenter(new Vector3());
    const halfW = Math.max(1, (b.max.x - b.min.x) / 2);
    const halfH = Math.max(1, (b.max.y - b.min.y) / 2);
    const halfD = Math.max(1, (b.max.z - b.min.z) / 2);
    const aspect = Math.max(0.01, this.host.clientWidth / Math.max(1, this.host.clientHeight));
    const r = Math.max(1, Math.hypot(halfW, halfH, halfD));
    const dir = this.camera.position.clone().sub(this.controls.target);
    if (dir.lengthSq() < 1e-8) dir.set(0.75, -1, 0.7);
    dir.normalize();
    const halfFovV = Math.atan(Math.tan((35 * Math.PI / 180) / 2) * Math.min(1, aspect));
    const d = this.camera instanceof PerspectiveCamera ? r / Math.sin(halfFovV) * 1.08 : r * Math.max(1, 1 / aspect) * 1.08;
    this.camera.position.copy(c).addScaledVector(dir, d);
    this.camera.near = d / 200;
    this.camera.far = d * 20;
    this.camera.zoom = 1;
    if (this.camera instanceof OrthographicCamera) {
      const h = r * Math.max(1, 1 / aspect) * 1.08;
      this.camera.left = -h * aspect; this.camera.right = h * aspect;
      this.camera.top = h; this.camera.bottom = -h;
    }
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(c);
    this.controls.update();
    this.invalidate();
    this.reportCameraDirection();
  }

  /** Nobody has turned, moved or zoomed since the last fit: the view may be made anew instead of kept. */
  get untouched(): boolean { return this.pristine; }

  /** The camera as it is now (kept per model for the session, owner 2026-10-17: re-entering the view shows the same pose). */
  getPose(): CameraPose {
    const ortho = this.camera instanceof OrthographicCamera;
    return { projection: this.projection, position: this.camera.position.toArray() as Vec3, up: this.camera.up.toArray() as Vec3,
      target: this.controls.target.toArray() as Vec3, zoom: this.camera.zoom, halfH: ortho ? (this.camera as OrthographicCamera).top : null,
      near: this.camera.near, far: this.camera.far };
  }

  /** Put the camera back to a saved pose (same projection only; otherwise the fitted view stays). */
  setPose(p: CameraPose): void {
    if (p.projection !== this.projection) return;
    this.camera.position.fromArray(p.position);
    this.camera.up.fromArray(p.up);
    this.controls.target.fromArray(p.target);
    this.camera.zoom = p.zoom;
    this.camera.near = p.near;
    this.camera.far = p.far;
    if (this.camera instanceof OrthographicCamera && p.halfH) {
      const aspect = Math.max(0.01, this.host.clientWidth / Math.max(1, this.host.clientHeight));
      this.camera.top = p.halfH; this.camera.bottom = -p.halfH;
      this.camera.left = -p.halfH * aspect; this.camera.right = p.halfH * aspect;
    }
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.invalidate();
    this.reportCameraDirection();
  }

  /** Animate to a standard face or edge direction around the current target. */
  view(view: StandardView): void { this.look(standardViewDirection(view)); }

  /** Look at one place along the shaft from the front, `half` mm above and below it on the screen. */
  closeUp(at: readonly [number, number, number], half: number): void {
    this.view('top'); const p = this.getPose(), n = this.camera.position.clone().sub(this.controls.target).normalize();
    const d = this.camera instanceof OrthographicCamera ? this.camera.position.distanceTo(this.controls.target) : half / Math.tan((this.camera.fov * Math.PI) / 360);
    this.setPose({ ...p, target: [at[0], at[1], at[2]], position: [at[0] + n.x * d, at[1] + n.y * d, at[2] + n.z * d], zoom: 1, halfH: p.halfH === null ? null : half, near: Math.min(p.near, d / 50) });
    this.pristine = false;                                   // chosen: a resize must not frame the whole motor again
  }

  /** The same from any direction (of any length). */
  look(from: readonly [number, number, number]): void {
    const direction = new Vector3(...from).normalize();
    // Top / bottom look along the motor axis: screen up = +Y and +X to the right on TOP (owner 2026-10-18 - with the
    // Z-up rule the view up was degenerate and TOP came out turned); every other view keeps Z up.
    const axial = Math.abs(direction.z) > 0.98;
    const center = this.controls.target.clone();
    const current = Math.max(1, this.camera.position.distanceTo(center));
    this.camera.position.copy(center).addScaledVector(direction, current);
    if (axial) this.camera.up.set(0, 1, 0); else this.camera.up.set(0, 0, 1);
    this.camera.lookAt(center);
    this.controls.update();
    this.invalidate();
    this.reportCameraDirection();
  }

  home(): void { this.view('top'); this.fit(); }

  // ---------------------------------------------------------------- measure

  private onPointerUp(e: PointerEvent): void {
    if (!this.root || this.controls.pinched || Math.hypot(e.clientX - this.down.x, e.clientY - this.down.y) > 4) return;   // a drag is an orbit
    const r = this.renderer.domElement.getBoundingClientRect();
    this.ray.setFromCamera(new Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), this.camera);
    const hits = this.ray.intersectObjects(this.root.children, true).filter((h) => {
      let o: Object3D | null = h.object;
      while (o) { if (!o.visible) return false; o = o.parent; }
      return this.plane.distanceToPoint(h.point) >= 0 || this.plane.constant > 1e8;      // not on the clipped-away half
    });
    if (!hits.length) { if (!this.measuring) this.onSelect(null); return; }
    if (!this.measuring) {
      // Machining's region overlay coincides with the base STEP shell. Prefer its
      // linked surface when both ray hits are at the same physical place.
      const regionHit = hits.find((hit) => hit.distance <= hits[0].distance + 0.1 && (() => {
        let parent: Object3D | null = hit.object;
        while (parent) { if (parent.name.startsWith('region:')) return true; parent = parent.parent; }
        return false;
      })());
      const chosenHit = regionHit ?? hits[0];
      let node: Object3D | null = chosenHit.object;
      while (node && !this.groups.some((g) => g.node === node)) node = node.parent;
      const face = (chosenHit.object as Mesh).geometry?.getAttribute('aFace');
      const machiningRegion = node && this.groups.some((g) => g.node === node && g.part.family === 'machining')
        ? (() => { let picked: Object3D | null = chosenHit.object; while (picked && picked !== node) { if (picked.name.startsWith('region:')) return picked.name; picked = picked.parent; } return null; })()
        : null;
      this.onSelect(machiningRegion ?? (node ? face && chosenHit.face ? `${node.name}/${face.getX(chosenHit.face.a)}` : node.name : null));
      return;
    }
    if (this.picks.length >= 2) this.clearMarks();
    this.picks.push(hits[0].point.clone());
    const rad = Math.max(0.15, this.motorLength / 90);
    const dot = new Mesh(new SphereGeometry(rad, 12, 8), new MeshBasicMaterial({ color: new Color(this.picks.length === 1 ? '#ef4444' : '#22c55e'), depthTest: false }));
    dot.position.copy(hits[0].point);
    dot.renderOrder = 10;
    this.marks.add(dot);
    if (this.picks.length === 2) {
      const g = new BufferGeometry();
      g.setAttribute('position', new Float32BufferAttribute([...this.picks[0].toArray(), ...this.picks[1].toArray()], 3));
      const line = new Line(g, new LineBasicMaterial({ color: 0xfacc15, depthTest: false }));
      line.renderOrder = 9;
      this.marks.add(line);
      this.onMeasure(distance(this.picks[0].toArray() as Vec3, this.picks[1].toArray() as Vec3));
    } else {
      this.onMeasure(null);
    }
    this.invalidate();
  }

  private clearMarks(): void {
    for (const c of [...this.marks.children]) {
      this.marks.remove(c);
      const m = c as Mesh;
      m.geometry?.dispose();
      (m.material as Material | undefined)?.dispose();
    }
    this.picks = [];
    this.onMeasure(null);
  }

  // ---------------------------------------------------------------- render loop

  invalidate(): void { this.dirty = true; }

  private resize(): void {
    const w = Math.max(1, this.host.clientWidth);
    const h = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(w, h, false);
    this.controls?.handleResize();
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    if (this.camera instanceof PerspectiveCamera) this.camera.aspect = w / h;
    else {
      const halfH = Math.max(1, Math.abs(this.camera.top - this.camera.bottom) / 2);
      this.camera.left = -halfH * (w / h); this.camera.right = halfH * (w / h);
      this.camera.top = halfH; this.camera.bottom = -halfH;
    }
    this.camera.updateProjectionMatrix();
    // a window that changed size (a taller frame, a resized browser) re-fits the model while the user has not moved the camera since the last fit,
    // so the model keeps filling the height (owner 2026-12-01); once he orbits / pans / zooms his view is left alone
    if (this.pristine && this.root && (Math.abs(w - this.fitW) > 0.02 * this.fitW || Math.abs(h - this.fitH) > 0.02 * this.fitH)) this.fit();
    this.invalidate();
  }

  private loop = (): void => {
    if (this.disposed) return;
    this.frame = requestAnimationFrame(this.loop);
    if (this.swinging.length) {
      const phase = Math.sin(performance.now() / 1000 / SWING_S * 2 * Math.PI);
      for (const m of this.swinging) m.uniforms.uPhase.value = phase;
      this.dirty = true;
    }
    if (!this.dirty) return;
    this.dirty = false;
    this.renderer.render(this.scene, this.camera);
  };

  dispose(): void {
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.ro.disconnect();
    this.controls.dispose();
    this.clear();
    this.threadMap?.dispose();
    this.threadMap = null;
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
  }
}
