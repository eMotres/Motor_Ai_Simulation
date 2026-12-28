/**
 * Mesh > 3D: the mesh Electromagnetic 3D solves the motor in work on, with its settings.
 *
 * The server builds it with the generator and the settings of a run, without solving (POST /api/static3d/runs/mesh): what stands here is counted on the finished mesh,
 * not estimated.  Its sizes are chosen here only; the calculation page
 * shows them in one line with a link to this page.  Quick and Final, which differ in the number of rotor angles, have this one mesh and stand beside Start.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, Link, MenuItem, Select, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { bool, shape } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import { useUIStore } from '../../stores/uiStore';
import type { GeometryWarning } from '../../stores/geometryWarningStore';
import GeometryWarningBanner from '../viewer3d/GeometryWarningBanner';
import { useNarrow } from '../common/useNarrow';
import { FieldVolumeViewer, type FieldVolumeHandle, type MeshInfo, type SectionDef } from '../../modules/viewer3d';
import { buildMesh, fetchCoil, fetchVolume } from '../static3d/run3dApi';
import { RequestError } from '../static3d/requestError';
import { isStandardMesh, meshSections, pictureSection, readSections, shown, thousands, turnedInto, unflat, withStandardMesh, type MeshDoc, type Plan, type RunDoc } from '../static3d/run3dModel';
import Run3DSections, { PictureSection } from '../static3d/Run3DSections';
import { useSettingRows } from '../static3d/settingRows';
import { Card, Row, useParts } from '../static3d/run3dUi';
import { refusal, useRun3DPlan, words } from '../static3d/useRun3DPlan';

interface Look { surfaces: boolean; sections: boolean; mesh: boolean; air: boolean; whole: boolean }
const LOOK: Look = { surfaces: true, sections: true, mesh: true, air: true, whole: true };
const readLook = shape<Look>({ surfaces: bool, sections: bool, mesh: bool, air: bool, whole: bool });
const SHOW = ['surfaces', 'sections', 'mesh', 'air'] as const;
const NO_FIELDS: Record<string, ArrayBuffer> = {}, NO_FIELD = { field: '', part: 'mag' } as const, NO_REGIONS: MeshDoc['regions'] = [];

const Mesh3DPage: React.FC = () => {
  const { t } = useTranslation('field3d'), narrow = useNarrow(), openTab = useUIStore((s) => s.setActiveTab);
  const { plan, error: planError, change, title } = useRun3DPlan(), rows = useSettingRows(plan, change);

  // ── the mesh: one request at a time, and only the newest wish waits ──
  const [doc, setDoc] = useState<MeshDoc | null>(null), [error, setError] = useState<string | null>(null), [unbuilt, setUnbuilt] = useState<GeometryWarning[]>([]), [building, setBuilding] = useState(false);
  const wish = useRef<Plan | null>(null), asking = useRef(false), alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; wish.current = null; }; }, []);
  useEffect(() => {
    if (!plan) return; wish.current = plan; if (asking.current) return; asking.current = true;
    void (async () => {
      while (wish.current && alive.current) {
        const p = wish.current; wish.current = null; setBuilding(true);
        try { const d = await buildMesh(p.preset, p.settings); if (!alive.current) break; if (!wish.current) { setDoc((old) => (old?.run_id === d.run_id ? old : d)); setError(null); setUnbuilt([]); } }
        catch (e) { if (alive.current && !wish.current) { setDoc(null); setError(refusal(t, e)); setUnbuilt(e instanceof RequestError ? e.warnings : []); } }
      }
      asking.current = false; if (alive.current) setBuilding(false);
    })();
  }, [plan, t]);

  const id = doc?.run_id ?? '', hasCoil = !!doc?.has_coil;
  const [mesh, setMesh] = useState<ArrayBuffer | null>(null), [coil, setCoil] = useState<ArrayBuffer | null>(null), [info, setInfo] = useState<MeshInfo | null>(null), [viewError, setViewError] = useState<string | null>(null);
  useEffect(() => {
    setMesh(null); setCoil(null); setInfo(null); setViewError(null); if (!id) return undefined; const stop = new AbortController();
    void Promise.all([fetchVolume(id, stop.signal), hasCoil ? fetchCoil(id, stop.signal) : null]).then(([m, c]) => { if (!stop.signal.aborted) { setCoil(c); setMesh(m); } }).catch((e: unknown) => { if (!stop.signal.aborted) setViewError(words(e)); });
    return () => stop.abort();
  }, [id, hasCoil]);

  // ── the picture ──
  const [look, setLook] = useRememberedView<Look>('mesh.3d.look', LOOK, (raw) => ({ ...LOOK, ...(readLook(raw) ?? {}) }));
  const [sections, setSections] = useRememberedView<SectionDef[] | null>('mesh.3d.sections', null, readSections);
  const [moving, setMoving] = useRememberedView<string | null>('mesh.3d.moving', null, (raw) => (typeof raw === 'string' && raw.length < 20 ? raw : null)), [handle, setHandle] = useState<string | null>(null);
  const viewer = useRef<FieldVolumeHandle>(null), M = plan?.machine;
  const reach = useMemo(() => info?.extent ?? { r: (M?.od_mm ?? 40) / 2, z0: -(M?.stack_mm ?? 10) / 2, z1: (M?.stack_mm ?? 10) / 2 }, [info, M]), gapR = Number((M?.gap_radius_mm ?? reach.r * 0.6).toFixed(2));
  const list = useMemo(() => unflat(sections ?? meshSections(reach, gapR)), [sections, reach, gapR]);
  const inHand = look.sections ? list.find((s) => s.id === moving && s.on) ?? null : null;
  const takeSection = (): void => {
    if (inHand) { setSections(list.map((s) => (s === inHand ? { ...s, on: false } : s))); setMoving(null); return; }
    const got = pictureSection(list, reach, gapR); if (!got) return; setSections(got.list); setMoving(got.id); setLook({ ...look, sections: true });
  };
  const regions = useMemo(() => (info?.regions ?? doc?.regions ?? NO_REGIONS) as RunDoc['regions'], [info, doc]), { partName, colours, tree } = useParts(regions);
  /** the gap from close by, in the plane that is cut there */
  const showGap = useCallback(() => {
    const got = pictureSection(list, reach, gapR), cut = got?.list.find((s) => s.id === got.id); if (!got || !cut || cut.kind !== 'z') return;
    setSections(got.list); setLook({ ...look, sections: true, mesh: true, air: true }); const a = Math.PI / 4;
    viewer.current?.view('top'); viewer.current?.closeUp([gapR * Math.cos(a), gapR * Math.sin(a), cut.pos], 6 * (M?.gap_mm ?? 0.5));
  }, [list, reach, gapR, look, M, setSections, setLook]);
  const picSection = inHand && mesh && <PictureSection under={narrow} s={inHand} reach={reach} gapR={gapR} onChange={(n) => setSections(list.map((s) => (s.id === n.id ? n : s)))} onKind={(k) => { const n = turnedInto(inHand, k, reach, gapR); setSections(list.map((s) => (s.id === n.id ? n : s))); setHandle(k === 'free' ? n.id : null); }} onClose={takeSection} />;

  // ── what the mesh is ──
  const m = doc?.mesh, thin = doc?.solver?.thin_iron, layers = m?.levels_mm ? m.levels_mm.length - 1 : null, memory = plan?.estimate?.memory_gb ?? null, caps = plan?.capabilities;
  const fact = (key: string, value: React.ReactNode, warn = false): React.ReactNode => <Row label={t(`mesh3d.${key}`)} tip={t(`mesh3d.${key}Tip`)}><Typography data-testid={`mesh3d-${key}`} sx={{ fontSize: 13, fontWeight: 700, color: warn ? 'warning.main' : undefined }}>{value}</Typography></Row>;
  const facts = <Card title={t('mesh3d.title')} testId="mesh3d-facts" right={building ? <Chip size="small" label={t('mesh3d.building')} data-testid="mesh3d-building" /> : undefined}>
    {fact('cells', m ? thousands(m.cells) : '–')}
    {fact('unknowns', m?.unknowns ? thousands(m.unknowns) : '–')}
    {fact('gapRows', m?.gap_rows ?? '–')}
    {fact('sheet', m && layers ? thousands(m.cells / layers) : '–')}
    {fact('layers', layers ?? '–')}
    {!!thin?.asked && fact('thin', thin.across !== undefined ? t('mesh3d.thinAt', { n: Number(thin.across.toFixed(1)), at: Number((thin.at_mm ?? 0).toFixed(2)) }) : t('mesh3d.noThin'), !!thin.few)}
    {fact('memory', memory !== null ? `${memory} GB` : t('expected.noMemory'))}
  </Card>;
  const settings = <Card title={t('mesh3d.settings')} tip={t('mesh3d.settingsTip')} testId="mesh3d-settings" right={plan && !isStandardMesh(plan) ? <Tooltip title={t('mesh3d.standardTip')} arrow><Button size="small" variant="outlined" onClick={() => change(withStandardMesh(plan))} data-testid="mesh3d-standard" sx={{ textTransform: 'none' }}>{t('mesh3d.standard')}</Button></Tooltip> : undefined}>
    {rows && caps && <>
      {rows.choice('symmetry', ['sector_half', 'sector'], caps.symmetries)}
      {shown('element_order', caps) && rows.choice('element_order', [1, 2], caps.element_orders)}
      {rows.box('h_gap_mm', 'mm')}{rows.box('h_solid_mm', 'mm')}{shown('n_thin', caps) && rows.box('n_thin')}{rows.box('h_end_mm', 'mm')}
      {rows.several('slabs', ['h_stack_mm', 'h_winding_mm'], 'mm')}
      {rows.several('layers', ['layers_stack', 'layers_end', 'layers_air'])}
      {rows.several('air', ['air_radial', 'air_axial'], '× R')}
    </>}
    {unbuilt.length > 0 ? <GeometryWarningBanner warnings={unbuilt} refused /> : (error ?? planError) && <Alert severity="error" data-testid="mesh3d-error" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{error ?? planError}</Alert>}
    <Link component="button" type="button" underline="hover" onClick={() => openTab('static3d')} data-testid="mesh3d-to-run" sx={{ fontSize: 13, mt: 0.5 }}>{t('mesh3d.toRun')}</Link>
  </Card>;
  const picture = <Box sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
    <Box data-testid="mesh3d-toolbar" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, p: 0.75, borderBottom: '1px solid', borderColor: 'divider' }}>
      <ToggleButtonGroup size="small" value={SHOW.filter((k) => look[k])} onChange={(_, v: string[]) => setLook({ ...look, ...Object.fromEntries(SHOW.map((k) => [k, v.includes(k)])) })} aria-label={t('toolbar.show')}>
        {SHOW.map((k) => <ToggleButton key={k} value={k} sx={{ px: 1, py: 0.25, fontSize: 13, textTransform: 'none' }}>{t(`toolbar.${k}`)}</ToggleButton>)}
      </ToggleButtonGroup>
      <Button size="small" variant={inHand ? 'contained' : 'outlined'} disabled={!mesh || (!inHand && !pictureSection(list, reach, gapR))} onClick={takeSection} data-testid="mesh3d-section-button" sx={{ textTransform: 'none' }}>{t('section.button')}</Button>
      <Button size="small" variant="outlined" disabled={!mesh || !info} onClick={showGap} data-testid="mesh3d-gap" sx={{ textTransform: 'none' }}>{t('mesh3d.showGap')}</Button>
      <Select size="small" value={look.whole ? 'whole' : 'solved'} onChange={(e) => setLook({ ...look, whole: e.target.value === 'whole' })} inputProps={{ 'aria-label': t('toolbar.extent') }}><MenuItem value="whole">{t('toolbar.whole')}</MenuItem><MenuItem value="solved">{t('toolbar.solved')}</MenuItem></Select>
    </Box>
    {viewError && <Alert severity="error" sx={{ m: 0.75 }}>{viewError}</Alert>}
    <Box sx={{ position: 'relative', height: narrow ? '62vh' : 'clamp(460px, 70vh, 900px)' }}>
      <FieldVolumeViewer ref={viewer} sourceKey={`${plan?.inputs.die ?? ''}/${plan?.inputs.config ?? ''}`} mesh={mesh} coil={coil} fields={NO_FIELDS} fieldsKey="" quantity={NO_FIELD} smooth={false} whole={look.whole} bodies={look.surfaces} look="solid" faces={look.sections} air={look.air}
        arrows={false} lines={false} meshLines={look.mesh} sections={look.sections ? list : []} arrowStep={reach.r / 20} lineRadius={gapR} scale={null} log={false} unit="" title={title} colours={colours} tree={tree} treeTitle={t('parts')} partName={partName}
        noValueText="" contextLostText={t('contextLost')} handle={handle} onHandle={(sid, normal, pos) => setSections(list.map((s) => (s.id === sid && s.kind === 'free' ? { ...s, normal, pos } : s)))} onInfo={setInfo} onError={setViewError} />
      {!narrow && picSection}
      {(building || (!!id && !mesh && !viewError)) && <Box sx={{ position: 'absolute', left: 0, right: 0, bottom: 10, textAlign: 'center', pointerEvents: 'none' }}><Chip size="small" label={t(building ? 'mesh3d.building' : 'mesh3d.loading')} /></Box>}
    </Box>
    {narrow && picSection}
  </Box>;
  const cuts = <Box sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}><Run3DSections list={list} reach={reach} gapR={gapR} handle={handle} onHandle={setHandle} onChange={(l) => setSections(l)} /></Box>;
  const column = { display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 } as const;
  return <Box data-testid="mesh3d-page" sx={{ ...column, p: { xs: 0.75, sm: 1 }, overflow: 'auto', height: '100%', '& > *': { flexShrink: 0 } }}>
    <Box sx={{ display: 'grid', gap: 1, alignItems: 'start', gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(290px, 320px) minmax(0, 1fr)' }}>
      {/* on a phone the picture comes first, its numbers and settings under it */}
      <Box sx={{ ...column, order: narrow ? 3 : 0 }}>{narrow ? <>{facts}{settings}</> : <>{settings}{facts}</>}</Box>
      <Box sx={{ ...column, order: 1 }}>{picture}{cuts}</Box>
    </Box>
  </Box>;
};
export default Mesh3DPage;
