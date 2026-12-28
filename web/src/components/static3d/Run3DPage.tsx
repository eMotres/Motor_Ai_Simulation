/**
 * Main tab "3D" > Simulation: the field of the motor in work, solved in 3-D.
 *
 * Every value that has a home in 2-D (motor, point, temperatures, materials) is shown read-only with a link to that home; this page owns the settings that exist in 3-D
 * only, the start button and the picture.  The server decides what a run would be (POST /runs/plan): what is missing, how long it takes, which stored runs no longer
 * belong to the motor in work.  Nothing on this page has an example value.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Link, MenuItem, Select, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import LinkIcon from '@mui/icons-material/Link';
import { useTranslation } from 'react-i18next';
import { useUIStore } from '../../stores/uiStore';
import { PART_COLORS } from '../../lib/partColors';
import { bool, oneOf, shape } from '../../lib/viewMemory';
import { useRememberedView } from '../../lib/useRememberedView';
import { dropLinkedRun, linkedRunOf } from '../../lib/linkedMotor';
import { useNarrow } from '../common/useNarrow';
import { fetchDesignation } from '../common/MotorDesignation';
import { evenSteps } from '../../lib/fieldSteps';
import { FieldVolumeViewer, fmtSI, sceneNameOf, type FieldVolumeHandle, type FieldVolumeViewerProps, type FlatMap, type MeshInfo, type SectionDef } from '../../modules/viewer3d';
import { cancelRun, deleteRun, fetchCoil, fetchFieldBlock, fetchPlan, fetchProgress, fetchRun, fetchVolume, mark2d, RequestError, startRun } from './run3dApi';
import { ARROWS_PER_RADIUS, canShow, DENSITIES, endFace, fieldsNeeded, fmt, linkedRow, partGroups, ofOtherPoint, pickRun, problemText, QUANTITIES, pictureSection, placeOf, quantityOf, sectionsAt, MAGNET_LIMIT_PCT, turnedInto, windingMissing, readSections, startSections, when, type Density, type Plan, type Progress, type RunDoc, type RunRow, type Settings } from './run3dModel';
import Run3DSettings from './Run3DSettings';
import Run3DSections, { PictureSection, UnrolledMap } from './Run3DSections';
import { LossCard, Run3DCurves, Run3DFacts, Run3DFigures } from './Run3DTables';
import { Card, useChangeWords } from './run3dUi';

const fmtPlace = (v: number): string => (Math.abs(v) >= 10000 ? fmtSI(v) : fmt(v));

interface Look { surfaces: boolean; sections: boolean; arrows: boolean; lines: boolean; mesh: boolean; air: boolean; whole: boolean; smooth: boolean; log: boolean }
const LOOK: Look = { surfaces: true, sections: true, arrows: false, lines: false, mesh: false, air: false, whole: true, smooth: true, log: false };
const readLook = shape<Look>({ surfaces: bool, sections: bool, arrows: bool, lines: bool, mesh: bool, air: bool, whole: bool, smooth: bool, log: bool });
const COLOURS: Record<string, string> = { stator: PART_COLORS.statorIron, rotor: PART_COLORS.rotorIron, magnet: PART_COLORS.magnetS, shaft: PART_COLORS.shaft, sleeve: PART_COLORS.sleeve, coil: PART_COLORS.copper, housing: '#94a3b8', air: '#e5e7eb', other: '#94a3b8' };
/** the fields of the winding whose end turns are calculated for one coil only */
const ONE_COIL = ['coil_J', 'coil_J_eddy', 'coil_p'];
const NO_FIELDS: Record<string, ArrayBuffer> = {};            // one object: a new one in every drawing would ask for the picture again and again
const words = (e: unknown): string => (e instanceof Error ? e.message : String(e));
const refusal = (t: Parameters<typeof problemText>[0], e: unknown): string => (e instanceof RequestError && e.problems.length ? e.problems.map((p) => problemText(t, p)).join('; ') : words(e));
const busyNow = (p: Progress | null): boolean => p?.status === 'queued' || p?.status === 'running';

