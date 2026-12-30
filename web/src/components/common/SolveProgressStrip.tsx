/**
 * SolveProgressStrip — the live "Computing X / N points" bar, pinned to the
 * VERY TOP of a tab (user request 2026-07-30: the strip used to live inside the
 * Transient panel far down the page; a running solve must be visible without
 * scrolling).
 *
 * Generalised out of `simulation/SolveProgressStrip` on 2026-09-07 — "we need
 * a progress bar in Mechanical and Thermal, same as in Simulation".  Same
 * bar, same look, different endpoint: every progress route returns the same
 * shape, so the only per-tab knowledge is the URL and the words.
 *
 * Self-contained: polls its endpoint on its own (350 ms while a solve runs,
 * 1.5 s when idle) and renders nothing at all when no solve is in flight — so
 * mounting it costs an idle page one cheap poll, and unmounting the panel stops
 * the poll.  The backend's `running` flag is the single source of truth, which
 * also covers solves launched by other panels (field viewer, animation).
 *
 * The fetch carries auth for free: `lib/apiAuth` replaces window.fetch and
 * attaches the Bearer token to every URL under the API base.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Box, CircularProgress } from '@mui/material';
import { useTranslation } from 'react-i18next';

import { formatProgressLine, formatQueueLine } from './progressLine';
import type { ProgressInfo } from './progressLine';
import ProgressStageRow from './ProgressStageRow';
import { etaIsLowerBound, hasStages } from './progressStages';
import { whenVisible } from '../../lib/pageVisible';
import { startAdaptiveStatusLoop } from '../../lib/statusLoop';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

export interface SolveProgressStripProps {
  /** Path after the API base, e.g. '/api/mechanical/progress'. */
  endpoint: string;
  /** The word after the counter.  Points for the transient's frame schedule,
   *  steps for the load cases / iterations Mechanical and Thermal march. */
  unit?: string;
  /** Names the running solve: kind → label, e.g. `{ modes: 'Modal analysis' }`. */
  kindLabels?: Record<string, string>;
  /** Full override of the leading text, when a tab needs its own sentence. */
  label?: (p: ProgressInfo) => string;
  /** Simulation only: guess the PWM composition when the backend omits it. */
  pwmFallback?: boolean;
  /** The run this strip is about (backend Stage 4).  Sent as `?run_id=`, so the
   *  bar follows THIS run rather than "whatever this router is doing" — which
   *  with several accounts on one server is somebody else's solve.  Omitted, the
   *  poll keeps its old no-argument form and the backend answers the caller's
   *  newest run in that router: that fall-back is why the tabs that have no run
   *  id yet need no change at all. */
  runId?: string;
  active?: boolean;
  localBusy?: boolean;
  runSignal?: number;
  /** Fires whenever this strip starts/stops showing a bar for a RUNNING solve
   *  (not a queued one).  Lets a page that mounts two strips against the same
   *  underlying solve — the Simulation tab's coupled orchestrator strip and its
   *  own transient strip, both of which go `running` together while the
   *  orchestrator's EM sub-step IS the transient solve — suppress the redundant
   *  one instead of stacking two near-identical bars (owner 2026-09-21: two
   *  bars, "steps" and "points", same numbers). */
  onActiveChange?: (active: boolean) => void;
}

