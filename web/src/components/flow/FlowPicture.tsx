// The picture of a result: which layers, which quantity, the cuts.  The files of the result are loaded together; what is a cut, a surface or a line is read from their shape.
import React, { Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, Checkbox, FormControlLabel, LinearProgress, MenuItem, Select, TextField, ToggleButton, ToggleButtonGroup, Tooltip } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { calculatedRotor, facing, FLOW_VIEW, FlowSceneViewer, isFlat, linScale, parseFlowGlb, planeOfPart, rangeMost, rangeOf, rotorBodies, stackOf, type FlowLayer, type FlowPart, type FlowProbe, type FlowRepeat, type FlowSection, type FlowSolid } from '../../modules/viewer3d';
import { useRememberedView } from '../../lib/useRememberedView';
import { bool, oneOf, shape } from '../../lib/viewMemory';
import { useActiveViewerAdapter } from '../model3d/ActiveModelAdapter';
import { fetchPicture } from './flowApi';
import { colourRange, extentOf, fieldsOf, fmt, planeOf, turning, typed, readSections, startSections, unitText, type Reach, type Result, type SectionDef } from './flowModel';
import FlowSections from './FlowSections';
import { named, reasons } from './FlowTables';

interface Look { motor: boolean; surfaces: boolean; lines: boolean; cuts: boolean }
const LOOK: Look = { motor: true, surfaces: false, lines: false, cuts: true }, WHOLE: Look = { motor: false, surfaces: true, lines: false, cuts: true };      // the surfaces of a whole motor are the motor
const readLook = shape<Look>({ motor: bool, surfaces: bool, lines: bool, cuts: bool });
const LAYERS = ['motor', 'cuts', 'surfaces', 'lines'] as const;
// the calculated rotor: quiet beside the colours of the air, its magnets in another tone
const ROTOR = { iron: { colour: '#b3bac4', opacity: 0.3 }, magnets: { colour: '#8d84a6', opacity: 0.45 } } as const;
interface CutFile { file: string; label: string; on: boolean; parts: FlowPart[]; repeat: FlowRepeat | null }
interface Loaded { id: string; cuts: FlowPart[]; cutFiles: CutFile[]; surfaces: { parts: FlowPart[]; repeat: FlowRepeat | null }[]; lines: { parts: FlowPart[]; repeat: FlowRepeat | null }[]; cutRepeat: FlowRepeat | null }