const Run3DPage: React.FC = () => {
  const { t, i18n } = useTranslation('field3d');
  const narrow = useNarrow(), openTab = useUIStore((s) => s.setActiveTab);
  // ── what a run would be ──
  const [preset, setPreset] = useRememberedView<'quick' | 'final'>('static3d.run.preset', 'quick', oneOf(['quick', 'final'] as const));
  const [settings, setSettings] = useState<Settings | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null), [planError, setPlanError] = useState<string | null>(null);
  const planSeq = useRef(0), asked2d = useRef('');
  const reload = useCallback(() => {
    const n = ++planSeq.current; asked2d.current = mark2d();
    fetchPlan(preset, settings).then((p) => { if (n === planSeq.current) { setPlan(p); setPlanError(null); } }).catch((e: unknown) => { if (n === planSeq.current) setPlanError(refusal(t, e)); });
  }, [preset, settings, t]);
  useEffect(() => { reload(); }, [reload]);
  // the 2-D side changes under this page too: the point menu in the header, a run that writes its point back, another window
  useEffect(() => { const id = window.setInterval(() => { if (document.visibilityState === 'visible' && mark2d() !== asked2d.current) reload(); }, 1000); return () => window.clearInterval(id); }, [reload]);

  // the motor by its standard designation, as in the header; the stored names when it has none
  const die = plan?.inputs.die ?? '', config = plan?.inputs.config ?? '', [named, setNamed] = useState<{ of: string; is: string | null }>({ of: '', is: null });
  useEffect(() => { let live = true; if (die && config) void fetchDesignation(die, config).then((a) => { if (live) setNamed({ of: `${die}\n${config}`, is: a?.complete && a.designation ? (a.built?.designation ?? a.designation) : null }); }); return () => { live = false; }; }, [die, config]);
  const title = (named.of === `${die}\n${config}` ? named.is : null) ?? [die, config].filter(Boolean).join(' ');

  // ── the run in work ──
  const [progress, setProgress] = useState<Progress | null>(null), [starting, setStarting] = useState(false), [runError, setRunError] = useState<string | null>(null);
  // a run is chosen for the point that is in work on the 2-D side: with another point there, the page goes to that point's own run
  const text200 = (raw: unknown): string | null => (typeof raw === 'string' && raw.length < 200 ? raw : null), duty = plan?.inputs.duty ?? '', dutyNow = useRef(duty); dutyNow.current = duty;
  const [wantedId, setWantedId] = useRememberedView<string | null>('static3d.run.id', null, text200), [wantedFor, setWantedFor] = useRememberedView<string | null>('static3d.run.for', null, text200);
  const setWanted = useCallback((id: string) => { setWantedId(id); setWantedFor(dutyNow.current); }, [setWantedId, setWantedFor]), wanted = wantedFor === duty ? wantedId : null;
  const busy = busyNow(progress) ? progress : null, busyId = busy?.run_id ?? '';
  useEffect(() => { fetchProgress().then((p) => { if (busyNow(p)) setProgress(p); }).catch(() => undefined); }, []);
  useEffect(() => {
    if (!busyId) return undefined; let live = true;
    const id = window.setInterval(() => { fetchProgress(busyId).then((p) => {
      if (!live) return; setProgress(p); if (busyNow(p)) return;
      if (p.status === 'done') setWanted(p.run_id); if (p.status === 'error') setRunError(p.error); if (p.status === 'unknown') setRunError(t('progress.lost'));
      reload();
    }).catch(() => undefined); }, 1500);
    return () => { live = false; window.clearInterval(id); };
  }, [busyId, reload, setWanted, t]);
  const start = useCallback(() => {
    setStarting(true); setRunError(null);
    startRun(preset, settings).then(({ run_id }) => fetchProgress(run_id)).then(setProgress).catch((e: unknown) => { setRunError(refusal(t, e)); reload(); }).finally(() => setStarting(false));
  }, [preset, settings, reload, t]);
  const cancel = useCallback(() => { if (busyId) cancelRun(busyId).catch((e: unknown) => setRunError(words(e))); }, [busyId]);

  // a link that names a run: looked up in the list of its own motor, once that motor is the one in work
  const [linkSays, setLinkSays] = useState<'missing' | 'copied' | null>(null);
  useEffect(() => {
    const id = plan ? linkedRunOf(plan.inputs.die ?? '', plan.inputs.config ?? '') : null; if (!plan || !id) return;
    dropLinkedRun(); const found = linkedRow(plan.runs, id); if (found) setWanted(found.run_id); else setLinkSays('missing');
  }, [plan, setWanted]);
  const [linkText, setLinkText] = useState<string | null>(null);         // shown to copy by hand where the browser refuses the clipboard
  const copyLink = (r: RunRow): void => { const full = `${window.location.origin}${r.link ?? ''}`; void (async () => { try { await navigator.clipboard.writeText(full); setLinkSays('copied'); } catch { setLinkText(full); } })(); };

  // ── the run on the screen ──
  const rows = useMemo(() => plan?.runs ?? [], [plan]), shownId = pickRun(rows, wanted, duty), row = rows.find((r) => r.run_id === shownId) ?? null;
  const [doc, setDoc] = useState<RunDoc | null>(null), [mesh, setMesh] = useState<ArrayBuffer | null>(null), [coil, setCoil] = useState<ArrayBuffer | null>(null);
  const [state, setState] = useState(0), [viewError, setViewError] = useState<string | null>(null), [loading, setLoading] = useState(false), [info, setInfo] = useState<MeshInfo | null>(null);
  const [blocks, setBlocks] = useState<{ key: string; got: Record<string, ArrayBuffer> }>({ key: '', got: {} });
  useEffect(() => {
    setDoc(null); setMesh(null); setCoil(null); setInfo(null); setState(0); setViewError(null); setBlocks({ key: '', got: {} });
    if (!shownId) return undefined;
    const stop = new AbortController(); setLoading(true);
    void (async () => {
      try {
        const d = await fetchRun(shownId); if (stop.signal.aborted) return; setDoc(d); setState(Math.max(0, d.states.findIndex((s) => s.fields.length > 0)));
        const [m, c] = await Promise.all([fetchVolume(shownId, stop.signal), d.has_coil ? fetchCoil(shownId, stop.signal) : null]); if (stop.signal.aborted) return; setCoil(c); setMesh(m);
      } catch (e) { if (!stop.signal.aborted) setViewError(words(e)); } finally { if (!stop.signal.aborted) setLoading(false); }
    })();
    return () => stop.abort();
  }, [shownId]);

  // ── the picture ──
  const [look, setLook] = useRememberedView<Look>('static3d.run.look', LOOK, (raw) => ({ ...LOOK, ...(readLook(raw) ?? {}) }));
  const [density, setDensity] = useRememberedView<Density>('static3d.run.arrows', 'medium', oneOf(DENSITIES));
  const [quantity, setQuantity] = useRememberedView<string>('static3d.run.quantity', 'Bmag', oneOf(QUANTITIES.map((q) => q.id)));
  const [sections, setSections] = useRememberedView<SectionDef[] | null>('static3d.run.sections', null, readSections);
  const [fixed, setFixed] = useState<{ min: number; max: number } | null>(null), [auto, setAuto] = useState<{ min: number; max: number } | null>(null);
  const [handle, setHandle] = useState<string | null>(null), [maps, setMaps] = useState<Readonly<Record<string, FlatMap>>>({});
  const viewer = useRef<FieldVolumeHandle>(null), [ends, setEnds] = useState<Parameters<NonNullable<FieldVolumeViewerProps['onRange']>>[0]>(null), [shownAt, setShownAt] = useState('');
  const beforeFace = useRef<{ list: SectionDef[]; look: Look } | null>(null);
  const [moving, setMoving] = useRememberedView<string | null>('static3d.run.moving', null, (raw) => (typeof raw === 'string' && raw.length < 20 ? raw : null));       // the section with its slider in the picture
  const have = useMemo(() => doc?.states[state]?.fields ?? [], [doc, state]), q = !doc || canShow(quantityOf(quantity), have) ? quantityOf(quantity) : quantityOf('Bmag');
  const key = `${shownId ?? ''}#${state}`, need = fieldsNeeded(q.id, have, look.arrows, look.lines).join(',');
  useEffect(() => {
    if (!shownId || !doc || !need) return undefined; const stop = new AbortController();
    void (async () => { for (const name of need.split(',')) {
      if (blocks.key === key && blocks.got[name]) continue;
      try { const b = await fetchFieldBlock(shownId, state, name, stop.signal); if (stop.signal.aborted) return; setBlocks((old) => ({ key, got: { ...(old.key === key ? old.got : {}), [name]: b } })); } catch (e) { if (!stop.signal.aborted) setViewError(words(e)); return; }
    } })();
    return () => stop.abort();
  }, [shownId, doc, need, key]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setFixed(null); }, [q.id]);
  const reach = useMemo(() => (info ? info.extent : { r: (plan?.machine.od_mm ?? 40) / 2, z0: -(plan?.machine.stack_mm ?? 10) / 2, z1: (plan?.machine.stack_mm ?? 10) / 2 }), [info, plan]);
  const gapR = Number((plan?.machine.gap_radius_mm ?? reach.r * 0.6).toFixed(2));
  const list = useMemo(() => sections ?? startSections(reach, gapR), [sections, reach, gapR]);
  const inHand = look.sections ? list.find((s) => s.id === moving && s.on) ?? null : null;
  const takeSection = (): void => {
    if (inHand) { setSections(list.map((s) => (s === inHand ? { ...s, on: false } : s))); setMoving(null); return; }
    const got = pictureSection(list, reach, gapR); if (!got) return; setSections(got.list); setMoving(got.id); setLook({ ...look, sections: true });
  };
  // the place with the weakest or the largest value, and the button that goes there
  const place = useMemo(() => (mesh ? placeOf(q, ends) : null), [mesh, q, ends]), steps = useMemo(() => (q.steps && fixed ? evenSteps(q.steps, fixed.min, fixed.max) : q.steps ?? null), [q, fixed]);
  const mark = useMemo(() => (shownAt && place && shownAt === `${key} ${q.id}` ? { p: place.p, r: reach.r * 0.02 } : null), [shownAt, place, key, q.id, reach.r]);
  const lost = Object.values(doc?.tables ?? {}).flat().find((r) => r.key === 'magnet_lost_pct')?.value ?? null;
  const showPlace = (): void => {
    if (!place) return; const got = sectionsAt(list, place.p, reach, gapR);
    setHandle(null); setSections(got.list); setMoving(got.id); setLook({ ...look, sections: true, surfaces: true }); setShownAt(`${key} ${q.id}`); viewer.current?.closeUp(place.p, reach.r * 0.13);
  };
  const missing = doc ? windingMissing(q, have, !!coil) : null;
  const regions = useMemo(() => (info?.regions ?? doc?.regions ?? []) as RunDoc['regions'], [info, doc]);
  const partName = useCallback((id: number): string => { const r = regions.find((x) => x.id === id); if (!r) return ''; const n = /_(\d+)$/.exec(r.name)?.[1]; return `${t(`part.${r.kind}`, { defaultValue: r.name })}${r.phase ? ` ${r.phase}` : n !== undefined ? ` ${Number(n) + 1}` : ''}`; }, [regions, t]);
  const colours = useMemo(() => Object.fromEntries(regions.map((r) => [r.id, r.kind === 'coil' && r.phase ? PART_COLORS.copperPhases['ABC'.indexOf(r.phase)] ?? PART_COLORS.copper : COLOURS[r.kind] ?? COLOURS.other])), [regions]);
  const tree = useMemo<FieldVolumeViewerProps['tree']>(() => partGroups(regions).map((g) => ({ key: g.kind, label: t(`group.${g.kind}`), colour: COLOURS[g.kind], sceneNames: g.parts.length === 1 ? [sceneNameOf(g.parts[0].id)] : undefined,
    children: g.parts.length > 1 ? g.parts.map((p) => ({ key: `${g.kind}:${p.id}`, label: partName(p.id), colour: colours[p.id], sceneNames: [sceneNameOf(p.id)] })) : undefined })), [regions, colours, partName, t]);
  const name = t(`quantity.${q.id}`), scale = fixed ?? auto;
  const save = useCallback(async () => {
    const s = doc?.states[state], b = await viewer.current?.picture([`${name}, ${q.unit}`, doc ? `${when(doc.finished_utc, i18n.language)}, ${t(`choice.solve_type.${doc.solve_type}`)}, ${t('toolbar.angle')} ${fmt(s?.theta_deg ?? 0)}°` : '']); if (!b) return;
    const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = `${[title, q.id, shownId].filter(Boolean).join('_').replace(/[^A-Za-z0-9._-]+/g, '_')}.png`; a.click(); window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }, [doc, state, name, q, title, shownId, t, i18n.language]);

  // ── words for what changed ──
  const { say, list: changeList } = useChangeWords();
  const changes = row?.changes ?? [], changeText = changeList(changes);
  const [asked, setAsked] = useState<RunRow | null>(null);
  const remove = (): void => { const r = asked; setAsked(null); if (r) deleteRun(r.run_id).then(reload).catch((e: unknown) => setRunError(words(e))); };

  const I = plan?.inputs, M = I?.materials ?? {}, link = (tab: 'geometry' | 'simulation' | 'materials'): React.ReactNode => <Link component="button" type="button" underline="hover" onClick={() => openTab(tab)} sx={{ fontSize: 13, ml: 0.5 }}>{t(`link.${tab}`)}</Link>;
  const fact = (label: string, value: React.ReactNode, to?: React.ReactNode): React.ReactNode => <Box key={label} sx={{ borderLeft: '1px solid', borderColor: 'divider', px: 1.25, minWidth: 0 }}><Box sx={{ fontSize: 12, color: 'text.secondary' }}>{label}</Box><Box sx={{ fontSize: 13.5, fontWeight: 700 }}>{value}{to}</Box></Box>;
  const given = (v: number | undefined, unit: string, digits = 4): string => (v === undefined ? t('notSet') : `${fmt(v, digits)}${unit}`);
  const top = <Box data-testid="run3d-from2d" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', rowGap: 0.75, bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, px: 1.25, py: 0.75 }}>
    <Tooltip title={t('from2d.tip')} arrow><Typography sx={{ fontSize: 13, fontWeight: 700, color: 'text.secondary', mr: 1.5 }}>{t('from2d.title')}</Typography></Tooltip>
    {I && <>
      {fact(t('from2d.motor'), title || t('from2d.unnamed'), link('geometry'))}{fact(t('from2d.point'), I.duty || '–')}
      {I.winding_A_rms === undefined ? fact(t('from2d.current'), given(I.current_A_rms, ' A')) : fact(t('from2d.currentOfLead'), `${given(I.current_A_rms, ' A')}, ${t('from2d.inEachWinding', { value: given(I.winding_A_rms, ' A') })}`)}{fact(t('from2d.gamma'), given(I.gamma_deg, '°'))}{fact(t('from2d.speed'), I.rpm === undefined ? t('notSet') : `${Math.round(I.rpm)} rpm`, link('simulation'))}
      {fact(t('from2d.mode'), t(`motorMode.${I.mode === 'generator' ? 'generator' : 'motor'}`))}
      {fact(t('from2d.temps'), `${I.coil_temp_c ?? '–'} / ${I.magnet_temp_c ?? t('from2d.cardTemp')}${I.magnet_temp_c === undefined ? '' : ' °C'}`)}
      {fact(t('from2d.iron'), M.stator_core === M.rotor_core ? M.stator_core ?? t('notSet') : `${M.stator_core ?? t('notSet')} / ${M.rotor_core ?? t('notSet')}`)}{fact(t('from2d.magnet'), M.magnet ?? t('notSet'))}{fact(t('from2d.shaft'), M.shaft ?? t('notSet'), link('materials'))}
      {fact(t('from2d.winding'), `${I.connection ?? '–'}, ${t(`star.${I.star_delta === 'delta' ? 'delta' : 'star'}`)}${I.layout ? `, ${t('from2d.typedLayout')}` : ''}`, link('simulation'))}
    </>}
  </Box>;
  const runsCard = <Card title={t('runs.title')} testId="run3d-runs">
    {linkSays && <Alert severity={linkSays === 'missing' ? 'warning' : 'success'} onClose={() => setLinkSays(null)} data-testid="run3d-link-says" sx={{ fontSize: 13, mb: 0.5 }}>{t(`runs.link.${linkSays}`)}</Alert>}
    {rows.length === 0 && <Box sx={{ fontSize: 13 }}>{plan ? t('runs.none') : ''}</Box>}
    {rows.map((r) => { const other = ofOtherPoint(r, duty), old = !other && !!r.changes?.length; return <Box key={r.run_id} sx={{ display: 'flex', alignItems: 'center', borderTop: '1px solid', borderColor: 'divider', bgcolor: r.run_id === shownId ? 'action.selected' : undefined }}>
      <Box component="button" type="button" aria-pressed={r.run_id === shownId} data-run={r.run_id} onClick={() => setWanted(r.run_id)} sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: 1, border: 0, bgcolor: 'transparent', color: 'inherit', font: 'inherit', fontSize: 13, textAlign: 'left', py: 0.75, px: 0.5, cursor: 'pointer' }}>
        <Box sx={{ flex: 1, minWidth: 0 }}>{when(r.finished_utc ?? r.created_utc, i18n.language)}<br />{r.older ? t('runs.older') : t(`preset.${r.preset}`, { defaultValue: r.preset })}, {t(`short.${r.solve_type}`, { defaultValue: r.solve_type })}{r.ran_by && <><br /><Box component="span" title={t('runs.ranBy')} data-testid="run3d-by" sx={{ overflowWrap: 'anywhere' }}>{r.ran_by}</Box></>}</Box>
        {r.converged === false && <Chip size="small" color="error" label={t('runs.notConverged')} />}
        <Tooltip title={old || other ? (r.changes ?? []).map(say).join(', ') : ''} arrow><Box component="span" sx={{ fontWeight: 700, color: other ? 'text.secondary' : old ? 'warning.dark' : 'success.dark' }}>{other ? r.duty : t(old ? 'runs.outdated' : 'runs.current')}</Box></Tooltip>
      </Box>
      {!!r.link && <Tooltip title={t('runs.copyLink')} arrow><IconButton size="small" aria-label={t('runs.copyLink')} data-testid="run3d-copy-link" onClick={() => copyLink(r)}><LinkIcon sx={{ fontSize: 18 }} /></IconButton></Tooltip>}
      {!r.older && !r.ran_by && <IconButton size="small" aria-label={t('runs.delete')} onClick={() => setAsked(r)}><DeleteOutlineIcon sx={{ fontSize: 18 }} /></IconButton>}
    </Box>; })}
  </Card>;

  const toggles = (['surfaces', 'sections', 'mesh', 'air', 'arrows', 'lines'] as const);
  const [lo, hi] = [scale ? fmt(scale.min) : '', scale ? fmt(scale.max) : ''];
  const bound = (k: 'min' | 'max', shown: string): React.ReactNode => <TextField key={`${k}${shown}`} size="small" defaultValue={shown} disabled={!scale || !fixed} slotProps={{ htmlInput: { 'aria-label': t(`toolbar.${k}`), inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width: 70 }}
    onBlur={(e) => { const v = Number(e.target.value.trim().replace(',', '.')); if (fixed && Number.isFinite(v) && (k === 'min' ? v < fixed.max : v > fixed.min)) setFixed({ ...fixed, [k]: v }); else e.target.value = shown; }} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />;
  const flats = list.filter((s) => s.kind === 'cylinder' && s.on && s.flat && !s.cut && maps[s.id]?.w > 0);
  // over the picture; on a phone under it, where it does not cover the scale
  const picSection = inHand && mesh && <PictureSection under={narrow} s={inHand} reach={reach} gapR={gapR} onChange={(n) => setSections(list.map((s) => (s.id === n.id ? n : s)))} onKind={(k) => { const n = turnedInto(inHand, k, reach, gapR); setSections(list.map((s) => (s.id === n.id ? n : s))); setHandle(k === 'free' ? n.id : null); }} onClose={takeSection} />;
  const centre = <Box sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
    <Box data-testid="run3d-toolbar" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, p: 0.75, borderBottom: '1px solid', borderColor: 'divider' }}>
      <Select size="small" value={q.id} onChange={(e) => setQuantity(e.target.value)} inputProps={{ 'aria-label': t('toolbar.quantity') }} sx={{ minWidth: 170 }}>
        {QUANTITIES.map((x) => { const got = canShow(x, have); return <MenuItem key={x.id} value={x.id} disabled={!got}>{t(`quantity.${x.id}`)}{got || !doc ? '' : ` (${t('notCalculated')})`}</MenuItem>; })}
      </Select>
      <ToggleButtonGroup size="small" value={toggles.filter((k) => look[k])} onChange={(_, v: string[]) => setLook({ ...look, ...Object.fromEntries(toggles.map((k) => [k, v.includes(k)])) })} aria-label={t('toolbar.show')}>
        {toggles.map((k) => <ToggleButton key={k} value={k} sx={{ px: 1, py: 0.25, fontSize: 13, textTransform: 'none' }}>{t(`toolbar.${k}`)}</ToggleButton>)}
      </ToggleButtonGroup>
      <Button size="small" variant={inHand ? 'contained' : 'outlined'} disabled={!mesh || (!inHand && !pictureSection(list, reach, gapR))} onClick={takeSection} data-testid="run3d-section-button" sx={{ textTransform: 'none' }}>{t('section.button')}</Button>
      {look.arrows && <Tooltip title={t('toolbar.arrowsTip')} arrow><Select size="small" value={density} onChange={(e) => setDensity(e.target.value as Density)} inputProps={{ 'aria-label': t('toolbar.density') }} data-testid="run3d-density">{DENSITIES.map((d) => <MenuItem key={d} value={d}>{t(`toolbar.arrowsStep.${d}`)}</MenuItem>)}</Select></Tooltip>}
      <Select size="small" value={fixed ? 'fixed' : look.log && !q.signed && !q.steps ? 'log' : 'auto'} onChange={(e) => { const v = e.target.value; setFixed(v === 'fixed' && auto ? { ...auto } : null); setLook({ ...look, log: v === 'log' }); }} inputProps={{ 'aria-label': t('toolbar.scale') }}>
        <MenuItem value="auto">{t('toolbar.auto')}</MenuItem><MenuItem value="log" disabled={q.signed || !!q.steps}>{t('toolbar.log')}</MenuItem><MenuItem value="fixed" disabled={!auto}>{t('toolbar.fixed')}</MenuItem>
      </Select>
      {fixed && <>{bound('min', lo)}<span>…</span>{bound('max', hi)}<Typography sx={{ fontSize: 13 }}>{q.unit}</Typography></>}
      {doc && doc.states.filter((s) => s.fields.length > 0).length > 1 && <Select size="small" value={String(state)} onChange={(e) => setState(Number(e.target.value))} inputProps={{ 'aria-label': t('toolbar.angle') }}>{doc.states.map((s, i) => <MenuItem key={i} value={String(i)} disabled={!s.fields.length}>{t('toolbar.angle')} {fmt(s.theta_deg)}°</MenuItem>)}</Select>}
      <Select size="small" value={look.whole ? 'whole' : 'solved'} onChange={(e) => setLook({ ...look, whole: e.target.value === 'whole' })} inputProps={{ 'aria-label': t('toolbar.extent') }}><MenuItem value="whole">{t('toolbar.whole')}</MenuItem><MenuItem value="solved">{t('toolbar.solved')}</MenuItem></Select>
      <Select size="small" value={look.smooth && !q.steps ? 'smooth' : 'cells'} disabled={!!q.steps} onChange={(e) => setLook({ ...look, smooth: e.target.value === 'smooth' })} inputProps={{ 'aria-label': t('toolbar.values') }}><MenuItem value="smooth">{t('toolbar.smooth')}</MenuItem><MenuItem value="cells">{t('toolbar.cells')}</MenuItem></Select>
      <Button size="small" variant="outlined" disabled={!mesh} onClick={() => void save()} sx={{ textTransform: 'none' }}>{t('toolbar.picture')}</Button>
    </Box>
    {viewError && <Alert severity="error" sx={{ m: 0.75 }}>{viewError}</Alert>}
    {missing && <Alert severity="info" data-testid="run3d-winding-missing" sx={{ m: 0.75, py: 0, alignItems: 'center' }} action={missing === 'old' ? <Button size="small" variant="outlined" disabled={!!busy || starting || !plan || plan.problems.length > 0} onClick={start}>{t('again')}</Button> : undefined}>{t(`winding.${missing}`)}</Alert>}
    {!missing && have.includes('coil_J_eddy') && ONE_COIL.includes(q.q.coil ?? q.q.field) && <Typography data-testid="run3d-one-coil" sx={{ fontSize: 13, color: 'text.secondary', px: 1, pb: 0.5 }}>{t('winding.oneCoil')}</Typography>}
    {place && <Box data-testid="run3d-place" sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1.5, rowGap: 0.25, px: 1, py: 0.5, fontSize: 13 }}>
      <Tooltip title={t(`place.${q.steps ? 'weakestTip' : 'largestTip'}`)} arrow><span>{t(`place.${q.steps ? 'weakest' : 'largest'}`)} <b>{fmtPlace(place.value)} {q.unit}</b>{q.steps ? '' : `, ${partName(place.part)}`}</span></Tooltip>
      <span>r {Math.hypot(place.p[0], place.p[1]).toFixed(2)} mm, {((Math.atan2(place.p[1], place.p[0]) * 180 / Math.PI + 360) % 360).toFixed(1)}°, z {place.p[2].toFixed(2)} mm</span>
      {q.steps && lost !== null && <Tooltip title={t('place.lostTip')} arrow><span>{t('place.lost')} <Box component="b" sx={{ color: lost > MAGNET_LIMIT_PCT ? 'warning.main' : undefined }}>{fmt(lost)} %</Box> {t('place.limit', { pct: MAGNET_LIMIT_PCT })}</span></Tooltip>}
      <Button size="small" variant="outlined" onClick={showPlace} data-testid="run3d-show-place" sx={{ textTransform: 'none', py: 0 }}>{t('place.show')}</Button>
    </Box>}
    <Box sx={{ position: 'relative', height: narrow ? '68vh' : 'clamp(420px, 62vh, 820px)' }}>
      {shownId ? <FieldVolumeViewer ref={viewer} sourceKey={shownId} mesh={mesh} coil={coil} fields={blocks.key === key ? blocks.got : NO_FIELDS} fieldsKey={key} quantity={q.q} smooth={look.smooth && !q.steps} whole={look.whole} bodies={look.surfaces} look="solid" faces={look.sections} air={look.air}
        arrows={look.arrows} lines={look.lines} meshLines={look.mesh} sections={look.sections ? list : []} arrowStep={reach.r / ARROWS_PER_RADIUS[density]} lineRadius={gapR} scale={fixed} steps={steps} mark={mark} log={look.log && !q.signed && !q.steps} unit={q.unit} title={[title, plan?.inputs.duty].filter(Boolean).join(', ')} colours={colours} tree={tree} treeTitle={t('parts')} partName={partName}
        noValueText={t('noValue')} restText={t('scale.rest')} coilText={t('scale.coil')} contextLostText={t('contextLost')} handle={handle} onHandle={(id, normal, pos) => setSections(list.map((s) => (s.id === id && s.kind === 'free' ? { ...s, normal, pos } : s)))} onInfo={setInfo} onRange={(r, s) => { setEnds(r); if (!fixed) setAuto(s); }} onMaps={setMaps} onError={(e) => setViewError(e)} />
        : <Box sx={{ display: 'grid', placeItems: 'center', height: '100%', p: 2 }}><Typography sx={{ fontSize: 14, textAlign: 'center' }}>{plan ? t('noRun') : ''}</Typography></Box>}
      {!narrow && picSection}
      {loading && <Box sx={{ position: 'absolute', left: 0, right: 0, bottom: 10, textAlign: 'center', pointerEvents: 'none' }}><Chip size="small" label={t('loading')} /></Box>}
    </Box>
    {narrow && picSection}
  </Box>;
  const cuts = shownId && <Box sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, p: 1.25, minWidth: 0 }}>
    <Run3DSections list={list} reach={reach} gapR={gapR} handle={handle} onHandle={setHandle} onChange={(l) => setSections(l)}
      onEndFace={(side) => { setHandle(null);
        // off: the sections and the switches as they were before the end face was asked for
        if (!side) { const b = beforeFace.current; beforeFace.current = null; setSections(b?.list ?? list.filter((s) => s.id !== 'face')); if (b) setLook(b.look); setFixed(null); viewer.current?.start(); return; }
        if (!list.some((s) => s.id === 'face')) beforeFace.current = { list, look };
        setSections(endFace(list, side, info?.stack ?? [reach.z0, reach.z1], reach.r)); setLook({ ...look, sections: true, arrows: true, whole: true, log: true }); setFixed(null); viewer.current?.view(side === 'front' ? 'top' : 'bottom'); }} />
    {look.sections && flats.map((s) => <UnrolledMap key={s.id} map={maps[s.id]} radius={s.kind === 'cylinder' ? s.pos : 0} name={name} unit={q.unit} scale={scale} log={look.log && !q.signed && !q.steps} steps={steps} partName={partName} />)}
  </Box>;
  const foreign = !!busy && ((busy.die ?? '') !== die || (busy.config ?? '') !== config);
  const left = <><Run3DSettings plan={plan} preset={plan?.preset ?? preset} busy={busy} foreign={foreign} starting={starting} error={runError ?? planError} onPreset={(p) => { setSettings(null); setPreset(p); }} onChange={setSettings} onStart={start} onCancel={cancel} />{runsCard}<Run3DFacts run={doc} /></>;
  const column = { display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 } as const;
  return <Box data-testid="run3d-page" sx={{ ...column, p: { xs: 0.75, sm: 1 }, overflow: 'auto', height: '100%', '& > *': { flexShrink: 0 } }}>
    {top}
    {row && ofOtherPoint(row, duty) ? <Alert severity="info" data-testid="run3d-other-point" sx={{ py: 0, alignItems: 'center' }} action={<Button size="small" variant="contained" disabled={!!busy || starting || !plan || plan.problems.length > 0} onClick={start}>{t('runPoint', { point: duty })}</Button>}>{t('otherPoint', { run: row.duty, now: duty })}</Alert>
      : row && changes.length > 0 && <Alert severity="warning" data-testid="run3d-outdated" sx={{ py: 0, alignItems: 'center' }} action={<Button size="small" variant="contained" disabled={!!busy || starting || !plan || plan.problems.length > 0} onClick={start}>{t('again')}</Button>}>{t('outdated', { changes: changeText })}</Alert>}
    <Box sx={{ display: 'grid', gap: 1, alignItems: 'start', gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(290px, 320px) minmax(0, 1fr)' }}>
      {/* on a phone the picture comes first once there is a run; one tree with another order, so that turning the phone does not load the run again */}
      <Box sx={{ ...column, order: narrow && shownId ? 3 : 0 }}>{left}</Box>
      {/* the places of the 2-D page: every figure, then the picture beside a curve, the losses beside its harmonics; on a phone one column, the picture first */}
      <Box sx={{ ...column, order: 1 }}>
        <Box sx={{ order: narrow ? 1 : 0, minWidth: 0 }}><Run3DFigures run={doc} empty={!plan ? '' : !shownId ? t('noRun') : loading ? t('loading') : '–'} /></Box>
        <Box sx={{ display: narrow ? 'contents' : 'grid', gap: 1, gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)', gridTemplateAreas: '"field chart" "cuts cuts" "loss spectrum"' }}>
          <Box sx={{ gridArea: 'field', order: 0, minWidth: 0 }}>{centre}</Box>
          {cuts && <Box sx={{ gridArea: 'cuts', order: 0, minWidth: 0 }}>{cuts}</Box>}
          {doc && <Run3DCurves run={doc} />}
          {doc && <Box sx={{ gridArea: 'loss', order: 3, minWidth: 0, display: 'grid' }}><LossCard rows={doc.tables.losses} /></Box>}
        </Box>
      </Box>
    </Box>
    <Dialog open={linkText !== null} onClose={() => setLinkText(null)} fullWidth maxWidth="sm"><DialogTitle>{t('runs.copyLink')}</DialogTitle><DialogContent><TextField fullWidth value={linkText ?? ''} onFocus={(e) => e.target.select()} slotProps={{ htmlInput: { readOnly: true, 'aria-label': t('runs.copyLink') } }} /></DialogContent><DialogActions><Button onClick={() => setLinkText(null)}>{t('runs.close')}</Button></DialogActions></Dialog>
    <Dialog open={!!asked} onClose={() => setAsked(null)}><DialogTitle>{t('runs.deleteTitle')}</DialogTitle><DialogContent>{asked && t('runs.deleteText', { when: when(asked.finished_utc, i18n.language) })}</DialogContent><DialogActions><Button onClick={() => setAsked(null)}>{t('runs.keep')}</Button><Button color="error" onClick={remove}>{t('runs.delete')}</Button></DialogActions></Dialog>
  </Box>;
};
export default Run3DPage;
