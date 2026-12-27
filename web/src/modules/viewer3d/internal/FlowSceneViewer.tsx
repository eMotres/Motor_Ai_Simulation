// The picture of a flow result: surfaces, stream lines and movable cuts in one colour scale, with the motor's own parts round them.
//
// The engine (camera, orbit, light, size) is the ModelViewer every 3-D view of the application uses, the colours are the shared band shader, so a legend reads
// here as it does beside a 2-D map.  The host decides what is drawn and what the words are; the server decided before that whether the numbers may be seen at all.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Box } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { BufferGeometry, Color, DoubleSide, Float32BufferAttribute, Group, LineSegments, Material, Mesh, Object3D, Plane, Raycaster, ShaderMaterial, Uint32BufferAttribute, Vector2, Vector3 } from 'three';
import { buildActiveScene, type ActiveMeshPart } from './activeScene';
import { BAND_FRAG, bandColor, N_BANDS } from './fieldColour';
import { normaliser, type FieldScale } from './fieldScale';
import { cutStack, type CutPlane, type FlowPart, type FlowRepeat, type FlowStack } from './flowCut';
import { BODY, type RotorBody } from './flowRotor';
import { ModelViewer } from './modelViewer';
import NavigationCube from './NavigationCube';

export interface FlowLayer { key: string; parts: readonly FlowPart[]; repeat?: FlowRepeat | null }
export interface FlowSection extends CutPlane { key: string; /** also take away what stands in front of the plane */ away?: boolean; /** mm in front of the plane where that begins: a stored cut lies in its plane only nearly */ slack?: number }
/** A body in one plain colour: its surface is as transparent as the motor round it, and where a plane of `faces` meets it stands its full cut. */
export interface FlowSolid extends RotorBody { key: string; name: string; colour: string; opacity: number }
/** From where the camera looks when a picture opens. */
export const FLOW_VIEW = [1, -1, 1] as const;
export interface FlowProbe { value: number | null; name: string; x: number; y: number; z: number }
export interface FlowSceneViewerProps {
  /** another result: the camera frames it anew */
  sceneKey: string;
  field: string;
  scale: FieldScale;
  /** surfaces and lines as stored */
  layers: readonly FlowLayer[];
  /** the space of the air, for the movable cuts */
  stack: FlowStack | null;
  stackRepeat?: FlowRepeat | null;
  sections: readonly FlowSection[];
  motor?: readonly ActiveMeshPart[] | null;
  /** bodies of the calculation itself, and the planes in which they are shown cut */
  solids?: readonly FlowSolid[] | null;
  faces?: readonly FlowSection[] | null;
  /** from where the camera looks when the picture opens and at its home; null = from above */
  from?: readonly [number, number, number] | null;
  probeText: (p: FlowProbe) => string[];
  legendTitle: string;
  /** written over the picture, e.g. that it is not a result */
  stamp?: string;
  contextLostText: string;
}

const VERT = `
  #include <clipping_planes_pars_vertex>
  attribute float aVal;
  varying float vVal;
  varying vec3 vPos;
  void main() {
    vVal = aVal;
    vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
    vPos = mvPosition.xyz;
    gl_Position = projectionMatrix * mvPosition;
    #include <clipping_planes_vertex>
  }
`;
const FRAG = `#include <clipping_planes_pars_fragment>\nvarying vec3 vPos; uniform float uShade; uniform float uPlain; uniform vec3 uColour; uniform float uAlpha;\n${BAND_FRAG
  .replace('void main() {', 'void main() {\n    #include <clipping_planes_fragment>')
  .replace('gl_FragColor = vec4(col, 1.0);', `if (uPlain > 0.5) col = uColour;
    if (uShade > 0.0) { vec3 nrm = normalize(cross(dFdx(vPos), dFdy(vPos))); col *= 1.0 - uShade * (1.0 - abs(nrm.z)); }
    gl_FragColor = vec4(col, uAlpha);`)}`;
const PLAIN = '#aab4c0';

