/** The picture of the strength page: the set-up with faces to pick, or a result of the open run with its scale. */
import { useEffect, useMemo, useState } from 'react';
import { Box, IconButton, MenuItem, Paper, TextField, Tooltip } from '@mui/material';
import PauseIcon from '@mui/icons-material/PauseCircleOutline';
import PlayIcon from '@mui/icons-material/PlayCircleOutline';
import { useTranslation } from 'react-i18next';
import SubTabs, { type SubTabItem } from '../../components/common/SubTabs';
import { N_BANDS, UnifiedViewer, bandColor } from '../viewer3d';
import { drawnTimes, faceColours, fmt, niceTop, togglePick, type Draft } from './plain';
import { fieldParts, lengths, setupParts, type BodyMesh } from './scene';
import type { Fields } from './store';
import type { Geometry, Result } from './types';

export type ViewId = 'setup' | 'stress' | 'safety' | 'u' | `mode${number}`;

interface Props {
  sourceKey: string; geometry: Geometry | null; meshes: BodyMesh[] | null; draft: Draft | null; picking: boolean; picked: number[]; onPicked: (ids: number[]) => void;
  hidden: ReadonlySet<string>; result: Result | null; fields: Fields | null; yields: Array<number | null>; view: ViewId; onView: (v: ViewId) => void; caseIndex: number; onCase: (i: number) => void;
}
interface Scale { title: string; ticks: Array<[number, string]> }

const EMPTY: ReadonlySet<string> = new Set();

export default function StrengthView(p: Props) {
  const { t } = useTranslation('structural');
  const { geometry: g, meshes, result, fields } = p;
  const [playing, setPlaying] = useState(true);
  const [enlarged, setEnlarged] = useState(true);
  const cases = result?.fine.cases ?? [], modes = result?.fine.modes ?? [];
  const c = cases[Math.min(p.caseIndex, cases.length - 1)];
  const ci = Math.min(p.caseIndex, Math.max(0, cases.length - 1));
  const mode = p.view.startsWith('mode') ? Number(p.view.slice(4)) : -1;

  const items: SubTabItem<ViewId>[] = [
    { id: 'setup', label: t('view.setup') },
    ...(fields && c ? [{ id: 'stress' as const, label: t('view.stress') }, { id: 'safety' as const, label: t('view.safety'), disabled: !p.yields.some((y) => y) }, { id: 'u' as const, label: t('view.u') }] : []),
    ...(fields ? modes.map((m, i) => ({ id: `mode${i}` as ViewId, label: `${t('view.mode', { n: i + 1 })} · ${fmt(m.hz)} Hz`, testId: `view-mode${i}` })) : []),
  ];
  const view: ViewId = items.some((i) => i.id === p.view && !i.disabled) ? p.view : 'setup';
  const { onView } = p;
  useEffect(() => { if (view !== p.view && fields) onView(view); }, [view, p.view, fields, onView]);

  const colours = useMemo(() => (p.draft ? faceColours(p.draft) : new Map<number, string>()), [p.draft]);
  const drawn = useMemo((): { parts: ReturnType<typeof setupParts> | null; scale: Scale | null; times: number } => {
    if (view === 'setup' || !fields || !g) return { parts: meshes && g ? setupParts(meshes, g, colours, p.draft ?? { loads: [] }) : null, scale: null, times: 1 };
    const A = fields.arrays, f32 = (name: string) => A[name]?.data as Float32Array | undefined;
    if (mode >= 0) {
      const move = f32(`mode${mode}`);
      if (!move) return { parts: null, scale: null, times: 1 };
      return { parts: fieldParts(fields.mesh, { value: lengths(move), move, times: 0.07 * g.diagonal, swing: playing, bands: N_BANDS }), scale: { title: t('scale.mode'), ticks: [[0, '0'], [0.5, '0.5'], [1, '1']] }, times: 1 };
    }
    const u = f32(`u${ci}`), vm = f32(`vm${ci}`);
    if (!u || !vm || !c) return { parts: null, scale: null, times: 1 };
    const times = enlarged ? drawnTimes(c.u, g.diagonal) : 1;
    if (view === 'u') {
      const top = niceTop(c.u), value = lengths(u).map((x) => x / top);
      return { parts: fieldParts(fields.mesh, { value, move: u, times, swing: false, bands: N_BANDS }), scale: { title: 'mm', ticks: ticks(top) }, times };
    }
    if (view === 'safety') {
      // the scale is even in stress / yield: 1 = the yield strength is reached
      const value = new Float32Array(vm.length), body = fields.mesh;
      for (let k = 0; k < body.body.length; k += 1) for (let q = 0; q < 3; q += 1) { const n = body.tri[3 * k + q], y = p.yields[body.body[k]]; value[n] = y ? vm[n] / y : 0; }
      return { parts: fieldParts(fields.mesh, { value, move: u, times, swing: false, bands: N_BANDS, blank: new Set(p.yields.flatMap((y, i) => (y ? [] : [i]))) }), scale: { title: t('scale.safety'), ticks: [[0, '∞'], [0.1, '10'], [0.25, '4'], [0.5, '2'], [1, '1']] }, times };
    }
    const top = niceTop(c.stress ?? c.nodal);
    return { parts: fieldParts(fields.mesh, { value: vm.map((x) => x / top), move: u, times, swing: false, bands: N_BANDS }), scale: { title: 'MPa', ticks: ticks(top) }, times };
  }, [view, fields, g, meshes, colours, p.draft, mode, playing, ci, c, enlarged, p.yields, t]);

  const lit = useMemo(() => (view === 'setup' && g && p.picked.length ? new Set(p.picked.map((i) => `body_${g.faces[i]?.body}/${i}`)) : EMPTY), [view, g, p.picked]);
  const select = (name: string | null) => {
    if (!p.picking || view !== 'setup' || !g || !name) return;
    const m = /^body_\d+\/(\d+)$/.exec(name);
    if (m) p.onPicked(togglePick(g, p.picked, Number(m[1])));
  };
  return (
    <Paper variant="outlined" sx={{ borderRadius: 2, display: 'flex', flexDirection: 'column', minWidth: 0, overflow: 'hidden' }} data-testid="strength-view">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1, borderBottom: '1px solid var(--line)', flexWrap: 'wrap', minHeight: 40 }}>
        <SubTabs value={view} items={items} onChange={p.onView} ariaLabel={t('view.label')} testId="strength-views" sx={{ flex: '1 1 260px' }} />
        {mode >= 0 && view !== 'setup' && <Tooltip title={playing ? t('pause') : t('play')}><IconButton size="small" aria-label={playing ? t('pause') : t('play')} onClick={() => setPlaying(!playing)}>{playing ? <PauseIcon /> : <PlayIcon />}</IconButton></Tooltip>}
        {mode < 0 && view !== 'setup' && c && <Tooltip title={t('shapeTip')}>
          <TextField select size="small" value={enlarged ? 'x' : '1'} onChange={(e) => setEnlarged(e.target.value === 'x')} inputProps={{ 'aria-label': t('shape') }} sx={{ '& .MuiSelect-select': { fontSize: 12.5, py: 0.5 } }}>
            <MenuItem value="1" dense>{t('shapeTrue')}</MenuItem><MenuItem value="x" dense>{t('shapeTimes', { n: fmt(drawnTimes(c.u, g?.diagonal ?? 1), 1) })}</MenuItem>
          </TextField></Tooltip>}
        {mode < 0 && view !== 'setup' && cases.length > 1 && (
          <TextField select size="small" value={String(ci)} onChange={(e) => p.onCase(Number(e.target.value))} inputProps={{ 'aria-label': t('case') }} sx={{ '& .MuiSelect-select': { fontSize: 12.5, py: 0.5 } }}>
            {cases.map((x, i) => <MenuItem key={x.case} value={String(i)} dense>{x.case}</MenuItem>)}
          </TextField>
        )}
      </Box>
      <Box sx={{ position: 'relative', height: { xs: '56vh', lg: 'calc(100vh - 470px)' }, minHeight: { xs: 300, lg: 440 } }}>
        <UnifiedViewer sourceKey={p.sourceKey} resetKey={p.sourceKey} activeParts={drawn.parts} toolbarSpec="full" keepView initialView="iso" contextLostText={t('contextLost')} noViewText={t('nothingYet')}
          onSceneSelect={select} highlightNames={lit} hiddenNames={p.hidden} />
        {drawn.scale && <Legend scale={drawn.scale} />}
      </Box>
    </Paper>
  );
}

