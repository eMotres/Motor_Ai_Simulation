// Simulations > Flow and heat (CFD): start a flow calculation of the active motor at its duty, look at the air inside, and see the temperatures beside today's estimate.
//
// Everything the 2-D side knows comes from the duty on the server (motor, point, losses, cooling); this page keeps only what a flow run has and a duty has not.
// It writes nothing into the motor or its duty.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, LinearProgress, Link, Tooltip, Typography } from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import { useTranslation } from 'react-i18next';
import { activeDuty } from '../../lib/dutySettings';
import { useRememberedView } from '../../lib/useRememberedView';
import { useUIStore } from '../../stores/motorStore';
import { fetchDesignation } from '../common/MotorDesignation';
import { useNarrow } from '../common/useNarrow';
import { deleteResult, fetchPlan, fetchResult, fetchRun, FlowError, startRun, stopRun, type Motor } from './flowApi';
import { changed, fmt, live, pick, pointChanges, when, type Plan, type Result, type Row, type Run, type Settings } from './flowModel';
import FlowPicture from './FlowPicture';
import FlowSettings, { problemText } from './FlowSettings';
import { Checks, Compare, Headline, HeatPaths, Inputs, Losses, More, Rounds, Sources, Temperatures, Trust, said } from './FlowTables';
import { Card } from './flowUi';

const readMotor = (): Motor | null => { const d = activeDuty(); return d ? { die: d.die, config: d.config, duty: d.duty } : null; };
const mark = (m: Motor | null): string => (m ? `${m.die}\n${m.config}\n${m.duty}` : '');
const words = (e: unknown): string => (e instanceof Error ? e.message : String(e));

