// Left column of the 3-D Simulation page: the settings that belong to 3-D only, what the run will take, Start, Cancel and progress.
import React from 'react';
import { Alert, Box, Button, LinearProgress, Link, MenuItem, Select, ToggleButton, ToggleButtonGroup, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import HelpTip from '../common/HelpTip';
import { Card, Row } from './run3dUi';
import { NumberBox, useSettingRows } from './settingRows';
import { PRESETS } from './useRun3DPlan';
import { countOf, coupledProgress, HEATING_MODES, problemText, span, thousands, waitsFor, type HeatingMode, type Plan, type Progress, type Settings } from './run3dModel';

export interface SettingsProps {
  plan: Plan | null;
  preset: 'quick' | 'final' | null;
  heating: HeatingMode;
  onHeating: (mode: HeatingMode) => void;
  onPreset: (p: 'quick' | 'final') => void;
  busy: Progress | null;
  /** the run in work belongs to another motor */
  foreign: boolean;
  starting: boolean;
  error: string | null;
  /** to Mesh > 3D, where the preset and the sizes are chosen */
  onMesh: () => void;
  onChange: (s: Settings) => void;
  onStart: () => void;
  onCancel: () => void;
}

const Run3DSettings: React.FC<SettingsProps> = ({ plan, preset, heating, onHeating, busy, foreign, starting, error, onPreset, onMesh, onChange, onStart, onCancel }) => {
  const { t } = useTranslation('field3d'), rows = useSettingRows(plan, onChange, heating === 'off' ? undefined : 'period');
  if (!plan || !rows) return <Card title={t('settings.title')} testId="run3d-settings">{error ? <Alert severity="error">{error}</Alert> : <LinearProgress />}</Card>;
  const s = plan.settings, caps = plan.capabilities, { choice, box, say, set } = rows;
  const e = plan.estimate, time = e?.seconds != null ? span(e.seconds) : null, mine = !!busy && !foreign;
  const left = busy?.left_s != null ? span(busy.left_s) : null, heatProgress = busy ? coupledProgress(busy) : null;
  return <Card title={t('settings.title')} tip={t('settings.tip')} testId="run3d-settings">
    {heating === 'off' && choice('solve_type', ['no_load', 'static', 'period'], caps.solve_types)}
    {heating === 'off' ? box('n_angles') : <Row label={t('set.n_angles')} tip={t('tip.coupledAngles')}><Typography sx={{ fontSize: 13 }}>{t('coupled.angles')}</Typography></Row>}
    {choice('coil_model', ['strip', 'simplified'], caps.coil_models)}
    <Row label={t('set.heating')} tip={t('tip.heating')}>
      <Select size="small" value={heating} onChange={(e) => onHeating(e.target.value as HeatingMode)} inputProps={{ 'aria-label': t('set.heating') }} sx={{ maxWidth: 178 }}>
        {HEATING_MODES.map((v) => <MenuItem key={v} value={v}>{t(`choice.heating.${v}`)}</MenuItem>)}
      </Select>
    </Row>
    <Row label={t('mesh3d.title')} tip={t('mesh3d.lineTip')}>
      <Box data-testid="run3d-mesh-line" sx={{ fontSize: 13, textAlign: 'right' }}>{t('mesh3d.line', { gap: String(s.h_gap_mm), iron: String(s.h_solid_mm) })}{' '}
        <Link component="button" type="button" underline="hover" onClick={onMesh} data-testid="run3d-to-mesh" sx={{ fontSize: 13, verticalAlign: 'baseline' }}>{t('mesh3d.link')}</Link></Box>
    </Row>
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
    <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1, mt: 1 }}>
      {heating === 'off' && <Tooltip title={t('settings.presetTip')} arrow><ToggleButtonGroup exclusive size="small" value={preset} onChange={(_, v) => { if (v) onPreset(v as 'quick' | 'final'); }} aria-label={t('settings.presets')}>
        {PRESETS.map((p) => <ToggleButton key={p} value={p} sx={{ px: 1.25, py: 0.25, textTransform: 'none', fontSize: 13 }}>{t(`preset.${p}`)}</ToggleButton>)}
      </ToggleButtonGroup></Tooltip>}
      <Button variant="contained" size="small" disabled={!!busy || starting || plan.problems.length > 0} onClick={onStart} data-testid="run3d-start">{t('start')}</Button>
      <Button variant="outlined" size="small" disabled={!mine} onClick={onCancel} data-testid="run3d-cancel">{t('cancel')}</Button>
    </Box>
    {busy && <Box sx={{ mt: 1 }} data-testid="run3d-progress">
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1, fontSize: 13, mb: 0.5 }}>
        <span title={busy.text || undefined}>{foreign ? t('progress.foreign') : busy.status === 'queued' ? t(waitsFor(busy)) : heatProgress?.pass != null ? '' : `${t(`stage.${busy.stage || 'mesh'}`, { defaultValue: busy.stage })}${countOf(busy.text)}`}{heatProgress && <span>{heatProgress.pass !== null && ` ${t('coupled.pass')} ${heatProgress.pass} / ${heatProgress.passes ?? t('coupled.unavailable')}`}{heatProgress.temperatures.filter(([k]) => ['winding', 'coil', 'magnet', 'bearing'].includes(k)).map(([k, v]) => `, ${t(`coupled.temperature.${k}`, { defaultValue: k })} ${v.toFixed(1)} °C`)}</span>}</span>
        {left && busy.status === 'running' && <span>{t('progress.left', { time: t(`time.${left.unit}`, { value: left.value }) })}</span>}
      </Box>
      <LinearProgress variant={busy.status === 'running' ? 'determinate' : 'indeterminate'} value={Math.round(100 * Math.max(busy.fraction, busy.left_s != null ? busy.elapsed_s / Math.max(busy.elapsed_s + busy.left_s, 1) : 0))} />
    </Box>}
  </Card>;
};
export default Run3DSettings;
