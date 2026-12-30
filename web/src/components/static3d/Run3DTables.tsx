// The results of the Electromagnetic 3D page: every figure beside the stored 2-D run, the losses as bars, one curve over the period with its harmonics, facts of the run.
// A number that was not calculated is said so in words; nothing here has a default value.
import React, { useMemo } from 'react';
import { Alert, Box, MenuItem, Select, Table, TableBody, TableCell, TableRow as Tr, Tooltip } from '@mui/material';
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip as ChartTip, XAxis, YAxis } from 'recharts';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import LossBarList from '../common/LossBarList';
import { useRememberedView } from '../../lib/useRememberedView';
import { Card, useChangeWords } from './run3dUi';
import { coupledBearingRings, coupledResult, coupledResultRows, fmt, fmtDiff, curvesOf, harmonicsOf, lossParts, MAGNET_LIMIT_PCT, span, thousands, when, type RunDoc, type TableRow } from './run3dModel';
import { bearingRingText, bearingRingWarning } from './points3dModel';

const cell = { fontSize: 13, py: 0.5, px: 0.5, whiteSpace: 'nowrap' } as const;
/** Notes that change what a number is worth: they are seen, not only found under the pointer. */
const SEEN = ['few_angles', 'sampled', 'ref_few_steps', 'ref_other_temp', 'ref_at_current', 'knee', 'sleeve_not_asked'];
/** Up to here the row stays plain: the limit is 2 % of the remanence lost for good, and a few cells at an edge are always beyond the knee. */
const OF_THE_MAGNET = ['magnet_lost_pct', 'demag_volume_pct'];
/** Two motors differ by tenths of a percent in efficiency. */
const digits = (r: TableRow): number => (r.key === 'efficiency_pct' ? 4 : 3);
/** Every figure of the run as a tile: the 3-D number, under it the stored 2-D one and by how much they differ.  `said`: numbers of the run that its notes name. */
const Tiles: React.FC<{ rows: TableRow[]; said: Record<string, unknown> }> = ({ rows, said }) => {
  const { t } = useTranslation('field3d');
  return <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(132px, 1fr))', gap: 0.75 }}>{rows.map((r) => {
    const total = r.key === 'loss_total_W', name = t(r.notes.includes('sampled') ? 'row.torque_ripple_sampled' : `row.${r.key}`, { ...said, defaultValue: r.key }), notes = r.notes.map((n) => t(`note.${n}`, { ...said, defaultValue: '' })).filter(Boolean).join(' ');
    const open = r.notes.some((n) => SEEN.includes(n)), amber = r.notes.includes('few_angles') || (OF_THE_MAGNET.includes(r.key) && (r.value ?? 0) > MAGNET_LIMIT_PCT), none = t(total ? (r.notes.includes('not_settled') ? 'notSettled' : 'notComplete') : 'notCalculated');
    return <Tooltip key={r.key} arrow enterTouchDelay={0} title={open ? '' : [r.value === null ? none : '', notes].filter(Boolean).join('. ')}>
      <Box data-row={r.key} sx={{ bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)', borderRadius: 1, px: 0.75, py: 0.5, minWidth: 0 }}>
        <Box sx={{ fontSize: 12, lineHeight: '15px', color: 'text.secondary', fontWeight: total ? 700 : 400 }}>{name}{open && <Box component="span" data-testid="run3d-note" sx={{ color: amber ? 'warning.dark' : undefined, ml: 0.5 }}><HelpTip title={notes} /></Box>}</Box>
        {r.value === null ? <Box sx={{ fontSize: 12, lineHeight: '18px', fontStyle: 'italic', color: 'text.secondary' }}>{total ? none : t('notIn3d')}</Box>
          : <Box sx={{ fontSize: 14, lineHeight: '18px', fontWeight: 700, color: amber ? 'warning.dark' : 'text.primary' }}>{fmt(r.value, digits(r))}<Box component="span" sx={{ fontSize: 12, fontWeight: 400, ml: 0.5 }}>{r.unit}</Box></Box>}
        {r.ref !== null && <Box data-testid="run3d-ref" sx={{ fontSize: 12, lineHeight: '15px', color: 'text.secondary' }}>{t('col.2d')} {fmt(r.ref, digits(r))} {r.unit}{r.diff !== null && ` (${fmtDiff(r.diff, r.diff_unit)})`}</Box>}
      </Box></Tooltip>; })}</Box>;
};