const FlowPage: React.FC = () => {
  const { t, i18n } = useTranslation('flow'), narrow = useNarrow(), openTab = useUIStore((s) => s.setActiveTab);
  const refusal = useCallback((e: unknown): string => (e instanceof FlowError && e.problems.length ? e.problems.map((p) => problemText(t, p)).join('; ') : words(e)), [t]);

  // ── the motor and its point: whatever the header shows ──
  const [motor, setMotor] = useState<Motor | null>(readMotor), here = mark(motor);
  useEffect(() => { const id = window.setInterval(() => { const m = readMotor(); if (mark(m) !== here) setMotor(m); }, 1000); return () => window.clearInterval(id); }, [here]);
  const [settings, setSettings] = useState<Partial<Settings>>({}), [plan, setPlan] = useState<Plan | null>(null), [planError, setPlanError] = useState<string | null>(null), seq = useRef(0);
  const reload = useCallback(() => {
    if (!motor) return;
    const n = ++seq.current;
    fetchPlan(motor, settings).then((p) => { if (n === seq.current) { setPlan(p); setPlanError(null); } }).catch((e: unknown) => { if (n === seq.current) { setPlan(null); setPlanError(refusal(e)); } });
  }, [motor, settings, refusal]);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => { setPlan(null); setSettings((s) => (Object.keys(s).length ? {} : s)); setRun(null); setRunError(null); }, [here]);
  const change = useCallback((patch: Partial<Settings>) => { if (plan) setSettings(changed({ ...plan.settings, ...patch }, plan.defaults)); }, [plan]);
  const [named, setNamed] = useState<{ of: string; is: string | null }>({ of: '', is: null }), die = motor?.die ?? '', config = motor?.config ?? '';
  useEffect(() => { let on = true; if (die && config) void fetchDesignation(die, config).then((a) => { if (on) setNamed({ of: `${die}\n${config}`, is: a?.complete && a.designation ? (a.built?.designation ?? a.designation) : null }); }); return () => { on = false; }; }, [die, config]);
  const title = (named.of === `${die}\n${config}` ? named.is : null) ?? `${die} ${config}`;

  // ── the run in work ──
  const [run, setRun] = useState<Run | null>(null), [starting, setStarting] = useState(false), [runError, setRunError] = useState<string | null>(null);
  const [wanted, setWanted] = useRememberedView<string | null>('flow.result', null, (raw) => (typeof raw === 'string' && raw.length < 200 ? raw : null));
  useEffect(() => { const r = plan?.runs.find(live); if (r) setRun((old) => (live(old) ? old : r)); }, [plan]);
  const runId = live(run) ? run!.id : '';
  useEffect(() => {
    if (!runId) return undefined; let on = true;
    const id = window.setInterval(() => { fetchRun(runId).then((r) => {
      if (!on) return; setRun(r); if (live(r)) return;
      if (r.status === 'done') { setRunError(null); setWanted(r.result_id ?? r.id); }
      if (r.status === 'error') setRunError(t('runFailed', { why: said(t, r.error) }));
      reload();
    }).catch(() => undefined); }, 1500);
    return () => { on = false; window.clearInterval(id); };
  }, [runId, reload, setWanted, t]);
  const start = useCallback(() => {
    if (!motor) return;
    setStarting(true); setRunError(null);
    startRun(motor, settings).then(({ id }) => fetchRun(id)).then(setRun).catch((e: unknown) => { setRunError(refusal(e)); reload(); }).finally(() => setStarting(false));
  }, [motor, settings, refusal, reload]);
  const stop = useCallback(() => { if (runId) stopRun(runId).then(setRun).catch((e: unknown) => setRunError(words(e))); }, [runId]);

  // ── the result on the screen ──
  const rows = useMemo(() => plan?.results ?? [], [plan]), shownId = pick(rows, wanted, plan?.duty ?? ''), [r, setR] = useState<Result | null>(null), [resultError, setResultError] = useState<string | null>(null);
  useEffect(() => {
    setR(null); setResultError(null);
    if (!shownId) return undefined;
    const ask = new AbortController();
    fetchResult(shownId, ask.signal).then((x) => { if (!ask.signal.aborted) setR(x); }).catch((e: unknown) => { if (!ask.signal.aborted) setResultError(words(e)); });
    return () => ask.abort();
  }, [shownId]);
  const changes = useMemo(() => (r ? pointChanges(r, r.today) : []), [r]);
  const [asked, setAsked] = useState<Row | null>(null), [pictureOf, setPictureOf] = useState<string | null>(null);
  const remove = (): void => { const x = asked; setAsked(null); if (x) deleteResult(x.id).then(reload).catch((e: unknown) => setRunError(words(e))); };

  if (!motor) return <Box data-testid="flow-page" sx={{ p: 2 }}><Alert severity="info">{t('noMotor')} <Link component="button" type="button" onClick={() => openTab('motors')}>{t('link.motors')}</Link></Alert></Box>;

  const today = plan?.today, link = (tab: 'geometry' | 'simulation' | 'thermal'): React.ReactNode => <Link component="button" type="button" underline="hover" onClick={() => openTab(tab as never)} sx={{ fontSize: 13, ml: 0.5 }}>{t(`link.${tab}`)}</Link>;
  const fact = (label: string, value: React.ReactNode, to?: React.ReactNode): React.ReactNode => <Box key={label} sx={{ borderLeft: '1px solid', borderColor: 'divider', px: 1.25, minWidth: 0 }}><Box sx={{ fontSize: 12, color: 'text.secondary' }}>{label}</Box><Box sx={{ fontSize: 13.5, fontWeight: 700 }}>{value}{to}</Box></Box>;
  const num = (v: number | null | undefined, unit: string, d = 4): string => (typeof v === 'number' ? `${fmt(v, d)} ${unit}` : t('notSet'));
  const top = <Box data-testid="flow-from2d" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', rowGap: 0.75, bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, px: 1.25, py: 0.75 }}>
    <Tooltip title={t('from2d.tip')} arrow><Typography sx={{ fontSize: 13, fontWeight: 700, color: 'text.secondary', mr: 1.5 }}>{t('from2d.title')}</Typography></Tooltip>
    {fact(t('from2d.motor'), title, link('geometry'))}{fact(t('from2d.duty'), motor.duty)}
    {today && <>{fact(t('from2d.speed'), typeof today.rpm === 'number' ? `${Math.round(today.rpm)} rpm` : t('notSet'))}{fact(t('from2d.current'), num(today.current_a, 'A'), link('simulation'))}{fact(t('from2d.losses'), num(today.loss_w, 'W', 3))}
      {fact(t('from2d.cooling'), [today.air_speed_ms === null ? '' : num(today.air_speed_ms, 'm/s', 3), today.air_temp_c === null ? '' : num(today.air_temp_c, '°C', 3)].filter(Boolean).join(', ') || t('notSet'), link('thermal'))}</>}
  </Box>;

  const chip = (x: Row): React.ReactNode => (x.verdict !== 'passed' ? <Chip size="small" color={x.verdict === 'preview' || x.verdict === 'unproved' ? 'warning' : 'error'} label={t(`runs.${x.verdict}`)} sx={{ height: 20 }} />
    : <Box component="span" sx={{ fontWeight: 700, whiteSpace: 'nowrap', color: x.outdated ? 'warning.dark' : 'text.primary' }}>{t(x.outdated ? 'runs.outdated' : 'runs.passed')}</Box>);
  const ended = (plan?.runs ?? []).filter((x) => x.status === 'error' || x.status === 'cancelled').slice(0, 3);
  const list = <Card title={t('runs.title')} tip={t('runs.tip')} testId="flow-runs">
    {plan && !rows.length && <Box sx={{ fontSize: 13 }}>{t('runs.none')}</Box>}
    {rows.map((x) => <Box key={x.id} sx={{ display: 'flex', alignItems: 'center', borderTop: '1px solid', borderColor: 'divider', bgcolor: x.id === shownId ? 'action.selected' : undefined }}>
      <Box component="button" type="button" aria-pressed={x.id === shownId} data-result={x.id} onClick={() => setWanted(x.id)} sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: 1, border: 0, bgcolor: 'transparent', color: 'inherit', font: 'inherit', fontSize: 13, textAlign: 'left', py: 0.75, px: 0.5, cursor: 'pointer' }}>
        <Box sx={{ flex: 1, minWidth: 0 }}><b>{t(`kind.${x.kind}`, { defaultValue: x.title })}</b>, {x.duty}<br />{[when(x.created_at, i18n.language), x.fineness ? t(`fineness.${x.fineness}`, { defaultValue: x.fineness }) : '', t(x.coupled ? 'runs.coupled' : 'runs.flowOnly')].filter(Boolean).join(', ')}</Box>{chip(x)}
      </Box>
      {plan?.can_delete && <IconButton size="small" aria-label={t('runs.delete')} onClick={() => setAsked(x)}><DeleteOutlineIcon sx={{ fontSize: 18 }} /></IconButton>}
    </Box>)}
    {ended.map((x) => <Box key={x.id} sx={{ borderTop: '1px solid', borderColor: 'divider', fontSize: 13, py: 0.75, px: 0.5 }}><b>{t(`status.${x.status}`)}</b>{x.error ? `: ${said(t, x.error)}` : ''}{x.settings?.case ? <><br />{[t(`kind.${x.settings.case}`), x.created ? when(x.created, i18n.language) : '', x.settings.fineness ? t(`fineness.${x.settings.fineness}`) : ''].filter(Boolean).join(', ')}</> : null}</Box>)}
    {(plan?.broken ?? []).map((x) => <Alert key={x.id} severity="warning" sx={{ py: 0, mt: 0.5, fontSize: 13 }}>{t('runs.broken', { id: x.id, why: x.why })}</Alert>)}
  </Card>;

  const centre = <Box data-testid="flow-centre" sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
    {resultError && <Alert severity="error" sx={{ m: 0.75 }}>{resultError}</Alert>}
    {r ? <FlowPicture key={r.kind === 'open_motor' ? 'motor' : 'gap'} r={r} asked={pictureOf === r.id} onAsk={() => setPictureOf(r.id)} height={narrow ? '62vh' : 'clamp(420px, 62vh, 820px)'} /> : <Box sx={{ display: 'grid', placeItems: 'center', minHeight: narrow ? 160 : 420, p: 2, fontSize: 14, textAlign: 'center' }}>{plan && !shownId ? t('noResult') : shownId && !resultError ? <LinearProgress aria-label={t('loading')} sx={{ width: '40%' }} /> : ''}</Box>}
  </Box>;
  const column = { display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 } as const, value = (k: string, v: number): string => (k === 'rpm' ? `${Math.round(v)} rpm` : k === 'air_temp_c' ? `${fmt(v)} °C` : `${fmt(v)} m/s`);
  return <Box data-testid="flow-page" sx={{ ...column, p: { xs: 0.75, sm: 1 }, overflow: 'auto', height: '100%', '& > *': { flexShrink: 0 } }}>
    {top}
    {r?.outdated && <Alert severity="warning" data-testid="flow-outdated" sx={{ py: 0 }}>{t('outdated')}</Alert>}
    {r && changes.length > 0 && <Alert severity="warning" data-testid="flow-other-point" sx={{ py: 0 }}>{t('otherPoint', { changes: changes.map((c) => t(`change.${c.key}`, { then: value(c.key, c.then), now: value(c.key, c.now) })).join('; ') })}</Alert>}
    {r && r.belongs_to.duty !== motor.duty && <Alert severity="info" data-testid="flow-other-duty" sx={{ py: 0 }}>{t('otherDuty', { result: r.belongs_to.duty, now: motor.duty })}</Alert>}
    <Box sx={{ display: 'grid', gap: 1, alignItems: 'start', gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(290px, 320px) minmax(0, 1fr) minmax(340px, 400px)' }}>
      {/* on a phone the picture comes first once there is a result; one tree in another order, so that turning the phone loads nothing again */}
      <Box sx={{ ...column, order: narrow && shownId ? 3 : 0 }}>
        <FlowSettings plan={plan} run={live(run) ? run : null} starting={starting} error={runError ?? planError} own={Object.keys(settings).length > 0} onChange={change} onReset={() => setSettings({})} onStart={start} onStop={stop} />{list}
      </Box>
      <Box sx={{ ...column, order: 1 }}>{centre}{r && !narrow && <>{r.coupling && <Rounds r={r} />}<Checks r={r} /><More r={r} narrow={false} /><Sources r={r} /></>}</Box>
      <Box sx={{ ...column, order: 2 }}>
        {r && <Trust r={r} />}{r && <Headline r={r} />}<Temperatures r={r} plan={plan} changes={changes} />{r && (narrow || !r.coupling) && <Rounds r={r} />}{r && narrow && <Checks r={r} />}<Losses r={r} plan={plan} />{r && <><Compare r={r} /><HeatPaths r={r} /><Inputs r={r} /></>}{r && narrow && <><More r={r} narrow /><Sources r={r} /></>}
      </Box>
    </Box>
    <Dialog open={!!asked} onClose={() => setAsked(null)}><DialogTitle>{t('runs.deleteTitle')}</DialogTitle><DialogContent>{asked && t('runs.deleteText', { when: when(asked.created_at, i18n.language) })}</DialogContent><DialogActions><Button onClick={() => setAsked(null)}>{t('runs.keep')}</Button><Button color="error" onClick={remove}>{t('runs.delete')}</Button></DialogActions></Dialog>
  </Box>;
};
export default FlowPage;
