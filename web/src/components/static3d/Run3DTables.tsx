// Right column of the 3-D Simulation page: the numbers beside the stored 2-D run, the losses by part, the curve over the period, facts of the run.
// A number that was not calculated is said so in words; nothing here has a default value.
import React, { useMemo, useState } from 'react';
import { Alert, Box, MenuItem, Select, Table, TableBody, TableCell, TableHead, TableRow as Tr, Tooltip } from '@mui/material';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip as ChartTip, XAxis, YAxis } from 'recharts';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import LossBarList from '../common/LossBarList';
import { Card, useChangeWords } from './run3dUi';
import { fmt, fmtDiff, lossParts, periodRows, span, thousands, when, type RunDoc, type TableRow } from './run3dModel';

const cell = { fontSize: 13, py: 0.5, px: 0.5, whiteSpace: 'nowrap' } as const;
/** Notes that change what a number is worth: they are seen, not only found under the pointer. */
const SEEN = ['few_angles', 'sampled', 'ref_few_steps', 'ref_other_temp', 'ref_at_current', 'knee', 'sleeve_not_asked'];
/** Up to here the row stays plain: the limit is 2 % of the remanence lost for good, and a few cells at an edge are always beyond the knee. */
const MAGNET_LIMIT_PCT = 2, OF_THE_MAGNET = ['magnet_lost_pct', 'demag_volume_pct'];
/** Two motors differ by tenths of a percent in efficiency. */
const digits = (r: TableRow): number => (r.key === 'efficiency_pct' ? 4 : 3);
/** `said`: numbers of the run that its notes name.  `behind`: rows below the total. */
const Rows: React.FC<{ rows: TableRow[]; total?: TableRow; behind?: TableRow[]; said: Record<string, unknown> }> = ({ rows, total, behind, said }) => {
  const { t } = useTranslation('field3d');
  const line = (r: TableRow, bold = false): React.ReactNode => {
    const w = bold ? 700 : 400, name = t(r.notes.includes('sampled') ? 'row.torque_ripple_sampled' : `row.${r.key}`, { ...said, defaultValue: r.key }), notes = r.notes.map((n) => t(`note.${n}`, { ...said, defaultValue: '' })).filter(Boolean).join(' ');
    const open = r.notes.some((n) => SEEN.includes(n)), amber = r.notes.includes('few_angles') || (OF_THE_MAGNET.includes(r.key) && (r.value ?? 0) > MAGNET_LIMIT_PCT) ? 'warning.dark' : undefined;
    return <Tr key={r.key} data-row={r.key}>
      <TableCell sx={{ ...cell, fontWeight: w, whiteSpace: 'normal', cursor: notes ? 'help' : undefined }}><Tooltip title={open ? '' : notes} arrow enterTouchDelay={0}><span>{name}</span></Tooltip>{open && <Box component="span" data-testid="run3d-note" sx={{ color: amber, ml: 0.5 }}><HelpTip title={notes} /></Box>}</TableCell>
      {r.value === null
        ? <><TableCell align="right" colSpan={r.ref === null ? 3 : 1} sx={{ ...cell, whiteSpace: r.ref === null ? 'nowrap' : 'normal', fontStyle: 'italic', color: 'text.secondary' }}>{t(bold ? (r.notes.includes('not_settled') ? 'notSettled' : 'notComplete') : 'notCalculated')}</TableCell>{r.ref !== null && <><TableCell align="right" sx={cell}>{fmt(r.ref)} {r.unit}</TableCell><TableCell align="right" sx={cell}>–</TableCell></>}</>
        : <><TableCell align="right" sx={{ ...cell, fontWeight: w, color: amber }}>{fmt(r.value, digits(r))} {r.unit}</TableCell><TableCell align="right" sx={cell}>{r.ref === null ? '–' : fmt(r.ref, digits(r))}</TableCell><TableCell align="right" sx={cell}>{fmtDiff(r.diff, r.diff_unit)}</TableCell></>}
    </Tr>;
  };
  return <Table size="small" sx={{ tableLayout: 'fixed', '& td:first-of-type, & th:first-of-type': { pl: 0 }, '& td:last-of-type, & th:last-of-type': { pr: 0 } }}>
    <TableHead><Tr><TableCell sx={cell} /><TableCell align="right" sx={{ ...cell, width: '28%' }}>{t('col.3d')}</TableCell><TableCell align="right" sx={{ ...cell, width: '22%' }}>{t('col.2d')}</TableCell><TableCell align="right" sx={{ ...cell, width: '20%' }}>{t('col.diff')}</TableCell></Tr></TableHead>
    <TableBody>{rows.map((r) => line(r))}{total && line(total, true)}{behind?.map((r) => line(r))}</TableBody>
  </Table>;
};

