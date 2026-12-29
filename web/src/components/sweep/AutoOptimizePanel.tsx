import { autoPointFieldTorque } from '../../lib/autoPointPower';
import { anyMarked, basesMixed, basisTag, isMarked } from '../../lib/shaftBasisLabel';
import { nsT } from '../../i18n/nsT';
import { useTranslation } from 'react-i18next';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { whenVisible } from '../../lib/pageVisible';
import {
  Box, Button, Card, CardContent, Chip, CircularProgress, Divider,
  LinearProgress, Table, TableBody, TableCell, TableHead, TableRow, TextField,
  ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import AutoAwesomeIcon from '@mui/icons-material/AutoAwesome';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import StopIcon from '@mui/icons-material/Stop';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import BookmarkAddIcon from '@mui/icons-material/BookmarkAdd';
import HelpTip from '../common/HelpTip';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip as RTooltip,
  ResponsiveContainer, ReferenceLine, ScatterChart, Scatter,
} from 'recharts';
import { designApplied, useMotorStore } from '../../stores/motorStore';
import { useRunSettings } from '../../lib/useRunSettings';
import { runSettingsBody } from '../../lib/runSettings';
import RunSettingsBar from './RunSettingsBar';
import { appliedSaveLine } from '../../lib/appliedAutoSave';
import { lineWeightText } from '../../lib/lineWeights';
import { draftNotice } from '../../lib/sweepApplyLocked';

/**
 * One-click optimization.
 *
 * The user types ONE number — the maximum torque ripple they will accept — and
 * presses Run.  Everything else (operating point, objective, variables, eval
 * fidelity) is assembled by the BACKEND from this project's standing
 * conventions, so this card cannot be the place where a run quietly disagrees
 * with them.  It shows what was assembled and what the run will cost, then the
 * live progress, then the result next to the design it started from.
 *
 * The full manual optimizer is not gone — it lives under "Advanced" below.
 */
const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

const fmt = (v: unknown, d = 2) =>
  (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d) : '—');
