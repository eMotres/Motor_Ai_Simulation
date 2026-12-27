// Left column of "Flow and heat (CFD)": the settings only a flow run has, what the run will take (from measured runs, or in words that there are none), start, progress, stop.
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, LinearProgress, MenuItem, Select, Switch, TextField, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { CASES, FINENESS, fmt, hour, live, span, typed, when, type Plan, type Problem, type Run, type Settings } from './flowModel';
import { Card, Line } from './flowUi';
import { RoundsTable, said, shapeText } from './FlowTables';

type T = ReturnType<typeof useTranslation>['t'];
/** A refusal in the language of the page; the server's English text when this page does not know its code. */
export const problemText = (t: T, p: Problem): string => {
  const field = t(`set.${p.field}`, { defaultValue: p.field }), parts = (p.values?.parts ?? []) as { key: string; value: number; low: number; high: number; shown?: string }[];
  return t(`problem.${p.code}`, { field, low: p.values?.low as number, high: p.values?.high as number, size: p.values?.size as number, defaultValue: p.text,
    parts: parts.map((x) => t(`area.${x.key}`, { value: x.shown ?? fmt(x.value), low: x.low, high: x.high, defaultValue: x.key })).join('; ') });
};
export const spanText = (t: T, seconds: number): string => { const s = span(seconds); return t(`time.${s.unit}`, { value: s.value }); };
/** Since when an order has no place on the server and how many come before it; what is not known is left out. */
export const waitText = (t: T, w: NonNullable<Run['waiting']>, lang: string): string =>
  [w.since != null ? t('waits.since', { when: hour(w.since, lang) }) : t('waits.place'), w.before != null ? t('waits.before', { n: w.before }) : ''].filter(Boolean).join(', ');