/** The loss card of the 2-D page with the numbers of this run, the stored 2-D run as a thin bar under each. */
export const LossCard: React.FC<{ rows: TableRow[]; run?: RunDoc | null }> = ({ rows, run }) => {
  const { t } = useTranslation(['field3d', 'simulation']), parts = lossParts(rows), coupled = coupledResult(run); if (!parts.length) return null;
  const key = (colour: string, name: string, h = 10): React.ReactNode => <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Box sx={{ width: 14, height: h, bgcolor: colour }} />{name}</Box>;
  const name = (k: string): string => t(`row.${k}`, { defaultValue: k });
  return <Card title={t('simulation:page.lossesW')} tip={coupled ? t('coupled.lossScope') : undefined} testId="run3d-loss-bars" right={<Box sx={{ fontSize: 12 }}>W</Box>}>
    <LossBarList bars={parts.map((p) => ({ key: p.key, label: t(`simulation:page.loss.${p.key}`), w: p.w, more: p.more, beside: p.beside, warn: p.open.length > 0, text: t('bars.none'),
      tip: p.rows.length ? p.rows.map((r) => `${name(r.key)}: ${r.value === null ? t('notCalculated') : `${fmt(r.value)} W`}${r.ref === null ? '' : ` (2-D ${fmt(r.ref)} W)`}`).join('; ') : t(`bars.${p.key}`) }))} />
    <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 1.5, mt: 1.25, fontSize: 12, color: 'text.secondary' }}>{key('var(--brand)', t('col.3d'))}{parts.some((p) => p.more) && key('color-mix(in srgb, var(--brand) 55%, white)', t('bars.ac'))}{parts.some((p) => p.beside !== null) && key('text.disabled', t('col.2d'), 5)}</Box>
    {coupled && Object.entries(coupled.excluded_heat_W).filter(([, v]) => v !== null && v > 0).map(([k, v]) => <Box key={k} data-testid="run3d-heat-outside" sx={{ fontSize: 12, color: 'text.secondary', mt: 0.5 }}>{t('coupled.excluded', { name: t(`coupled.loss.${k}`, { defaultValue: k }) })}: {fmt(v as number)} W</Box>)}
  </Card>;
};

/** What the notes of a run name. */
const saidOf = (run: RunDoc): Record<string, unknown> => {
  const { tables: T } = run, taken = run.solver.taken_from_the_rotor_W ?? {};
  return { positions: run.states.length, slices: run.solver.magnet_slices ?? 0, slice: fmt(run.solver.magnet_slice_mm ?? 0), slots: fmt(run.solver.copper_beyond_dc_in_slots_W ?? 0), turns: fmt(run.solver.copper_beyond_dc_in_end_turns_W ?? 0), drag: fmt(Object.values(taken).reduce((a, b) => a + b, 0)), eddies: fmt(T.losses.reduce((a, r) => a + (r.key in taken ? r.value ?? 0 : 0), 0)), upTo: fmt(run.solver.end_turns_up_to_harmonic ?? null), sigma: fmt(1e-6 * (run.solver.shaft_conductivity_S_m ?? 0)), stated: String(run.solver.shaft_conductivity_of_the_card ?? true), factor: fmt(T.two_d.end_factor ?? null, 4), band: fmt(run.solver.sleeve_conductivity_S_m ?? null) };
};