/** `body` = a plain colour, shown as it is written, and how much it covers; it lies a little behind everything else, so a coloured surface at the same place is the one that is seen. */
function materialOf(coloured: boolean, shade: number, planes: Plane[], body?: { colour: string; opacity: number }): ShaderMaterial {
  const clear = !!body && body.opacity < 1;
  return new ShaderMaterial({ vertexShader: VERT, fragmentShader: FRAG, side: DoubleSide, clipping: true, clippingPlanes: planes, transparent: clear, depthWrite: !clear,
    ...(body ? { polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 } : {}),
    uniforms: { uBands: { value: N_BANDS }, uIso: { value: coloured && shade === 0 ? 0.35 : 0 }, uShade: { value: shade }, uPlain: { value: coloured ? 0 : 1 }, uColour: { value: body ? new Color(body.colour).convertLinearToSRGB() : new Color(PLAIN) }, uAlpha: { value: body?.opacity ?? 1 } } });
}
function geometryOf(positions: Float32Array, values: Float32Array | null, index: Uint32Array | null, to01: (v: number) => number): BufferGeometry {
  const g = new BufferGeometry(), n = positions.length / 3, t = new Float32Array(n);
  if (values) for (let i = 0; i < n; i += 1) t[i] = to01(values[i]);
  g.setAttribute('position', new Float32BufferAttribute(positions, 3));
  g.setAttribute('aVal', new Float32BufferAttribute(t, 1));
  if (index) g.setIndex(new Uint32BufferAttribute(index, 1));
  return g;
}
const turns = (r?: FlowRepeat | null): number[] => (r && r.count > 1 ? Array.from({ length: Math.min(r.count, 200) }, (_, i) => i * r.angle_deg) : [0]);

function dispose(root: Object3D): void {
  root.traverse((o) => {
    const m = o as Mesh;
    m.geometry?.dispose();
    for (const mt of Array.isArray(m.material) ? m.material : m.material ? [m.material] : []) (mt as Material).dispose();
  });
}

/** Everything of one picture as a group; the values lie beside each object (`userData.values`) for the reading under the pointer. */
export function buildFlowScene(p: Pick<FlowSceneViewerProps, 'field' | 'scale' | 'layers' | 'stack' | 'stackRepeat' | 'sections' | 'motor' | 'solids' | 'faces'>): Group {
  const root = new Group(), to01 = normaliser(p.scale);
  root.name = 'Flow';
  const away = p.sections.filter((s) => s.away).map((s) => new Plane(new Vector3(-s.n[0], -s.n[1], -s.n[2]), s.d + (s.slack ?? 1e-4)));
  for (const layer of p.layers) for (const part of layer.parts) {
    const values = part.fields[p.field] ?? null, g = geometryOf(part.positions, values, part.index, to01), lines = part.mode !== 'triangles';
    const m = materialOf(!!values, lines ? 0 : 0.28, away);
    for (const deg of turns(layer.repeat)) {
      const o = lines ? new LineSegments(g, m) : new Mesh(g, m);
      o.name = part.name; o.rotation.z = deg * Math.PI / 180; o.userData.values = values;
      root.add(o);
    }
  }
  if (p.stack && p.stack.levels.every((l) => l.fields[p.field])) for (const s of p.sections) {
    const others = away.filter((_, i) => p.sections.filter((x) => x.away)[i].key !== s.key), m = materialOf(true, 0, others);
    for (const deg of turns(p.stackRepeat)) {
      const cut = cutStack(p.stack, p.field, s, deg);
      if (!cut.values.length) continue;
      const o = new Mesh(geometryOf(cut.positions, cut.values, null, to01), m);
      o.name = s.key; o.userData.values = cut.values; o.userData.section = true;
      root.add(o);
    }
  }
  for (const s of p.solids ?? []) {
    const add = (positions: Float32Array, m: ShaderMaterial): void => { const o = new Mesh(geometryOf(positions, null, null, to01), m); o.name = s.name; o.userData.values = null; root.add(o); };
    add(s.skin.positions, materialOf(false, 0.28, away, s));
    for (const f of p.faces ?? []) {
      const others = away.filter((_, i) => p.sections.filter((x) => x.away)[i].key !== f.key), cut = cutStack(s.stack, BODY, f);
      if (cut.values.length) add(cut.positions, materialOf(false, 0, others, { colour: s.colour, opacity: 1 }));
    }
  }
  if (p.motor?.length) {
    const scene = buildActiveScene(p.motor, 'motor');
    if (scene) {
      scene.root.name = 'Motor';
      scene.root.traverse((o) => {
        const m = o as Mesh;
        if (!m.isMesh) return;
        for (const mt of Array.isArray(m.material) ? m.material : [m.material]) { (mt as Material).clippingPlanes = away; (mt as Material).side = DoubleSide; }
        m.userData.values = null;
      });
      root.add(scene.root);
    }
  }
  return root;
}

