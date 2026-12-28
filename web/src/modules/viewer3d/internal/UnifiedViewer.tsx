import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Box } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { Axis, PartGroup, StandardView, Vec3 } from './model3d';
import { formatMm } from './model3d';
import PartTree, { type PartTreeProps } from './PartTree';
import ModelCanvas, { type ModelCanvasHandle, type ObjectSceneAdapter } from './ModelCanvas';
import ViewerToolbar from './ViewerToolbar';
import NavigationCube from './NavigationCube';
import { controlsFor, treeStartsCollapsed, type ViewerToolbarSpec } from './toolbarSpec';
import { buildActiveScene, type ActiveMeshPart } from './activeScene';
import { hiddenKeysByDefault, hiddenSceneNames, isolateHiddenKeys, selectedKeyForScene, selectedSceneNames } from './treeState';

export interface UnifiedViewerProps {
  sourceKey: string;
  resetKey: string;
  glbUrl?: string | null;
  /** A caller-owned scene, such as a project assembly. ModelCanvas clones and owns its displayed copy. */
  objectScene?: ObjectSceneAdapter | null;
  activeParts?: ActiveMeshPart[] | null;
  toolbarSpec: ViewerToolbarSpec;
  tree?: PartTreeProps['nodes'] | null;
  selectedKey?: string | null;
  onSelectedKeyChange?: (key: string | null) => void;
  contextLostText: string;
  simplifiedText?: string;
  simplifiedTip?: string;
  noViewText?: string;
  onLoaded?: (r: { groups: PartGroup[]; range: { min: number; max: number } }) => void;
  onMeasure?: (mm: number | null) => void;
  onError?: (message: string | null) => void;
  hostExtras?: React.ReactNode;
  /** show ONLY the top-level groups of these families (one part of the motor, e.g. a BOM line), no tree (owner 2026-10-18) */
  onlyFamilies?: readonly string[] | null;
  /** top-level scene nodes the host hides on top of the tree (a view filter); the view is fitted again when it changes */
  hiddenNames?: ReadonlySet<string> | null;
  /** with `onlyFamilies`: glow these families and ghost the rest of what is shown (an assembly step's own parts on the earlier ones) */
  highlightFamilies?: readonly string[] | null;
  /** the tree panel's title (default: the motor's "Motor Assembly"); a host with another assembly names it */
  treeTitle?: string;
  /** scene node names the host lights (the rest is dimmed): a part picked in a host's own table, no tree needed; empty / absent = no glow from here */
  highlightNames?: ReadonlySet<string> | null;
  /** a part picked IN the view, by its scene node name (null = the empty space): reported as it is, before the tree maps it to a row */
  onSceneSelect?: (name: string | null) => void;
  /** the explode slider's start value (0..1) after every load / reset; default 0 */
  defaultExplode?: number;
  /** opt in to "Show all" / "Isolate" in the tree header (the host supplies the words) */
  treeActions?: { showAll: string; isolate: string };
  /** every scene node hidden right now (tree rows, host filters, `onlyFamilies`), reported when it changes - what a host needs to say "the visible parts" */
  onHiddenNamesChange?: (names: ReadonlySet<string>) => void;
  /** with `activeParts`: a scene rebuilt under the same sourceKey keeps the camera (a panel switch changed what is drawn, the machine is the same) */
  keepView?: boolean;
  /** a standard view the camera takes once per resetKey after the first load (default: what the viewer opens with) */
  initialView?: StandardView;
}

// the projection the viewer was last left in, kept for this tab's session (owner 2026-10-17)
let lastProjection: 'perspective'|'orthographic' = 'orthographic';