const NumberBox: React.FC<{ value: string | number; error?: string; label: string; onCommit: (v: number | string) => void }> = ({ value, error, label, onCommit }) => {
  const [text, setText] = useState(String(value));
  useEffect(() => { setText(String(value)); }, [value]);
  const commit = (): void => { if (text !== String(value)) onCommit(typed(text)); };
  return <TextField size="small" value={text} error={!!error} title={error} onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
    slotProps={{ htmlInput: { 'aria-label': label, inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width: 84 }} />;
};

export interface FlowSettingsProps {
  plan: Plan | null; run: Run | null; starting: boolean; error: string | null; own: boolean;
  onChange: (patch: Partial<Settings>) => void; onReset: () => void; onStart: () => void; onStop: () => void;
}
const FlowSettings: React.FC<FlowSettingsProps> = ({ plan, run, starting, error, own, onChange, onReset, onStart, onStop }) => {
  const { t, i18n } = useTranslation('flow');
  if (!plan) return <Card title={t('settings.title')} testId="flow-settings">{error ? <Alert severity="error">{error}</Alert> : <LinearProgress />}</Card>;
  const s = plan.settings, e = plan.engine, busy = live(run), no = plan.problems.find((p) => p.code === 'engine_none' || p.code === 'engine_silent');
  const say = (f: string): string | undefined => { const p = plan.problems.find((x) => x.field === f); return p && problemText(t, p); };
  const from = (k: string): string => (s[k as keyof Settings] === plan.defaults[k as keyof Settings] ? t(`basis.${['duty', 'closed'].includes(plan.defaults_basis[k]) ? plan.defaults_basis[k] : 'assumed'}`) : t('basis.typed'));
  const box = (k: 'air_speed_ms' | 'air_temp_c' | 'rpm', unit: string): React.ReactNode => (
    <Line label={t(`set.${k}`)} tip={`${t(`tip.${k}`)} ${from(k)}`}><NumberBox label={t(`set.${k}`)} value={s[k] ?? ''} error={say(k)} onCommit={(v) => onChange({ [k]: v } as Partial<Settings>)} /><Typography sx={{ fontSize: 13, width: 30 }}>{unit}</Typography></Line>);
  const cases = CASES.filter((c) => e.cases.includes(c));
  const x = plan.expected, shownProblems = plan.problems.filter((p) => p !== no), waits = run?.status === 'queued' ? run.waiting : null;
  return <Card title={t('settings.title')} tip={t('settings.tip')} testId="flow-settings" right={own ? <Button size="small" onClick={onReset} sx={{ textTransform: 'none', fontSize: 13, py: 0 }}>{t('settings.reset')}</Button> : undefined}>
    <Line label={t('set.case')} tip={t(`caseTip.${s.case}`)}>
      {cases.length > 1 ? <Select size="small" value={s.case} onChange={(ev) => onChange({ case: ev.target.value as Settings['case'] })} inputProps={{ 'aria-label': t('set.case') }} sx={{ maxWidth: 200 }}>
        {cases.map((c) => <MenuItem key={c} value={c}>{t(`case.${c}`)}</MenuItem>)}
      </Select> : <Box data-testid="flow-case" sx={{ fontSize: 13, fontWeight: 700, textAlign: 'right' }}>{t(`case.${s.case}`)}</Box>}
    </Line>
    {box('air_speed_ms', 'm/s')}{box('air_temp_c', '°C')}{box('rpm', 'rpm')}
    <Line label={t('set.fineness')} tip={t('tip.fineness')}>
      <ToggleButtonGroup exclusive size="small" value={s.fineness} onChange={(_, v) => { if (v) onChange({ fineness: v as Settings['fineness'] }); }} aria-label={t('set.fineness')}>
        {FINENESS.map((f) => <ToggleButton key={f} value={f} disabled={!e.fineness.includes(f)} sx={{ px: 1, py: 0.25, textTransform: 'none', fontSize: 13 }}>{t(`fineness.${f}`)}</ToggleButton>)}
      </ToggleButtonGroup>
    </Line>
    <Line label={t('set.coupled')} tip={t('tip.coupled')}><Switch size="small" checked={s.coupled} disabled={!e.coupled && !s.coupled} onChange={(ev) => onChange({ coupled: ev.target.checked })} slotProps={{ input: { 'aria-label': t('set.coupled') } }} /></Line>
    <Box sx={{ borderTop: '1px solid', borderColor: 'divider', mt: 0.5, pt: 0.5 }}>
      <Line label={t('expected.label')}>
        <Box data-testid="flow-expected" sx={{ fontSize: 13, fontWeight: 700, textAlign: 'right' }}>{x ? [spanText(t, 60 * x.minutes), x.memory_gb != null ? `${fmt(x.memory_gb)} GB` : t('expected.noMemory')].join(', ') : t('expected.none')}</Box>
        <HelpTip title={x ? t(`expected.${x.basis}`, { runs: x.runs, cpus: x.cpus ?? 0 }) : t('expected.noneTip')} />
      </Line>
    </Box>
    {(plan.hints ?? []).filter((h) => h.code !== 'shape_later').map((h) => <Alert key={h.code} severity={h.code === 'poles' ? 'info' : 'warning'} data-testid={`flow-hint-${h.code}`} sx={{ py: 0, my: 0.5, fontSize: 13 }}>{t(`hint.${h.code}`, { parts: shapeText(t, h.parts ?? []), poles: h.poles, flow: h.flow })}</Alert>)}
    {no && <Alert severity="info" data-testid="flow-no-solver" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{no.code === 'engine_silent' ? t('engine.silent', { when: when(e.last_seen, i18n.language) }) : t('engine.none')}</Alert>}
    {shownProblems.map((p) => <Alert key={`${p.field}${p.code}`} severity="error" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{problemText(t, p)}</Alert>)}
    {error && <Alert severity="error" data-testid="flow-error" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{error}</Alert>}
    {!busy && e.connected && !!plan.ahead && <Alert severity="info" data-testid="flow-ahead" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{t('waits.ahead', { n: plan.ahead })}</Alert>}
    {!busy && plan.hints?.some((h) => h.code === 'shape_later') && <Box data-testid="flow-hint-shape_later" sx={{ fontSize: 13, color: 'text.secondary', mt: 0.75 }}>{t('hint.shape_later')}</Box>}
    {!busy && <Button fullWidth variant="contained" disabled={starting || plan.problems.length > 0} onClick={onStart} data-testid="flow-start" sx={{ textTransform: 'none', mt: 0.5 }}>{t('start')}</Button>}
    {waits && <Box data-testid="flow-waits" sx={{ fontSize: 13, mt: 0.5 }}>{waitText(t, waits, i18n.language)}{!!run?.fraction && <LinearProgress variant="determinate" value={100 * run.fraction} sx={{ mt: 0.5 }} />}</Box>}
    {run && busy && !waits && <Box data-testid="flow-progress" sx={{ mt: 0.5 }}>
      <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, fontSize: 13 }}><b>{t(`status.${run.status}`, { defaultValue: run.status })}</b><Box sx={{ flex: 1 }} />{typeof run.fraction === 'number' && run.status === 'running' && <span>{Math.round(100 * run.fraction)} %</span>}</Box>
      <LinearProgress sx={{ my: 0.5 }} {...(typeof run.fraction === 'number' && run.status === 'running' ? { variant: 'determinate', value: 100 * run.fraction } : {})} />
      <Box sx={{ fontSize: 13 }}>{[run.stage && t(`stage.${run.stage}`, { defaultValue: run.stage }), said(t, run.text)].filter(Boolean).join(': ')}</Box>
      <Box sx={{ fontSize: 13 }}>{[typeof run.elapsed_s === 'number' ? t('elapsed', { time: spanText(t, run.elapsed_s) }) : '', typeof run.left_s === 'number' ? t('left', { time: spanText(t, run.left_s) }) : ''].filter(Boolean).join(', ')}</Box>
    </Box>}
    {run && busy && <>
      {!!run.passes?.length && <RoundsTable passes={run.passes} testId="flow-progress-rounds" />}
      {run.error && <Alert severity="warning" data-testid="flow-run-problem" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{said(t, run.error)}</Alert>}
      {run.can_stop && <Button fullWidth variant="outlined" color="error" disabled={run.status === 'stopping'} onClick={onStop} data-testid="flow-stop" sx={{ textTransform: 'none', mt: 0.75 }}>{t('stop')}</Button>}
    </>}
  </Card>;
};
export default FlowSettings;
