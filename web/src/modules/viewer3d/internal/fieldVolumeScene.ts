// The three.js side of the 3-D field view: pieces of the background thread -> meshes, one shader for bodies, sections, arrows and lines, and what lies under a pixel.
//
// Colours are the field maps' (jet, 11 bands, an iso-line on every band edge: fieldColour.ts), computed per pixel from the value itself, so a change of the scale
// needs no new triangles.  What a section cuts away is decided per pixel too (fieldSections.ts), with the same test for every kind of piece.
import {
  BufferGeometry, Color, DoubleSide, Float32BufferAttribute, FloatType, Group, LineBasicMaterial, LineLoop, LineSegments, Mesh, NearestFilter, NoBlending, NormalBlending, RGBAFormat, ShaderMaterial, Vector2, Vector3, Vector4, WebGLRenderTarget,
  type OrthographicCamera, type PerspectiveCamera, type Scene, type WebGLRenderer,
} from 'three';
import { MAX_CONDITIONS, clipUniforms, type ClipGroup } from './fieldSections.ts';
import { NO_VALUE, type Piece } from './fieldVolumeJob.ts';
import type { FieldSteps } from '../../../lib/fieldSteps.ts';

export interface ColourScale { min: number; max: number; log: boolean; bands: number; /** bands with edges and colours of their own instead of the rainbow */ steps?: FieldSteps | null }
const STEPS = 11;                                       // as many as N_BANDS
export type BodyLook = 'solid' | 'clear';
const PICK = 1;                                          // the layer of everything that answers to the pointer
const MAX_PARTS = 96;

const VERT = `
  attribute float aVal; attribute float aReg;
  varying float vVal; varying float vReg; varying vec3 vP; varying vec3 vE;
  void main() {
    vVal = aVal; vReg = aReg;
    vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xyz;
    vec4 e = viewMatrix * w; vE = e.xyz;
    gl_Position = projectionMatrix * e;
  }`;
const CLIP = `
  uniform int uCount; uniform vec4 uPlane[${MAX_CONDITIONS}]; uniform vec2 uKind[${MAX_CONDITIONS}]; uniform float uGroup; uniform float uOwn;
  varying vec3 vP;
  bool gone() {
    if (uGroup < -1.5) return false;                       // arrows and field lines: whole ones, chosen before
    float m = 1e30, cur = -1.0, k = 0.0;
    for (int i = 0; i < ${MAX_CONDITIONS}; i++) {
      if (i >= uCount) break;
      float g = uKind[i].y;
      if (g != cur) {
        if (cur >= 0.0) { if (cur == uGroup) { if (m < 0.0) return true; } else if (m > 0.0) return true; }
        cur = g; m = 1e30; k = 0.0;
      }
      float f = uKind[i].x < 0.5 ? dot(uPlane[i].xyz, vP) - uPlane[i].w : uPlane[i].z * (length(vP.xy) - uPlane[i].w);
      if (!(g == uGroup && k == uOwn)) m = min(m, f);
      k += 1.0;
    }
    if (cur >= 0.0) { if (cur == uGroup) { if (m < 0.0) return true; } else if (m > 0.0) return true; }
    return false;
  }`;
