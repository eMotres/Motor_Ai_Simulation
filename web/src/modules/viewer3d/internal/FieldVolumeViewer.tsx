/**
 * FieldVolumeViewer - a solved 3-D field: bodies, sections of every kind, arrows, field lines, one colour scale, the value under the pointer, a picture.
 *
 * The engine is the 3-D viewer's own (modelViewer.ts: camera, orbit, fit, cube, tree); only what is drawn differs.  The mesh and the fields go to a background thread once
 * (fieldVolume.worker.ts) and every section is cut there, so the page is never held and a moved slider asks the server nothing.  Requests do not queue: while one is
 * computed only the newest wish is kept.
 *
 * The host owns everything with a meaning: names, units, which quantity, the sections, the texts.  It fetches; the module does not.
 */
import React, { forwardRef, useCallback, useEffect, useLayoutEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { Box, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { BoxGeometry, Group, Mesh, MeshBasicMaterial, Object3D, Quaternion, Vector3 } from 'three';
import { TransformControls } from 'three/examples/jsm/controls/TransformControls.js';
import { ModelViewer } from './modelViewer';
import NavigationCube from './NavigationCube';
import PartTree, { type PartTreeProps } from './PartTree';
import ViewerToolbar from './ViewerToolbar';
import { controlsFor, treeStartsCollapsed } from './toolbarSpec';
import { hiddenKeysByDefault, hiddenSceneNames } from './treeState';
import type { StandardView, Vec3 } from './model3d';
import { bandColor, N_BANDS } from './fieldColour';
import { firstStep, type FieldSteps } from '../../../lib/fieldSteps';
import { linScale, logScale, fmtFor, fmtLog, ownScale, fmtSI, type FieldScale } from './fieldScale';
import { FieldVolumeScene, type BodyLook } from './fieldVolumeScene';
import { sectionPlan, type SectionDef } from './fieldSections';
import { airReach, type MeshInfo, type PictureAnswer, type PictureRequest } from './fieldVolumeJob';
import type { FlatMap } from './fieldVolumeShapes';
import type { Quantity } from './fieldVolume';

export interface FieldVolumeHandle { fit(): void; /** the view a new run starts with */ start(): void; view(v: StandardView): void; /** close to one place, seen along the shaft */ closeUp(p: Vec3, half: number): void; picture(lines?: string[]): Promise<Blob | null> }
export interface FieldVolumePick { p: Vec3; part: number; value: number | null }
export interface FieldVolumeViewerProps {
  /** the run and the mesh; another one starts afresh, the same one keeps the camera */
  sourceKey: string;
  mesh: ArrayBuffer | null;
  coil?: ArrayBuffer | null;
  /** the loaded fields of the state on the screen, by name; `fieldsKey` changes with the state */
  fields: Readonly<Record<string, ArrayBuffer>>;
  fieldsKey: string;
  quantity: Quantity;
  smooth: boolean;
  whole: boolean;
  bodies: boolean;
  look: BodyLook;
  faces: boolean;
  air: boolean;
  arrows: boolean;
  lines: boolean;
  /** the borders of the solved cells on what is drawn */
  meshLines?: boolean;
  sections: SectionDef[];
  arrowStep: number;
  lineRadius: number;
  lineCount?: number;
  /** null: the 1 % and 99 % values of the parts shown */
  scale: { min: number; max: number } | null;
  /** bands with edges and colours of their own, for a quantity whose values have a meaning of their own; the same object between renders */
  steps?: FieldSteps | null;
  /** a ring around one place, mm */
  mark?: { p: Vec3; r: number } | null;
  log: boolean;
  unit: string;
  title: string;
  /** colour of every part number */
  colours: Readonly<Record<number, string>>;
  tree: PartTreeProps['nodes'];
  treeTitle?: string;
  /** the part under the pointer in words */
  partName: (part: number) => string;
  noValueText: string;
  /** heads of the two columns of numbers when the winding has a scale of its own */
  restText?: string;
  coilText?: string;
  contextLostText: string;
  /** the free plane that shows its handle */
  handle?: string | null;
  onHandle?: (id: string, normal: Vec3, pos: number) => void;
  onInfo?: (i: MeshInfo) => void;
  /** `scale`: of the parts; the winding may have its own beside it */
  onRange?: (r: PictureAnswer['range'], scale: { min: number; max: number } | null) => void;
  onMaps?: (m: Readonly<Record<string, FlatMap>>) => void;
  onTiming?: (ms: Readonly<Record<string, number>>) => void;
  onError?: (e: string | null) => void;
  toolbarExtras?: React.ReactNode;
}
const START: Vec3 = [0.5, -1, 0.72];
const partOf = (name: string): number => Number(name.slice(5));

const FieldVolumeViewer = forwardRef<FieldVolumeHandle, FieldVolumeViewerProps>((p, ref) => {
  const { t } = useTranslation('model3d');
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<{ v: ModelViewer; s: FieldVolumeScene; move: TransformControls; turn: TransformControls; grip: Object3D; framed: string } | null>(null);
  const cb = useRef(p); useLayoutEffect(() => { cb.current = p; });
  const link = useRef<{ w: Worker; next: number; wait: Map<number, (m: { ok: boolean; error?: string; info?: MeshInfo; answer?: PictureAnswer }) => void> } | null>(null);
  const [info, setInfo] = useState<MeshInfo | null>(null);
  const [range, setRange] = useState<PictureAnswer['range']>(null), [ranges, setRanges] = useState<PictureAnswer['ranges']>(null);
  const [dir, setDir] = useState<Vec3>([1, -1, 1]);
  const [up, setUp] = useState<Vec3>([0, 0, 1]);
  const [projection, setProjection] = useState<'perspective' | 'orthographic'>('orthographic');
  const [edges, setEdges] = useState(true);
  const [hiddenKeys, setHiddenKeys] = useState<ReadonlySet<string>>(new Set());
  const [hover, setHover] = useState<{ x: number; y: number; width: number; hit: FieldVolumePick } | null>(null);
  // another mesh: nothing of the old one stays; another list of parts: its own choice of what is hidden at first (both set while drawing, so no picture with the old values comes between)
  const [meshOf, setMeshOf] = useState({ mesh: p.mesh, coil: p.coil }), treeKey = p.tree.map((n) => n.key).join('|'), [treeOf, setTreeOf] = useState('');
  if (meshOf.mesh !== p.mesh || meshOf.coil !== p.coil) { setMeshOf({ mesh: p.mesh, coil: p.coil }); setInfo(null); setRange(null); setHover(null); }
  if (treeOf !== treeKey) { setTreeOf(treeKey); setHiddenKeys(hiddenKeysByDefault(p.tree)); }
  const maps = useRef<Record<string, FlatMap>>({});
  const kept = useRef<{ key: string; pose: ReturnType<ModelViewer['getPose']> } | null>(null);      // the view somebody chose, when the engine had to be made anew
  const want = useRef<PictureRequest | null>(null), busy = useRef(false);
  const fail = useCallback((e: string | null) => cb.current.onError?.(e), []);

  const ask = useCallback((m: Record<string, unknown>, transfer: Transferable[] = []) => new Promise<{ ok: boolean; error?: string; info?: MeshInfo; answer?: PictureAnswer }>((done) => {
    const l = link.current; if (!l) return; const id = l.next++; l.wait.set(id, done); l.w.postMessage({ ...m, id }, transfer);
  }), []);

  // ── the engine and the thread live as long as the component ─────────────────
  useEffect(() => {
    if (!host.current) return undefined;
    const w = new Worker(new URL('./fieldVolume.worker.ts', import.meta.url), { type: 'module' });
    const l = { w, next: 1, wait: new Map() } as NonNullable<typeof link.current>; link.current = l;
    w.onmessage = (e: MessageEvent<{ id: number; ok: boolean; error?: string }>) => { const f = l.wait.get(e.data.id); l.wait.delete(e.data.id); f?.(e.data); };
    w.onerror = (e) => fail(e.message || 'worker');
    const v = new ModelViewer(host.current), s = new FieldVolumeScene();
    v.scene.add(s.root); v.onCameraDirection = setDir; v.onCameraUp = setUp; v.onContextLost = () => fail(cb.current.contextLostText);
    const grip = new Object3D(); v.scene.add(grip);
    const make = (mode: 'translate' | 'rotate'): TransformControls => {
      const c = new TransformControls(v.camera, v.renderer.domElement); c.setMode(mode); c.setSpace('local'); c.setSize(mode === 'translate' ? 0.75 : 0.6);
      if (mode === 'translate') { c.showX = false; c.showY = false; } else c.showZ = false;
      c.addEventListener('change', () => v.invalidate());
      // the pointer on the handle moves the handle, not the camera
      c.addEventListener('axis-changed', (e) => { v.controls.enabled = !(e as unknown as { value: unknown }).value; });
      c.addEventListener('dragging-changed', (e) => { v.controls.enabled = !(e as unknown as { value: boolean }).value; });
      c.addEventListener('objectChange', () => {
        const id = cb.current.handle; if (!id) return; const n = new Vector3(0, 0, 1).applyQuaternion(grip.quaternion);
        cb.current.onHandle?.(id, [n.x, n.y, n.z], grip.position.dot(n));
      });
      v.scene.add(c.getHelper()); c.enabled = false; c.getHelper().visible = false; return c;
    };
    busy.current = false;
    engine.current = { v, s, move: make('translate'), turn: make('rotate'), grip, framed: '' };
    return () => { const g = engine.current; engine.current = null; if (g?.framed && !v.untouched) kept.current = { key: g.framed, pose: v.getPose() }; g?.move.dispose(); g?.turn.dispose(); g?.s.dispose(); v.onContextLost = () => {}; v.onCameraDirection = () => {}; v.onCameraUp = () => {}; v.dispose(); w.terminate(); link.current = null; };
  }, [fail]);

  // ── mesh, then fields ───────────────────────────────────────────────────────
  const sentFields = useRef<{ key: string; names: Map<string, ArrayBuffer> }>({ key: '', names: new Map() });
  useEffect(() => {
    let live = true; sentFields.current = { key: '', names: new Map() };
    engine.current?.s.update({}, []); engine.current?.v.invalidate(); maps.current = {}; cb.current.onMaps?.({});
    if (!p.mesh) return undefined;
    ask({ op: 'mesh', mesh: p.mesh, coil: p.coil ?? null }).then((a) => {
      if (!live) return; if (!a.ok || !a.info) { fail(a.error ?? 'mesh'); return; }
      fail(null); setInfo(a.info); cb.current.onInfo?.(a.info);
      const g = engine.current; if (!g) return; const { r, z0, z1 } = a.info.extent; g.s.setAir(a.info.airId, airReach(a.info.extent));
      // an invisible box tells the engine what to frame; the pieces come later and change all the time
      const box = new Mesh(new BoxGeometry(2 * r, 2 * r, Math.max(0.1, z1 - z0)), new MeshBasicMaterial({ colorWrite: false, depthWrite: false })); box.position.z = (z0 + z1) / 2; box.userData.ownEdges = true; box.name = 'frame';
      const root = new Group(); root.name = 'Frame'; root.add(box); 
      // a new run is framed; the same run keeps the view somebody chose, also in an engine made anew (which itself has framed nothing yet)
      const key = cb.current.sourceKey, k = kept.current, pose = g.framed === key ? (g.v.untouched ? null : g.v.getPose()) : !g.framed && k?.key === key ? k.pose : null; kept.current = null; g.framed = key;
      g.v.setObject(root, []);
      if (pose) g.v.setPose(pose); else { const n = new Vector3(...START).normalize(); g.v.camera.up.set(0, 0, 1); g.v.camera.position.copy(g.v.controls.target).addScaledVector(n, 100); g.v.controls.update(); g.v.fit(); }
    });
    return () => { live = false; };
  }, [p.mesh, p.coil, ask, fail]);

  useEffect(() => {
    if (!info) return; const s = sentFields.current;
    if (s.key !== p.fieldsKey) { s.key = p.fieldsKey; s.names.clear(); void ask({ op: 'drop' }); }
    for (const [name, buffer] of Object.entries(p.fields)) if (s.names.get(name) !== buffer) { s.names.set(name, buffer); void ask({ op: 'field', name, buffer }).then((a) => { if (!a.ok) fail(a.error ?? name); }); }
  }, [info, p.fields, p.fieldsKey, ask, fail]);

  // ── the tree ────────────────────────────────────────────────────────────────
  const hidden = useMemo(() => [...hiddenSceneNames(p.tree, hiddenKeys)].map(partOf).filter(Number.isFinite).sort((a, b) => a - b), [p.tree, hiddenKeys]);

  // ── pictures: one at a time, only the newest wish waits ─────────────────────
  const pump = useCallback(() => {
    if (busy.current) return; busy.current = true;
    const one = async (request: PictureRequest): Promise<void> => {
      const a = await ask({ op: 'picture', request }), g = engine.current;
      if (a.ok && a.answer && g) {
        const plan = sectionPlan(request.sections);
        g.s.update(a.answer.pieces, a.answer.slots); g.s.setClip(plan.groups); setRange(a.answer.range); setRanges(a.answer.ranges);
        const m: Record<string, FlatMap> = {}; let changed = Object.keys(maps.current).length !== a.answer.mapSlots.length;
        for (const id of a.answer.mapSlots) { const x = a.answer.maps[id] ?? maps.current[id]; if (x) m[id] = x; if (a.answer.maps[id]) changed = true; }
        if (changed) { maps.current = m; cb.current.onMaps?.(m); }
        cb.current.onTiming?.(a.answer.ms); g.v.invalidate();
      } else if (!a.ok) fail(a.error ?? 'picture');
    };
    void (async () => { while (want.current) { const next = want.current; want.current = null; await one(next); } busy.current = false; })();
  }, [ask, fail]);
  // stands after the effect that hands the fields over: the thread gets them before it is asked for the picture
  const sectionKey = JSON.stringify(p.sections), hiddenKey = hidden.join(',');
  useEffect(() => {
    if (!info) return;
    want.current = { quantity: p.quantity, smooth: p.smooth, whole: p.whole, hidden, bodies: p.bodies, faces: p.faces, air: p.air, arrows: p.arrows, lines: p.lines, outline: edges, mesh: !!p.meshLines, sections: p.sections,
      arrowStep: p.arrowStep, lineCount: p.lineCount ?? 60, lineRadius: p.lineRadius };
    pump();
  }, [info, p.fields, p.fieldsKey, p.quantity.field, p.quantity.part, p.quantity.coil, p.smooth, p.whole, hiddenKey, p.bodies, p.faces, p.air, p.arrows, p.lines, p.meshLines, edges, sectionKey, p.arrowStep, p.lineCount, p.lineRadius, pump]);   // eslint-disable-line react-hooks/exhaustive-deps

  // on a logarithmic scale, and on one that somebody typed, everything is read on the same one
  const split = !p.scale && !p.log && !p.steps && ownScale(ranges) ? ranges : null;
  const shown = useMemo(() => {
    if (p.scale) return p.scale; if (!range || !Number.isFinite(range.lo)) return null;
    if (p.steps) return { min: p.steps.edges[firstStep(p.steps, range.min)], max: p.steps.edges[p.steps.edges.length - 1] };
    if (p.log) { const hi = range.max > 0 ? range.max : 1; return { min: Math.max(range.lo, hi * 1e-4), max: hi }; }
    return split ? { min: split.rest.lo, max: split.rest.hi } : { min: range.lo, max: range.hi };
  }, [p.scale, p.steps, p.log, range, split]);
  const coilShown = useMemo(() => (split ? { min: split.coil.lo, max: split.coil.hi } : null), [split]);
  useEffect(() => { cb.current.onRange?.(range, shown); }, [range, shown]);
  useEffect(() => { const g = engine.current; if (g && shown) { g.s.setScale({ ...shown, log: p.log, bands: N_BANDS, steps: p.steps }, coilShown); g.v.invalidate(); } }, [shown, coilShown, p.log, p.steps]);
  useEffect(() => { const g = engine.current; if (g) { g.s.setMark(p.mark ?? null); g.v.invalidate(); } }, [p.mark]);
  useEffect(() => { const g = engine.current; if (g) { g.s.setColours(p.colours); g.v.invalidate(); } }, [p.colours]);
  useEffect(() => { const g = engine.current; if (g) { g.s.setLook(p.look); g.v.invalidate(); } }, [p.look]);
  useEffect(() => { const g = engine.current; if (!g) return; g.v.setProjection(projection); g.move.camera = g.v.camera; g.turn.camera = g.v.camera; }, [projection]);

  // ── the handle of the free plane ────────────────────────────────────────────
  const free = p.sections.find((s) => s.id === p.handle && s.kind === 'free' && s.on);
  useEffect(() => {
    const g = engine.current; if (!g) return; const on = !!free && free.kind === 'free' && !!info;
    for (const c of [g.move, g.turn]) { c.enabled = on; c.getHelper().visible = on; if (on) c.attach(g.grip); else c.detach(); }
    if (free && free.kind === 'free' && !g.move.dragging && !g.turn.dragging) { const n = new Vector3(...free.normal).normalize(); g.grip.quaternion.copy(new Quaternion().setFromUnitVectors(new Vector3(0, 0, 1), n)); g.grip.position.copy(n).multiplyScalar(free.pos); }
    if (!on) g.v.controls.enabled = true;
    g.v.invalidate();
  }, [free, info]);

  // ── the value under the pointer ─────────────────────────────────────────────
  const timer = useRef(0), last = useRef<{ x: number; y: number } | null>(null);
  const look = useCallback((x: number, y: number) => {
    const g = engine.current, el = host.current; if (!g || !el) return;
    const hit = g.s.pick(g.v.renderer, g.v.scene, g.v.camera, x, y, el.clientWidth, el.clientHeight); g.v.invalidate();
    setHover(hit ? { x, y, width: el.clientWidth, hit } : null);
  }, []);
  const onMove = useCallback((e: React.PointerEvent) => {
    if (e.buttons || e.pointerType === 'touch') { setHover(null); return; }
    const b = host.current!.getBoundingClientRect(); last.current = { x: e.clientX - b.left, y: e.clientY - b.top };
    if (!timer.current) timer.current = window.setTimeout(() => { timer.current = 0; if (last.current) look(last.current.x, last.current.y); }, 45);
  }, [look]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const linear = (s: { min: number; max: number }): FieldScale => linScale(s.min, s.max, p.unit, '', Math.max(Math.abs(s.min), Math.abs(s.max)) >= 10000 ? fmtSI : fmtFor(Math.max(Math.abs(s.min), Math.abs(s.max))));
  const scale: FieldScale | null = shown ? (p.log ? logScale(shown.min, shown.max, p.unit, '', fmtLog) : linear(shown)) : null, coilScale = coilShown ? linear(coilShown) : null;
  // the bands of the legend, from the top down: colour and upper edge; the lowest edge stands alone under them
  const first = p.steps && shown ? firstStep(p.steps, shown.min) : 0, nBands = p.steps ? p.steps.colours.length - first : N_BANDS;
  const swatch = (i: number): readonly [number, number, number] => (p.steps ? p.steps.colours[p.steps.colours.length - 1 - i] : bandColor(N_BANDS - 1 - i, N_BANDS));
  const edgeText = (i: number): string => (p.steps ? fmtFor(p.steps.edges[p.steps.edges.length - 1])(p.steps.edges[p.steps.edges.length - 1 - i]) : scale!.fmt(scale!.edge(N_BANDS - i)));
  const hasRange = !!range && Number.isFinite(range.max);
  useImperativeHandle(ref, () => ({
    fit: () => engine.current?.v.fit(),
    start: () => { const v = engine.current?.v; if (v) { v.look(START); v.fit(); } },
    view: (v) => engine.current?.v.view(v),
    closeUp: (at, half) => engine.current?.v.closeUp(at, half),
    picture: (lines = []) => new Promise((done) => {
      const g = engine.current; if (!g) { done(null); return; }
      g.v.renderer.render(g.v.scene, g.v.camera); const src = g.v.renderer.domElement, W = src.width, H = src.height, k = W / Math.max(1, host.current!.clientWidth), c = document.createElement('canvas');
      const text = [p.title, ...lines].filter(Boolean), head = Math.round((14 + 18 * text.length) * k); c.width = W; c.height = H + head; const x = c.getContext('2d'); if (!x) { done(null); return; }
      x.fillStyle = '#ffffff'; x.fillRect(0, 0, W, H + head); x.drawImage(src, 0, head); x.fillStyle = '#111827';
      text.forEach((s, i) => { x.font = `${i ? 400 : 700} ${Math.round((i ? 12 : 14) * k)}px Arial, sans-serif`; x.fillText(s, 10 * k, (18 + 18 * i) * k); });
      if (scale && hasRange) {
        const bh = 20 * k, x0 = W - (coilScale ? 134 : 78) * k, y0 = head + 24 * k; x.font = `${Math.round(11 * k)}px Arial, sans-serif`; x.fillText(p.unit, x0, y0 - 9 * k);
        for (let i = 0; i < nBands; i++) { const [r, gr, b] = swatch(i); x.fillStyle = `rgb(${r},${gr},${b})`; x.fillRect(x0, y0 + i * bh, 16 * k, bh + 1); }
        x.fillStyle = '#111827'; for (let i = 0; i <= nBands; i++) x.fillText(edgeText(i), x0 + 21 * k, y0 + i * bh + 4 * k);
        if (coilScale) { for (let i = 0; i <= N_BANDS; i++) x.fillText(coilScale.fmt(coilScale.edge(N_BANDS - i)), x0 + 77 * k, y0 + i * bh + 4 * k); x.fillText(p.restText ?? '', x0 + 21 * k, y0 + (N_BANDS + 1) * bh); x.fillText(p.coilText ?? '', x0 + 77 * k, y0 + (N_BANDS + 1) * bh); }
      }
      c.toBlob((b) => done(b), 'image/png');
    }),
  }), [p.title, p.unit, p.restText, p.coilText, p.steps, scale, coilScale, hasRange]);   // eslint-disable-line react-hooks/exhaustive-deps -- the bands follow steps and scale

  const onView = (v: StandardView): void => engine.current?.v.view(v), cubeLabel = useCallback((v: StandardView) => t(`cube.${v}`), [t]);
  const polar = hover ? { r: Math.hypot(hover.hit.p[0], hover.hit.p[1]), a: ((Math.atan2(hover.hit.p[1], hover.hit.p[0]) * 180) / Math.PI + 360) % 360 } : null;
  return <Box data-testid="field-volume-viewer" sx={{ display: 'flex', flexDirection: 'column', width: '100%', height: '100%', minHeight: 0, minWidth: 0 }}>
    <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', borderBottom: '1px solid var(--line-soft)', bgcolor: 'var(--panel)', '& [data-testid="unified-viewer-toolbar"]': { borderBottom: 0 } }}>
      <ViewerToolbar full={false} sceneReady={!!info} controls={new Set(controlsFor('field'))} section={{ on: false, axis: 'x', position: 0 }} sectionRange={{ min: 0, max: 1 }} explode={0} measure={false} edges={edges} projection={projection} t={t}
        onView={onView} onFit={() => engine.current?.v.fit()} onHome={() => engine.current?.v.home()} onProjection={setProjection} onSection={() => {}} onExplode={() => {}} onMeasure={() => {}} onEdges={setEdges} />
      <Box sx={{ flex: 1 }} />{p.toolbarExtras}
    </Box>
    <Box sx={{ flex: 1, minHeight: 0, position: 'relative' }}>
      <Box ref={host} data-testid="field-volume-canvas" onPointerMove={onMove} onPointerLeave={() => { last.current = null; setHover(null); }}
        onClick={(e) => { const b = host.current!.getBoundingClientRect(); look(e.clientX - b.left, e.clientY - b.top); }} sx={{ position: 'absolute', inset: 0, touchAction: 'none' }} />
      {info && <Box sx={{ position: 'absolute', top: 8, right: 8, zIndex: 6 }}><NavigationCube cameraDirection={dir} cameraUp={up} onView={onView} onHome={() => engine.current?.v.home()} label={cubeLabel} title={t('cube.title')} homeLabel={t('home')} /></Box>}
      {info && p.tree.length > 0 && <PartTree nodes={p.tree} title={p.treeTitle} hiddenKeys={hiddenKeys} onToggle={(key) => setHiddenKeys((s) => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; })}
        defaultCollapsed={treeStartsCollapsed(window.innerWidth)} style={{ maxWidth: 'calc(100% - 136px)' }} rowsMaxHeight="calc(100% - 40px)" />}
      {scale && hasRange && <Box data-testid="field-volume-legend" sx={{ position: 'absolute', right: 12, bottom: 12, zIndex: 5, bgcolor: 'var(--overlay)', borderRadius: 1, px: 0.75, py: 0.5, fontSize: 11, color: 'var(--text-1)' }}>
        <Box sx={{ mb: 0.75, fontWeight: 700 }}>{p.unit}</Box>
        {coilScale && <Box data-testid="field-volume-two-scales" sx={{ display: 'flex', ml: '22px', mb: 1, fontWeight: 700 }}><Box sx={{ width: 50 }}>{p.restText}</Box><Box>{p.coilText}</Box></Box>}
        <Box sx={{ display: 'flex' }}>
          <Box>{Array.from({ length: nBands }, (_, i) => { const c = swatch(i); return <Box key={i} sx={{ width: 16, height: 17, bgcolor: `rgb(${c.map(Math.round).join(',')})` }} />; })}</Box>
          <Box sx={{ position: 'relative', width: 44, ml: 0.75 }}>{Array.from({ length: nBands + 1 }, (_, i) => <Box key={i} sx={{ position: 'absolute', top: 17 * i - 7, lineHeight: '14px', whiteSpace: 'nowrap' }}>{edgeText(i)}</Box>)}</Box>
          {coilScale && <Box sx={{ position: 'relative', width: 44, ml: 0.75 }}>{Array.from({ length: N_BANDS + 1 }, (_, i) => <Box key={i} sx={{ position: 'absolute', top: 17 * i - 7, lineHeight: '14px', whiteSpace: 'nowrap' }}>{coilScale.fmt(coilScale.edge(N_BANDS - i))}</Box>)}</Box>}
        </Box>
      </Box>}
      {hover && polar && <Box data-testid="field-volume-readout" sx={{ position: 'absolute', left: Math.min(hover.x + 14, Math.max(0, hover.width - 190)), top: Math.max(4, hover.y - 78), zIndex: 7, pointerEvents: 'none', bgcolor: 'rgba(17,24,39,.93)', color: '#fff', borderRadius: 1, px: 1, py: 0.5, fontSize: 12, lineHeight: 1.4, whiteSpace: 'nowrap' }}>
        <Typography sx={{ fontSize: 12.5, fontWeight: 700 }}>{hover.hit.value === null ? p.noValueText : `${(Math.abs(hover.hit.value) >= 10000 ? fmtSI : fmtFor(hover.hit.value))(hover.hit.value)} ${p.unit}`}</Typography>
        {p.partName(hover.hit.part) && <Box>{p.partName(hover.hit.part)}</Box>}
        <Box>x {hover.hit.p[0].toFixed(2)} · y {hover.hit.p[1].toFixed(2)} · z {hover.hit.p[2].toFixed(2)} mm</Box>
        <Box>r {polar.r.toFixed(2)} mm · {polar.a.toFixed(1)}°</Box>
      </Box>}
    </Box>
  </Box>;
});
FieldVolumeViewer.displayName = 'FieldVolumeViewer';
export default FieldVolumeViewer;