const UnifiedViewer: React.FC<UnifiedViewerProps> = (p) => {
  const { t } = useTranslation('model3d');
  const full = p.toolbarSpec === 'full';
  const controlSet = useMemo(() => new Set(controlsFor(p.toolbarSpec)), [p.toolbarSpec]);
  const canvas = useRef<ModelCanvasHandle>(null);
  const viewport = useViewportWidth();
  const [explode, setExplode] = useState(0);
  const [section, setSection] = useState<{ on: boolean; axis: Axis; position: number }>({ on:false, axis:'x', position:0 });
  const [range, setRange] = useState({ min:-1, max:1 });
  const [measure, setMeasure] = useState(false);
  const [edges, setEdges] = useState(true);     // CAD-style outlines on by default (owner 2026-10-18)
  const [measuredMm, setMeasuredMm] = useState<number | null>(null);
  const [sceneReady, setSceneReady] = useState(false);
  const [projection, setProjectionState] = useState<'perspective'|'orthographic'>(() => lastProjection);
  const setProjection = useCallback((m: 'perspective'|'orthographic') => { lastProjection = m; setProjectionState(m); }, []);
  const [cameraDirection, setCameraDirection] = useState<Vec3>([1,-1,1]);
  const [cameraUp, setCameraUp] = useState<Vec3>([0,0,1]);
  const [hiddenKeys, setHiddenKeys] = useState<ReadonlySet<string>>(new Set());
  const [localSelected, setLocalSelected] = useState<string | null>(null);
  const [loadedGroups, setLoadedGroups] = useState<PartGroup[]>([]);
  const initialized = useRef('');
  const viewApplied = useRef('');
  const initialView = p.initialView;
  const initializedWithRows = useRef(false);
  const resetKey = `${p.resetKey}\u0000${p.toolbarSpec}`;
  const selectedKey = p.selectedKey === undefined ? localSelected : p.selectedKey;
  const tree = p.tree ?? [];
  const activeScene = useMemo(() => p.activeParts ? buildActiveScene(p.activeParts, p.sourceKey) : null, [p.activeParts, p.sourceKey]);
  const objectScene: ObjectSceneAdapter | null = p.objectScene ?? activeScene;
  useEffect(() => {
    if (initialized.current !== resetKey) {
      initialized.current = resetKey; initializedWithRows.current = false;
      setHiddenKeys(new Set()); setExplode(p.defaultExplode ?? 0); setMeasure(false); setMeasuredMm(null); setSection({ on:false, axis:'x', position:0 }); setLocalSelected(null);
      p.onMeasure?.(null); p.onSelectedKeyChange?.(null);
    }
    if (!initializedWithRows.current && tree.length > 0) {
      initializedWithRows.current = true; setHiddenKeys(hiddenKeysByDefault(tree));
    }
  }, [resetKey, tree, p.onMeasure, p.onSelectedKeyChange, p.defaultExplode]);
  useEffect(() => { canvas.current?.setProjection(projection); }, [projection]);
  useEffect(() => { if (!full) { setExplode(0); setSection((s) => ({ ...s, on:false })); setMeasure(false); setMeasuredMm(null); } }, [full]);
  const onlyKey = (p.onlyFamilies ?? []).join('|');
  const hiddenNodes = useMemo(() => {
    if (p.onlyFamilies && p.onlyFamilies.length > 0) {
      const keep = new Set(p.onlyFamilies);
      return new Set(loadedGroups.filter((g) => !keep.has(g.family) && !keep.has(g.name)).map((g) => g.name));
    }
    const hidden = hiddenSceneNames(tree, hiddenKeys);
    for (const name of p.hiddenNames ?? []) hidden.add(name);
    return hidden;
  }, [tree, hiddenKeys, loadedGroups, onlyKey, p.hiddenNames]);  // eslint-disable-line react-hooks/exhaustive-deps
  // the view frames what is shown: after the other parts are hidden, fit to the remaining one
  useEffect(() => { if (onlyKey && loadedGroups.length) { const h = window.setTimeout(() => canvas.current?.fit(), 60); return () => window.clearTimeout(h); } return undefined; }, [onlyKey, loadedGroups]);
  const reportHidden = p.onHiddenNamesChange;
  useEffect(() => { reportHidden?.(hiddenNodes); }, [hiddenNodes, reportHidden]);
  const lastFilter = useRef(p.hiddenNames ?? null);
  useEffect(() => {
    if (lastFilter.current === (p.hiddenNames ?? null)) return undefined;
    lastFilter.current = p.hiddenNames ?? null;
    const h = window.setTimeout(() => canvas.current?.fit(), 60);
    return () => window.clearTimeout(h);
  }, [p.hiddenNames]);
  const glowKey = (p.highlightFamilies ?? []).join('|');
  const highlight = useMemo(() => {
    if (p.highlightFamilies && p.highlightFamilies.length > 0) {
      const glow = new Set(p.highlightFamilies);
      return new Set(loadedGroups.filter((g) => glow.has(g.family) || glow.has(g.name)).map((g) => g.name));
    }
    if (p.highlightNames && p.highlightNames.size > 0) return new Set(p.highlightNames);
    return selectedSceneNames(tree, selectedKey ?? null);
  }, [tree, selectedKey, loadedGroups, glowKey, p.highlightNames]);  // eslint-disable-line react-hooks/exhaustive-deps
  const tools = useMemo(() => ({ hidden:new Set<string>(), explode, section, measure, edges }), [explode, section, measure, edges]);
  const loaded = useCallback((r: { groups: PartGroup[]; range: { min:number; max:number } }) => {
    setExplode(p.defaultExplode ?? 0); setMeasure(false); setMeasuredMm(null); p.onMeasure?.(null);
    if (initialView && viewApplied.current !== resetKey) { viewApplied.current = resetKey; const v = initialView; window.setTimeout(() => { canvas.current?.view(v); canvas.current?.fit(); }, 0); }
    setRange(r.range); setSection({ on:false, axis:'x', position:(r.range.min+r.range.max)/2 }); setLoadedGroups(r.groups); p.onLoaded?.(r);
  }, [p.onLoaded, p.onMeasure, p.defaultExplode, initialView, resetKey]);
  const changeSection = useCallback((s: { on:boolean; axis:Axis; position:number }) => {
    if (s.axis !== section.axis) { const r = canvas.current?.sectionRange(s.axis) ?? range; setRange(r); setSection({ ...s, position:(r.min+r.max)/2 }); }
    else setSection(s);
  }, [section.axis, range]);
  const onView = useCallback((v: StandardView) => canvas.current?.view(v), []);
  const onHome = useCallback(() => canvas.current?.home(), []);
  const cubeLabel = useCallback((v: StandardView) => t(`cube.${v}`), [t]);
  const onSelectName = (name: string | null) => {
    p.onSceneSelect?.(name);
    const key = name ? selectedKeyForScene(tree, name) : null;
    if (p.selectedKey === undefined) setLocalSelected(key);
    p.onSelectedKeyChange?.(key);
  };
  const onSelectRow = (key: string) => {
    const next = key === selectedKey ? null : key;
    if (p.selectedKey === undefined) setLocalSelected(next);
    p.onSelectedKeyChange?.(next);
  };
  // after an isolate / Show all the view frames what is shown (the viewer's own fit keeps the orbit direction and changes target and distance only)
  const refit = () => { window.setTimeout(() => canvas.current?.fit(), 80); };
  const treeActions = p.treeActions ? { showAll: p.treeActions.showAll, isolate: p.treeActions.isolate, canIsolate: !!selectedKey && isolateHiddenKeys(tree, selectedKey) !== null,
    onShowAll: () => { setHiddenKeys(new Set()); refit(); },
    onIsolate: () => { const keys = selectedKey ? isolateHiddenKeys(tree, selectedKey) : null; if (keys) { setHiddenKeys(keys); refit(); } },
    // "only this" on any row: everything else is hidden and the row is highlighted in the view
    onIsolateRow: (key: string) => {
      const keys = isolateHiddenKeys(tree, key);
      if (!keys) return;
      setHiddenKeys(keys);
      refit();
      if (p.selectedKey === undefined) setLocalSelected(key);
      p.onSelectedKeyChange?.(key);
    } } : undefined;
  return <Box data-testid="unified-viewer" sx={{ display:'flex', flexDirection:'column', width:'100%', height:'100%', minHeight:0, minWidth:0, position:'relative' }}>
    <ViewerToolbar full={full} sceneReady={sceneReady} controls={controlSet} section={section} sectionRange={range} explode={explode} measure={measure} edges={edges} projection={projection} t={t}
      onView={onView} onFit={() => canvas.current?.fit()} onHome={onHome} onProjection={setProjection} onSection={changeSection} onExplode={setExplode}
      onMeasure={(v) => { setMeasure(v); if (!v) setMeasuredMm(null); }} onEdges={setEdges} />
    {p.hostExtras}
    <Box sx={{ flex:1, minHeight:0, minWidth:0, position:'relative' }}>
      <ModelCanvas ref={canvas} keepView={p.keepView} sourceKey={p.sourceKey} glbUrl={p.glbUrl} objectScene={objectScene} tools={tools} fullAccess={full} highlight={highlight} hiddenNodes={hiddenNodes}
        contextLostText={p.contextLostText} simplifiedText={p.simplifiedText} simplifiedTip={p.simplifiedTip} noViewText={p.noViewText} onLoaded={loaded} onReady={setSceneReady}
        onMeasure={(mm) => { setMeasuredMm(mm); p.onMeasure?.(mm); }} onCameraDirection={setCameraDirection} onCameraUp={setCameraUp} onSelect={onSelectName} onError={p.onError} />
      {sceneReady && <Box sx={{ position:'absolute', top:8, right:8, zIndex:6 }}><NavigationCube cameraDirection={cameraDirection} cameraUp={cameraUp} onView={onView} onHome={onHome} label={cubeLabel} title={t('cube.title')} homeLabel={t('home')} /></Box>}
      {controlSet.has('tree') && sceneReady && tree.length > 0 && <PartTree nodes={tree} title={p.treeTitle} hiddenKeys={hiddenKeys} onToggle={(key) => setHiddenKeys((s) => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; })}
        selectedKey={selectedKey} onSelect={onSelectRow} defaultCollapsed={treeStartsCollapsed(viewport)} actions={treeActions} style={{ maxWidth:'calc(100% - 136px)' }} rowsMaxHeight="calc(100% - 40px)" />}
      {full && measure && <Box aria-live="polite" sx={{ position:'absolute', bottom:8, right:10, zIndex:5, px:1, py:.35, bgcolor:'var(--overlay)', border:'1px solid var(--line)', borderRadius:1, fontSize:11 }}>{measuredMm == null ? t('measureHint') : formatMm(measuredMm)}</Box>}
    </Box>
  </Box>;
};

function useViewportWidth(): number {
  const [width, setWidth] = useState(() => typeof window === 'undefined' ? 1200 : window.innerWidth);
  useEffect(() => { const onResize = () => setWidth(window.innerWidth); window.addEventListener('resize', onResize); return () => window.removeEventListener('resize', onResize); }, []);
  return width;
}
export default UnifiedViewer;