/** The loss card of the 2-D page with the numbers of this run, the stored 2-D run as a thin bar under each. */
const LossCard: React.FC<{ rows: TableRow[] }> = ({ rows }) => {
  const { t } = useTranslation(['field3d', 'simulation']), parts = lossParts(rows); if (!parts.length) return null;
  const key = (colour: string, name: string, h = 10): React.ReactNode => <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}><Box sx={{ width: 14, height: h, bgcolor: colour }} />{name}</Box>;
  const name = (k: string): string => t(`row.${k}`, { defaultValue: k });
  return <Card title={t('simulation:page.lossesW')} testId="run3d-loss-bars" right={<Box sx={{ fontSize: 12 }}>W</Box>}>
    <LossBarList bars={parts.map((p) => ({ key: p.key, label: t(`simulation:page.loss.${p.key}`), w: p.w, more: p.more, beside: p.beside, warn: p.open.length > 0, text: t('bars.none'),
      tip: p.rows.length ? p.rows.map((r) => `${name(r.key)}: ${r.value === null ? t('notCalculated') : `${fmt(r.value)} W`}${r.ref === null ? '' : ` (2-D ${fmt(r.ref)} W)`}`).join('; ') : t(`bars.${p.key}`) }))} />
    <Box sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 1.5, mt: 1.25, fontSize: 12, color: 'text.secondary' }}>{key('var(--brand)', t('col.3d'))}{parts.some((p) => p.more) && key('color-mix(in srgb, var(--brand) 55%, white)', t('bars.ac'))}{parts.some((p) => p.beside !== null) && key('text.disabled', t('col.2d'), 5)}</Box>
  </Card>;
};