/** The value where a ray met an object: between the corners of the triangle, or between the two ends of the line. */
function valueAt(hit: { object: Object3D; point: Vector3; face?: { a: number; b: number; c: number } | null; index?: number }): number | null {
  const values = hit.object.userData.values as Float32Array | null | undefined;
  if (!values) return null;
  const g = (hit.object as Mesh).geometry, pos = g.getAttribute('position'), local = hit.object.worldToLocal(hit.point.clone()), at = (i: number): Vector3 => new Vector3().fromBufferAttribute(pos, i);
  if (hit.face) {
    const { a, b, c } = hit.face, A = at(a), e1 = at(b).sub(A), e2 = at(c).sub(A), q = local.sub(A), d11 = e1.dot(e1), d12 = e1.dot(e2), d22 = e2.dot(e2), q1 = q.dot(e1), q2 = q.dot(e2), det = d11 * d22 - d12 * d12;
    if (Math.abs(det) < 1e-20) return values[a];
    const u = (d22 * q1 - d12 * q2) / det, v = (d11 * q2 - d12 * q1) / det;
    return values[a] + u * (values[b] - values[a]) + v * (values[c] - values[a]);
  }
  if (hit.index === undefined) return null;
  const ix = g.index, i = ix ? ix.getX(hit.index) : hit.index, j = ix ? ix.getX(hit.index + 1) : hit.index + 1, A = at(i), e = at(j).sub(A), f = Math.max(0, Math.min(1, local.sub(A).dot(e) / Math.max(e.lengthSq(), 1e-20)));
  return values[i] + f * (values[j] - values[i]);
}

