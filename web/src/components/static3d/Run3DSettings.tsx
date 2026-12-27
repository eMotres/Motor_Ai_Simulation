// Left column of the 3-D Simulation page: the settings that belong to 3-D only, what the run will take, Start, Cancel and progress.
import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, LinearProgress, MenuItem, Select, TextField, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { Card, Row } from './run3dUi';
import { countOf, idle, problemText, shown, span, thousands, typed, waitsFor, type Plan, type Progress, type Settings } from './run3dModel';

const NumberBox: React.FC<{ value: string | number; error?: string; disabled?: boolean; label: string; width?: number; onCommit: (v: number | string) => void }> = ({ value, error, disabled, label, width = 78, onCommit }) => {
  const [text, setText] = useState(String(value));
  useEffect(() => { setText(String(value)); }, [value]);
  const commit = (): void => { if (text !== String(value)) onCommit(typed(text)); };
  return <TextField size="small" value={text} error={!!error} disabled={disabled} title={error} onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); }}
    slotProps={{ htmlInput: { 'aria-label': label, inputMode: 'decimal', style: { textAlign: 'right' } } }} sx={{ width }} />;
};

export interface SettingsProps {
  plan: Plan | null;
  preset: string;
  busy: Progress | null;
  /** the run in work belongs to another motor */
  foreign: boolean;
  starting: boolean;
  error: string | null;
  onPreset: (p: 'quick' | 'final') => void;
  onChange: (s: Settings) => void;
  onStart: () => void;
  onCancel: () => void;
}