const ticks = (top: number): Array<[number, string]> => [0, 0.25, 0.5, 0.75, 1].map((x) => [x, fmt(x * top)]);

/** The colour scale: the same bands as the view paints. */
const Legend: React.FC<{ scale: Scale }> = ({ scale }) => (
  <Box data-testid="strength-legend" sx={{ position: 'absolute', right: { xs: 'auto', sm: 12 }, left: { xs: 0, sm: 'auto' }, top: { xs: 'auto', sm: 208 }, bottom: 16, height: { xs: 190, sm: 'auto' }, maxHeight: 300, display: 'flex', gap: 0.75, pointerEvents: 'none', fontSize: 11.5, color: 'var(--text-1)' }}>
    <Box sx={{ position: 'relative', width: 46 }}>
      {scale.ticks.map(([x, label]) => <Box key={x} sx={{ position: 'absolute', right: 0, bottom: `calc(${100 * x}% - 8px)`, bgcolor: 'var(--overlay)', px: 0.4, borderRadius: 0.5 }}>{label}</Box>)}
    </Box>
    <Box sx={{ width: 15, display: 'flex', flexDirection: 'column-reverse', border: '1px solid var(--line)' }}>
      {Array.from({ length: N_BANDS }, (_, i) => <Box key={i} sx={{ flex: 1, bgcolor: `rgb(${bandColor(i, N_BANDS).map(Math.round).join(',')})` }} />)}
    </Box>
    <Box sx={{ position: 'absolute', top: -24, right: { xs: 'auto', sm: 0 }, left: { xs: 10, sm: 'auto' }, whiteSpace: 'nowrap', bgcolor: 'var(--overlay)', px: 0.4, borderRadius: 0.5 }}>{scale.title}</Box>
  </Box>
);