/** Every figure of the run, open. */
export const Run3DFigures: React.FC<{ run: RunDoc | null; empty: string }> = ({ run, empty }) => {
  const { t, i18n } = useTranslation('field3d'), { list } = useChangeWords();
  if (!run) return <Card title={t('compare.title')} testId="run3d-compare"><Box sx={{ fontSize: 13 }}>{empty}</Box></Card>;
  const { tables: T } = run, said = saidOf(run), has = (r: TableRow): boolean => r.value !== null || r.ref !== null, open = T.losses.filter((r) => r.value === null), partly = open.length > 0 && open.length < T.losses.length, absent = [...T.main, ...(partly ? [] : T.losses), ...(T.shaft ?? [])].filter((r) => !has(r));
  const source = T.two_d.source ? t(`source2d.${T.two_d.source}`, { date: when(T.two_d.computed_at, i18n.language, true) }) : '';
  const coupled = coupledResult(run);
  const value = (v: number | null, unit: string): string => v === null ? t('coupled.unavailable') : `${fmt(v)} ${unit}`;
  const resultRows = coupledResultRows(run);
  const details = [source, absent.length ? t('absent', { names: absent.map((r) => t(`row.${r.key}`, { defaultValue: r.key })).join(', ') }) : '', T.main.some((r) => r.value !== null && r.ref !== null) ? t('compare.scope') : '', partly ? t('losses.open', { parts: open.map((r) => t(`openPart.${r.key}`, { defaultValue: t(`row.${r.key}`, { defaultValue: r.key }) })).join(', ') }) : '', T.total.value !== null && T.left_out?.length ? t('leftOut.title', { parts: T.left_out.map((k) => t(`leftOut.${k}`, { ...said, defaultValue: k })).join(', ') }) : ''].filter(Boolean).join(' ');
  return <Card title={t('compare.title')} tip={[t('compare.tip'), details].filter(Boolean).join(' ')} testId="run3d-compare">
    {coupled && <Box data-testid="run3d-coupled-results" sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 1fr))', gap: 0.75, mb: 0.75 }}>
      {resultRows.map(({ key, requested, result, unit }) => <Box key={key} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1, px: 0.75, py: 0.5, minWidth: 0 }}>
        <Box sx={{ fontSize: 12, lineHeight: '15px', color: 'text.secondary' }}>{t(`coupled.${key}`)}</Box>
        <Box sx={{ fontSize: 14, lineHeight: '18px', fontWeight: 700 }}>{value(result, unit)}</Box>
        {requested !== null && <Box sx={{ fontSize: 12, lineHeight: '15px', color: 'text.secondary' }}>{t('coupled.requested')} {value(requested, unit)}</Box>}
      </Box>)}
    </Box>}
    {coupledBearingRings(run).map((ring) => <Box key={ring.end} data-testid="run3d-bearing-rings" sx={{ fontSize: 12.5, mb: 0.75 }}>
      <Box>{bearingRingText(ring, t)}</Box>
      {bearingRingWarning(ring, t) && <Alert severity="warning" sx={{ py: 0, fontSize: 12.5 }}>{bearingRingWarning(ring, t)}</Alert>}
    </Box>)}
    {T.two_d.missing && <Alert severity="info" sx={{ py: 0, mb: 0.75, fontSize: 13 }}>{T.two_d.differs?.length ? t('missing2d.other_motor_named', { changes: list(T.two_d.differs) }) : t(`missing2d.${T.two_d.missing}`)}</Alert>}
    {T.two_d.checked === false && <Alert severity="warning" sx={{ py: 0, mb: 0.75, fontSize: 13 }}>{t('unchecked2d')}</Alert>}
    <Tiles rows={T.main.filter(has)} said={said} />
    <Box data-testid="run3d-losses" sx={{ mt: 1 }}><Tiles rows={[T.total, ...T.losses.filter(has), ...(T.shaft ?? []).filter(has)]} said={said} /></Box>
  </Card>;
};

/** Mesh, time, memory of the run and what it warns of. */
export const Run3DFacts: React.FC<{ run: RunDoc | null }> = ({ run }) => {
  const { t } = useTranslation('field3d'); if (!run) return null;
  const wall = run.solver.wall_s ? span(run.solver.wall_s) : null;
  const thin = run.solver.thin_iron;
  const facts: Array<[string, string]> = [
    [t('fact.mesh'), run.mesh.cells ? t(`fact.${run.mesh.kind}`, { n: thousands(run.mesh.cells) }) : t('notMeasured')], [t('fact.unknowns'), run.mesh.unknowns ? thousands(run.mesh.unknowns) : t('notMeasured')],
    [t('fact.time'), wall ? t(`time.${wall.unit}`, { value: wall.value }) : t('notMeasured')], [t('fact.memory'), run.solver.peak_gb ? `${run.solver.peak_gb} GB` : t('notMeasured')],
    [t('fact.converged'), run.solver.converged === true ? (typeof run.solver.error_bound === 'number' ? t('fact.bound', { value: fmt(100 * run.solver.error_bound, 2) }) : t('yes')) : run.solver.converged === false ? t('no') : t('notMeasured')], [t('fact.coil'), run.has_coil ? t('yes') : t('fact.noCoil')],
    ...(thin ? [[t('fact.thin'), typeof thin.across === 'number' ? t('fact.thinHas', { across: fmt(thin.across, 2), at: fmt(thin.at_mm ?? null, 2) }) : t(thin.asked > 0 ? 'fact.thinNone' : 'fact.thinOff')] as [string, string]] : [])];
  return <Card title={t('fact.title')} testId="run3d-facts">
      <Table size="small"><TableBody>{facts.map(([k, v]) => <Tr key={k}><TableCell sx={{ ...cell, pl: 0 }}>{k}</TableCell><TableCell align="right" sx={{ ...cell, pr: 0, whiteSpace: 'normal' }}>{v}</TableCell></Tr>)}</TableBody></Table>
      {run.warnings.filter((w): w is string => typeof w === 'string').map((w) => <Alert key={w} severity="warning" sx={{ py: 0, mt: 0.5, fontSize: 13 }}>{(/^[a-z_]+$/.test(w) ? t(`warning.${w}`, { defaultValue: w }) : w)}</Alert>)}
    </Card>;
};