const FRAG = `
  uniform float uMin; uniform float uMax; uniform float uLog; uniform float uBands; uniform float uIso; uniform float uOpacity; uniform float uShade; uniform float uPick; uniform float uHatch;
  uniform vec3 uColours[${MAX_PARTS}]; uniform vec3 uPlain; uniform vec3 uAir; uniform float uStep; uniform float uEdge[${STEPS + 1}]; uniform vec3 uStepColour[${STEPS}];
  varying float vVal; varying float vReg; varying vec3 vE;
  ${CLIP}
  vec3 jet(float x) { return vec3(clamp(1.5 - abs(4.0 * x - 3.0), 0.0, 1.0), clamp(1.5 - abs(4.0 * x - 2.0), 0.0, 1.0), clamp(1.5 - abs(4.0 * x - 1.0), 0.0, 1.0)); }
  void main() {
    if (gone()) discard;
    int part = int(vReg + 0.5);
    if (abs(vReg - uAir.x) < 0.5 && (length(vP.xy) > uAir.y || abs(vP.z) > uAir.z)) discard;     // the air ends on a clean edge, not on whole triangles
    if (uPick > 1.5) { gl_FragColor = vec4(vReg + 1.0, vVal, 0.0, 1.0); return; }
    if (uPick > 0.5) { gl_FragColor = vec4(vP, 1.0); return; }
    vec3 n = normalize(cross(dFdx(vE), dFdy(vE)));
    float light = abs(n.z) * 0.75 + abs(n.y) * 0.18 + abs(n.x) * 0.30;
    if (vVal < -1e25) {
      // pale, so that copper or a blue magnet without a value is never read as a colour of the scale
      vec3 c = vReg < -0.5 ? uPlain : mix(uColours[clamp(part, 0, ${MAX_PARTS - 1})], vec3(0.80), 0.62);
      if (uHatch > 0.5 && vReg > -0.5) c = mod(gl_FragCoord.x + gl_FragCoord.y, 9.0) < 2.5 ? vec3(0.42) : vec3(0.86);        // not calculated here: grey hatching, never plain copper
      gl_FragColor = vec4(c * mix(1.0, 0.45 + 0.75 * min(light, 1.0), min(1.0, uShade * 3.0)), uOpacity); return;
    }
    float t = uLog > 0.5 ? (vVal <= 0.0 ? 0.0 : (log(vVal) - log(uMin)) / max(log(uMax) - log(uMin), 1e-9)) : (vVal - uMin) / max(uMax - uMin, 1e-30);
    t = clamp(t, 0.0, 1.0);
    vec3 col = jet(uBands > 0.5 ? (min(floor(t * uBands), uBands - 1.0) + 0.5) / uBands : t);
    if (uBands > 0.5 && uIso > 0.0 && t > 0.0 && t < 1.0) {                   // as the 2-D maps: a thin line on every band edge, not at the clamped ends
      float s = t * uBands, d = min(fract(s), 1.0 - fract(s)) / max(fwidth(s), 1e-6);
      col = mix(col, col * 0.30, uIso * (1.0 - smoothstep(0.0, 1.0, d)));
    }
    if (uStep > 0.5) {
      float at = 0.0; col = uStepColour[0];
      for (int i = 0; i < ${STEPS}; i++) if (i == 0 || vVal >= uEdge[i]) { col = uStepColour[i]; at = float(i) + (vVal - uEdge[i]) / max(uEdge[i + 1] - uEdge[i], 1e-9); }
      if (uIso > 0.0 && at > 0.0 && at < ${STEPS}.0) { float d = min(fract(at), 1.0 - fract(at)) / max(fwidth(at), 1e-6); if (fwidth(at) > 1e-6) col = mix(col, col * 0.45, uIso * (1.0 - smoothstep(0.0, 1.0, d))); }
    }
    gl_FragColor = vec4(col * mix(1.0, 0.55 + 0.55 * min(light, 1.0), uShade), uOpacity);
  }`;
const LINE_FRAG = `
  uniform vec4 uInk; uniform vec3 uAir; ${CLIP}
  void main() { if (gone() || length(vP.xy) > uAir.y || abs(vP.z) > uAir.z) discard; gl_FragColor = uInk; }`;

type Uniform = { value: unknown };

export class FieldVolumeScene {
  readonly root = new Group();
  private pieces = new Map<string, Mesh | LineSegments>();
  private readonly shared: Record<string, Uniform>;
  /** the scale of the winding: the shared one, or its own */
  private readonly coil: Record<string, Uniform> = { uMin: { value: 0 }, uMax: { value: 1 } };
  private target: WebGLRenderTarget | null = null;
  private mark: LineLoop | null = null;
  private look: BodyLook = 'solid';
  private readonly px = new Float32Array(4);

  constructor() {
    const { plane, kind } = clipUniforms([]);
    this.root.name = 'FieldVolume';
    this.shared = {
      uCount: { value: 0 }, uPlane: { value: vec4s(plane) }, uKind: { value: vec2s(kind) }, uMin: { value: 0 }, uMax: { value: 1 }, uLog: { value: 0 }, uBands: { value: 11 }, uIso: { value: 0.45 }, uPick: { value: 0 },
      uColours: { value: Array.from({ length: MAX_PARTS }, () => new Color('#64748b')) }, uPlain: { value: new Color(0.03, 0.05, 0.10) }, uStep: { value: 0 }, uEdge: { value: Array.from({ length: STEPS + 1 }, (_, i) => i) }, uStepColour: { value: Array.from({ length: STEPS }, () => new Vector3()) }, uAir: { value: new Vector3(-9, 0, 0) },
    };
  }