const SolveProgressStrip: React.FC<SolveProgressStripProps> = ({
  endpoint, unit = 'points', kindLabels, label, pwmFallback = false, runId,
  onActiveChange, active, localBusy = false, runSignal,
}) => {
  const { t } = useTranslation('common');
  const [p, setP] = useState<ProgressInfo | null>(null);
  // Local ticking clock between polls so "elapsed" advances smoothly.
  const [, force] = useState(0);
  const seenStart = useRef(0);

  useEffect(() => { onActiveChange?.(!!p?.running); }, [p?.running, onActiveChange]);

  const pollState = useRef({ active: active ?? true, busy: localBusy });
  pollState.current.active = active ?? true;
  pollState.current.busy = localBusy;
  const progressLoop = useRef<ReturnType<typeof startAdaptiveStatusLoop> | null>(null);
  const runIdRef = useRef(runId);
  runIdRef.current = runId;
  const initialRunSignal = useRef({ runSignal, runId });
  useEffect(() => { if (runSignal !== initialRunSignal.current.runSignal || runId !== initialRunSignal.current.runId) {
      progressLoop.current?.wake();
    }
    initialRunSignal.current = { runSignal, runId }; }, [runSignal, runId]);
  useEffect(() => { progressLoop.current?.update(); }, [active, localBusy]);
  useEffect(() => {
    let alive = true;
    let failures = 0;
    let backendBusy = false;
    let backendActivity = false;
    const loop = startAdaptiveStatusLoop(async () => {
      if (active === undefined) await whenVisible();
      if (!alive) return { base: 1500, busy: false, failures, retryAfter: null };
      let retryAfter: string | null = null;
      try {
        const requestedRunId = runIdRef.current;
        const url = requestedRunId
          ? `${API}${endpoint}${endpoint.includes('?') ? '&' : '?'}run_id=${encodeURIComponent(requestedRunId)}`
          : `${API}${endpoint}`;
        const r = await fetch(url);
        if (r.ok) {
          const j: ProgressInfo & { field_busy?: { solving?: number; queued?: number } } = await r.json();
          failures = 0;
          if (requestedRunId !== runIdRef.current) return { base: 1500, busy: backendActivity, failures, retryAfter };
          backendBusy = !!j.running || !!j.queued;
          backendActivity = backendBusy || !!j.field_busy?.solving || !!j.field_busy?.queued;
          // Same object while nothing changed → no re-render of the strip's
          // parent tree every 1.5 s on an idle backend (see TransientCharts).
          if (alive) setP(prev => (prev
            && prev.running === j.running && prev.step === j.step
            && prev.total === j.total && prev.phase === j.phase
            && prev.elapsed_s === j.elapsed_s && prev.eta_s === j.eta_s
            && prev.queued === j.queued && prev.position === j.position
            && JSON.stringify(prev.stages) === JSON.stringify(j.stages))
            ? prev : j);
        }
        if (!r.ok) {
          failures = Math.min(failures + 1, 99);
          retryAfter = r.headers.get('Retry-After');
        }
      } catch { /* polling errors are not user-facing */
        failures = Math.min(failures + 1, 99);
      }
      // A QUEUED run polls at the running rate: its position is the only thing
      // moving, and it is what the user is waiting to see move.
      return { base: pollState.current.busy || backendBusy ? 350 : 1500, busy: backendActivity, failures, retryAfter };
    }, () => pollState.current, 1500, active === undefined ? 1500 : 15000);
    progressLoop.current = loop;
    return () => { alive = false; loop.stop(); progressLoop.current = null; };
  }, [endpoint, active === undefined]);

  useEffect(() => {           // 200 ms repaint while running, for the clock
    if (!p?.running) return;
    const t = window.setInterval(() => force(x => x + 1), 200);
    return () => window.clearInterval(t);
  }, [p?.running]);

  // WAITING FOR A SLOT.  Not running, but very much not nothing: on a shared
  // server the gap between pressing Run and the first frame is the queue, and a
  // strip that renders nothing there is the "hung server" this component
  // exists to prevent.  One short line and a tooltip — the standing UI rule.
  const queueLine = formatQueueLine(p ?? {});
  if (!p?.running && queueLine) {
    return (
      <Box title="waiting for a solver slot on this server"
        sx={{ position: 'sticky', top: 0, zIndex: 20,
        display: 'flex', alignItems: 'center', gap: 0.8,
        px: 1.25, py: 0.75, mb: 1,
        bgcolor: 'var(--panel-2)', border: '1px solid var(--line-soft)',
        borderRadius: 1, fontFamily: 'monospace', fontSize: 12,
        color: 'var(--text-3)' }}>
        <CircularProgress size={11} thickness={6}
          sx={{ color: 'var(--text-4)', verticalAlign: 'middle' }} />
        <span>{queueLine}</span>
      </Box>
    );
  }

  if (!p?.running) { seenStart.current = 0; return null; }

  const line = formatProgressLine(p, unit, kindLabels);
  const { step, total, pct } = line;
  const prefix = label ? label(p) : line.prefix;
  const perPt = p.per_step_s ?? 0;
  const eta = p.eta_s ?? 0;
  // Native tooltip, not a second line of text: the UI rule is one short line,
  // and the phase/composition words are already the long part of it.  Only for
  // a kind-reporting endpoint — the transient sends no kind, so its strip keeps
  // exactly the behaviour it had before this component was generalised.
  const tip = p.kind
    ? [line.prefix.replace(/\s·$/, ''), p.phase, p.composition].filter(Boolean).join(' · ')
    : undefined;

  // ONE ROW OF STAGES (owner 2026-10-30).  When the backend reports the run's
  // stages, the single counter (whose total grows as the adaptive warm-up
  // extends, so its ETA jumps) gives way to one segment per stage in execution
  // order, each with its own bar and frame count.  The total elapsed and ETA
  // stay at the right; while an adaptive stage runs the ETA is a lower bound.
  if (hasStages(p.stages)) {
    const lower = etaIsLowerBound(p.stages);
    return (
      <Box title={tip}
        sx={{ position: 'sticky', top: 0, zIndex: 20,
        display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1,
        px: 1.25, py: 0.75, mb: 1,
        bgcolor: 'var(--panel-2)', border: '1px solid var(--line-accent)',
        borderRadius: 1, fontFamily: 'monospace',
        boxShadow: '0 2px 12px rgba(37,99,235,0.25)' }}>
        <CircularProgress size={11} thickness={6}
          sx={{ color: 'var(--brand)', flex: '0 0 auto' }} />
        <ProgressStageRow stages={p.stages} />
        <Box sx={{ flex: '0 0 auto', marginLeft: 'auto', fontSize: 12,
          color: 'var(--text-3)', whiteSpace: 'nowrap' }}
          title={lower ? t('progress.adaptiveHint') : undefined}>
          {t('progress.elapsed')}&nbsp;
          <b style={{ color: 'var(--text-0)' }}>{(p.elapsed_s ?? 0).toFixed(1)} s</b>
          {eta ? `   ·   ${t('progress.eta')} ${lower ? '≥ ' : ''}${eta.toFixed(0)} s` : ''}
        </Box>
      </Box>
    );
  }

  return (
    <Box title={tip}
      sx={{ position: 'sticky', top: 0, zIndex: 20,
      display: 'flex', flexDirection: 'column', gap: 0.5,
      px: 1.25, py: 0.75, mb: 1,
      bgcolor: 'var(--panel-2)', border: '1px solid var(--line-accent)',
      borderRadius: 1, fontFamily: 'monospace',
      boxShadow: '0 2px 12px rgba(37,99,235,0.25)' }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between',
        alignItems: 'baseline', fontSize: 12, color: 'var(--text-2)' }}>
        <span>
          <CircularProgress size={11} thickness={6}
            sx={{ color: 'var(--brand)', mr: 0.8, verticalAlign: 'middle' }} />
          {prefix}&nbsp;<b style={{ color: 'var(--text-0)' }}>{step}</b>
          &nbsp;/&nbsp;<b>{total}</b>&nbsp;{unit}
          {(() => {
            // A voltage/PWM run marches settling periods before the reported
            // one, so its total is bigger than the panel's steps/period — a
            // bare "432 points" over a 144-step panel reads as a bug ("what the
            // hell is this", 2026-08-31).  The BACKEND now says how the total is made
            // up, because it is the only thing that knows: under the PWM
            // mixed-resolution schedule the settle marches coarse and the
            // reported window fine, so the old "total / 3" arithmetic here was
            // simply wrong (2×36 + 8 + 144 = 224, not 3 × anything).  The
            // client math survives only as the fallback for a backend that
            // does not send a composition yet — and only on the transient
            // endpoint, which is the only schedule it describes.
            if (p.composition) {
              return <span style={{ color: 'var(--text-4)' }}>
                &nbsp;= {p.composition}</span>;
            }
            if (!pwmFallback) return null;
            try {
              const drv = JSON.parse(localStorage.getItem('sim.drive') || '"current"');
              if ((drv === 'pwm_voltage' || drv === 'voltage') && total % 3 === 0) {
                return <span style={{ color: 'var(--text-4)' }}>
                  &nbsp;= {total / 3}/period × 3 (2 settling + 1 reported)</span>;
              }
            } catch { /* label only */ }
            return null;
          })()}
          {perPt ? `   ·   ${perPt.toFixed(2)} s/pt` : ''}
          <span style={{ color: 'var(--text-4)', marginLeft: 10 }}>{p.phase}</span>
        </span>
        <span style={{ color: 'var(--text-3)' }}>
          elapsed&nbsp;<b style={{ color: 'var(--text-0)' }}>{(p.elapsed_s ?? 0).toFixed(1)} s</b>
          {eta ? `   ·   ETA ${eta.toFixed(0)} s` : ''}
        </span>
      </Box>
      <Box sx={{ width: '100%', height: 6, bgcolor: 'var(--line-soft)',
        borderRadius: 3, overflow: 'hidden' }}>
        <Box sx={{ width: `${pct}%`, height: '100%', bgcolor: 'var(--brand)',
          transition: 'width 300ms linear' }} />
      </Box>
    </Box>
  );
};

export default SolveProgressStrip;