/** `asked` = the picture of a result that failed a check is wanted all the same; the page keeps it, because the result can be fetched again while the picture opens. */
const FlowPicture: React.FC<{ r: Result; height: string; asked: boolean; onAsk: () => void }> = ({ r, height, asked, onAsk }) => {
  const { t } = useTranslation('flow'), usable = r.verdict.usable, whole = r.kind === 'open_motor', start = whole ? WHOLE : LOOK;
  const [data, setData] = useState<Loaded | null>(null), [error, setError] = useState<string | null>(null);
  const wanted = usable || asked, files = useMemo(() => r.views.flatMap((v) => v.files), [r]);
  useEffect(() => {
    if (!wanted || !files.length) return undefined;
    const stop = new AbortController(); setError(null);
    Promise.all(files.map(async (f) => ({ f, parts: parseFlowGlb(await fetchPicture(r.id, f.file, stop.signal)) }))).then((all) => {
      if (stop.signal.aborted) return;
      const cuts = all.filter((a) => a.parts.length > 0 && a.parts.every(isFlat)), rest = all.filter((a) => !cuts.includes(a)), group = (want: boolean): Loaded['lines'] => rest.map((a) => ({ parts: a.parts.filter((p) => (p.mode === 'lines') === want), repeat: a.f.repeat ?? null })).filter((a) => a.parts.length > 0);
      setData({ id: r.id, cuts: cuts.flatMap((c) => c.parts), cutFiles: cuts.map((c) => ({ file: c.f.file, label: c.f.layer ?? c.f.file, on: c.f.on !== false, parts: c.parts, repeat: c.f.repeat ?? null })), cutRepeat: cuts[0]?.f.repeat ?? null, surfaces: group(false), lines: group(true) });
    }).catch((e: unknown) => { if (!stop.signal.aborted) setError(e instanceof Error ? e.message : String(e)); });
    return () => stop.abort();
  }, [r.id, files, wanted]);

  const [look, setLook] = useRememberedView<Look>(whole ? 'flow.lookWhole' : 'flow.look', start, (raw) => ({ ...start, ...(readLook(raw) ?? {}) }));
  const [cutOpen, setCutOpen] = useRememberedView<boolean>(whole ? 'flow.openWhole' : 'flow.open', whole, (raw) => (typeof raw === 'boolean' ? raw : null));       // the motor cut open at the stored cuts
  const [quantity, setQuantity] = useRememberedView<string>('flow.quantity', 'speed', (raw) => (typeof raw === 'string' && raw.length < 60 ? raw : null));
  const [cutsBy, setCutsBy] = useRememberedView<Record<string, SectionDef[]>>('flow.cuts', {}, (raw) => (raw && typeof raw === 'object' && !Array.isArray(raw) && Object.keys(raw).length < 40 ? Object.fromEntries(Object.entries(raw).flatMap(([k, v]) => { const s = readSections(v); return s ? [[k, s]] : []; })) : null));
  const fields = useMemo(() => fieldsOf(r.views), [r]), field = fields.find((f) => f.key === quantity) ?? fields[0];
  const loaded = data?.id === r.id ? data : null, stack = useMemo(() => (loaded && new Set(loaded.cutFiles.map((c) => `${c.repeat?.count}/${c.repeat?.angle_deg}`)).size === 1 ? stackOf(loaded.cuts) : null), [loaded]);
  // cuts that were stored one by one cannot be moved, only switched
  const [chosen, setChosen] = useState<{ id: string; files: string[] } | null>(null), first = loaded?.cutFiles.filter((c) => c.on) ?? [];
  const storedCuts = chosen?.id === r.id ? chosen.files : (first.length ? first : loaded?.cutFiles ?? []).map((c) => c.file), storedKey = storedCuts.join('|');
  const reach = useMemo<Reach>(() => {
    let rr = 1, z0 = Infinity, z1 = -Infinity;
    for (const p of [...(loaded?.cuts ?? []), ...(loaded?.surfaces ?? []).flatMap((s) => s.parts)]) for (let i = 0; i < p.positions.length; i += 3) { rr = Math.max(rr, Math.hypot(p.positions[i], p.positions[i + 1])); z0 = Math.min(z0, p.positions[i + 2]); z1 = Math.max(z1, p.positions[i + 2]); }
    return z0 <= z1 ? { r: rr, z0: stack ? stack.z[0] : z0, z1: stack ? stack.z[stack.z.length - 1] : z1 } : { r: 1, z0: 0, z1: 1 };
  }, [loaded, stack]);
  // a whole motor opens with a look at its first cut along the shaft, a little from the side and from above; everything else from above
  const from = useMemo<readonly [number, number, number] | null>(() => {
    const c = whole ? loaded?.cutFiles.find((x) => x.on) : undefined, p = c ? planeOfPart(c.parts[0]) : null;
    if (!p || Math.abs(p.n[2]) > 0.5) return null;
    const [x, y] = facing(p, FLOW_VIEW).n;
    return [x - 0.3 * y, y + 0.3 * x, 0.35];
  }, [whole, loaded]);
  const motorKey = `${r.belongs_to.die}/${r.belongs_to.configuration}`, list = useMemo(() => cutsBy[motorKey] ?? startSections(reach), [cutsBy, motorKey, reach]);

  // the motor as the application builds it, turned and moved to nothing: the solver works in the same frame, only the stack may start at another height.  What turns stays out: the
  // application shows it at its zero position, while the air was stored at the end of the run and sometimes with another number of poles
  const adapter = useActiveViewerAdapter(), sameMotor = r.outdated !== true && !whole;
  const walls = useMemo(() => { const every = loaded?.surfaces.flatMap((s) => s.parts) ?? [], stator = every.filter((p) => /stator|tooth|teeth|yoke/i.test(p.name)); return extentOf((stator.length ? stator : every).map((p) => p.positions)); }, [loaded]);
  const motor = useMemo(() => {
    const parts = (adapter.parts ?? []).filter((p) => !['in_band', 'out_band', 'wire_insulation', 'slot_insulation'].includes(p.key)), size = (key: (k: string) => boolean) => extentOf(parts.filter((p) => key(p.key)).map((p) => p.vertices));
    if (!parts.length || !loaded || !sameMotor) return null;
    const iron = size((k) => k === 'stator_core') ?? size(() => true), dz = walls && iron ? (walls.z0 + walls.z1 - iron.z0 - iron.z1) / 2 : 0;
    return { z0: (iron?.z0 ?? 0) + dz, z1: (iron?.z1 ?? 0) + dz, bore: size((k) => k === 'rotor_core')?.r0, under: size((k) => k.startsWith('magnet'))?.r0,
      parts: parts.filter((p) => !turning(p.key)).map((p) => ({ ...p, opacity: p.key.startsWith('coil') ? 0.05 : 0.16, vertices: Array.isArray((p.vertices as number[][])[0]) ? (p.vertices as number[][]).map((q) => [q[0], q[1], q[2] + dz]) : (p.vertices as number[]).map((x, i) => (i % 3 === 2 ? x + dz : x)) })) };
  }, [adapter.parts, loaded, sameMotor, walls]);
  // the rotor of the calculation: what the stored air leaves free inside, where it stood at the end
  const rotor = useMemo(() => {
    const cut = whole ? undefined : loaded?.cutFiles.find((c) => Math.abs(planeOfPart(c.parts[0])?.n[2] ?? 0) > 0.999), shape = cut ? calculatedRotor(cut.parts[0], cut.repeat) : null;
    if (!cut || !shape) return null;
    const top = Math.max(...shape.steps.map((s) => s.r0)), ends = walls ?? motor, z = cut.parts[0].positions[2], bodies = rotorBodies(shape, { bore: motor?.bore ?? 0.7 * top, under: motor?.under ?? 0.85 * top, z0: ends?.z0 ?? z - 0.1 * top, z1: ends?.z1 ?? z + 0.1 * top });
    const solids: FlowSolid[] = [{ key: 'rotor', name: 'calculated rotor', ...ROTOR.iron, ...bodies.iron }];
    if (bodies.magnets) solids.push({ key: 'magnets', name: 'calculated magnet', ...ROTOR.magnets, ...bodies.magnets });
    return { solids, magnets: shape.magnets };
  }, [whole, loaded, walls, motor]);

  // stored cuts that are switched on and hold the quantity; one without it would only stand in the way of the surfaces
  const shownCuts = useMemo(() => (loaded && look.cuts && !stack ? loaded.cutFiles.filter((c) => storedKey.split('|').includes(c.file) && (!whole || !field || c.parts.some((p) => p.fields[field.key]))) : []), [loaded, look.cuts, stack, storedKey, whole, field]);
  const layers = useMemo<FlowLayer[]>(() => {
    if (!loaded) return [];
    const out: FlowLayer[] = [];
    if (look.surfaces) out.push(...loaded.surfaces.map((s, i) => ({ key: `surface${i}`, parts: s.parts, repeat: s.repeat })));
    if (look.lines) out.push(...loaded.lines.map((s, i) => ({ key: `lines${i}`, parts: s.parts, repeat: s.repeat })));
    out.push(...shownCuts.map((c) => ({ key: `cut ${c.file}`, parts: c.parts, repeat: c.repeat })));
    return out;
  }, [loaded, look, shownCuts]);
  const sections = useMemo<FlowSection[]>(() => (look.cuts && stack ? list.filter((s) => s.on).map((s) => ({ key: s.id, ...planeOf(s), away: s.away }))
    : cutOpen ? shownCuts.flatMap((c) => { const p = planeOfPart(c.parts[0]); return p ? [{ key: c.file, ...facing(p, FLOW_VIEW), away: true, slack: 1e-3 * reach.r }] : []; }) : []), [look.cuts, stack, list, cutOpen, shownCuts, reach]);
  // the calculated rotor is seen cut wherever the air is
  const airCut = look.cuts && !!stack && !!field && stack.levels.every((l) => l.fields[field.key]);
  const faces = useMemo<FlowSection[]>(() => (stack ? list.filter((s) => airCut && s.on).map((s) => ({ key: s.id, ...planeOf(s) })) : shownCuts.flatMap((c) => { const p = planeOfPart(c.parts[0]); return p ? [{ key: c.file, ...p }] : []; })), [airCut, stack, list, shownCuts]);
  // the range of the colours: most of the area, everything, or what was typed; the values themselves are never touched
  const [mode, setMode] = useRememberedView<'most' | 'all'>('flow.scale', 'most', oneOf(['most', 'all'] as const)), [own, setOwn] = useState<{ key: string; lo: number; hi: number } | null>(null);
  const range = useMemo<[number, number]>(() => {
    if (!loaded || !field) return [0, 1];
    const parts = [...loaded.cuts, ...loaded.surfaces.flatMap((s) => s.parts), ...loaded.lines.flatMap((s) => s.parts)], own2 = parts.filter((p) => p.mode === 'triangles' && p.fields[field.key]);
    return colourRange((mode === 'most' ? rangeMost(own2.length ? own2 : parts, field.key) : rangeOf(parts, field.key)) ?? [field.min, field.max], field);
  }, [loaded, field, mode]);
  const typedRange = own && own.key === field?.key ? own : null, lo = typedRange?.lo ?? range[0], hi = typedRange?.hi ?? range[1];
  const scale = useMemo(() => linScale(lo, hi, unitText(field?.unit), '', usable ? (v: number) => fmt(v) : () => ''), [field, usable, lo, hi]);
  const probeText = useCallback((p: FlowProbe): string[] => {
    const name = sections.some((s) => s.key === p.name) ? t('probe.air') : p.name === 'calculated rotor' ? t('probe.rotor') : p.name === 'calculated magnet' ? t('probe.magnet') : named(t, p.name.replace(/^coil_\d+$/, 'winding').replace(/^magnet_\d+$/, 'magnets'));
    const at = `r ${fmt(Math.hypot(p.x, p.y))} mm, z ${fmt(p.z)} mm`;
    return p.value !== null && usable && field ? [`${fmt(p.value)} ${unitText(field.unit)}`, name, at] : [name, at];
  }, [sections, t, usable, field]);

  if (!files.length) return <Box sx={{ p: 2, fontSize: 14 }}>{t('picture.none')}</Box>;
  if (!wanted) return <Box data-testid="flow-withheld" sx={{ display: 'grid', placeItems: 'center', minHeight: 240, p: 2, textAlign: 'center' }}><Box><Box sx={{ fontSize: 14, mb: 1.5, maxWidth: 520 }}>{t(`withheld.${r.verdict.status}`, reasons(t, r))}</Box><Button variant="outlined" onClick={onAsk} sx={{ textTransform: 'none' }}>{t('withheld.show')}</Button></Box></Box>;
  const inSurfaces = !!field && (loaded?.surfaces ?? []).some((s) => s.parts.some((p) => p.fields[field.key])), inCuts = !!field && (loaded?.cuts ?? []).some((p) => p.fields[field.key]);
  const seenRotor = look.motor ? rotor : null, poles = r.scope?.poles, flow = seenRotor?.magnets || r.scope?.poles_in_flow;
  const choose = (key: string): void => {                    // a quantity that no visible layer holds would show nothing: its layer comes on with it
    setQuantity(key);
    if (!loaded) return;
    const s = loaded.surfaces.some((x) => x.parts.some((p) => p.fields[key])), c = loaded.cuts.some((p) => p.fields[key]);
    if (s && !c) setLook({ ...look, surfaces: true }); else if (c && !s) setLook({ ...look, cuts: true, surfaces: whole && look.surfaces });
  };
  return <>
    <Box data-testid="flow-toolbar" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, p: 0.75, borderBottom: '1px solid', borderColor: 'divider' }}>
      {field && <Select size="small" value={field.key} onChange={(e) => choose(e.target.value)} inputProps={{ 'aria-label': t('toolbar.quantity') }} sx={{ minWidth: 190 }}>
        {fields.map((f) => <MenuItem key={f.key} value={f.key}>{named(t, f.label)}{f.unit ? `, ${unitText(f.unit)}` : ''}</MenuItem>)}</Select>}
      <ToggleButtonGroup size="small" value={LAYERS.filter((k) => look[k])} onChange={(_, v: string[]) => setLook(Object.fromEntries(LAYERS.map((k) => [k, v.includes(k)])) as unknown as Look)} aria-label={t('toolbar.show')}>
        {LAYERS.filter((k) => !whole || k !== 'motor').map((k) => <ToggleButton key={k} value={k} disabled={k === 'motor' && !sameMotor && !rotor} sx={{ px: 1, py: 0.25, fontSize: 13, textTransform: 'none' }}>{t(`toolbar.${k}`)}</ToggleButton>)}
      </ToggleButtonGroup>
      {usable && field && <>
        <Tooltip title={t(typedRange ? 'scale.typedTip' : `scale.${mode}Tip`)} arrow placement="top"><Select size="small" value={typedRange ? 'typed' : mode} onChange={(e) => { const v = e.target.value; if (v === 'typed') setOwn({ key: field.key, lo, hi }); else { setOwn(null); setMode(v as 'most' | 'all'); } }} inputProps={{ 'aria-label': t('scale.label') }}>
          {(['most', 'all', 'typed'] as const).map((k) => <MenuItem key={k} value={k}>{t(`scale.${k}`)}</MenuItem>)}</Select></Tooltip>
        {typedRange && (['lo', 'hi'] as const).map((k) => <TextField key={`${k}${typedRange[k]}`} size="small" defaultValue={fmt(typedRange[k])} slotProps={{ htmlInput: { 'aria-label': t(`scale.${k}`), inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width: 76 }}
          onBlur={(e) => { const v = typed(e.target.value); if (typeof v === 'number' && (k === 'lo' ? v < typedRange.hi : v > typedRange.lo)) setOwn({ ...typedRange, [k]: v }); else e.target.value = fmt(typedRange[k]); }} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />)}
      </>}
    </Box>
    {error && <Alert severity="error" sx={{ m: 0.75 }}>{t('picture.failed', { why: error })}</Alert>}
    <Box sx={{ position: 'relative', height }}>
      {/* the words of the cube of directions come from another file of words: only the picture waits for them, not the page */}
      <Suspense fallback={<LinearProgress />}>{loaded && field ? <FlowSceneViewer sceneKey={r.id} field={field.key} scale={scale} layers={layers} stack={stack} stackRepeat={loaded.cutRepeat} sections={sections} motor={look.motor ? motor?.parts ?? null : null} solids={seenRotor?.solids ?? null} faces={faces} from={from} probeText={probeText} stamp={usable ? undefined : t('withheld.stamp')}
        legendTitle={`${named(t, field.label)}${field.unit && usable ? `, ${unitText(field.unit)}` : ''}`} contextLostText={t('picture.context')} /> : !error && <LinearProgress />}</Suspense>
      {loaded && look.cuts && !inCuts && inSurfaces && !look.surfaces && <Box sx={{ position: 'absolute', left: 0, right: 0, bottom: 10, textAlign: 'center', fontSize: 13, pointerEvents: 'none' }}>{t('picture.onSurfaces')}</Box>}
    </Box>
    {seenRotor && <Box data-testid="flow-rotor-note" sx={{ px: 1, py: 0.75, fontSize: 13, borderTop: '1px solid', borderColor: 'divider' }}>{t(poles && flow && poles !== flow ? 'picture.rotorPoles' : 'picture.rotor', { flow, poles })}</Box>}
    {loaded && look.cuts && (stack ? <Box sx={{ p: 1, borderTop: '1px solid', borderColor: 'divider' }}><FlowSections list={list} reach={reach} note={t('cut.note', { at: stack.z.map((z) => fmt(z)).join(' / ') })} onChange={(l) => setCutsBy({ ...cutsBy, [motorKey]: l })} /></Box>
      : loaded.cuts.length > 0 && <Box data-testid="flow-stored-cuts" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, p: 1, fontSize: 13, borderTop: '1px solid', borderColor: 'divider' }}>
        {loaded.cutFiles.length > 1 && <ToggleButtonGroup size="small" value={storedCuts} onChange={(_, v: string[]) => setChosen({ id: r.id, files: v })} aria-label={t('toolbar.cuts')} sx={{ flexWrap: 'wrap' }}>
          {loaded.cutFiles.map((c) => <ToggleButton key={c.file} value={c.file} sx={{ px: 1, py: 0.25, fontSize: 13, textTransform: 'none' }}>{named(t, c.label)}</ToggleButton>)}</ToggleButtonGroup>}
        <Tooltip title={t('cut.awayTip')} arrow><FormControlLabel control={<Checkbox size="small" checked={cutOpen} onChange={(e) => setCutOpen(e.target.checked)} sx={{ p: 0.25 }} />} label={t('cut.away')} slotProps={{ typography: { fontSize: 13 } }} sx={{ mx: 0 }} /></Tooltip>
        <span>{t('cut.stored')}</span></Box>)}
  </>;
};
export default FlowPicture;