  private body(group: number, own: number, o: { opacity: number; shade: number; front?: number; coil?: boolean; hatch?: boolean }): ShaderMaterial {
    const m = new ShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, side: DoubleSide, transparent: o.opacity < 1, depthWrite: o.opacity >= 1,
      uniforms: { ...this.shared, ...(o.coil ? this.coil : {}), uHatch: { value: o.hatch ? 1 : 0 }, uGroup: { value: group }, uOwn: { value: own }, uOpacity: { value: o.opacity }, uShade: { value: o.shade } } });
    m.polygonOffset = true; m.polygonOffsetFactor = o.front ? 0 : 1; m.polygonOffsetUnits = o.front ? 0 : 1;
    return m;
  }

  /** Put the changed pieces in and take the gone ones out. */
  update(pieces: Record<string, Piece>, slots: readonly string[]): void {
    const keep = new Set(slots);
    for (const [k, o] of [...this.pieces]) if (!keep.has(k) || pieces[k]) { this.root.remove(o); o.geometry.dispose(); (o.material as ShaderMaterial).dispose(); this.pieces.delete(k); }
    for (const [k, p] of Object.entries(pieces)) {
      if (!p.pos.length) continue;
      const g = new BufferGeometry(); g.setAttribute('position', new Float32BufferAttribute(p.pos, 3));
      let o: Mesh | LineSegments;
      if (p.kind === 'lines') {
        o = new LineSegments(g, new ShaderMaterial({ vertexShader: 'varying vec3 vP; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }', fragmentShader: LINE_FRAG, transparent: true, depthWrite: false,
          uniforms: { ...this.shared, uGroup: { value: p.group }, uOwn: { value: p.own }, uInk: { value: new Vector4(0.07, 0.09, 0.15, k.startsWith('faceedge') || k.startsWith('coiledge:') ? 0.9 : k === 'mesh' || k.startsWith('facemesh') ? 0.3 : 0.5) } } }));
        o.renderOrder = 3;
      } else {
        g.setAttribute('aVal', new Float32BufferAttribute(p.val!, 1)); g.setAttribute('aReg', new Float32BufferAttribute(p.reg!, 1));
        const body = k === 'body' || k === 'coil', thin = k === 'arrows' || k === 'lines', section = !body && !thin;
        o = new Mesh(g, this.body(p.group, p.own, { opacity: body && this.look === 'clear' ? 0.18 : 1, shade: section ? 0 : thin ? 0.5 : 0.4, front: k.startsWith('coilface') ? 1 : 0, coil: k.startsWith('coil'), hatch: p.hatch }));
        o.renderOrder = body && this.look === 'clear' ? 4 : 1;
        if (!thin && !(body && this.look === 'clear')) o.layers.enable(PICK);   // the pointer reads the face behind an arrow
      }
      o.name = k; o.frustumCulled = false; this.root.add(o); this.pieces.set(k, o);
    }
  }

  setLook(look: BodyLook): void {
    if (look === this.look) return; this.look = look;
    for (const k of ['body', 'coil']) {
      const o = this.pieces.get(k) as Mesh | undefined; if (!o) continue; const m = o.material as ShaderMaterial, clear = look === 'clear';
      m.transparent = clear; m.depthWrite = !clear; m.uniforms.uOpacity.value = clear ? 0.18 : 1; m.needsUpdate = true; o.renderOrder = clear ? 4 : 1; if (clear) o.layers.disable(PICK); else o.layers.enable(PICK);
    }
  }
  setClip(groups: readonly ClipGroup[]): void {
    const u = clipUniforms(groups); this.shared.uCount.value = u.count; this.shared.uPlane.value = vec4s(u.plane); this.shared.uKind.value = vec2s(u.kind);
  }
  /** `coil`: the winding's own ends, else it takes those of the rest */
  setScale(s: ColourScale, coil: { min: number; max: number } | null = null): void {
    const low = (x: number): number => (s.log ? Math.max(x, 1e-30) : x), c = coil ?? s; this.coil.uMin.value = low(c.min); this.coil.uMax.value = c.max;
    this.shared.uMin.value = low(s.min); this.shared.uMax.value = s.max; this.shared.uLog.value = s.log ? 1 : 0; this.shared.uBands.value = s.bands;
    this.shared.uStep.value = s.steps ? 1 : 0; if (s.steps) { this.shared.uEdge.value = [...s.steps.edges]; this.shared.uStepColour.value = s.steps.colours.map((c) => new Vector3(c[0] / 255, c[1] / 255, c[2] / 255)); }
  }
  /** A ring around the place that is talked about, across the shaft, seen through everything; null takes it away. */
  setMark(m: { p: readonly [number, number, number]; r: number } | null): void {
    if (this.mark) { this.root.remove(this.mark); this.mark.geometry.dispose(); (this.mark.material as LineBasicMaterial).dispose(); this.mark = null; }
    if (!m) return; const n = 64, g = new BufferGeometry();
    g.setAttribute('position', new Float32BufferAttribute(Array.from({ length: n }, (_, i) => [m.p[0] + m.r * Math.cos((2 * Math.PI * i) / n), m.p[1] + m.r * Math.sin((2 * Math.PI * i) / n), m.p[2]]).flat(), 3));
    this.mark = new LineLoop(g, new LineBasicMaterial({ color: 0x111827, depthTest: false, transparent: true })); this.mark.renderOrder = 9; this.mark.frustumCulled = false; this.mark.name = 'mark'; this.root.add(this.mark);
  }
  /** The part that is air and how far it is drawn, mm. */
  setAir(id: number, reach: { r: number; z: number }): void { (this.shared.uAir.value as Vector3).set(id, reach.r, reach.z); }
  setColours(c: Readonly<Record<number, string>>): void {
    const a = this.shared.uColours.value as Color[]; for (const [id, hex] of Object.entries(c)) if (Number(id) >= 0 && Number(id) < MAX_PARTS) a[Number(id)] = displayColour(hex);
  }

  /** What is drawn at a pixel of the canvas (CSS pixels from its corner): the point in mm, the part and the value on the screen. */
  pick(renderer: WebGLRenderer, scene: Scene, camera: PerspectiveCamera | OrthographicCamera, x: number, y: number, w: number, h: number): { p: [number, number, number]; part: number; value: number | null } | null {
    this.target ??= new WebGLRenderTarget(1, 1, { type: FloatType, format: RGBAFormat, minFilter: NearestFilter, magFilter: NearestFilter });
    const meshes = [...this.pieces.values()].filter((o) => (o as Mesh).isMesh && o.layers.isEnabled(PICK));
    const old = renderer.getRenderTarget(), alpha = renderer.getClearAlpha(), colour = renderer.getClearColor(new Color()), mask = camera.layers.mask;
    const read = (mode: number): Float32Array => { this.shared.uPick.value = mode; renderer.clear(); renderer.render(scene, camera); renderer.readRenderTargetPixels(this.target!, 0, 0, 1, 1, this.px); return this.px.slice(); };
    try {
      for (const o of meshes) (o.material as ShaderMaterial).blending = NoBlending;
      camera.setViewOffset(w, h, Math.floor(x), Math.floor(y), 1, 1); camera.layers.set(PICK);
      renderer.setRenderTarget(this.target); renderer.setClearColor(0x000000, 0);
      const a = read(1); if (a[3] < 0.5) return null;
      const b = read(2); return { p: [a[0], a[1], a[2]], part: Math.round(b[0]) - 1, value: b[1] < NO_VALUE * 1e-3 ? null : b[1] };
    } finally {
      this.shared.uPick.value = 0; for (const o of meshes) (o.material as ShaderMaterial).blending = NormalBlending;
      camera.clearViewOffset(); camera.layers.mask = mask; renderer.setRenderTarget(old); renderer.setClearColor(colour, alpha);
    }
  }

  dispose(): void { this.update({}, []); this.target?.dispose(); this.target = null; }
}
/** The shader writes the colour as it is (the field maps do too): no conversion to linear light. */
function displayColour(hex: string): Color { const c = new Color(); const v = parseInt(hex.replace('#', ''), 16); c.r = ((v >> 16) & 255) / 255; c.g = ((v >> 8) & 255) / 255; c.b = (v & 255) / 255; return c; }
const vec4s = (a: Float32Array): Vector4[] => Array.from({ length: MAX_CONDITIONS }, (_, i) => new Vector4(a[4 * i], a[4 * i + 1], a[4 * i + 2], a[4 * i + 3]));
const vec2s = (a: Float32Array): Vector2[] => Array.from({ length: MAX_CONDITIONS }, (_, i) => new Vector2(a[2 * i], a[2 * i + 1]));