/** One curve over the period, chosen in the head of the card, and under it the harmonics of the same curve. */
export const Run3DCurves: React.FC<{ run: RunDoc | null }> = ({ run }) => {
  const { t } = useTranslation(['field3d', 'simulation']), curves = useMemo(() => (run ? curvesOf(run) : []), [run]);
  const [want, setWant] = useRememberedView<string>('static3d.run.curve', 'torque_Nm', (raw) => (typeof raw === 'string' && raw.length < 60 ? raw : null));
  const c = curves.find((x) => x.id === want) ?? curves[0], spec = useMemo(() => (c ? harmonicsOf(c) : null), [c]);
  const name = (id: string): string => t(`curve.${id}`, { defaultValue: id }), none = <Box sx={{ fontSize: 13, fontStyle: 'italic', color: 'text.secondary' }}>{t('notCalculated')}</Box>;
  const mean2d = run && c?.id === 'torque_Nm' ? run.tables.main.find((r) => r.key === 'torque_mean_Nm')?.ref ?? null : null, note = { fontSize: 12, color: 'text.secondary' } as const;
  return <>
    <Card title={t('period.title')} testId="run3d-period" place={{ gridArea: 'chart', order: 2 }} right={curves.length ? <Select size="small" value={c.id} onChange={(e) => setWant(e.target.value)} inputProps={{ 'aria-label': t('period.title') }} data-testid="run3d-curve">{curves.map((x) => <MenuItem key={x.id} value={x.id}>{name(x.id)}</MenuItem>)}</Select> : undefined}>
      {c ? <Box sx={{ flex: '1 1 320px', height: 320, maxHeight: 820 }}><ResponsiveContainer width="100%" height="100%"><LineChart data={c.rows} margin={{ top: 6, right: 8, left: -6, bottom: 0 }}>
        <CartesianGrid stroke="var(--line)" vertical={false} /><XAxis dataKey="angle" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 12 }} tickFormatter={(v: number) => `${Math.round(v)}°`} />
        <YAxis domain={['auto', 'auto']} tick={{ fontSize: 12 }} width={56} tickFormatter={(v: number) => fmt(v)} /><ChartTip formatter={(v, k) => [fmt(Number(v), 4), c.lines.length > 1 ? String(k) : name(c.id)]} labelFormatter={(v) => `${Number(v).toFixed(1)}°`} />
        {c.lines.length > 1 && <Legend verticalAlign="top" height={22} wrapperStyle={{ fontSize: 12 }} />}
        {mean2d !== null && <ReferenceLine y={mean2d} stroke="#b45309" strokeDasharray="5 4" label={{ value: t('period.mean2d'), fontSize: 12, position: 'insideTopRight' }} />}
        {c.lines.map((l, i) => <Line key={l} dataKey={l} stroke={c.lines.length > 1 ? ['#ef4444', '#10b981', '#60a5fa'][i % 3] : '#2563eb'} strokeWidth={2} dot={c.rows.length < 30} isAnimationActive={false} />)}
      </LineChart></ResponsiveContainer></Box> : none}
    </Card>
    <Card title={spec ? t('spectrum.title', { curve: name(c.id) }) : t('spectrum.none')} testId="run3d-spectrum" place={{ gridArea: 'spectrum', order: 2 }}>
      {spec ? <><Box sx={note}>{c.id === 'torque_Nm' ? t('spectrum.torque', { mean: fmt(spec.mean), pp: fmt(spec.swing) }) : t('spectrum.other', { v1: fmt(spec.v1), thd: spec.thd.toFixed(1) })}</Box>
        <Box sx={{ flex: '1 1 260px', height: 260 }}><ResponsiveContainer width="100%" height="100%"><BarChart data={spec.rows} margin={{ top: 8, right: 8, left: -6, bottom: 0 }}>
          <CartesianGrid stroke="var(--line)" vertical={false} /><XAxis dataKey="order" tick={{ fontSize: 12 }} interval="preserveStart" /><YAxis tick={{ fontSize: 12 }} width={56} tickFormatter={(v: number) => fmt(v)} />
          <ChartTip formatter={(v) => [fmt(Number(v), 4), t('spectrum.amplitude')]} labelFormatter={(v) => t('spectrum.order', { n: String(v) })} />
          <Bar dataKey="amp" isAnimationActive={false}>{spec.rows.map((r) => <Cell key={r.order} fill={(c.id === 'torque_Nm' ? r.order % 6 === 0 : r.order === 1) ? '#f59e0b' : '#3b82f6'} />)}</Bar>
        </BarChart></ResponsiveContainer></Box></> : <Box sx={{ fontSize: 13, color: 'text.secondary' }}>{t(c ? 'spectrum.why' : 'notCalculated')}</Box>}
    </Card>
  </>;
};