const FlowSceneViewer: React.FC<FlowSceneViewerProps> = (props) => {
  const { sceneKey, field, scale, layers, stack, stackRepeat, sections, motor, solids, faces, from = null, legendTitle, stamp, contextLostText } = props;
  const { t } = useTranslation('model3d');
  const host = useRef<HTMLDivElement>(null), viewer = useRef<ModelViewer | null>(null), shown = useRef<Group | null>(null), framed = useRef('');
  const say = useRef(props.probeText); say.current = props.probeText;
  const [direction, setDirection] = useState<readonly [number, number, number]>(FLOW_VIEW);
  const [up, setUp] = useState<readonly [number, number, number]>([0, 0, 1]);
  const [probe, setProbe] = useState<{ left: number; top: number; lines: string[]; flip: boolean } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const el = host.current;
    if (!el) return undefined;
    let v: ModelViewer;
    try { v = new ModelViewer(el); } catch { setFailed(true); return undefined; }
    viewer.current = v;
    v.onCameraDirection = (d) => setDirection(d as [number, number, number]);
    v.onCameraUp = (u) => setUp(u as [number, number, number]);
    v.onContextLost = () => setFailed(true);
    const ray = new Raycaster(), canvas = v.renderer.domElement;
    let frame = 0, last: PointerEvent | null = null;
    const look = (): void => {
      frame = 0;
      const e = last, root = shown.current;
      if (!e || !root) return;
      const r = canvas.getBoundingClientRect();
      ray.setFromCamera(new Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), v.camera);
      ray.params.Line = { threshold: 0.004 * (v.camera.position.distanceTo(v.controls.target) / Math.max(v.camera.zoom, 1e-6)) };
      const seen = ray.intersectObjects(root.children, true).filter((h) => {
        const mt = (h.object as Mesh).material as Material | undefined;
        return h.object.visible && !(mt?.clippingPlanes ?? []).some((c) => (c as Plane).distanceToPoint(h.point) < 0);
      });
      const hit = seen.find((h) => ((h.object as Mesh).material as Material | undefined)?.transparent !== true) ?? seen[0];      // what is seen through a transparent part is what the pointer means
      if (!hit) { setProbe(null); return; }
      const lines = say.current({ value: valueAt(hit), name: hit.object.name, x: hit.point.x, y: hit.point.y, z: hit.point.z });
      const left = e.clientX - r.left, top = e.clientY - r.top;
      setProbe({ left, top, lines, flip: left > r.width * 0.6 });
    };
    const move = (e: PointerEvent): void => { last = e; if (e.buttons) { setProbe(null); return; } if (!frame) frame = requestAnimationFrame(look); };
    const leave = (): void => { last = null; setProbe(null); };
    canvas.addEventListener('pointermove', move); canvas.addEventListener('pointerleave', leave);
    canvas.addEventListener('pointerup', move);              // a tap on the phone reads the value too
    return () => {
      if (frame) cancelAnimationFrame(frame);
      canvas.removeEventListener('pointermove', move); canvas.removeEventListener('pointerleave', leave); canvas.removeEventListener('pointerup', move);
      v.onContextLost = () => {};
      if (shown.current) dispose(shown.current);
      shown.current = null; viewer.current = null; framed.current = '';
      v.dispose();
    };
  }, []);

  useEffect(() => {
    const v = viewer.current;
    if (!v) return;
    const next = buildFlowScene({ field, scale, layers, stack, stackRepeat, sections, motor, solids, faces }), before = shown.current, first = framed.current !== sceneKey && next.children.length > 0;
    shown.current = next;
    v.setOwned(next, first, from);
    if (first) framed.current = sceneKey;
    if (before) dispose(before);
    setProbe(null);
  }, [sceneKey, field, scale, layers, stack, stackRepeat, sections, motor, solids, faces, from]);

  const bands = useMemo(() => Array.from({ length: N_BANDS }, (_, i) => N_BANDS - 1 - i), []);
  return <Box ref={host} data-testid="flow-view" sx={{ position: 'relative', width: '100%', height: '100%', overflow: 'hidden', bgcolor: 'var(--panel-2)', touchAction: 'none' }}>
    <Box data-testid="flow-legend" sx={{ position: 'absolute', left: 10, top: 10, zIndex: 3, px: 1, py: 0.75, borderRadius: 1, bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', fontSize: 12, lineHeight: 1.2, pointerEvents: 'none', maxWidth: { xs: 104, sm: 150 } }}>
      <Box sx={{ fontWeight: 700, mb: 0.75 }}>{legendTitle}</Box>
      <Box sx={{ display: 'flex' }}>
        <Box sx={{ width: 14 }}>{bands.map((k) => <Box key={k} sx={{ height: 15, bgcolor: `rgb(${bandColor(k, N_BANDS).map(Math.round).join(',')})` }} />)}</Box>
        <Box sx={{ position: 'relative', ml: 0.75, width: 62, height: 15 * N_BANDS, fontVariantNumeric: 'tabular-nums' }}>
          {[...bands.map((k) => k + 1), 0].filter((k) => k % 2 === 1 || k === 0 || k === N_BANDS).filter((k) => k !== 1).map((k) => <Box key={k} component="span" sx={{ position: 'absolute', top: 15 * (N_BANDS - k) - 7 }}>{scale.fmt(scale.edge(k))}</Box>)}
        </Box>
      </Box>
    </Box>
    {stamp && <Box data-testid="flow-stamp" sx={{ position: 'absolute', left: 0, right: 0, bottom: 14, zIndex: 3, textAlign: 'center', pointerEvents: 'none' }}>
      <Box component="span" sx={{ display: 'inline-block', px: 2, py: 0.75, borderRadius: 1, bgcolor: 'error.main', color: '#fff', fontWeight: 700, fontSize: 14 }}>{stamp}</Box></Box>}
    <Box sx={{ position: 'absolute', right: 8, top: 8, zIndex: 3 }}>
      <NavigationCube cameraDirection={direction} cameraUp={up} onView={(x) => viewer.current?.view(x)} onHome={() => { const v = viewer.current; if (v && from) { v.look(from); v.fit(); } else v?.home(); }} label={(x) => t(`cube.${x}`)} title={t('cube.title')} homeLabel={t('home')} />
    </Box>
    {probe && <Box data-testid="flow-probe" sx={{ position: 'absolute', zIndex: 4, left: probe.left, top: probe.top, transform: `translate(${probe.flip ? 'calc(-100% - 12px)' : '14px'}, 10px)`, px: 1, py: 0.5, borderRadius: 1, bgcolor: 'rgba(17,24,39,.93)', color: '#fff', fontSize: 12, lineHeight: 1.45, whiteSpace: 'nowrap', pointerEvents: 'none' }}>
      {probe.lines.map((l, i) => <Box key={l} sx={{ fontWeight: i === 0 ? 700 : 400 }}>{l}</Box>)}</Box>}
    {failed && <Box role="alert" sx={{ position: 'absolute', inset: 0, zIndex: 5, display: 'grid', placeItems: 'center', bgcolor: 'background.paper', p: 3, textAlign: 'center' }}>{contextLostText}</Box>}
  </Box>;
};
export default FlowSceneViewer;
