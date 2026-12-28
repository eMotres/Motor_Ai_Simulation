/**
 * PhysicsDashboard — the FEM view of the Simulation tab.
 *
 * Every panel here is a finite-element solve:
 *   SummaryTable        — the last transient's summary card
 *   FemAnimationViewer  — field frames across one electrical period
 *   FemFieldChart       — magnetostatic / coupled-eddy field inspector
 *   TransientCharts     — T(t), P(t), V(t) from the sliding-band transient
 *
 * It used to ALSO fetch /api/simulation/physics — an analytic Green's-function
 * MMF / B_r / Steinmetz-loss estimate — and render all of it into Papers with
 * `display: 'none'`. Nothing of that payload had been visible for a long time,
 * yet it was recomputed on every Run, and `if (!data) return null` meant a
 * failure of that analytic endpoint blanked the FEM panels below it. Endpoint
 * and panels are gone; the "real FEM" chip in the header is now literal.
 */
import React from 'react';
import { Box, Button } from '@mui/material';
import { nsT } from '../../i18n/nsT';
import { useTranslation } from 'react-i18next';
import FemFieldChart       from './FemFieldChart';
import FemAnimationViewer  from './FemAnimationViewer';
import TransientCharts     from './TransientCharts';
import SummaryTable        from './SummaryTable';
import StoredRunSelector   from './StoredRunSelector';
import SimPointSwitcher    from './SimPointSwitcher';
import { useMotorStore }   from '../../stores/motorStore';
import { geoSigsDiffer, geoSignature } from '../common/geoSig';
import { appliedChartsNote, appliedSourceOf } from '../../lib/appliedSummary';
import type { AppliedSource } from '../../lib/appliedSummary';
import { loadedPointKey, watchLoadedPoint } from '../../lib/loadedPoint';
import { applyS1AsOperatingPoint, s1AutoSetPlan, s1AutoSetNoticeText }
                            from './coupledApi';
import type { TransientSummary } from './SummaryTable';
import type { FemPayload } from './fem-types';

const tx = nsT('simulation');

interface Props {
  gamma_deg:      number;
  I_phase_rms?:   number;
  // Winding connection currently SELECTED in the left panel.  Part of the
  // operating point (it divides the coil current), so the summary card has to
  // be able to tell it apart from the one its numbers were solved with.
  connection?:    string;
  // Ticks on each "Run Simulation" press; forwarded to the FEM panels
  // which only (re)solve on that signal.
  runNonce?:      number;
  onBusyChange?:  (busy: boolean) => void;
  // Steps per electrical period (set in the left panel).  Drives both the
  // transient n_steps_per_period and the animation n_frames so they share
  // one backend cache key.
  steps?:         number;
  // When true the next run tells the backend to discard cached frames and
  // recompute the whole period ("Start fresh"); false resumes them.
  fresh?:         boolean;
  // Forwards the latest transient-run summary up to the parent (SimulationPanel)
  // so it can be snapshotted by the "Save simulation" card.
  onSummary?:     (s: TransientSummary | null) => void;
  // Field-based magnet/shaft eddy losses (vs slab estimate) — see TransientCharts.
  fieldLosses?:   boolean;
  // Per-element irreversible demagnetisation — de-rates Br → torque/EMF + %-map.
  demag?:         boolean;
  // Coupled σ·∂A/∂t eddy-current solve in the run — see TransientCharts.
  eddyCoupled?:   boolean;
  // Band-limit T(t) to the physical 6·k orders (default ON; off = raw torque).
  torqueFilter?:  boolean;
  // Transient EXCITATION SOURCE — sinusoidal current, sinusoidal voltage (FOC
  // verification), PWM inverter, 120° block, or an imposed waveform.  Threaded
  // to TransientCharts only: the static / animation views stay current-driven
  // (illustrative).
  drive?:         'current' | 'voltage' | 'pwm_voltage' | 'custom_current'
                  | 'bldc_current';
  vPeak?:         number;
  vDelta?:        number;
  // (no vBus / fSwitch: the PWM carrier and DC link are the Controller's,
  //  resolved by the backend — 2026-09-24)
  iBlock?:        number;   // bldc_current: flat-top block amplitude [A]
  waveform?:      string;   // custom_current: JSON [[θe_deg, i_A], …]
  // ── GENERATOR → BATTERY ─────────────────────────────────────────────
  // The pack on the DC link and the two loops that use it.  Threaded to
  // TransientCharts only, like every other drive-side field: the static and
  // animation views stay current-driven and have no bridge.
  battery?:       Record<string, unknown> | null;
  busCouple?:     boolean;
  chargeMax?:     boolean;
  /** The panel's speed — the third coordinate of the operating point the
   *  summary card checks itself against (2026-09-13: a card of the 22 900
   *  rpm peak sat unflagged under a panel set to 20 900). */
  rpm?:           number;
}