const pct = (v: unknown, d = 2) =>
  (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(d)}%` : '—');

/** "1 h 12 m" / "4 m 30 s" / "18 s" — a duration a person can plan around. */
function humanSeconds(s: number): string {
  if (!Number.isFinite(s) || s <= 0) return '—';
  const t = Math.round(s);
  if (t < 90) return `${t} s`;
  const m = Math.round(t / 60);
  if (m < 90) return `${m} m`;
  return `${Math.floor(m / 60)} h ${m % 60} m`;
}

const ptTorque = autoPointFieldTorque;
const shaftTx = nsT('simulation');

/** Signed delta with its sign always shown — a "+0.02 Nm" reads as a gain. */
function delta(now?: number, was?: number, d = 3, unit = ''): string {
  if (!Number.isFinite(Number(now)) || !Number.isFinite(Number(was))) return '';
  const x = Number(now) - Number(was);
  return `${x >= 0 ? '+' : ''}${x.toFixed(d)}${unit}`;
}

type Plan = {
  objective: string;
  mode: 'cmaes' | 'screen';
  ripple_max_pct: number;
  ripple_penalty_lambda: number;
  operating_point: { current_a: number; rpm: number; gamma_deg: number };
  eval: Record<string, any>;
  variables: { name: string; x0: number; sigma: number; delta: number; unit: string }[];
  budget_evals: number; population: number; generations: number;
  screen?: { n_screen_evals: number; group_size: number; alphas: number[] };
  cost: {
    s_per_eval: number; s_per_eval_source: string; n_samples: number;
    n_evals_max: number; parallel_workers: number;
    est_wall_seconds: number; est_cpu_seconds: number;
    final_solves?: { n_solves: number; steps_per_period: number; gap_layers: number; s_per_solve: number };
  };
};

const AutoOptimizePanel: React.FC = () => {
  useTranslation('simulation');
  // the run settings of THIS panel: read-only, the values of the Mesh / Simulation tabs resolved by the server
  const rs = useRunSettings('auto');
  const rsKey = JSON.stringify(rs.request?.overrides ?? null);
  const { connectedToApi, descentState, loadLastDescent, applyDescentBest, cancelDescent,
          appliedSave, verifyAndApplyDescentPoint, openedRun } = useMotorStore();
  const [verifying, setVerifying] = useState(false);
  const [verifyMsg, setVerifyMsg] = useState<string | null>(null);

  const [maxRipple, setMaxRipple] = useState<number>(() => {
    try { return Math.max(0.1, Number(JSON.parse(localStorage.getItem('auto.maxRipple') ?? '5')) || 5); }
    catch { return 5; }
  });
  // WHICH SEARCH runs it.  Not cosmetic: on the CIANO20 150_35 the population
  // search spent 434 evals without beating its own baseline, and the engineer
  // beat it by hand with the screening method in a dozen solves.  Only the
  // person looking at the machine knows which question is being asked, so the
  // choice is theirs — and it is remembered.
  const [mode, setMode] = useState<'cmaes' | 'screen'>(() => {
    try {
      const v = JSON.parse(localStorage.getItem('auto.mode') ?? '"cmaes"');
      return v === 'screen' ? 'screen' : 'cmaes';
    } catch { return 'cmaes'; }
  });
  // FAST SEARCH: a short static field solve ranks the candidates, the full Optimization preset decides on the shortlist.
  // Off unless the person switches it on; the choice is remembered.
  const [fast2d, setFast2d] = useState<boolean>(() => {
    try { return JSON.parse(localStorage.getItem('auto.fast2d') ?? 'false') === true; } catch { return false; }
  });
  const updFast2d = (on: boolean) => {
    setFast2d(on);
    try { localStorage.setItem('auto.fast2d', JSON.stringify(on)); } catch { /* quota */ }
  };
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planBusy, setPlanBusy] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const applied = useMotorStore(designApplied);
  const [savedPoint, setSavedPoint] = useState<string | null>(null);
  const startedAt = useRef<number | null>(null);

  const st: any = descentState || {};
  useEffect(() => { setSavedPoint(null); setVerifyMsg(null); }, [st.run_id]);   // they belong to the run they were said about
  const auto = st.auto || {};
  const isAuto = !!auto.objective;             // this state came from an auto run
  const running = !!st.running;
  const result = st.result;
  const best = st.best?.metrics;
  const certified = st.final_validation_status === 'certified' && st.apply_eligible === true;
  const base = st.baseline;
  // the current-vs-optimized table names a basis only for a marked design, and for an earlier one next to a marked one
  const baseMarked = isMarked(base), bestMarked = isMarked(best);
  const pairMixed = basesMixed([baseMarked, bestMarked]);
  const baseTag = basisTag(baseMarked, pairMixed), bestTag = basisTag(bestMarked, pairMixed);
  const tagTx = (tag: 'current' | 'earlier') => shaftTx(tag === 'current' ? 'shaftBasisCurrent' : 'shaftBasisEarlier');
  // Pareto-dominance over the run's OWN cloud, at the run's OWN operating point
  // (backend: motor_ai_sim/optimization/pareto.py).
  const pareto = st.pareto || null;
  const nDom = Number(pareto?.n_dominating) || 0;
  // THE GATE THE RUN USED — not the number currently typed in the form.  The
  // card showed the form's 5 % over a run that was gated at 12.3 %, which makes
  // the fence line, the "under the gate" count and the verdict describe a run
  // that never happened.
  const runGate = Number(auto.max_ripple_pct);
  const gate = (isAuto && Number.isFinite(runGate)) ? runGate : maxRipple;

  const updRipple = (v: number) => {
    const x = Math.max(0.1, Math.min(100, v || 0));
    setMaxRipple(x);
    try { localStorage.setItem('auto.maxRipple', JSON.stringify(x)); } catch { /* quota */ }
  };

  const updMode = (m: 'cmaes' | 'screen' | null) => {
    if (!m) return;                       // the group must always have a choice
    setMode(m);
    try { localStorage.setItem('auto.mode', JSON.stringify(m)); } catch { /* quota */ }
  };

  // ── Pre-flight: assemble + quote, WITHOUT launching ────────────────────────
  // Project rule: a run says what it costs before it starts.  So the card fetches
  // the plan as soon as the number changes and shows it next to the Run button —
  // the estimate is not an afterthought printed once the FEM is already burning.
  const fetchPlan = useCallback(async (ripple: number, m: string, rec: { preset: string; overrides: Record<string, unknown>; magnet_temp_c?: number } | null) => {
    if (!connectedToApi || !rec) return;
    setPlanBusy(true); setPlanError(null);
    try {
      const r = await fetch(`${API}/api/optimization/auto/plan`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ max_ripple_pct: ripple, mode: m, run_settings: { preset: rec.preset, overrides: rec.overrides, ...(rec.magnet_temp_c != null ? { magnet_temp_c: rec.magnet_temp_c } : {}) } }),
      });
      const j = await r.json().catch(() => null);
      if (!r.ok) throw new Error(j?.detail ?? `HTTP ${r.status}`);
      setPlan(j.plan as Plan);
    } catch (e: any) {
      setPlan(null); setPlanError(String(e?.message ?? e));
    } finally {
      setPlanBusy(false);
    }
  }, [connectedToApi]);

  useEffect(() => {
    setPlan(null);   // a plan belongs to the settings it was built with
    const t = setTimeout(() => { void fetchPlan(maxRipple, mode, rs.request); }, 350);
    return () => clearTimeout(t);
  }, [maxRipple, mode, fetchPlan, rsKey, rs.resolved?.sig]);   // eslint-disable-line react-hooks/exhaustive-deps

  // ── Live progress ─────────────────────────────────────────────────────────
  // Poll here rather than leaning on the Advanced panel's mirror: this card is
  // usable with Advanced collapsed, and a progress bar that only moves when
  // another component happens to be mounted is worse than no progress bar.
  useEffect(() => {
    if (!connectedToApi) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (!alive) return;
      await whenVisible();              // a hidden tab polls nothing (lib/pageVisible)
      if (!alive) return;
      await loadLastDescent();
      if (!alive) return;
      const on = (useMotorStore.getState().descentState as any)?.running;
      timer = setTimeout(tick, on ? 2000 : 5000);
    };
    timer = setTimeout(tick, 500);
    return () => { alive = false; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connectedToApi]);

  const launch = async () => {
    if (!rs.ready || !rs.resolved) return;
    const rsReq = rs.verify();        // the tabs may have changed since the line was shown: the run uses what the line shows
    if (!rsReq) { setLaunchError('The run settings changed since they were shown. Check the line above and press Run again.'); return; }
    setLaunchError(null); setSavedPoint(null);
    startedAt.current = Date.now();
    try {
      const r = await fetch(`${API}/api/optimization/auto`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ max_ripple_pct: maxRipple, mode, ...(fast2d ? { fast2d: true } : {}),
                               run_settings: runSettingsBody(rsReq, rs.resolved!) }),
      });
      const j = await r.json().catch(() => null);
      if (!r.ok) { if (r.status === 409) rs.refresh(); throw new Error(j?.detail ?? `HTTP ${r.status}`); }
      useMotorStore.setState({ openedRun: null });   // the new run takes the place of a saved one
      await loadLastDescent();
    } catch (e: any) {
      setLaunchError(String(e?.message ?? e));
    }
  };

  const savePoint = async () => {
    try {
      const r = await fetch(`${API}/api/optimization/auto/compare_point`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: '' }),
      });
      const j = await r.json().catch(() => null);
      if (!r.ok) throw new Error(j?.detail ?? `HTTP ${r.status}`);
      setSavedPoint(j?.name ?? 'saved');
      try { window.dispatchEvent(new CustomEvent('compare-points-changed')); } catch { /* SSR */ }
    } catch (e: any) {
      setLaunchError(String(e?.message ?? e));
    }
  };

  // ── ETA from the MEASURED rate of THIS run ────────────────────────────────
  // The pre-flight quote uses the median of past evals; once the run is going,
  // its own elapsed/eval is the better number, so switch to it.
  const nEvals = Number(st.n_evals) || 0;
  const budget = Number(auto.budget_evals) || Number(plan?.budget_evals) || 0;
  const workers = Number(auto.cost?.parallel_workers) || Number(plan?.cost?.parallel_workers) || 1;
  const elapsed = startedAt.current ? (Date.now() - startedAt.current) / 1000 : NaN;
  const liveSPer = (Number.isFinite(elapsed) && nEvals > 1)
    ? (elapsed * workers) / nEvals
    : Number(auto.cost?.s_per_eval) || Number(plan?.cost?.s_per_eval) || NaN;
  const remaining = Math.max(0, budget - nEvals);
  const etaS = Number.isFinite(liveSPer) ? (remaining / Math.max(1, workers)) * liveSPer : NaN;
  const progPct = budget > 0 ? Math.min(99, Math.round((100 * nEvals) / budget)) : 0;

  const rj = auto.rejects || result?.rejects;
  const op = auto.operating_point || plan?.operating_point;
  const cost = plan?.cost;

  return (
    <Card variant="outlined" sx={{ mb: 2, borderColor: 'rgba(34,197,94,0.45)' }}>
      <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
        {/* ── The whole input: one number and a button ── */}
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
          <AutoAwesomeIcon sx={{ fontSize: 20, color: '#22c55e' }} />
          <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
            One-click optimization
          </Typography>
          <TextField
            label="Max torque ripple" type="number" size="small" value={maxRipple}
            onChange={(e) => updRipple(+e.target.value)}
            disabled={running}
            InputProps={{ endAdornment: <Typography sx={{ fontSize: 12, ml: 0.5 }}>%</Typography> }}
            inputProps={{ min: 0.1, max: 100, step: 0.5, style: { width: 64 }}}
            InputLabelProps={{ sx: { fontSize: 12 } }}
          />
          {/* WHICH search. One short label each; the reasoning lives in the
              tooltip, not on the card. */}
          <ToggleButtonGroup exclusive size="small" value={mode} disabled={running}
            onChange={(_e, m) => updMode(m)}
            sx={{ '& .MuiToggleButton-root': { py: 0.35, px: 1, fontSize: 11,
                                               textTransform: 'none' } }}>
            <Tooltip placement="top" title={
              'Explore: CMA-ES draws a whole population per generation and adapts its own '
              + 'covariance. It can leave the basin the current design sits in, which is what '
              + 'you want for a machine nobody has optimised yet — but it needs O(N²) evals '
              + 'before that covariance means anything.'}>
              <ToggleButton value="cmaes">Explore</ToggleButton>
            </Tooltip>
            <Tooltip placement="top" title={
              'Refine: deviate every variable by ±0.2 mm (0.02 for dimensionless ones), rank '
              + 'what actually moves the machine, descend the most influential few, then polish '
              + 'with the rest in groups of four. Starts paying after 2×N evals, and it is the '
              + 'method that beat a 434-eval CMA-ES run by hand on this motor. Local: it finds '
              + 'the nearest optimum, it does not change basin.'}>
              <ToggleButton value="screen">Refine</ToggleButton>
            </Tooltip>
          </ToggleButtonGroup>
          <Tooltip placement="top" title={
            'Fast search: every candidate is ranked with a short static 2-D solve that includes magnet damage and the '
            + 'braking by eddy currents. The best quarter, at least eight, is then computed with the full Optimization preset; only '
            + 'those figures are shown and saved. A machine the short solve cannot represent is computed the full way.'}>
            <ToggleButton value="fast2d" size="small" selected={fast2d} disabled={running} onChange={() => updFast2d(!fast2d)}
              sx={{ py: 0.35, px: 1, fontSize: 11, textTransform: 'none' }}>Fast 2D search</ToggleButton>
          </Tooltip>
          {running ? (
            <Button variant="contained" color="error" size="small" startIcon={<StopIcon />}
              onClick={() => cancelDescent()}>
              Stop
            </Button>
          ) : (
            <Button variant="contained" color="success" size="small" startIcon={<PlayArrowIcon />}
              disabled={!connectedToApi || !plan || !rs.ready || (plan as any).run_settings?.sig !== rs.resolved?.sig} onClick={launch}>
              Run
            </Button>
          )}
          <HelpTip title={
            'You give the ripple limit; everything else follows this project\'s standing rules. '
            + 'Operating point: the Simulation tab\'s current settings (check the point there first). '
            + 'Objective: maximum perpendicular distance above the current-only baseline line — '
            + 'a design that beats simply cranking current. Variables: the config sweep whitelist, '
            + 'searched with NO artificial range box: the geometry validator is the only fence, so '
            + 'a knob may leave the range a human would have typed. Every evaluation is a real P2 '
            + 'sliding-band transient; candidates whose cross-section is not buildable, or whose '
            + 'nonlinear solve did not converge, are rejected, not scored.'} />
        </Box>

        {/* ── Cost quote + what was assembled (BEFORE launching) ── */}
        {planError && (
          <Typography color="error" variant="caption" sx={{ display: 'block', mt: 1 }}>
            {planError}
          </Typography>
        )}
        {launchError && (
          <Typography color="error" variant="caption" sx={{ display: 'block', mt: 1 }}>
            {launchError}
          </Typography>
        )}
        {planBusy && !plan && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
            Assembling the run…
          </Typography>
        )}

        <Box sx={{ mt: 1.25 }}><RunSettingsBar rs={rs} /></Box>
        {plan && !running && (
          <Box sx={{ mt: 1.25, display: 'flex', gap: 0.75, flexWrap: 'wrap', alignItems: 'center' }}>
            <Chip size="small" variant="outlined" sx={{ height: 22, fontSize: 10.5 }}
              label={`${fmt(plan.operating_point.current_a, 1)} A · ${fmt(plan.operating_point.rpm, 0)} rpm · γ ${fmt(plan.operating_point.gamma_deg, 1)}°`} />
            <Chip size="small" variant="outlined" sx={{ height: 22, fontSize: 10.5 }}
              label={plan.mode === 'screen'
                ? `${plan.variables.length} vars · screen ${plan.screen?.n_screen_evals ?? 0} evals`
                : `${plan.variables.length} vars · unboxed`} />
            <Chip size="small" variant="outlined" sx={{ height: 22, fontSize: 10.5 }}
              label={`obj: above baseline · ripple ≤ ${fmt(plan.ripple_max_pct, 1)}% (λ ${plan.ripple_penalty_lambda})`} />
            <Chip size="small" variant="outlined" sx={{ height: 22, fontSize: 10.5 }}
              label={`P2 · ${plan.eval.steps_per_period} steps/T · ${plan.eval.n_sectors <= 0 ? 'full ring' : `1/${plan.eval.n_sectors}`}`} />
            {plan.eval.steps_per_period_requested
              && plan.eval.steps_per_period_requested < plan.eval.steps_per_period && (
              <Tooltip placement="top" title={
                `The Simulation tab is set to ${plan.eval.steps_per_period_requested} frames per electrical period. `
                + 'Torque ripple is a high-harmonic quantity: below ~48 frames it aliases, and a run whose '
                + 'constraint IS ripple would then be holding a number it measured wrong. The optimizer uses 48 '
                + 'and pins that back into the Simulation tab when you apply the result, so the re-solve matches.'}>
                <Chip size="small" variant="outlined" sx={{ height: 22, fontSize: 10.5, color: '#f59e0b', borderColor: 'rgba(245,158,11,0.6)' }}
                  label={`frames raised ${plan.eval.steps_per_period_requested} → ${plan.eval.steps_per_period} (anti-aliasing)`} />
              </Tooltip>
            )}
          </Box>
        )}

        {/* The FULL variable list, up front — user request: what exactly the
            run will search, with the starting value and the machine-scaled
            initial step (sigma) per variable. Same data the backend logs at
            run start, so screen and log cannot disagree. */}
        {plan && !running && plan.variables?.length > 0 && (
          <Box sx={{ mt: 1, display: 'grid', gap: '2px 14px',
                     gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))' }}>
            {plan.variables.map(v => (
              <Box key={v.name} sx={{ display: 'flex', justifyContent: 'space-between',
                                      fontSize: 11, color: 'var(--text-2)',
                                      borderBottom: '1px dashed var(--panel)', py: 0.2 }}>
                <span>{v.name}</span>
                <span style={{ color: 'var(--text-1)', fontVariantNumeric: 'tabular-nums' }}>
                  {fmt(v.x0, v.unit === 'mm' ? 2 : 3)}{v.unit === 'mm' ? ' mm' : ''}
                  <span style={{ color: 'var(--text-4)' }}>
                    {plan.mode === 'screen'
                      ? ` · ±${fmt(v.delta, 2)}`
                      : ` · σ ${fmt(v.sigma, 2)}`}
                  </span>
                </span>
              </Box>
            ))}
          </Box>
        )}

        {cost && !running && fast2d && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.75 }}>
            The time below is for the full search; with Fast 2D search it is an upper estimate.
          </Typography>
        )}
        {cost && !running && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.75 }}>
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              <strong>Cost:</strong> ≤ {cost.n_evals_max} evals → ≈{' '}
              <strong>{humanSeconds(cost.est_wall_seconds)}</strong>
            </Typography>
            <HelpTip title={`Up to ${cost.n_evals_max} FEM evals × ${fmt(cost.s_per_eval, 1)} s/eval `
              + (cost.s_per_eval_source === 'measured'
                ? `(measured on this machine, ${cost.n_samples} evals)`
                : '(estimated — this machine has not timed an eval yet)')
              + (cost.final_solves ? `, then ${cost.final_solves.n_solves} final solves at ${cost.final_solves.steps_per_period} steps/period, `
                + `${fmt(cost.final_solves.s_per_solve, 1)} s each` : '')
              + ` → ≈ ${humanSeconds(cost.est_wall_seconds)} wall clock on ${cost.parallel_workers} parallel `
              + `workers (${humanSeconds(cost.est_cpu_seconds)} CPU). The budget is a hard cap, not a guess.`} />
          </Box>
        )}

        {/* ── Live progress ── */}
        {running && (
          <Box sx={{ mt: 1.25 }}>
            {st.fast2d_requested === true && (
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.5 }}>
                Fast 2D search: figures appear after the full computation of the best candidates.
              </Typography>
            )}
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5, flexWrap: 'wrap' }}>
              <CircularProgress size={14} />
              <Typography variant="caption" sx={{ fontWeight: 600 }}>
                {st.phase === 'baseline' ? 'baseline + reference line…'
                  : st.phase === 'starting' ? 'starting…'
                  : auto.mode === 'screen'
                    ? (st.phase === 'screening' ? 'screening every variable…'
                      : st.phase === 'polish' ? 'polishing the rest…'
                      : `descending · step ${st.iter ?? 0}`)
                    : `generation ${st.iter ?? 0}/${auto.generations ?? '?'}`}
              </Typography>
              <Chip size="small" variant="outlined" sx={{ height: 20, fontSize: 10 }}
                label={`${nEvals}/${budget || '?'} evals`} />
              {best && (
                <Chip size="small" variant="outlined" color="success" sx={{ height: 20, fontSize: 10 }}
                  label={`best ${fmt(best.T_em_Nm, 3)} N·m · ripple ${fmt(best.T_ripple_pct, 2)}%`} />
              )}
              {Number.isFinite(etaS) && remaining > 0 && (
                <Chip size="small" variant="outlined" sx={{ height: 20, fontSize: 10 }}
                  label={`ETA ≈ ${humanSeconds(etaS)}`} />
              )}
              {rj && rj.rejected > 0 && (
                <Tooltip placement="top" title={
                  `Candidates the fences stopped: ${rj.rejected_geometry} not buildable (geometry validator), `
                  + `${rj.rejected_unconverged} whose nonlinear solve did not converge, `
                  + `${rj.rejected_mesh ?? 0} whose mesh would be pathologically fine (mesh budget — rejected in seconds instead of timing out), `
                  + `${rj.rejected_timeout} timed out, ${rj.rejected_other} other. `
                  + `Before any of that, ${rj.resampled_geometry ?? 0} unbuildable candidates were caught in-process `
                  + `and re-drawn from the same distribution at no eval cost (${rj.prefenced_geometry ?? 0} stayed `
                  + 'unbuildable and took the penalty instead). '
                  + 'The search is unboxed on purpose, so some rejection is expected — but a run fencing most '
                  + 'of what it samples is thrashing, not converging.'}>
                  <Chip size="small" variant="outlined"
                    sx={{ height: 20, fontSize: 10,
                          color: rj.reject_pct > 70 ? '#ef4444' : '#f59e0b',
                          borderColor: rj.reject_pct > 70 ? 'rgba(239,68,68,0.6)' : 'rgba(245,158,11,0.6)' }}
                    label={`${rj.rejected} fenced (${fmt(rj.reject_pct, 0)}%)`} />
                </Tooltip>
              )}
            </Box>
            <LinearProgress
              variant={st.phase === 'baseline' || st.phase === 'starting' ? 'indeterminate' : 'determinate'}
              value={progPct} sx={{ height: 6, borderRadius: 3 }} />
          </Box>
        )}

        {/* What the screening actually measured: which knobs move this machine.
            The most useful thing a screening run produces is not the winner —
            it is the ranked list, because the engineer keeps it after the run.
            One line of chips; the numbers live in the tooltip. */}
        {auto.mode === 'screen' && auto.sensitivity?.rows?.length > 0 && (
          <Box sx={{ mt: 1, display: 'flex', gap: 0.6, flexWrap: 'wrap',
                     alignItems: 'center' }}>
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              Most influential:
            </Typography>
            {auto.sensitivity.rows.slice(0, 6).map((r: any) => {
              const inert = !r.measured
                || Math.abs(r.influence) <= (auto.sensitivity.noise_floor ?? 0);
              const on = (auto.active_set ?? []).includes(r.name);
              return (
                <Tooltip key={r.name} placement="top" title={
                  `${r.name}: moving it by one screening deviation changes the objective by `
                  + `${fmt(r.influence, 5)}; the design wants it to go `
                  + `${r.direction < 0 ? 'DOWN' : 'UP'}. `
                  + (r.one_sided ? 'Only one side was buildable, so this is a one-sided slope. ' : '')
                  + (inert ? 'Under the noise floor — not evidence of anything. ' : '')
                  + `Noise floor ${fmt(auto.sensitivity.noise_floor, 5)}.`}>
                  <Chip size="small" variant={on ? 'filled' : 'outlined'}
                    sx={{ height: 20, fontSize: 10,
                          opacity: inert ? 0.45 : 1,
                          borderColor: on ? 'rgba(34,197,94,0.6)' : undefined }}
                    label={`${r.name} ${r.direction < 0 ? '↓' : '↑'}`} />
                </Tooltip>
              );
            })}
            {auto.active_why && <HelpTip title={String(auto.active_why)} />}
          </Box>
        )}

        {/* Trajectory chart — user request: the run's history must be visible
            HERE, not only inside the collapsed Advanced panel. Same store
            history the DescentPanel charts read (st.history), compact form:
            torque + ripple per accepted eval, with the ripple gate line. */}
        {/* Gated on POINTS as well as history: a CMA-ES generation is 12 evals
            long, so gating on history alone kept the cloud hidden for the first
            ~2 hours of a run that already had a dozen measured designs. */}
        {((st.history || []).length > 1 || (st.points || []).length > 1) && (() => {
          const hist = (st.history || []).map((h: any, i: number) => ({
            // The persisted history rows name the fields T_em_Nm / T_ripple_pct
            // (checked against the live /descent/progress payload — do not
            // guess field names, they burned this chart once already).
            i, torque: h.torque ?? h.T_em_Nm ?? h.T_avg_Nm,
            ripple: h.ripple ?? h.T_ripple_pct,
          })).filter((p: any) => Number.isFinite(p.torque) && Number.isFinite(p.ripple));
          // Every eval with metrics, straight from the backend's `points` cloud.
          // TORQUE IS DERIVED, NOT ASSUMED: points published before `_pt` carried
          // T_em_Nm have only td (= T/mass) and mass, and keying blindly on
          // p.torque made this chart drop EVERY point of the finished 110-eval
          // run — the card read "0 designs measured" over a cloud of 87.
          const cloud = ((st.points || []) as any[])
            .map((p) => ({ torque: ptTorque(p), ripple: p.ripple, td: p.td,
                           eff: (p.eff ?? (p.shaft_conv === 1 ? NaN : 0)) * 100, kind: p.kind, shaft_conv: p.shaft_conv,
                           dominates: !!p.dominates, front: !!p.pareto_front }))
            .filter((p) => Number.isFinite(p.torque) && Number.isFinite(p.ripple));
          const nUnderGate = cloud.filter((p) => p.ripple <= gate).length;
          // Designs that beat the starting one on torque AND ripple AND
          // efficiency — the answer F cannot give (see the verdict tooltip).
          const domPts = cloud.filter((p) => p.dominates);
          const bestPt = best && Number.isFinite(best.T_em_Nm)
            ? [{ ripple: best.T_ripple_pct, torque: best.T_em_Nm, shaft_conv: best.shaft_convention === 'fe_on_shaft_k3d_v1' ? 1 : best.shaft_conv }] : [];
          const basePt = base && Number.isFinite(base.T_em_Nm)
            ? [{ ripple: base.T_ripple_pct, torque: base.T_em_Nm, shaft_conv: base.shaft_convention === 'fe_on_shaft_k3d_v1' ? 1 : base.shaft_conv }] : [];
          // the basis words only when a marked design is on these charts (then an earlier one says so too); charts of
          // earlier designs alone keep their earlier labels
          const chartMarked = anyMarked([...cloud, ...bestPt, ...basePt, ...((st.history || []) as any[])]
            .map((p: any) => isMarked(p)));
          const tLabel = chartMarked ? `${shaftTx('fieldTorque')} [N·m]` : 'T [N·m]';
          return (
          <Box sx={{ mt: 1.5, display: 'flex', gap: 2, flexWrap: 'wrap' }}>
            {/* Trajectory: what the search did over time */}
            <Box sx={{ flex: 1, minWidth: 320, height: 200 }}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={hist} margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke="var(--panel)" strokeDasharray="2 4" />
                  <XAxis dataKey="i" tick={{ fontSize: 10, fill: 'var(--text-2)' }}
                    label={{ value: 'eval', position: 'insideBottomRight', fontSize: 10, fill: 'var(--text-3)' }} />
                  <YAxis yAxisId="t" tick={{ fontSize: 10, fill: 'var(--text-2)' }}
                    width={44} domain={['auto', 'auto']} />
                  <YAxis yAxisId="r" orientation="right" width={40}
                    tick={{ fontSize: 10, fill: 'var(--text-2)' }} domain={[0, 'auto']} />
                  <RTooltip contentStyle={{ background: 'var(--app-bg)',
                    border: '1px solid var(--line-soft)', fontSize: 11 }} />
                  <ReferenceLine yAxisId="r" y={gate} stroke="#f59e0b"
                    strokeDasharray="4 3" label={{ value: `≤${fmt(gate, 1)}%`, fontSize: 10, fill: '#f59e0b' }} />
                  <Line yAxisId="t" dataKey="torque" name={tLabel} dot={false}
                    stroke="#60a5fa" strokeWidth={2} isAnimationActive={false} />
                  <Line yAxisId="r" dataKey="ripple" name="ripple [%]" dot={false}
                    stroke="#f87171" strokeWidth={1.5} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
              {/* This chart is the INCUMBENT, one row per generation — a flat
                  line is the run saying no generation improved on the previous
                  best, not a broken chart.  The spread of what it tried is the
                  cloud on the right. */}
              <Tooltip placement="top" title={
                'The best-so-far design after each generation. A flat line means no generation '
                + 'beat the previous best — the search measured many designs (right) and kept none '
                + 'of them.'}>
                <Typography variant="caption" sx={{ display: 'block', mt: -0.5,
                    color: 'var(--text-3)', fontSize: 10, cursor: 'help' }}>
                  best so far · {hist.length} generation{hist.length === 1 ? '' : 's'} ⓘ
                </Typography>
              </Tooltip>
            </Box>
            {/* Points cloud: EVERY measured design as torque×ripple, the ripple
                gate as the vertical fence, the current design and the best point
                called out — the user's "chart with points".
                It used to plot `hist` (st.history = one row per GENERATION, i.e.
                the incumbent), so a 62-eval run drew 6 dots and read as "found
                nothing".  It now plots st.points — every eval that produced
                metrics — per the standing rule: publish all points, the user
                filters by ripple on the chart. */}
            <Box sx={{ flex: 1, minWidth: 320, height: 200 }}>
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke="var(--panel)" strokeDasharray="2 4" />
                  <XAxis type="number" dataKey="ripple" name="ripple"
                    tick={{ fontSize: 10, fill: 'var(--text-2)' }} domain={[0, 'auto']}
                    label={{ value: 'ripple %', position: 'insideBottomRight', fontSize: 10, fill: 'var(--text-3)' }} />
                  <YAxis type="number" dataKey="torque" name="T"
                    tick={{ fontSize: 10, fill: 'var(--text-2)' }} width={44}
                    domain={['auto', 'auto']}
                    label={{ value: tLabel, angle: -90, position: 'insideLeft', fontSize: 10, fill: 'var(--text-3)' }} />
                  <RTooltip cursor={{ strokeDasharray: '3 3' }}
                    {...(chartMarked ? { labelFormatter: (_label: any, payload: any) =>
                      shaftTx(payload?.[0]?.payload?.shaft_conv === 1 ? 'shaftBasisCurrent' : 'shaftBasisEarlier') } : {})}
                    contentStyle={{ background: 'var(--app-bg)',
                      border: '1px solid var(--line-soft)', fontSize: 11 }} />
                  <ReferenceLine x={gate} stroke="#f59e0b" strokeDasharray="4 3"
                    label={{ value: `≤${fmt(gate, 1)}%`, fontSize: 10, fill: '#f59e0b' }} />
                  <Scatter name="evals" data={cloud} fill="#60a5fa"
                    opacity={0.55} isAnimationActive={false} />
                  {/* Designs that beat the current one on ALL THREE axes — the
                      set F cannot see, drawn so it cannot be missed. */}
                  <Scatter name="beats on all 3" data={domPts} fill="#e879f9"
                    shape="triangle" isAnimationActive={false} />
                  <Scatter name="current design" data={basePt} fill="#34d399"
                    shape="diamond" isAnimationActive={false} />
                  <Scatter name="best" data={bestPt} fill="#f87171"
                    shape="star" isAnimationActive={false} />
                </ScatterChart>
              </ResponsiveContainer>
              {/* One line — what the gate line is separating. No text walls. */}
              <Tooltip placement="top" title={
                `Every evaluated design is plotted, including the ones over the ripple gate — `
                + `nothing is hidden server-side. Points left of the ${fmt(gate, 1)}% line `
                + `satisfy the ripple limit; points right of it do not.`
                + (nDom > 0
                  ? ` ▲ = the ${nDom} design(s) at or better than the current one on torque, `
                    + 'ripple AND efficiency at the same operating point.'
                  : ' No design here beat the current one on all three axes at once.')}>
                <Typography variant="caption" sx={{ display: 'block', mt: -0.5,
                    color: 'var(--text-3)', fontSize: 10, cursor: 'help' }}>
                  {cloud.length} designs measured · {nUnderGate} under the ripple gate
                  {pareto ? ` · ${nDom} beat all 3 axes` : ''} ⓘ
                </Typography>
              </Tooltip>
            </Box>
          </Box>
          );
        })()}

        {st.error && !running && (
          <Typography color="error" variant="caption" sx={{ display: 'block', mt: 1 }}>
            {st.error}
          </Typography>
        )}
        {isAuto && best && !certified && (
          <Typography color="warning.main" variant="caption" sx={{ display: 'block', mt: 1 }}>
            {running ? '3× preliminary screening; 6× winner validation pending.'
                     : '3× preliminary result; verify at 6× before applying.'}
          </Typography>
        )}

        {/* ── Result: the optimized design NEXT TO the one it started from ── */}
        {isAuto && !running && best && base && (
          <Box sx={{ mt: 1.5 }}>
            <Divider sx={{ mb: 1 }} />

            {/* The objective's OWN verdict, in words.
                F is the signed perpendicular distance above the current-only
                baseline line.  F < 0 means the winner does not beat simply
                raising the current — the ripple gate cost more than it bought.
                Leaving that to be inferred from the deltas is how a run that
                answered "no" gets read as "here is your optimized motor". */}
            {/* Verdict is ONE line; the reasoning lives in the tooltip — the
                standing UI rule (no text walls, details on hover). The first
                version was a paragraph and the user rightly objected. */}
            {/* F ≤ 0 is not the whole answer.  The perpendicular metric can lie
                almost along the EFFICIENCY axis (lib/lineWeights.ts) and ripple below
                the gate earns exactly nothing — so a run can score F ≤ 0 while its
                own cloud holds designs that are better on torque, ripple AND
                efficiency.  When it does, the card says so on the same line. */}
            {typeof st.best?.F === 'number' && st.best.F <= 0 && (
              <Tooltip placement="top" title={
                `Below the current-only baseline line: every point on that line is reachable by `
                + `just raising current. The ripple limit ${fmt(auto.max_ripple_pct, 2)}% sits below the `
                + `current design's own ${fmt(base.T_ripple_pct, 2)}%, so the optimizer had to buy ripple `
                + `with torque. Raise the limit, or accept the trade on purpose. `
                + `F${lineWeightText(st.baseline_line || result?.baseline_line) ? `: ${lineWeightText(st.baseline_line || result?.baseline_line)}; it` : ''} `
                + `gives no credit for ripple below the gate, so it answers "did we beat raising `
                + `the current", not "did we find anything better". `
                + (nDom > 0
                  ? `${nDom} of this run's own candidates, at its own operating point, are at least as `
                    + 'good as the current design on torque, ripple AND efficiency — pick one from the '
                    + 'cloud (▲) in Advanced and apply it.'
                  : 'Pareto check: not one candidate of this run beat the current design on all three '
                    + 'axes at once, so "nothing better" is the honest answer here.')}>
                <Typography variant="caption" sx={{ display: 'inline-block', mb: 1, px: 1, py: 0.4,
                    borderRadius: 1, border: '1px solid', color: nDom > 0 ? '#e879f9' : '#f59e0b',
                    borderColor: nDom > 0 ? '#e879f9' : '#f59e0b',
                    fontWeight: 700, cursor: 'help',
                    bgcolor: nDom > 0 ? 'rgba(232,121,249,0.08)' : 'rgba(245,158,11,0.08)' }}>
                  {nDom > 0
                    ? `F ${fmt(st.best.F, 3)} · but ${nDom} design(s) beat the current one on all three axes · ⓘ`
                    : `⚠ not better than current (F = ${fmt(st.best.F, 3)}) · ⓘ`}
                </Typography>
              </Tooltip>
            )}
            {typeof st.best?.F === 'number' && st.best.F > 0 && (
              <Tooltip placement="top" title={
                `Above the current-only baseline line — this design beats what simply raising `
                + `the current would give.`}>
                <Typography variant="caption" sx={{ display: 'inline-block', mb: 1, color: '#22c55e',
                    fontWeight: 700, cursor: 'help' }}>
                  ✓ better than current (F = {fmt(st.best.F, 3)}) · ⓘ
                </Typography>
              </Tooltip>
            )}
            <Table size="small" sx={{ mb: 1, width: 'auto', '& td, & th': { py: 0.3, px: 1 } }}>
              <TableHead>
                <TableRow>
                  <TableCell sx={{ fontSize: 10, color: 'text.secondary' }}>—</TableCell>
                  <TableCell align="right" sx={{ fontSize: 10, color: 'text.secondary' }}>{baseMarked || bestMarked ? shaftTx('fieldTorque') : 'Torque'}</TableCell>
                  <TableCell align="right" sx={{ fontSize: 10, color: 'text.secondary' }}>Ripple</TableCell>
                  <TableCell align="right" sx={{ fontSize: 10, color: 'text.secondary' }}>Efficiency</TableCell>
                  <TableCell align="right" sx={{ fontSize: 10, color: 'text.secondary' }}>N·m/kg</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                <TableRow>
                  <TableCell sx={{ fontSize: 11 }}>{baseTag ? <Tooltip title={tagTx(baseTag)}><span>Current design</span></Tooltip> : 'Current design'}</TableCell>
                  <TableCell align="right" sx={{ fontSize: 11 }}>{fmt(base.T_em_Nm, 3)}</TableCell>
                  <TableCell align="right" sx={{ fontSize: 11 }}>{fmt(base.T_ripple_pct, 2)}%</TableCell>
                  <TableCell align="right" sx={{ fontSize: 11 }}>{pct(base.efficiency)}</TableCell>
                  <TableCell align="right" sx={{ fontSize: 11 }}>{fmt(base.torque_per_mass, 3)}</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell sx={{ fontSize: 11, fontWeight: 700 }}>{bestTag ? <Tooltip title={tagTx(bestTag)}><span>Optimized</span></Tooltip> : 'Optimized'}</TableCell>
                  <TableCell align="right" sx={{ fontSize: 11, fontWeight: 700 }}>
                    {fmt(best.T_em_Nm, 3)}
                    <Typography component="span" sx={{ fontSize: 10, ml: 0.5, color: 'text.secondary' }}>
                      {delta(best.T_em_Nm, base.T_em_Nm, 3)}
                    </Typography>
                  </TableCell>
                  <TableCell align="right" sx={{ fontSize: 11, fontWeight: 700,
                    color: (best.T_ripple_pct ?? 1e9) <= (auto.max_ripple_pct ?? 1e9) ? '#22c55e' : '#f59e0b' }}>
                    {fmt(best.T_ripple_pct, 2)}%
                    <Typography component="span" sx={{ fontSize: 10, ml: 0.5, color: 'text.secondary' }}>
                      {delta(best.T_ripple_pct, base.T_ripple_pct, 2)}
                    </Typography>
                  </TableCell>
                  <TableCell align="right" sx={{ fontSize: 11, fontWeight: 700 }}>
                    {pct(best.efficiency)}
                    <Typography component="span" sx={{ fontSize: 10, ml: 0.5, color: 'text.secondary' }}>
                      {delta((best.efficiency ?? (best.shaft_convention === 'fe_on_shaft_k3d_v1' ? NaN : 0)) * 100, (base.efficiency ?? (base.shaft_convention === 'fe_on_shaft_k3d_v1' ? NaN : 0)) * 100, 2, ' pp')}
                    </Typography>
                  </TableCell>
                  <TableCell align="right" sx={{ fontSize: 11, fontWeight: 700 }}>
                    {fmt(best.torque_per_mass, 3)}
                    <Typography component="span" sx={{ fontSize: 10, ml: 0.5, color: 'text.secondary' }}>
                      {delta(best.torque_per_mass, base.torque_per_mass, 3)}
                    </Typography>
                  </TableCell>
                </TableRow>
              </TableBody>
            </Table>

            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
              {certified ? (
                <Button variant="outlined" color="success" size="small"
                  startIcon={applied ? <CheckCircleIcon /> : <PlayArrowIcon />} disabled={applied}
                  onClick={async () => {
                    setVerifyMsg(null);
                    const r = await applyDescentBest();   // ok only when the geometry was written
                    setVerifyMsg(r.ok ? (r.draftFrom ? draftNotice(r.draftFrom) : null) : `Not applied: ${r.error}`);
                  }}>
                  {applied ? 'Applied to design' : 'Apply to design'}
                </Button>
              ) : (
                // A preliminary best (a run stored before the 6× validation,
                // or one whose validation failed): the server re-solves it at
                // 6× on demand and only that answer is applied.
                <Button variant="outlined" color="success" size="small"
                  startIcon={applied ? <CheckCircleIcon /> : <PlayArrowIcon />}
                  disabled={applied || verifying || !connectedToApi}
                  onClick={async () => {
                    setVerifying(true); setVerifyMsg(null);
                    const r = await verifyAndApplyDescentPoint('best');
                    setVerifying(false);
                    setVerifyMsg(r.ok ? (r.draftFrom ? draftNotice(r.draftFrom) : null) : `Not applied: ${r.error}`);
                  }}>
                  {applied ? 'Applied to design' : verifying ? 'Verifying at 6×…' : 'Verify at 6× & apply'}
                </Button>
              )}
               <Button variant="outlined" size="small" startIcon={<BookmarkAddIcon />}
                 disabled={!certified || !!openedRun}   // the server files the point of ITS last run, not of the saved one on screen
                onClick={savePoint}>
                Save as Compare point
              </Button>
              {(auto.compare_point?.name || savedPoint) && (
                <Typography variant="caption" sx={{ color: '#22c55e' }}>
                  saved as “{savedPoint ?? auto.compare_point?.name}”
                </Typography>
              )}
              {auto.compare_point_error && (
                <Typography variant="caption" color="error">
                  compare point not saved: {auto.compare_point_error}
                </Typography>
              )}
              {verifyMsg && (
                <Typography variant="caption" color={verifyMsg.startsWith('Not') ? 'error' : 'text.secondary'}>{verifyMsg}</Typography>
              )}
            </Box>

            {/* WHERE THE APPLIED DESIGN WENT.  Applying now archives the design
                as its own motor, so a restart cannot take it; this line says
                which motor, or — loudly — that the archiving failed. */}
            {appliedSave && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.5 }}>
                <Typography variant="caption"
                  sx={{ color: appliedSave.busy ? 'text.secondary'
                        : appliedSave.ok ? '#22c55e' : '#ef4444',
                        fontWeight: appliedSave.ok ? 400 : 700 }}>
                  {appliedSave.busy ? 'saving the applied design…' : appliedSaveLine(appliedSave)}
                </Typography>
                {!appliedSave.busy && (
                  <HelpTip title={appliedSave.ok
                    ? 'Every apply from this tab is archived as a NEW motor in the Motors tab — '
                      + 'the design you are editing can no longer be lost to a restart. The source '
                      + 'motor is not touched, and the new motor\'s description carries the run '
                      + 'that produced it: mode, run id, operating point, ripple gate, F and its metrics.'
                    : 'The design IS applied — the editor holds it — but it was NOT archived, so a '
                      + 'backend restart would lose it. Save it by hand (Motors → Save as new motor) '
                      + 'or fix the reason above.'} />
                )}
              </Box>
            )}

            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.75 }}>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                {result?.n_evals ?? nEvals} FEM evals
                {rj ? ` · ${rj.rejected} rejected` : ''}
                {op ? ` · ${fmt(op.current_a, 1)} A / ${fmt(op.rpm, 0)} rpm / γ ${fmt(op.gamma_deg, 1)}°` : ''}
              </Typography>
              <HelpTip title={(rj
                ? `${rj.rejected} candidates rejected by the fences: ${rj.rejected_geometry} not buildable, `
                  + `${rj.rejected_unconverged} unconverged`
                  + `${rj.rejected_mesh ? `, ${rj.rejected_mesh} mesh budget` : ''}`
                  + `${rj.rejected_timeout ? `, ${rj.rejected_timeout} timed out` : ''}. `
                  + `${rj.resampled_geometry ? `${rj.resampled_geometry} more were caught before the FEM and re-drawn at no eval cost. ` : ''}`
                : '')
                + (op ? `Solved at ${fmt(op.current_a, 1)} A / ${fmt(op.rpm, 0)} rpm / γ ${fmt(op.gamma_deg, 1)}°. ` : '')
                + 'The result is filed as a Compare point with its full geometry, metrics and provenance.'} />
            </Box>
          </Box>
        )}
      </CardContent>
    </Card>
  );
};

export default AutoOptimizePanel;
