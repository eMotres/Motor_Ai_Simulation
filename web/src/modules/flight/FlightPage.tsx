/** Flight (Simulation menu): a multirotor of OUR motor, propeller and pack flown by the geometric SE(3) controller.
 *  Staff only (the routes are).  The page computes nothing: it sends the vehicle and the mission to /api/flight/run and plots the answer.
 *  Frame numbers carry a source; a placeholder is shown as such and is never presented as data. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, MenuItem, Paper, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';

import HelpTip from '../../components/common/HelpTip';
import { useRememberedView } from '../../lib/useRememberedView';
import { flightApi } from './api';
import FlightCharts from './FlightCharts';
import { SOURCES, defaultEditor, placeholderKeys, toBody, validateEditor, type FlightEditor } from './plain';
import type { BatchState, FlightOptions, FlightRun, FrameKey, FrameSource } from './types';

const motorKey = (die: string | null, config: string | null, card: string | null, kind: string | null) => [die ?? '', config ?? '', card ?? '', kind ?? ''].join('\u0001');

const SRC_COLOR: Record<FrameSource, string> = { placeholder: '#f59e0b', measured: '#34d399', cad: '#38bdf8' };

export default function FlightPage() {
  const { t } = useTranslation('flight');
  const [ed, setEd] = useRememberedView<FlightEditor>('flight.editor', defaultEditor(), validateEditor);
  const [opts, setOpts] = useState<FlightOptions | null>(null);
  const [run, setRun] = useState<FlightRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bad, setBad] = useState<Record<string, string>>({});
  const abort = useRef<AbortController | null>(null);
  const [batch, setBatch] = useState<BatchState | null>(null);          // a mission over the request cap: a queue job, polled

  useEffect(() => {
    const ctl = new AbortController();
    flightApi.options(ctl.signal).then(setOpts).catch((e) => { if (e?.name !== 'AbortError') setError(e instanceof Error ? e.message : String(e)); });
    return () => ctl.abort();
  }, []);
  useEffect(() => () => abort.current?.abort(), []);
  // a remembered selection that the picker now marks unusable (or no longer lists) is dropped, never flown by surprise
  useEffect(() => {
    if (!opts) return;
    const m = opts.motors.find((x) => motorKey(x.die, x.config, x.card_id, x.kind) === motorKey(ed.die, ed.config, ed.cardId, ed.motorKind));
    const badMotor = (ed.die || ed.config || ed.cardId) && (!m || !!m.unusable);
    const badProp = ed.propId && !opts.propellers.some((p) => p.id === ed.propId);
    if (badMotor || badProp) setEd({ ...ed, ...(badMotor ? { die: '', config: '', cardId: '', motorKind: '' } : {}), ...(badProp ? { propId: '' } : {}) });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts]);

  const set = <K extends keyof FlightEditor>(k: K, v: FlightEditor[K]) => setEd({ ...ed, [k]: v });
  const setSrc = (k: FrameKey, v: FrameSource) => setEd({ ...ed, src: { ...ed.src, [k]: v } });
  const holes = useMemo(() => placeholderKeys(ed), [ed]);

  useEffect(() => {
    if (!batch || !['queued', 'running'].includes(batch.status)) return;
    const id = setInterval(() => {
      flightApi.batch(batch.run_id).then((b) => {
        setBatch(b);
        if (b.status === 'done' && b.run) { setRun(b.run); setBusy(false); }
        else if (b.status === 'failed' || b.status === 'interrupted') { setError(b.error ?? t(`batch.${b.status}`)); setBusy(false); }
        else if (b.status === 'stopped') setBusy(false);
      }).catch((e) => { setError(e instanceof Error ? e.message : String(e)); setBusy(false); });
    }, 2000);
    return () => clearInterval(id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batch?.run_id, batch?.status]);

  const stopBatch = useCallback(() => { if (batch) void flightApi.stopBatch(batch.run_id).catch(() => undefined); }, [batch]);

  const start = async () => {
    const built = toBody(ed);
    setBad(built.errors);
    if (!built.vehicle) { setError(t('invalid')); return; }
    abort.current?.abort();
    const ctl = new AbortController(); abort.current = ctl;
    setBusy(true); setError(null); setBatch(null);
    const steps = Math.round(Number(ed.duration) / Number(ed.dt));
    let queued = false;
    try {
      if (opts && steps > opts.max_steps) {           // too long for a request: submit it to the queue and poll
        const r = await flightApi.startBatch(built.vehicle, built.mission);
        setBatch({ run_id: r.run_id, status: r.status as BatchState['status'], total: r.total, position: r.position });
        queued = true;
        return;
      }
      setRun(await flightApi.run(built.vehicle, built.mission, ctl.signal));
    }
    catch (e) { if ((e as { name?: string })?.name !== 'AbortError') setError(e instanceof Error ? e.message : String(e)); }
    finally { if (!queued) setBusy(false); }
  };

  const field = (k: keyof FlightEditor, label: string, unit?: string, tip?: string) => (
    <TextField size="small" value={String(ed[k])} onChange={(e) => set(k, e.target.value as never)} error={!!bad[k]}
      label={unit ? `${label}, ${unit}` : label}
      InputProps={{ endAdornment: tip ? <HelpTip title={tip} /> : undefined }} InputLabelProps={{ shrink: true }}
      inputProps={{ 'aria-label': label, 'data-unit': unit }} sx={{ minWidth: 0 }} />
  );
  const srcChip = (k: FrameKey) => (
    <TextField select size="small" value={ed.src[k]} onChange={(e) => setSrc(k, e.target.value as FrameSource)} data-testid={`src-${k}`}
      sx={{ minWidth: 118, '& .MuiSelect-select': { color: SRC_COLOR[ed.src[k]], fontWeight: 600 } }}>
      {SOURCES.map((s) => <MenuItem key={s} value={s}>{t(`source.${s}`)}</MenuItem>)}
    </TextField>
  );
  const row = (k: FrameKey, _label: string, fields: React.ReactNode, tip?: string) => (
    <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(90px, 1fr))', gap: 1, flex: 1 }}>{fields}</Box>
      {srcChip(k)}
      {tip ? <HelpTip title={tip} /> : null}
    </Box>
  );
  const s = run?.summary;
  const fmt = (v: number | null | undefined, d = 3) => (v == null || !Number.isFinite(v) ? '–' : Number(v).toPrecision(d));

  return (
    <Box sx={{ p: 2, display: 'grid', gridTemplateColumns: { xs: '1fr', lg: '420px 1fr' }, gap: 2, alignItems: 'start' }} data-testid="flight-page">
      <Paper sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
        <Typography sx={{ fontWeight: 700, fontSize: 14 }}>{t('vehicle')}</Typography>
        <TextField select size="small" label={t('motor')} value={ed.die || ed.config || ed.cardId ? motorKey(ed.die, ed.config, ed.cardId, ed.motorKind) : ''} error={!!bad.motor}
          onChange={(e) => { const m = (opts?.motors ?? []).find((x) => motorKey(x.die, x.config, x.card_id, x.kind) === String(e.target.value)); if (m) setEd({ ...ed, die: m.die ?? '', config: m.config ?? '', cardId: m.card_id ?? '', motorKind: m.kind }); }}
          InputLabelProps={{ shrink: true }}>
          {(opts?.motors ?? []).map((m) => <MenuItem key={motorKey(m.die, m.config, m.card_id, m.kind)} value={motorKey(m.die, m.config, m.card_id, m.kind)} disabled={!!m.unusable}>{m.name}{m.kind !== 's1' ? ` · ${t(`motorKind.${m.kind}`)}` : ''}{m.application === null ? ` · ${t('applicationNotSet')}` : ''}{m.unusable ? ` — ${m.unusable}` : ''}</MenuItem>)}
        </TextField>
        <TextField select size="small" label={t('propeller')} value={ed.propId} error={!!bad.propId} onChange={(e) => set('propId', e.target.value)} InputLabelProps={{ shrink: true }}>
          {(opts?.propellers ?? []).map((p) => <MenuItem key={p.id} value={p.id}>{p.id} · {p.diameter_mm} mm</MenuItem>)}
        </TextField>
        {field('vRef', t('vRef'), 'V', t('vRefTip'))}

        <Typography sx={{ fontWeight: 600, fontSize: 13, mt: 0.5 }}>{t('frame')}</Typography>
        <TextField select size="small" label={t('layout')} value={ed.layout} onChange={(e) => set('layout', e.target.value as FlightEditor['layout'])} InputLabelProps={{ shrink: true }}>
          {(['quad_x', 'hex', 'octo'] as const).map((l) => <MenuItem key={l} value={l}>{t(`layoutName.${l}`)}</MenuItem>)}
        </TextField>
        {row('arm_m', t('arm'), field('arm', t('arm'), 'm'))}
        {row('mass_kg', t('mass'), field('mass', t('mass'), 'kg'), t('massTip'))}
        {row('inertia_kgm2', t('inertia'), <>{field('ixx', 'Ixx', 'kg·m²')}{field('iyy', 'Iyy', 'kg·m²')}{field('izz', 'Izz', 'kg·m²')}</>, t('inertiaTip'))}
        {row('drag_area_m2', t('dragArea'), field('cda', t('dragArea'), 'm²'))}
        {row('rotor_inertia_kgm2', t('rotorInertia'), field('jr', t('rotorInertia'), 'kg·m²'), t('rotorInertiaTip'))}
        {holes.length > 0 && <Alert severity="warning" sx={{ py: 0 }} data-testid="placeholder-alert">{t('placeholderAlert', { n: holes.length })}</Alert>}

        <Typography sx={{ fontWeight: 600, fontSize: 13, mt: 0.5 }}>{t('battery')}</Typography>
        <Box sx={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr 1fr', gap: 1 }}>
          <TextField select size="small" label={t('chemistry')} value={ed.chemistry} onChange={(e) => set('chemistry', e.target.value)} InputLabelProps={{ shrink: true }}>
            {Object.entries(opts?.chemistries ?? { lipo: { label: 'LiPo' } }).map(([k, v]) => <MenuItem key={k} value={k}>{(v as { label: string }).label}</MenuItem>)}
          </TextField>
          {field('cells', t('cells'))}
          {field('ah', t('capacity'), 'Ah')}
        </Box>
        <Typography sx={{ fontWeight: 600, fontSize: 13, mt: 0.5 }}>{t('controller')}</Typography>
        <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1 }}>
          {field('iBw', t('currentBw'), 'Hz', t('currentBwTip'))}
          {field('avionics', t('avionics'), 'W')}
        </Box>

        <Typography sx={{ fontWeight: 700, fontSize: 14, mt: 1 }}>{t('mission')}</Typography>
        <TextField select size="small" label={t('trajectory')} value={ed.kind} onChange={(e) => set('kind', e.target.value as FlightEditor['kind'])} InputLabelProps={{ shrink: true }}>
          {(['hover', 'goto', 'helix'] as const).map((k) => <MenuItem key={k} value={k}>{t(`trajectoryName.${k}`)}</MenuItem>)}
        </TextField>
        <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 1 }}>
          {field('duration', t('duration'), 's')}
          {field('dt', t('step'), 's', t('stepTip', { max: opts?.max_steps ?? 40000 }))}
          {field('tilt', t('startTilt'), '°', t('startTiltTip'))}
          {field('z', t('height'), 'm')}
          {ed.kind === 'goto' && <>{field('gx', 'x', 'm')}{field('gy', 'y', 'm')}{field('gz', 'z', 'm')}{field('gT', t('moveTime'), 's')}</>}
          {ed.kind === 'helix' && <>{field('radius', t('radius'), 'm')}{field('period', t('period'), 's')}{field('climb', t('climb'), 'm/s')}{field('headingRate', t('headingRate'), '°/s')}</>}
        </Box>
        <Button variant="contained" onClick={() => void start()} disabled={busy || !opts} data-testid="flight-run" sx={{ textTransform: 'none' }}>
          {busy ? <CircularProgress size={18} /> : t('run')}
        </Button>
      </Paper>

      <Paper sx={{ p: 1.5, minWidth: 0 }}>
        {batch && (batch.status === 'queued' || batch.status === 'running') && (
          <Alert severity="info" sx={{ py: 0, mb: 1 }} data-testid="flight-batch" action={<Button size="small" onClick={stopBatch}>{t('batch.stop')}</Button>}>
            {batch.status === 'queued' ? t('batch.queued', { position: batch.position ?? 0 }) : t('batch.running', { done: batch.done ?? 0, total: batch.total ?? 0 })}
          </Alert>
        )}
        {batch?.status === 'stopped' && <Alert severity="warning" sx={{ py: 0, mb: 1 }}>{t('batch.stopped')}</Alert>}
        {error && <Alert severity="error" sx={{ py: 0, mb: 1 }} data-testid="flight-error">{error}</Alert>}
        {!run && !error && !batch && <Typography sx={{ color: 'var(--text-2)', fontSize: 13 }}>{t('noRun')}</Typography>}
        {run && s && (
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
              {run.warnings.filter((w) => !w.startsWith('the requested motor speed was above the best-angle voltage limit in ')
                && !w.startsWith('the requested motor speed was beyond the available motor map speed in ')
                && !w.startsWith('it is not known whether these motor points use the best current angle')).map((w, i) => <Chip key={i} size="small" color="warning" variant="outlined" label={w} sx={{ height: 'auto', '& .MuiChip-label': { whiteSpace: 'normal', py: 0.25 } }} />)}
              {(s.speed_unreached_steps ?? 0) > 0 && <Tooltip title={t(run.motor.angle_unverified || !run.motor.voltage_limit_modelled ? 'speedMapUnreachedTip' : 'speedUnreachedTip')}><Chip size="small" color="warning" variant="outlined" label={t('speedUnreached', { n: s.speed_unreached_steps })} /></Tooltip>}
              {run.motor.angle_unverified && <Tooltip title={t('angleUnverifiedTip')}><Chip size="small" color="warning" variant="outlined" label={t('angleUnverified')} /></Tooltip>}
              <Tooltip title={run.motor.source}><Chip size="small" label={t('motorMap', { name: run.motor.source })} sx={{ maxWidth: '100%' }} /></Tooltip>
              {run.motor.labels?.map((l) => <Chip key={l} size="small" label={l} />)}
            </Box>
            <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 1 }} data-testid="flight-summary">
              {([
                ['attMax', fmt(s.max_attitude_error_psi), 'Ψ'], ['posRms', fmt(s.pos_err_rms_m), 'm'], ['posMax', fmt(s.pos_err_max_m), 'm'],
                ['vMin', fmt(s.min_bus_voltage_V), 'V'], ['iPhase', fmt(s.peak_phase_current_A), 'A'], ...(s.peak_phase_current_extrapolated_A ? [['iPhaseExt', fmt(s.peak_phase_current_extrapolated_A), 'A']] : []), ['iBus', fmt(s.peak_bus_current_A), 'A'],
                ['energy', fmt(s.energy_Wh), 'Wh'], ['power', fmt(s.mean_power_W), 'W'], ['flightTime', fmt(s.flight_time_at_mean_power_min, 3), 'min'],
                ['hoverRpm', fmt(s.hover_trim.rpm, 4), 'rpm'], ['satSteps', String(s.torque_limited_steps), `/ ${run.steps}`], ['allocSat', String(s.allocation_saturated_steps), `/ ${run.steps}`], ['mapExt', String(s.map_extrapolated_steps ?? 0), `/ ${run.steps}`],
              ] as [string, string, string][]).map(([k, v, u]) => (
                <Box key={k} sx={{ border: '1px solid var(--line-soft)', borderRadius: 1, px: 1, py: 0.5 }}>
                  <Typography sx={{ fontSize: 11, color: 'var(--text-3)' }}>{t(`tile.${k}`)}</Typography>
                  <Typography sx={{ fontSize: 15, fontWeight: 700 }}>{v} <span style={{ fontSize: 11, fontWeight: 400 }}>{u}</span></Typography>
                </Box>
              ))}
            </Box>
            {s.torque_limited_steps > 0 && (
              <Alert severity="error" sx={{ py: 0 }} data-testid="saturation-alert">{t('saturated', { rotors: s.torque_limited_steps_per_rotor.map((n, i) => `${i + 1}: ${n}`).join(', ') })}</Alert>
            )}
            <FlightCharts series={run.series} />
            <Box><Tooltip title={t('runInfo', { dt: run.dt_s, hash: run.input_hash, model: run.model })}><Chip size="small" variant="outlined" label={t('runChip', { steps: run.steps })} /></Tooltip></Box>
          </Box>
        )}
      </Paper>
    </Box>
  );
}