// ── main component ────────────────────────────────────────────────────────────
const PhysicsDashboard: React.FC<Props> = ({ gamma_deg, I_phase_rms, connection = '', runNonce = 0, onBusyChange, steps = 12, fresh = false, onSummary, fieldLosses = true, demag = false, torqueFilter = false, eddyCoupled = true, drive = 'current', vPeak = 0, vDelta = 0, iBlock = 0, waveform = '', battery = null, busCouple = false, chargeMax = false, rpm }) => {
  // Latest FEM solve payload — kept around so future siblings can reuse it.
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const [_femPayload, setFemPayload] = React.useState<FemPayload | null>(null);
  // Most recent transient-run summary — drives the top-of-tab overview card.
  const [transientSummary, setTransientSummary] =
    React.useState<TransientSummary | null>(null);
  // A design applied from the Sweep/Optimization tab pushes its already-computed
  // FEM summary here so the card shows those exact numbers WITHOUT a re-run.
  // A fresh Run (runNonce increments) supersedes it.
  const [appliedSummary, setAppliedSummary] = React.useState<TransientSummary | null>(null);
  // Kept even after a Run supersedes it, so the Run can be REPORTED against the
  // point it was supposed to reproduce instead of silently replacing it.
  const appliedRef = React.useRef<TransientSummary | null>(null);
  // WHAT the applied summary is, and FOR WHICH catalog point (owner 2026-11-11: after a motor switch in one
  // session the charts read "⚠ stale (computed before the Sweep design was applied)" until a reload).  Every
  // catalog load pushes its stored summary through the same event as a Sweep design, so the flag fired on a
  // stored run whose own waveforms were on screen, and an applied summary of the motor just left survived the
  // switch.  `source`: 'sweep' (a Sweep design - the charts below really are from before it), 'stored-run'
  // (a stored run: summary AND its waveforms), 'stored-summary' (stored numbers, no stored waveforms).
  const [appliedSource, setAppliedSource] = React.useState<AppliedSource>('sweep');
  const appliedPointRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    const onApply = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      const s = detail?.summary;
      if (s) {
        setAppliedSummary(s as TransientSummary); appliedRef.current = s as TransientSummary;
        setAppliedSource(appliedSourceOf(detail?.source));
        appliedPointRef.current = loadedPointKey();
      }
    };
    window.addEventListener('sim-apply-summary', onApply as EventListener);
    // ANOTHER point / machine was loaded: an applied summary that is not that point's leaves with the one it
    // belonged to (the new point's own, if it has one, is pushed by its load right after)
    const unwatch = watchLoadedPoint((now) => {
      if (appliedPointRef.current === now) return;
      appliedPointRef.current = null; appliedRef.current = null;
      setAppliedSummary(null); setAppliedSource('sweep');
    });
    return () => { window.removeEventListener('sim-apply-summary', onApply as EventListener); unwatch(); };
  }, []);
  // A refined ripple of the point on the card (TransientCharts "Refine
  // ripple") belongs on an APPLIED summary too — a duty's saved run is the
  // card the engineer refined.
  React.useEffect(() => {
    const onRefined = (e: Event) => {
      const block = (e as CustomEvent).detail?.block;
      if (!block) return;
      setAppliedSummary((a) => {
        if (!a) return a;
        const next = { ...a, ripple_refined: block } as TransientSummary;
        appliedRef.current = next;
        return next;
      });
    };
    window.addEventListener('sim-ripple-refined', onRefined as EventListener);
    return () => window.removeEventListener('sim-ripple-refined', onRefined as EventListener);
  }, []);
  // An applied design REPLACES the geometry, so everything on the card belongs to the
  // previous one.  Drop it instead of presenting it as current while the recompute
  // this apply kicked off is still running.
  React.useEffect(() => {
    const onApplied = () => setTransientSummary(null);
    window.addEventListener('sim-design-applied', onApplied);
    return () => window.removeEventListener('sim-design-applied', onApplied);
  }, []);
  // A fresh Run supersedes an applied summary — but only once ITS OWN result is in.
  // (Was: cleared the moment runNonce ticked, which made an auto-recompute fall back
  // to the PREVIOUS design's numbers for the whole solve.)
  const appliedNonceRef = React.useRef(runNonce);
  const [runPending, setRunPending] = React.useState(false);
  React.useEffect(() => {
    if (runNonce !== appliedNonceRef.current) { appliedNonceRef.current = runNonce; setRunPending(true); }
  }, [runNonce]);
  React.useEffect(() => {
    if (runPending && transientSummary) { setAppliedSummary(null); setRunPending(false); }
  }, [runPending, transientSummary]);
  useTranslation('simulation');
  const [historySlot, setHistorySlot] = React.useState<HTMLElement | null>(null);
  const [lossSlot, setLossSlot] = React.useState<HTMLElement | null>(null);
  const [rotor, setRotor] = React.useState(false);
  const [rotorSeen, setRotorSeen] = React.useState(false);   // mounted once opened, so a finished animation survives closing it
  const shownSummary = appliedSummary ?? transientSummary;
  // ── MACHINE IDENTITY of the shown numbers ──────────────────────────────
  // The summary card is the LAST thing the user reads, and it kept presenting
  // the previous machine's physics as current after another motor was loaded
  // (user 2026-08-31: "when loading a new motor, data from the old one
  // remained — this glitch has been unfixed for ages").  The charts already carry
  // two witnesses on every summary (_geoSig — this client's stamp of the run,
  // _geoStaleBackend — the server's own fingerprint verdict on the restored
  // last transient); the card just never looked at them.  An applied duty
  // summary belongs to the machine that was just applied, so only the
  // transient path is checked.
  const liveGeometry = useMotorStore(st => st.geometry);
  const liveGeoSig = React.useMemo(
    () => geoSignature(liveGeometry as Record<string, unknown>), [liveGeometry]);
  const summaryStale = !appliedSummary && !!transientSummary && (
    ((transientSummary as any)._geoSig != null
      && geoSigsDiffer((transientSummary as any)._geoSig, liveGeoSig))
    || (transientSummary as any)._geoStaleBackend === true);
  // "vs applied point" delta chip removed (user request 2026-08-20): the
  // header line had no room for it and the η delta was routinely nonsense
  // when the applied point carried no recorded results.

  // ── AUTO-SET the operating point from a VERIFIED S1 run (owner 2026-09-21,
  // fourth round, screenshot: the dashboard DIMMED after a `continuous` run
  // and the panel still read the setpoint 63.64 A under tiles at 48.6 A —
  // *«why is the screen dimmed … the currents don't match again»*).  The dimming
  // IS SummaryTable's own operating-point staleness guard (`opStale`, current
  // vs `liveOp.current`) — this is the current mismatch, not the geometry
  // fingerprint (the "3D ×0.951 ⚠ recompute" chip is the unrelated inherited
  // passport).  Fixing the mismatch clears the dim by itself: writing the S1
  // current through `applyS1AsOperatingPoint` brings `liveOp.current` back
  // within the guard's own 0.05 A tolerance.  A manual "Use N A…" button once
  // did this on click, but sat unnoticed at the end of a row — removed (owner,
  // fourth round: *«can't you just record this current yourself and run the
  // solver with it automatically?»*): the panel now moves BY ITSELF.  Only for a REAL
  // verification pass (`s1AutoSetPlan` — record_is_s1 AND verified === true);
  // an estimate or a contradiction never moves the setpoint (rule 2 of the
  // brief), and the S1 line already says why.  Never silent (project rule):
  // one visible line under the header, with an undo back to the previous
  // setpoint.
  const [s1Notice, setS1Notice] =
    React.useState<{ from: number; to: number } | null>(null);
  const s1AppliedForRef = React.useRef<TransientSummary | null>(null);
  React.useEffect(() => {
    if (!transientSummary || s1AppliedForRef.current === transientSummary) return;
    s1AppliedForRef.current = transientSummary;      // once per NEW run only
    const plan = s1AutoSetPlan(transientSummary.coupling, I_phase_rms ?? null);
    if (!plan) return;
    applyS1AsOperatingPoint(plan.to);
    setS1Notice(plan);
  }, [transientSummary, I_phase_rms]);
  const undoS1Notice = React.useCallback(() => {
    if (!s1Notice) return;
    applyS1AsOperatingPoint(s1Notice.from);
    setS1Notice(null);
  }, [s1Notice]);
  // Forward the shown summary to the parent (for the Save-simulation snapshot) and
  // persist it, so "Save as new motor" stamps the card with the numbers the user
  // actually SEES here — not a stale .last_transient on disk.
  React.useEffect(() => {
    onSummary?.(shownSummary);
    try {
      if (shownSummary) localStorage.setItem('sim.lastSummary', JSON.stringify(shownSummary));
    } catch { /* quota */ }
  }, [shownSummary]);  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>

      {/* ── Header ── */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap', '&:empty': { display: 'none' } }}>
        {/* The motor's computed POINTS (its duties): load one, charts included,
            with nothing solved.  The run chips beside it then belong to the
            chosen point.  Renders nothing for a motor with a single point. */}
        <SimPointSwitcher />
        {/* Which of this duty's SAVED runs is on screen (sine / PWM / BLDC).
            Renders nothing until the loaded duty has more than one. */}
        <StoredRunSelector />
      </Box>

      {/* ── S1 auto-set notice (owner 2026-09-21, fourth round) — never silent:
           the setpoint just moved on its own, so this says to what, from what,
           and offers the one click back.  `undo` restores the PREVIOUS
           setpoint through the same setter, exactly like a typed value. ── */}
      {s1Notice && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
          px: 1.25, py: 0.75, borderRadius: 1, bgcolor: 'rgba(74,222,128,0.10)',
          border: '1px solid #16a34a', color: '#4ade80', fontSize: 12,
          fontWeight: 600, alignSelf: 'flex-start' }}>
          <span>{s1AutoSetNoticeText(s1Notice).slice(0, -'undo'.length)}</span>
          <Box component="span" onClick={undoS1Notice}
            sx={{ textDecoration: 'underline', cursor: 'pointer', fontWeight: 700 }}>
            undo
          </Box>
        </Box>
      )}

      {/* ── Top-of-tab summary card — populated by TransientCharts, or by a
           design applied from the Sweep tab (numbers reused, no re-run) ── */}
      {summaryStale && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5,
          px: 1.25, py: 0.75, borderRadius: 1, bgcolor: 'rgba(239,68,68,0.10)',
          border: '1px solid #b91c1c', color: '#f87171', fontSize: 12,
          fontWeight: 700, alignSelf: 'flex-start' }}>
          ⚠ {tx((transientSummary as any)?._staleNote ? 'page.staleOlder' : 'page.staleMachine')}
        </Box>
      )}
      {/* ── The page (owner 2026-12-26): every figure, then the field beside one chart from a list, the losses beside the spectrum of that chart; one column on a phone ── */}
      <Box data-testid="sim-page-grid" sx={{ display: 'grid', gap: 1.5, gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)',
        gridTemplateAreas: `"sum sum" "status status" "field chart" "loss spectrum" "anim anim"`,
        '@media (max-width: 1100px)': { gridTemplateColumns: 'minmax(0, 1fr)', gridTemplateAreas: `"sum" "status" "field" "chart" "spectrum" "loss" "anim"` } }}>
        <SummaryTable summary={shownSummary} fromSweep={!!appliedSummary} page off={summaryStale} historyRef={setHistorySlot} lossRef={setLossSlot}
          liveOp={{ current: I_phase_rms, gamma: gamma_deg, connection, rpm }}/>
        {/* the field: its own maps solve only when asked (Re-solve), a finished run's maps come from the server's store */}
        <Box data-testid="sim-card-field" sx={{ gridArea: 'field', minWidth: 0, display: 'grid', '& > *': { minWidth: 0 } }}>
          <FemFieldChart gamma_deg={gamma_deg} I_phase_rms={I_phase_rms} compact extraAction={
            <Button size="small" aria-expanded={rotor} onClick={() => { setRotor(!rotor); setRotorSeen(true); }} sx={{ fontSize: 12, textTransform: 'none' }}>
              {tx(rotor ? 'page.hideRotor' : 'page.turnRotor')}
            </Button>} />
        </Box>
        {/* the turning rotor: its own solve, started by its own button only; hidden, it keeps the frames it has */}
        {rotorSeen && (
          <Box sx={{ gridArea: 'anim', minWidth: 0, display: rotor ? 'block' : 'none' }}>
            <FemAnimationViewer gamma_deg={gamma_deg} I_phase_rms={I_phase_rms}
              n_frames={Math.min(steps, 24)} runNonce={runNonce} fresh={fresh} onPayload={setFemPayload}/>
          </Box>
        )}
        {/* T(t), P(t), V(t): one FEM solve per time step */}
        <TransientCharts page historySlot={historySlot} lossSlot={lossSlot} gamma_deg={gamma_deg} I_phase_rms={I_phase_rms} fieldLosses={fieldLosses}
          demag={demag} torqueFilter={torqueFilter} eddyCoupled={eddyCoupled}
          drive={drive} vPeak={vPeak} vDelta={vDelta}
          iBlock={iBlock} waveform={waveform}
          battery={battery as never} busCouple={busCouple} chargeMax={chargeMax}
          steps={steps} runNonce={runNonce} fresh={fresh} onBusyChange={onBusyChange}
          appliedNote={appliedChartsNote(!!appliedSummary, appliedSource)}
          onSummary={setTransientSummary}/>
      </Box>
    </Box>
  );
};

export default PhysicsDashboard;