const Run3DSettings: React.FC<SettingsProps> = ({ plan, preset, busy, foreign, starting, error, onPreset, onChange, onStart, onCancel }) => {
  const { t } = useTranslation('field3d');
  if (!plan) return <Card title={t('settings.title')} testId="run3d-settings">{error ? <Alert severity="error">{error}</Alert> : <LinearProgress />}</Card>;
  const s = plan.settings, caps = plan.capabilities, solve = String(s.solve_type), of = (f: string) => plan.problems.find((p) => p.field === f);
  const say = (f: string): string | undefined => { const p = of(f); return p && problemText(t, p); };
  const why = (f: string): string | undefined => { const w = idle(f, solve, caps); return w ? t(`idle.${w}`) : undefined; };
  const set = (k: string, v: string | number): void => onChange({ ...s, [k]: v });
  const choice = (k: string, all: readonly (string | number)[], have: readonly (string | number)[]): React.ReactNode => (
    <Row label={t(`set.${k}`)} tip={why(k) ?? t(`tip.${k}`)} muted={!!why(k)}>
      <Select size="small" value={String(s[k] ?? '')} disabled={!!why(k)} error={!!of(k)} onChange={(e) => set(k, k === 'element_order' ? Number(e.target.value) : e.target.value)}
        inputProps={{ 'aria-label': t(`set.${k}`) }} sx={{ maxWidth: 178 }}>
        {all.map((v) => <MenuItem key={v} value={String(v)} disabled={!have.includes(v)}>{t(`choice.${k}.${v}`, { deg: plan.machine.sector_deg })}{have.includes(v) ? '' : ` (${t('notYet')})`}</MenuItem>)}
      </Select>
    </Row>);
  const box = (k: string, unit = ''): React.ReactNode => (
    <Row label={t(`set.${k}`)} tip={why(k) ?? t(`tip.${k}`)} muted={!!why(k)}><NumberBox label={t(`set.${k}`)} value={s[k] as number} disabled={!!why(k)} error={say(k)} onCommit={(v) => set(k, v)} /><Typography sx={{ fontSize: 13, width: 24 }}>{unit}</Typography></Row>);
  const several = (label: string, all: string[], unit = ''): React.ReactNode => { const keys = all.filter((k) => shown(k, caps)); return keys.length > 0 && (
    <Row label={t(`set.${label}`)} tip={`${t(`tip.${label}`)}${keys.some(why) ? ` ${t('idle.some', { fields: keys.filter(why).map((k) => t(`set.${k}`)).join(', ') })}` : ''}`}>
      {keys.map((k) => <NumberBox key={k} width={keys.length > 2 ? 46 : 56} label={t(`set.${k}`)} value={s[k] as number} disabled={!!why(k)} error={say(k)} onCommit={(v) => set(k, v)} />)}<Typography sx={{ fontSize: 13, width: 24 }}>{unit}</Typography>
    </Row>); };
  const e = plan.estimate, time = e?.seconds != null ? span(e.seconds) : null, mine = !!busy && !foreign;
  const left = busy?.left_s != null ? span(busy.left_s) : null;
  return <Card title={t('settings.title')} tip={t('settings.tip')} testId="run3d-settings" right={
    <ToggleButtonGroup exclusive size="small" value={preset} onChange={(_, v) => { if (v) onPreset(v as 'quick' | 'final'); }} aria-label={t('settings.presets')}>
      {(['quick', 'final'] as const).map((p) => <ToggleButton key={p} value={p} sx={{ px: 1.25, py: 0.25, textTransform: 'none', fontSize: 13 }}>{t(`preset.${p}`)}</ToggleButton>)}
    </ToggleButtonGroup>}>
    {choice('solve_type', ['no_load', 'static', 'period'], caps.solve_types)}
    {box('n_angles')}
    {choice('coil_model', ['strip', 'simplified'], caps.coil_models)}
    {choice('symmetry', ['sector_half', 'sector'], caps.symmetries)}
    {shown('element_order', caps) && choice('element_order', [1, 2], caps.element_orders)}
    {box('h_gap_mm', 'mm')}{box('h_solid_mm', 'mm')}{shown('n_thin', caps) && box('n_thin')}{box('h_end_mm', 'mm')}
    {several('slabs', ['h_stack_mm', 'h_winding_mm'], 'mm')}
    {several('layers', ['layers_stack', 'layers_end', 'layers_air'])}
    {several('air', ['air_radial', 'air_axial'], '× R')}
    <Row label={t('set.tol')} tip={t('tip.tol')}><NumberBox label={t('set.tol')} value={typeof s.tol === 'number' ? Number((s.tol * 100).toPrecision(6)) : String(s.tol)} error={say('tol')} onCommit={(v) => set('tol', typeof v === 'number' ? v / 100 : v)} /><Typography sx={{ fontSize: 13, width: 24 }}>%</Typography></Row>
    <Box sx={{ borderTop: '1px solid', borderColor: 'divider', mt: 0.75, pt: 0.75 }}>
      <Row label={t('expected.label')}>
        <Box data-testid="run3d-expected" sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', columnGap: 1.25, ml: 1, fontSize: 13, fontWeight: 700 }}>
          {e ? <><span>{time ? t(`time.${time.unit}`, { value: time.value }) : t('expected.noTime')}</span><span>{e.memory_gb != null ? `${e.memory_gb} GB` : t('expected.noMemory')}</span><span>{t('expected.cells', { value: thousands(e.cells) })}</span></> : <span>–</span>}
        </Box>
        {e?.basis && <HelpTip title={`${t('expected.basis', { from: e.basis.from, cells: thousands(e.basis.cells), time: t(`time.${span(e.basis.seconds).unit}`, { value: span(e.basis.seconds).value }) })} ${e.memory_basis ? t('expected.memoryBasis', { from: e.memory_basis }) : t('expected.memoryNone')}${e.daxis_s ? ` ${t('expected.daxis', { n: e.daxis_s })}` : ''} ${t('expected.limits', { memory: plan.limits.memory_gb, process: plan.limits.process_gb ?? plan.limits.memory_gb })}`} />}
      </Row>
    </Box>
    {plan.problems.map((p) => <Alert key={`${p.field}${p.text}`} severity="error" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{problemText(t, p)}</Alert>)}
    {error && <Alert severity="error" sx={{ py: 0, my: 0.5, fontSize: 13 }}>{error}</Alert>}
    <Box sx={{ display: 'flex', gap: 1, mt: 1 }}>
      <Button variant="contained" size="small" disabled={!!busy || starting || plan.problems.length > 0} onClick={onStart} data-testid="run3d-start">{t('start')}</Button>
      <Button variant="outlined" size="small" disabled={!mine} onClick={onCancel} data-testid="run3d-cancel">{t('cancel')}</Button>
    </Box>
    {busy && <Box sx={{ mt: 1 }} data-testid="run3d-progress">
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1, fontSize: 13, mb: 0.5 }}>
        <span title={busy.text || undefined}>{foreign ? t('progress.foreign') : busy.status === 'queued' ? t(waitsFor(busy)) : `${t(`stage.${busy.stage || 'mesh'}`, { defaultValue: busy.stage })}${countOf(busy.text)}`}</span>
        {left && busy.status === 'running' && <span>{t('progress.left', { time: t(`time.${left.unit}`, { value: left.value }) })}</span>}
      </Box>
      <LinearProgress variant={busy.status === 'running' ? 'determinate' : 'indeterminate'} value={Math.round(100 * Math.max(busy.fraction, busy.left_s != null ? busy.elapsed_s / Math.max(busy.elapsed_s + busy.left_s, 1) : 0))} />
    </Box>}
  </Card>;
};
export default Run3DSettings;