const CURVES = ['torque_Nm', 'emf_A_V', 'flux_linkage_A_Wb'] as const;
/** `empty`: what is said while there is no run to show (none yet, or one on its way). */
const Run3DTables: React.FC<{ run: RunDoc | null; empty: string }> = ({ run, empty }) => {
  const { t, i18n } = useTranslation('field3d'), { list } = useChangeWords();
  const names = useMemo(() => { if (!run) return []; const all = Object.keys(run.series).filter((c) => c !== 'theta_deg' && c !== 'electrical_deg'); return [...CURVES.filter((c) => all.includes(c)), ...all.filter((c) => !(CURVES as readonly string[]).includes(c))].filter((c) => periodRows(run, c).length > 0); }, [run]);
  const [curve, setCurve] = useState<string>('torque_Nm'), name = names.includes(curve) ? curve : names[0];
  if (!run) return <Card title={t('compare.title')} testId="run3d-compare"><Box sx={{ fontSize: 13 }}>{empty}</Box></Card>;
  const { tables: T } = run, pts = name ? periodRows(run, name) : [], mean2d = name === 'torque_Nm' ? T.main.find((r) => r.key === 'torque_mean_Nm')?.ref ?? null : null, wall = run.solver.wall_s ? span(run.solver.wall_s) : null;
  const open = T.losses.filter((r) => r.value === null), partly = open.length > 0 && open.length < T.losses.length;
  const taken = run.solver.taken_from_the_rotor_W ?? {};
  const said = { positions: run.states.length, slices: run.solver.magnet_slices ?? 0, slice: fmt(run.solver.magnet_slice_mm ?? 0), slots: fmt(run.solver.copper_beyond_dc_in_slots_W ?? 0), turns: fmt(run.solver.copper_beyond_dc_in_end_turns_W ?? 0), drag: fmt(Object.values(taken).reduce((a, b) => a + b, 0)), eddies: fmt(T.losses.reduce((a, r) => a + (r.key in taken ? r.value ?? 0 : 0), 0)), upTo: fmt(run.solver.end_turns_up_to_harmonic ?? null), sigma: fmt(1e-6 * (run.solver.shaft_conductivity_S_m ?? 0)), stated: String(run.solver.shaft_conductivity_of_the_card ?? true), factor: fmt(T.two_d.end_factor ?? null, 4), band: fmt(run.solver.sleeve_conductivity_S_m ?? null) };
  const thin = run.solver.thin_iron;
  const source = T.two_d.source ? t(`source2d.${T.two_d.source}`, { date: when(T.two_d.computed_at, i18n.language, true) }) : '';
  const facts: Array<[string, string]> = [
    [t('fact.mesh'), run.mesh.cells ? t(`fact.${run.mesh.kind}`, { n: thousands(run.mesh.cells) }) : t('notMeasured')], [t('fact.unknowns'), run.mesh.unknowns ? thousands(run.mesh.unknowns) : t('notMeasured')],
    [t('fact.time'), wall ? t(`time.${wall.unit}`, { value: wall.value }) : t('notMeasured')], [t('fact.memory'), run.solver.peak_gb ? `${run.solver.peak_gb} GB` : t('notMeasured')],
    [t('fact.converged'), run.solver.converged === true ? (typeof run.solver.error_bound === 'number' ? t('fact.bound', { value: fmt(100 * run.solver.error_bound, 2) }) : t('yes')) : run.solver.converged === false ? t('no') : t('notMeasured')], [t('fact.coil'), run.has_coil ? t('yes') : t('fact.noCoil')],
    ...(thin ? [[t('fact.thin'), typeof thin.across === 'number' ? t('fact.thinHas', { across: fmt(thin.across, 2), at: fmt(thin.at_mm ?? null, 2) }) : t(thin.asked > 0 ? 'fact.thinNone' : 'fact.thinOff')] as [string, string]] : [])];
  return <>
    <LossCard rows={T.losses} />
    <Card title={t('compare.title')} tip={[t('compare.tip'), source].filter(Boolean).join(' ')} testId="run3d-compare">
      {T.two_d.missing && <Alert severity="info" sx={{ py: 0, mb: 0.5, fontSize: 13 }}>{T.two_d.differs?.length ? t('missing2d.other_motor_named', { changes: list(T.two_d.differs) }) : t(`missing2d.${T.two_d.missing}`)}</Alert>}
      {T.two_d.checked === false && <Alert severity="warning" sx={{ py: 0, mb: 0.5, fontSize: 13 }}>{t('unchecked2d')}</Alert>}
      <Rows rows={T.main} said={said} />
      {T.main.some((r) => r.value !== null && r.ref !== null) && <Box data-testid="run3d-scope" sx={{ mt: 0.5, fontSize: 12, color: 'text.secondary' }}>{t('compare.scope')}</Box>}
    </Card>
    <Card title={t('losses.title')} testId="run3d-losses"><Rows rows={T.losses} total={T.total} behind={T.shaft} said={said} />
      {partly && <Box data-testid="run3d-open-losses" sx={{ mt: 0.5, fontSize: 12, color: 'text.secondary' }}>{t('losses.open', { parts: open.map((r) => t(`openPart.${r.key}`, { defaultValue: t(`row.${r.key}`, { defaultValue: r.key }) })).join(', ') })}</Box>}
      {T.total.value !== null && !!T.left_out?.length && <Box data-testid="run3d-left-out" sx={{ mt: 0.5, fontSize: 12, color: 'text.secondary' }}>{t('leftOut.title', { parts: T.left_out.map((k) => t(`leftOut.${k}`, { ...said, defaultValue: k })).join(', ') })}</Box>}
    </Card>
    <Card title={t('period.title')} testId="run3d-period" right={names.length > 1 ? <Select size="small" value={name} onChange={(e) => setCurve(e.target.value)} inputProps={{ 'aria-label': t('period.title') }}>{names.map((c) => <MenuItem key={c} value={c}>{t(`curve.${c}`, { defaultValue: c })}</MenuItem>)}</Select> : undefined}>
      {pts.length ? <Box sx={{ height: 170 }}><ResponsiveContainer width="100%" height="100%"><LineChart data={pts} margin={{ top: 6, right: 8, left: -6, bottom: 0 }}>
        <CartesianGrid stroke="var(--line)" vertical={false} /><XAxis dataKey="angle" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 12 }} tickFormatter={(v: number) => `${Math.round(v)}°`} />
        <YAxis domain={['auto', 'auto']} tick={{ fontSize: 12 }} width={52} tickFormatter={(v: number) => fmt(v)} /><ChartTip formatter={(v) => [fmt(Number(v), 4), t(`curve.${name}`, { defaultValue: name })]} labelFormatter={(v) => `${Number(v).toFixed(1)}°`} />
        {mean2d !== null && <ReferenceLine y={mean2d} stroke="#b45309" strokeDasharray="5 4" label={{ value: t('period.mean2d'), fontSize: 12, position: 'insideTopRight' }} />}
        <Line dataKey="value" stroke="#2563eb" strokeWidth={2} dot={pts.length < 30} isAnimationActive={false} />
      </LineChart></ResponsiveContainer></Box> : <Box sx={{ fontSize: 13, fontStyle: 'italic', color: 'text.secondary' }}>{t('notCalculated')}</Box>}
    </Card>
    <Card title={t('fact.title')} testId="run3d-facts">
      <Table size="small"><TableBody>{facts.map(([k, v]) => <Tr key={k}><TableCell sx={{ ...cell, pl: 0 }}>{k}</TableCell><TableCell align="right" sx={{ ...cell, pr: 0, whiteSpace: 'normal' }}>{v}</TableCell></Tr>)}</TableBody></Table>
      {run.warnings.map((w) => <Alert key={w} severity="warning" sx={{ py: 0, mt: 0.5, fontSize: 13 }}>{(/^[a-z_]+$/.test(w) ? t(`warning.${w}`, { defaultValue: w }) : w)}</Alert>)}
    </Card>
  </>;
};
export default Run3DTables;
