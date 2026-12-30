/**
 * ActiveFamilyStrip — the always-visible line under the tabs saying WHICH
 * die / configuration / duty is loaded in the editor, whether the Simulation
 * panel has drifted off that duty's operating point, and (for writers) a
 * one-click "Save to duty" that writes the CURRENT point back into it —
 * recording the last run's results too when that run matches the point.
 */
import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Box, Typography, Button, Tooltip, CircularProgress } from '@mui/material';
import { useMotorStore } from '../../stores/motorStore';
import { useUIStore } from '../../stores/uiStore';
import { useTabContextStore } from '../../stores/tabContextStore';
import { stripContextFor } from '../../lib/stripContext';
import { askTake, openTakeReportIfHeld } from '../../lib/takes';
import TabContextStrip from './TabContextStrip';
import { startAdaptiveStatusLoop } from '../../lib/statusLoop';
import {
  ConfirmDialog, TextPromptDialog, type ConfirmState, type TextPromptState,
} from './PromptDialogs';
import { applyDutyEverywhere } from '../../lib/dutyApply';
import { registerSavers } from '../../lib/loadGuard';
import { markRunsSaved } from '../../lib/unsavedWork';
import { quotedRipple } from '../../lib/rippleAccuracy';
import { isShaftConvention } from '../../lib/apply3d';
import { releasedOffers, diffText, type DieDiff, type ReleasedCtxLike } from '../../lib/releasedContext';
import HelpTip from './HelpTip';
import { rememberDieSettings } from '../../lib/dieSettings';
import {
  activeDuty, clearDutyCycle, clearDutyOp, dutyKey, readDutyCycle, rememberDutyOp,
  setActiveDuty, ASSIGN_KEY, MAGNET_KEY,
} from '../../lib/dutySettings';
import {
  adoptionDecision, dutyApplyInProgress, markContextReleased, pointIsOpenHere,
  readAppliedContext, rememberAppliedContext, solveBusyHere, solverRunning,
} from '../../lib/familyFollow';
import { followActiveDuty } from '../../lib/dutyLocalApply';
import { driveLabel } from '../../lib/dutyRuns';
import { assignmentSignature } from '../../lib/dutyMaterials';
import { currentMatJson } from '../../lib/apiAuth';
import { canWriteServer } from '../../lib/localAuth';
import { mayFollowSharedContext, uiCanWrite } from '../../lib/accessUi';
import { controllerMirrorApplies, type ControllerMirror } from '../controller/controllerApi';
import { useAuth } from '../../contexts/AuthContext';
import { useLastMotorState } from '../../lib/lastMotor';
import { fetchFamilyTree } from '../../lib/familyTree';
import { modeNames, type RowDie } from '../../lib/catalogRows';
import { dutyEfficiencyPct } from '../../lib/dutyEfficiency';
import { dutyLabel, isShortTime, type DutyClassInfo } from '../../lib/dutyClass';
import { suggestDieName } from '../../lib/dieNames';
import { buildClashOf, movedLine, movedSave, type BuildClash } from '../../lib/buildClash';
import { SaveRefusedError, type SaveRefusal } from '../../lib/saveRefusal';
import SaveRefusedDialog from './SaveRefusedDialog';
import { fetchDesignation } from './MotorDesignation';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

/** The efficiency a duty is SAVED with — the one the summary card shows.
 *
 * User 2026-09-11: *"why is a different number being saved?"* — the card read
 * 98.46 % and the catalog row 98.73 %, and the row was wrong twice over:
 *
 *   1. it saved the ELECTROMAGNETIC efficiency, while the standing rule
 *      (2026-09-09, "one efficiency, at the shaft") is that the one number a
 *      reader sees carries bearings and windage too;
 *   2. it used the MOTORING expression P_mech/(P_mech+losses) on a machine
 *      running as a GENERATOR, where the losses come off the input rather than
 *      adding to it — on the live Ø200 that alone was +0.02 pp.
 *
 * So it is computed here exactly as `SummaryTable` computes the tile: shaft
 * when the mechanical loss is known, electromagnetic when it is not (no
 * bearings on the machine = the mechanical term is UNKNOWN, not zero), and the
 * direction taken from the run's own `op_mode`.  Two places, one formula — if
 * that ever has to move, it moves into a lib both import.
 *
 * `pMechW` MUST be the raw ROTOR mechanical power (T·ω, `SummaryTable`'s
 * `pMechAbs` — i.e. `|P_mech_W|`, k3d-scaled where that applies), never the
 * shaft power: this function derives the shaft power itself by applying
 * `P_bearings_W`/`P_windage_W` to `pMechW` ONCE.  Passing an already
 * shaft-corrected value here applies bearings + windage a second time and
 * under-reports η (bug found 2026-09-30: the L155 catalog row read ~0.15 pp
 * low because the caller had already subtracted the mechanical loss out of
 * `PmW` before handing it to this function).
 */
interface Ctx {
  active: boolean; die?: string; config?: string; duty?: string | null;
  die_locked?: boolean; config_locked?: boolean; can_write?: boolean;
  duty_point?: { current_arms: number; rpm: number; gamma_deg: number;
                 mode: string } | null;
  /** SHORT-TIME OR CONTINUOUS per duty (owner 2026-10-19) — the strip names
   *  the loaded duty and its dropdown entries with it. */
  duty_classes?: Record<string, DutyClassInfo> | null;
  build?: { stack_mm?: number | null; wire_height_mm?: number | null;
            turns?: number | null } | null;
  // Set once by the auto-transition that landed this die/config (2026-09-20):
  // a die-defining edit moved here from `die`, at `at`, for these reasons.
  // reason 'shared_die' (2026-10-30): the edit was not written into a die that
  // other configurations (`others`) are built on; 'build_differs': a duty save
  // from another lamination (a wider slot) was saved on the die it is.
  transitioned_from?: { die: string; at?: string | null; diffs?: DieDiff[] | null;
                        reason?: string | null; others?: string[] | null } | null;
  // This configuration's wire stack derives another slot width than its die has
  // (owner 2026-11-13): a warning, never a refusal.  null = the slot is the die's.
  slot_mismatch?: SlotMismatch | null;
}
interface SlotMismatch { code: string; message: string; die_slot_mm: number; config_slot_mm: number }
/** The strip's one short line for it ("slot 3.667 mm ≠ die 3.24 mm"); the tooltip carries the message. */
export const slotMismatchLine = (w: Pick<SlotMismatch, 'die_slot_mm' | 'config_slot_mm'>) =>
  `slot ${w.config_slot_mm} mm ≠ die ${w.die_slot_mm} mm`;

const readLS = (k: string, d: any) => {
  try { const v = localStorage.getItem('sim.' + k); return v == null ? d : JSON.parse(v); }
  catch { return d; }
};

/** "23:05" — the clock time, which is how the user remembers when they loaded
 *  the other machine. */
const hhmm = (ms: number) => {
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};

const ActiveFamilyStrip: React.FC = () => {
  const { user, enforced, isAdmin, resolved } = useAuth();
  const { t: tc } = useTranslation('common');
  const identity = user?.email?.trim().toLowerCase() ?? null;
  const lastMotor = useLastMotorState();
  const [ctx, setCtx] = useState<Ctx | null>(null);
  // the loaded motor by its standard designation (owner 2026-11-17: no old names once a motor has one); the stored
  // die / configuration names move to the tooltip.  null while it loads, for an incomplete name, or with no motor.
  const [desig, setDesig] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setDesig(null);
    if (ctx?.die && ctx?.config) {
      void fetchDesignation(String(ctx.die), String(ctx.config))
        .then((a) => { if (alive) setDesig(a?.complete && a.designation ? (a.built?.designation ?? a.designation) : null); });
    }
    return () => { alive = false; };
  }, [ctx?.die, ctx?.config]);
  const [viewedModel, setViewedModel] = useState<string | null>(null);
  useEffect(() => {
    const onViewed = (e: Event) => setViewedModel((e as CustomEvent<{ name?: string | null }>).detail?.name || null);
    window.addEventListener('model3d-view-selected', onViewed);
    return () => window.removeEventListener('model3d-view-selected', onViewed);
  }, []);
  const liveGeometry = useMotorStore(s => s.geometry) as Record<string, unknown>;
  // Which context this tab shows (owner 2026-10-26): the live machine only on machine-bound tabs; Development and
  // Production name THEIR motor, tabs without a motor show nothing.  The hooks and dialogs below keep running.
  const activeTab = useUIStore(s => s.activeTab) as string;
  const tabProject = useTabContextStore(s => s.project);
  const tabProduction = useTabContextStore(s => s.production);
  const stripCtx = stripContextFor({ tab: activeTab, project: tabProject, production: tabProduction });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  // A refused save because the on-screen BUILD differs from the configuration
  // — offers the way out instead of leaving a dead end: 'config' = a new
  // configuration of the same die; 'die' = the refusal names the DIE's
  // cross-section (another lamination, e.g. a wider slot), which no
  // configuration of this die can carry (lib/buildClash).
  const [buildClash, setBuildClash] = useState<BuildClash>(null);
  // the last save of the editor was refused: the dialog (closed by the user) and the "not saved" state of the button that outlives it
  const [refused, setRefused] = useState<SaveRefusal | null>(null);
  const [saveFailed, setSaveFailed] = useState(false);
  const [askCfg, setAskCfg] = useState<TextPromptState | null>(null);
  // The RELEASED-context offers (2026-09-20): a new die's name, a new
  // configuration's name, or the "discard and reload" confirmation.
  const [askDie, setAskDie] = useState<TextPromptState | null>(null);
  const [askReload, setAskReload] = useState<ConfirmState | null>(null);
  // The MODE dropdown (owner 2026-10-13): the loaded configuration's duties.
  const [modes, setModes] = useState<string[]>([]);
  const [askSwitch, setAskSwitch] = useState<ConfirmState | null>(null);
  // ticks so the drift marker re-evaluates while the user types in the panel
  const [, setTick] = useState(0);

  const load = () => {
    if (enforced && identity && !isAdmin) {
      const selection = lastMotor.email === identity && lastMotor.status === 'loaded'
        ? lastMotor.selection : null;
      setCtx(selection ? { active: true, die: selection.die, config: selection.config,
        duty: selection.duty, can_write: false } : { active: false, can_write: false });
      return Promise.resolve();
    }
    return fetch(`${API}/api/family/context`)
    .then(r => r.json()).then((j0: Ctx) => {
      // The server's can_write is true for every registered account (own
      // workspace); the strip's writer controls and the follower are for a
      // session that may write the SHARED config.
      const j: Ctx = { ...j0, can_write: uiCanWrite(j0?.can_write, canWriteServer()) };
      // Ordinary user (no write rights): the server context is the OWNER's
      // machine, not this client's.  When the user has ▶-copied a duty, the
      // strip names THEIR copy from local context instead.
      setCtx(j);
    }).catch(() => setCtx(null));
  };
  useEffect(() => {
    const onChange = () => { void load(); };
    window.addEventListener('family-changed', onChange);
    window.addEventListener('sim-design-applied', onChange);
    const onOp = () => setTick(t => t + 1);
    window.addEventListener('sim-operating-point', onOp);
    // The context is RE-FETCHED on the tick, not just re-rendered: the events
    // above are same-document, so a duty loaded in ANOTHER browser (or another
    // tab) reached this strip only on an F5.  It is what makes the follower
    // below possible at all — and what the header has to do anyway to stop
    // naming a machine somebody else replaced.
    const loop = startAdaptiveStatusLoop(async () => {
      setTick(t => t + 1); await load();
      return { base: 5000, busy: false, failures: 0, retryAfter: null };
    }, () => ({ active: true, busy: false }), 5000);
    return () => {
      window.removeEventListener('family-changed', onChange);
      window.removeEventListener('sim-design-applied', onChange);
      window.removeEventListener('sim-operating-point', onOp);
      loop.stop();
    };
  }, [identity, enforced, isAdmin, lastMotor]);

  // ── FOLLOW a machine loaded in another browser ──────────────────────────────
  // The header already showed the new die; the Electromagnetic panel did not
  // know, because its operating point lives in THIS browser's localStorage and
  // only ▶ writes it.  The first Run then PATCHed the previous machine's point
  // into the shared config and solved it here (2026-09-08 23:23 — the Ø200's
  // 687 A / 20 900 rpm on a 40 mm generator: 194 kW, 11 891 V, "thermal
  // runaway" to 48 873 °C).  Now: when the polled context names a die/config/
  // duty this browser's panel has not applied, that duty's point is adopted —
  // the LOCAL half of ▶ and nothing else (lib/dutyLocalApply): no activate, no
  // geometry PUT, no winding / materials / simulation PATCH, because the
  // browser that pressed ▶ already made every one of them.
  const [adopted, setAdopted] =
    useState<{ config: string; duty: string; at: number } | null>(null);
  const following = useRef(false);
  useEffect(() => {
    // /api/family/context can answer before /api/me establishes the account's
    // role. Never adopt that shared context (or persist its mesh block) until
    // the role is resolved and this session is allowed to write shared state.
    if (!mayFollowSharedContext(resolved, enforced, isAdmin)) return;
    if (!ctx) return;
    const applied = readAppliedContext();
    const verdict = adoptionDecision(ctx, applied);
    if (verdict === 'release') { markContextReleased(); return; }
    if (verdict === 'seed') {
      // Baseline only — a browser that has never applied a duty must not have
      // its own un-saved point reset by a page reload ("≠ point changed" is a
      // legitimate state and F5 must not undo it).
      rememberAppliedContext(String(ctx.die), String(ctx.config), ctx.duty ?? null,
                             (ctx as { at?: string | null }).at ?? null);
      return;
    }
    if (verdict !== 'adopt') return;
    if (following.current || dutyApplyInProgress()) return;
    // NEVER under a solve in flight: a run's fetch is already out with the
    // fields as they are, and swapping them mid-flight leaves the charts
    // describing one point and the panel another.  Postponed, not dropped —
    // the 5 s poll above brings this effect straight back.
    if (solveBusyHere()) return;
    following.current = true;
    void (async () => {
      try {
        if (await solverRunning()) return;
        // Queued geometry edits belong to the machine that was just replaced;
        // a debounced replay landing now would save a foreign machine into the
        // new die (same guard the catalog's own ▶ raises).  Dropping them also
        // makes the refresh below a plain GET.
        useMotorStore.setState({ pendingGeometryEdits: null });
        await useMotorStore.getState().fetchGeometryFromApi();
        await followActiveDuty(String(ctx.die), String(ctx.config), String(ctx.duty));
        setAdopted({ config: String(ctx.config), duty: String(ctx.duty),
                     at: Date.now() });
      } catch { /* a failed follow simply retries on the next poll */ }
      finally { following.current = false; }
    })();
  }, [ctx, resolved, enforced, isAdmin]);

  // The modes of the loaded configuration, re-read when the context or the catalog changes.
  useEffect(() => {
    if (!ctx?.active || !ctx.die || !ctx.config) { setModes([]); return; }
    let alive = true;
    const read = (fresh: boolean) => fetchFamilyTree({ fresh })
      .then((t) => { if (alive) setModes(modeNames(t.dies as RowDie[], ctx.die, ctx.config)); })
      .catch(() => { /* keep the last list; the name stays readable */ });
    void read(false);
    const onChanged = () => { void read(true); };
    window.addEventListener('family-changed', onChanged);
    return () => { alive = false; window.removeEventListener('family-changed', onChanged); };
  }, [ctx?.active, ctx?.die, ctx?.config]);

  // Has the Simulation panel drifted off the loaded duty's operating point?
  // (`ctx` may still be null or RELEASED here — the released branch renders
  // below, after the save closures it shares are defined.)
  const p = ctx?.duty_point ?? null;
  const cur = Number(readLS('current', NaN));
  const rpm = Number(readLS('rpm', NaN));
  const gam = Number(readLS('gamma', NaN));
  const mode = readLS('opMode', 'motor');
  const near = (a: number, b: number, tol: number) =>
    Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= tol;
  const drifted = !!p && !(
    near(cur, p.current_arms, Math.max(0.05, 0.001 * p.current_arms))
    && near(rpm, p.rpm, 0.5) && near(gam, p.gamma_deg, 0.01)
    && mode === p.mode);
  // "= on point" in the header and "no point is open" on a page under it cannot both be true.
  useEffect(() => {
    if (!mayFollowSharedContext(resolved, enforced, isAdmin) || dutyApplyInProgress() || solveBusyHere()) return;
    if (!pointIsOpenHere(ctx, readAppliedContext(), activeDuty(), !!p && !drifted)) return;
    setActiveDuty(String(ctx?.die), String(ctx?.config), String(ctx?.duty));
    window.dispatchEvent(new CustomEvent('duty-materials-changed'));
  });

  // Switch to another mode of the same configuration: loads that mode's point, materials
  // and last STORED results through the ▶ load (nothing is solved).  A panel that has drifted
  // off its point asks first - the load replaces it.
  const switchMode = (name: string) => {
    if (!ctx?.die || !ctx.config || name === ctx.duty) return;
    const go = async () => {
      setBusy(true); setMsg(null);
      try {
        const done = await applyDutyEverywhere(String(ctx.die), String(ctx.config), name, !!ctx.can_write);
        if (done.declined) { setBusy(false); return; }
        setMsg(`✓ ${name} — ${done.message}`);
        window.dispatchEvent(new CustomEvent('family-changed'));
      } catch (e: any) { setMsg(`✗ ${e?.message ?? e}`); }
      setBusy(false);
    };
    if (drifted) {
      setAskSwitch({
        title: `Load mode '${name}'?`,
        body: 'The panel is off the current mode’s point; loading replaces it. Use Save first to keep it.',
        onConfirm: () => { void go(); },
      });
    } else void go();
  };
  // "+ new mode": a duty from the CURRENT point, through the same save as "Save to duty"
  // (it upserts by name), then it becomes the loaded mode.
  const newMode = () => setAskCfg({
    title: `New mode under ${ctx?.die} / ${ctx?.config}`,
    label: 'Mode name',
    hint: 'Captures the CURRENT point (and the last run when it matches) as a new mode',
    onSubmit: (n) => {
      const name = n.trim();
      if (!name) return;
      void (async () => {
        await save({ duty: name });
        try {
          await applyDutyEverywhere(String(ctx?.die), String(ctx?.config), name, !!ctx?.can_write);
        } catch { /* saved; loading it is a convenience */ }
        window.dispatchEvent(new CustomEvent('family-changed'));
      })();
    },
  });

  const lockGlyph = ctx?.die_locked && ctx?.config_locked ? '🔒🔒'
                  : ctx?.die_locked ? '🔒' : '🔓';
  const lockTip = ctx?.die_locked && ctx?.config_locked
    ? 'Die AND configuration locked — geometry is read-only; only Simulation parameters move'
    : ctx?.die_locked
      ? 'Die locked — stack length, wire and turns are editable; stamped geometry is not'
      : 'Nothing locked — the whole geometry is editable';

  // Save the CURRENT Simulation point back into the loaded duty; then, when
  // the LAST finished run sits exactly on that point, record its results too.
  const save = async (target?: { die?: string; config?: string; duty?: string }) => {
    // `setCtx` is asynchronous.  The "save as new configuration" and "save as
    // new die" flows must therefore pass the freshly-created canonical names
    // explicitly; otherwise this closure still writes to the triple that was
    // active before (or to none at all, on a released context).
    // `let`: a save from another lamination lands on the die the machine IS
    // (backend `transitioned`, owner 2026-10-30) and the result recording follows it.
    let tDie = String(target?.die || ctx?.die || '');
    const tDuty = String(target?.duty || ctx?.duty || '');
    const targetConfig = String(target?.config || ctx?.config || '');
    if (!tDie || !tDuty || !targetConfig) return 'no duty is loaded';
    setBusy(true); setMsg(null); setSaveFailed(false);
    // null = saved; text = why not (the load guard's "Save and load" reads it)
    let outcome: string | null = null;
    try {
      // Does the LAST finished run sit on the point being saved?  Then its
      // MEASURED torque/power replace the duty's stored kW/Nm (an old target
      // must not outlive a real run at the new point), and its results are
      // recorded right after.
      const s = readLS('lastSummary', null);
      // Match the run by its INPUTS (current, speed, γ, the REQUESTED mode).
      // s.op_mode is derived from the power-flow sign — a generator-mode run
      // near a zero-crossing reads "motor" there, and comparing it against
      // the panel toggle silently refused to record honest results (seen
      // live: γ=197° generator point saved twice with no results).  γ is
      // compared too — same I and rpm at a different angle is a different
      // point.  Older summaries lack op_mode_requested: the γ+I+rpm match is
      // then decisive.
      const runMatches = !!(s
        && near(Number(s.I_terminal_rms_A ?? s.I_phase_rms_A), cur, Math.max(0.5, 0.002 * cur))
        && near(Number(s.rpm), rpm, 1)
        && near(Number(s.gamma_deg), gam, 0.05)
        && (s.op_mode_requested == null || s.op_mode_requested === mode));
      // ── WHICH EXCITATION produced it ──────────────────────────────────────
      // The duty's PRIMARY result is the sine-current run — that is the row the
      // catalog shows and what everything is compared against.  A PWM (or BLDC)
      // run of the same point is a different question about that point, so it
      // is filed under `runs[<drive>]` and leaves the primary alone.  Saving it
      // over the primary is what turned every later Run into a twelve-minute
      // PWM solve, because loading the duty restored the PWM settings
      // (2026-09-02).  The summary itself names the source it was solved from
      // (backend `summary.drive`); the panel toggle is only the fallback for a
      // summary old enough not to carry it.
      const drive = String((s as any)?.drive || readLS('drive', 'current') || 'current');
      // The WAVEFORMS of that same run, for the stored-run sidecar — but only
      // when the cached transient IS this summary's run.  `sim.lastSummary` can
      // hold an APPLIED summary (a Sweep design, a restored duty) while
      // `sim.lastTransient` still holds an older solve; storing that pair would
      // file one run's charts under another run's numbers.  The summary inside
      // the transient is the one this card was built from, so the two have to
      // be the SAME RUN, not merely describe the same point (2026-09-13: two
      // duties were saved with the numbers of one run and no waveforms at all
      // because a same-point test is the only question the save could ask).
      //
      // Is THIS payload the run `s` describes?  `computed_at` is the run's own
      // identity and the summary now carries it (`_runAt`, stamped in
      // TransientCharts); when either side predates the stamp, fall back to the
      // old same-point test, which is all those runs can offer.
      const isRunOf = (t: any): boolean => {
        if (!t?.summary || !s) return false;
        if (!Array.isArray(t.time_s) || !t.time_s.length) return false;
        const at = (s as any)._runAt;
        if (at && t.computed_at) return String(t.computed_at) === String(at);
        return near(Number(t.summary.rpm), Number(s.rpm), 1e-6)
          && near(Number(t.summary.I_phase_rms_A), Number(s.I_phase_rms_A), 1e-6)
          && near(Number(t.summary.gamma_deg), Number(s.gamma_deg), 1e-6)
          && String(t.summary.drive ?? 'current') === drive;
      };
      const lastT = readLS('lastTransient', null) as any;
      let tOfRun: any = isRunOf(lastT) ? lastT : null;
      // The browser copy can be BEHIND the server's: a coupled run whose
      // payload never reached localStorage, a run made in another tab, a
      // reload mid-run.  The save then filed the numbers without their charts
      // and the report lost its torque / current / voltage figures (user
      // 2026-09-13, twice: 14:29 and 21:01, both right after a coupled run —
      // the backend's own copy of that very run was correct both times).  The
      // server's last transient IS the run this card was built from — ask for
      // it (restore=true solves nothing) and take it when it is that run.
      if (!tOfRun && s) {
        try {
          const rr = await fetch(`${API}/api/kernel/run`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ capability: 'solver.em_transient',
                                   payload: { restore: true } }),
          });
          const jj = rr.ok ? await rr.json() : null;
          const bt = jj?.result?.raw;
          if (isRunOf(bt)) tOfRun = bt;
        } catch { /* offline — reported as "no waveforms" below */ }
      }
      // WYSIWYG save (user's call): if the 3D ×k_flux toggle is ON, the
      // catalog gets the SAME corrected numbers the screen shows — torque,
      // power and voltages ×k, efficiency recomputed on the corrected power
      // (losses stay 2D, same as the display), and the applied k recorded
      // in the result so the row never hides that it is corrected.
      const k3d = ((): number | null => {
        try {
          return localStorage.getItem('sim.apply3d') === '1' && s?.end3d?.k_flux
            ? Number(s.end3d.k_flux) : null;
        } catch { return null; }
      })();
      // THE SHAFT-SIDE CONVENTION (lib/apply3d.ts isShaftConvention): the run's shaft torque and power already carry the
      // factor on the field part and the core loss on the shaft - a motor duty stores its shaft torque, a generator its
      // field torque x k (the quantity the torque hold matches), and the power is not scaled a second time.
      const sc = isShaftConvention(s);
      const Tn = sc
        ? Math.abs(Number(mode === 'generator' ? s?.T_field_k_Nm : s?.T_shaft_Nm))
        : Math.abs(Number(s?.T_em_avg_Nm)) * (k3d ?? 1);
      // The rotor's own T·ω (k3d-scaled), i.e. SummaryTable's `pMechAbs` —
      // the mechanical loss has NOT been applied to this yet.  Both `PmW`
      // below and `dutyEfficiencyPct` derive the shaft power from this same
      // rotor figure; feeding either of them the OTHER'S already-derived
      // shaft power double-applies bearings + windage.
      const rotorW = sc ? Number(s?.P_mech_W) : Math.abs(Number(s?.P_mech_W)) * (k3d ?? 1);
      // The duty's kW is the SHAFT power — the number the card's "Mech power"
      // tile shows (SummaryTable `pShaft`): rotor T·ω plus the bearings and
      // windage a generator's prime mover must also supply, minus them on a
      // motor.  It used to be the rotor T·ω alone, so the catalog row printed
      // 496.8 kW beside a loss column that already included the 1.3 kW of
      // friction and a shaft efficiency — three numbers that did not agree
      // with each other or with the card (user 2026-09-13: "why different
      // values, I just saved the motor").  One efficiency, at the
      // shaft (2026-09-09) — and one power to go with it.  Unknown mechanical
      // loss (no bearings named) leaves the rotor number, as the card does.
      const PmW = ((): number => {
        const extra = Number(s?.P_mech_extra_W);
        if (!Number.isFinite(extra)) return rotorW;
        return mode === 'generator' ? rotorW + extra : Math.max(0, rotorW - extra);
      })();
      const dutyBody: any = { name: tDuty, mode, from_current: true };
      if (runMatches) {
        // The backend routes the snapshot on this: `current` owns the primary,
        // everything else is stored beside it.
        dutyBody.drive = drive;
        // The MATERIAL ASSIGNMENT this run was solved with — the run's own
        // stamp when it has one (TransientCharts writes `_matSig` on a fresh
        // solve), the live assignment otherwise.  Stored so a re-assignment
        // under a saved run can flag it instead of silently changing what its
        // numbers mean.
        try {
          const ms = String(tOfRun?._matSig || assignmentSignature(currentMatJson()) || '');
          if (ms) dutyBody.assignment_sig = ms;
        } catch { /* the signature is a staleness hint, never a blocker */ }
        dutyBody.torque_nm = Tn || undefined;
        dutyBody.power_kw = PmW / 1000 || undefined;
        // COMPLETE computed state rides the duty (user: "all of this should
        // be saved"): the mesh the numbers were solved on + the raw
        // summary (raw, not the 3D-scaled view — the display toggles
        // re-derive their corrections from it on load).
        try {
          // EVERY panel setting (user: "save everything that can be saved"): the full
          // mesh.* and sim.* localStorage state, keyed verbatim so restore is
          // a plain write-back.  Heavy result caches are excluded — they are
          // not settings.
          // runNonce is the RUN TRIGGER, not a setting: saving it and then
          // writing it back on load made the panel see a changed nonce and
          // START A SOLVE BY ITSELF (user 2026-08-25: "who turned on the
          // computation again?").  Result caches are excluded for the same "not a
          // setting" reason.
          const SKIP = new Set(['sim.lastTransient', 'sim.lastSummary',
                                'sim.viewSummary', 'sim.runNonce',
                                // machine-owned, not a panel setting: the DC
                                // link derives from the battery of whatever
                                // machine is loaded
                                'sim.vBus']);
          const settings: Record<string, unknown> = {};
          for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i)!;
            if (!k.startsWith('mesh.') && !k.startsWith('sim.')) continue;
            if (SKIP.has(k)) continue;
            try { settings[k] = JSON.parse(localStorage.getItem(k)!); }
            catch { settings[k] = localStorage.getItem(k); }
          }
          dutyBody.mesh = settings;
        } catch { /* settings block optional — the save itself must not fail */ }
        dutyBody.summary = s;
      }
      // ── the duty's MATERIALS ────────────────────────────────────────────────
      // A separate dict on the duty entry, NOT part of the mesh/settings block:
      // it is not a panel setting, it is what this duty is made of (user
      // 2026-09-01: "all materials, for every duty"), and it must be saved
      // even when no matching run backs the click — the settings block is
      // written only on a matching run, and a material pick would otherwise
      // never reach the yaml.  A `null` entry is this duty SAYING "the
      // machine's own" and is sent as such.  Sent only when the duty actually
      // has an opinion: a duty that runs the machine's materials keeps a body
      // byte-identical to the ones written before this feature existed, and the
      // restore side reads an absent dict as "the machine's".
      try {
        const raw = localStorage.getItem(ASSIGN_KEY);
        const map = raw == null ? null : JSON.parse(raw);
        if (map && typeof map === 'object' && Object.keys(map).length) {
          dutyBody.materials = map;
        } else {
          // LEGACY (2026-09-01, morning): a magnet-only pick under its own key,
          // from a session that predates the map.  Saved in the new shape so
          // the yaml never learns the retired key.
          const mg = localStorage.getItem(MAGNET_KEY);
          const mv = mg == null ? null : JSON.parse(mg);
          if (typeof mv === 'string' && mv) dutyBody.materials = { magnet: mv };
        }
      } catch { /* no picks — the machine's materials it is */ }
      // ── the duty's DUTY CYCLE ───────────────────────────────────────────────
      // (2026-09-14)  Sent exactly the way `materials` above is, and for the
      // same reason: it is not a panel setting and not excitation-specific —
      // it is what the machine DOES with this point — so it must reach the yaml
      // even when no matching run backs the click.  The settings block is
      // written only on a matching run, and a cycle the user just wrote in the
      // editor would otherwise never be saved at all.  The backend validates it
      // by name (routes/family._validate_duty_cycle) and writes it on every
      // save; sent only when the duty actually has one, so a duty that has
      // never defined a cycle keeps a body byte-identical to the ones written
      // before this feature existed.
      let dcSent: Record<string, unknown> | null = null;
      try {
        dcSent = readDutyCycle(dutyKey(tDie, targetConfig, tDuty));
        if (dcSent) dutyBody.duty_cycle = dcSent;
      } catch { /* no cycle — the continuous point it stays */ }
      // NOTE for the overlay bookkeeping further down: `mesh` is the ONLY
      // place the snapshot keeps coil temp / drive / voltages, it is written
      // ONLY on the matching-run branch above, and the backend REPLACES it
      // wholesale (routes/family.py: `entry[k] = dict(v)`).  So a save
      // without a matching run must not send a partial block — it would
      // erase the mesh this duty was solved on — and it must not be treated
      // as having captured the point either.
      // These are duty-owned thermal inputs, even when no matching EM run is
      // available to snapshot mesh/simulation settings. Keep the serialized
      // text values in the ordinary duty settings block for exact replay.
      const thermalSettings: Record<string, unknown> = {};
      const readThermal = (key: string, fallback: string): unknown => {
        const raw = localStorage.getItem(`therm.${key}`);
        if (raw == null) return fallback;
        // Preserve malformed storage text: the backend validator must reject
        // it visibly rather than a duty save silently turning it into zero.
        try { return JSON.parse(raw); } catch { return raw; }
      };
      const heatText = readThermal('addedHeat', '[]');
      thermalSettings.addedHeat = typeof heatText === 'string' ? heatText : JSON.stringify(heatText ?? []);
      thermalSettings.armGWPerK = String(readThermal('armGWPerK', '0') ?? '0');
      thermalSettings.armTempC = String(readThermal('armTempC', '') ?? '');
      const heatPathRaw = localStorage.getItem('therm.heatPath');
      if (heatPathRaw != null) {
        try { thermalSettings.heatPath = JSON.parse(heatPathRaw); }
        catch { thermalSettings.heatPath = heatPathRaw; }
      }
      dutyBody.thermal_settings = thermalSettings;
      const postDuty = () => fetch(`${API}/api/family/duty`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // the editor's own Save: the move to the die the machine on screen IS is wanted here (an explicit target of an agent never moves)
        body: JSON.stringify({ die: tDie, config: targetConfig, duty: dutyBody, allow_move: true }),
      });
      let r = await postDuty();
      if (!r.ok) {
        // a structured refusal ({code, message}, e.g. new_die_requires_explicit_save) is shown by its message
        let dj = (await r.clone().json().catch(() => ({}))).detail;
        // An existing catalogue motor is saved only by whoever took it (owner 2026-11-30): ask what the take is for, take it, repeat the save
        // (the take id rides on the request, lib/apiAuth).  Cancelled = the refusal's own message.
        if (dj && typeof dj === 'object' && dj.code === 'take_required' && await askTake(tDie, targetConfig)) {
          r = await postDuty();
          if (!r.ok) dj = (await r.json().catch(() => ({}))).detail;
        }
        if (!r.ok) throw new SaveRefusedError(r.status, dj);
      }
      // The save may have AUTO-RENAMED the configuration (M1-L200 -> M1-L220
      // when the stack changed) — the result recording must follow the NEW
      // name, or it 404s and the fresh run's numbers are silently lost
      // (measured: exactly that happened on the first renamed save).
      const rj = await r.json().catch(() => ({} as any));
      openTakeReportIfHeld();      // a saved point of a TAKEN motor sits in the holder's copy: the report offers *Save into the motor* (the catalogue stays as it was until then)
      // A successful save is the strongest possible statement that the panel's
      // settings ARE this die's settings — remember them, so loading any duty
      // of this die later restores the user's own mesh, not a stray snapshot.
      // ANOTHER LAMINATION (owner 2026-10-30): the backend moved the
      // configuration to the die the machine on screen is and saved there.
      const srcDie = tDie;
      const moved = movedSave(rj);
      if (moved) tDie = moved.die;
      try { rememberDieSettings(tDie); } catch { /* convenience */ }
      const cfgName = (rj && rj.config) ? String(rj.config) : targetConfig;
      const refiled = cfgName !== targetConfig || tDie !== srcDie;
      // The duty's SNAPSHOT now states this point, so the local per-duty
      // overlay has nothing left to say — dropping it is what makes a save
      // stick: otherwise the pre-save edit would keep winning on every later
      // selection of this duty (lib/dutySettings.ts).  Both names are cleared
      // because the save may have auto-renamed the configuration.
      //
      // ONLY when a matching run put the settings block into the snapshot.
      // Without one the yaml took the canonical point (I / rpm / γ / mode,
      // via from_current) but NOT the coil temp or the drive — the overlay is
      // still the only record of those, and clearing it would hand this duty
      // back to whatever its sibling last left on the panel.
      try {
        if (runMatches) {
          clearDutyOp(dutyKey(srcDie, targetConfig, tDuty));
          if (refiled) clearDutyOp(dutyKey(tDie, cfgName, tDuty));
        }
        // An auto-rename (M1-L200 → M1-L220) moves the duty to a new
        // configuration, and its per-duty memory has to move with it — the
        // point on the panel IS that memory, so re-filing it under the new
        // name is the whole migration.
        if (refiled) {
          setActiveDuty(tDie, cfgName, tDuty);
          if (!runMatches) rememberDutyOp(dutyKey(tDie, cfgName, tDuty));
          clearDutyOp(dutyKey(srcDie, targetConfig, tDuty));
        }
        // The DUTY CYCLE overlay, on the same rule as the point's but WITHOUT
        // the matching-run condition: the block was sent on this save whatever
        // the run said, so the yaml now states it and the un-saved edit has
        // nothing left to add.  It becomes this duty's snapshot layer in the
        // same breath, so the editor keeps showing what was just saved.
        if (dcSent) {
          clearDutyCycle(dutyKey(srcDie, targetConfig, tDuty),
                         refiled ? null : dcSent);
          if (refiled) {
            clearDutyCycle(dutyKey(tDie, cfgName, tDuty), dcSent);
          }
        }
      } catch { /* memory is a convenience, never a blocker */ }
      let extra = rj && rj.renamed_to ? ` · renamed to ${rj.renamed_to}` : '';
      if (moved) {
        extra += ` · ${movedLine(moved)}`;
        setCtx((c) => (c ? { ...c, die: tDie, config: cfgName, duty: tDuty } : c));
      }
      // ── THE CONTROLLER TAB'S OWN SETTINGS ride THIS save too ───────────────
      // Owner 2026-09-22: *"when saving the motor, the current controller
      // should also be saved with all its settings"* — not only the Controller
      // tab's own "Save settings" button.  The tab mirrors its current form
      // (device, topology, mapping, N parallel per bridge, R_g, dead time,
      // carrier, DC link, cooling, couple-with-EM) to `localStorage` under
      // `ctrl.settings`, TAGGED with the die/config it was captured for —
      // the same "current panel state rides the save" shape `mesh.*`/`sim.*`
      // already use above, except TAGGED because the Controller tab (unlike
      // Simulation) is not always the one just edited: a mirror from a
      // DIFFERENT motor, still sitting in this browser from an earlier
      // session, must never land on the one being saved now.  Silently
      // skipped when nothing was ever configured, or when the tag does not
      // match — one status line either way, folded into THIS save's own.
      try {
        const raw = localStorage.getItem('ctrl.settings');
        const mirrored = raw ? JSON.parse(raw) as ControllerMirror : null;
        // Tagged with whichever name was ACTIVE when the Controller tab wrote
        // the mirror — which is `targetConfig`, the name this save WENT IN
        // with, not necessarily `cfgName`, the name it may have come OUT
        // with.  A die-defining geometry change auto-renames the
        // configuration as part of THIS save (§1 above already carries both
        // names through the duty-op / duty-cycle overlays for exactly this
        // reason); a mirror check against `cfgName` alone silently missed a
        // save whose rename it could not have anticipated (bug found
        // 2026-09-22: CIANO14 50 edited -> L15's controller tab had a device
        // chosen and mirrored, yet no PATCH was ever sent — only
        // `cfgName`, the post-rename name, was compared, mirror tagged under
        // `targetConfig` never matched, and the whole block was skipped with
        // no error to show for it, matching the owner's server log: GETs
        // only, no PATCH attempt at all).
        const mirrorMatch = controllerMirrorApplies(mirrored, tDie, targetConfig)
          ? mirrored : controllerMirrorApplies(mirrored, tDie, cfgName) ? mirrored : null;
        if (mirrorMatch) {
          const cr = await fetch(`${API}/api/family/config/`
            + `${encodeURIComponent(tDie)}/${encodeURIComponent(cfgName)}/controller`, {
            method: 'PATCH', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(mirrorMatch.block),
          });
          extra += cr.ok ? ' + controller settings' : ' (controller settings NOT saved)';
        }
      } catch { /* the controller mirror is best-effort, never blocks the duty save */ }
      // KV as DISPLAYED (user: with the pressed buttons): the summary card
      // publishes its view copy (sim.viewSummary) with the KV button already
      // applied and view_flags saying which convention is on screen.
      const vw = ((): any => {
        try {
          const v = JSON.parse(localStorage.getItem('sim.viewSummary') || 'null');
          return (v && s && v.rpm === s.rpm && v.I_phase_rms_A === s.I_phase_rms_A
                  && v.gamma_deg === s.gamma_deg) ? v : null;
        } catch { return null; }
      })();
      if (runMatches) {
        const rr = await fetch(`${API}/api/family/duty_result`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ die: tDie, config: cfgName, duty: tDuty,
            drive, assignment_sig: dutyBody.assignment_sig,
            // the machine the run was solved on (its own stamp): the server refuses a result that belongs to another machine than this configuration's die
            ...(typeof s?._geoSig === 'string' && s._geoSig ? { geo_sig: s._geoSig } : {}),
            result: { efficiency_pct: dutyEfficiencyPct(s, rotorW),
                      // the shaft-power convention of these numbers (1 = core loss on the shaft; the catalog never ranks two)
                      ...(sc ? { shaft_conv: 1 } : {}),
                      // the refined ripple when there is one (lib/rippleAccuracy)
                      ripple_pct: quotedRipple(s).value ?? s.T_ripple_pct,
                      v_ll_peak_v: Number(s.V_line_peak_V) * (k3d ?? 1),
                      loss_w: s.P_loss_total_W, mass_kg: s.mass_total_kg,
                      // …and the mechanical watts that η above already carries,
                      // so the catalog's loss column can be read either way.
                      ...(Number.isFinite(Number(s.P_bearings_W))
                          || Number.isFinite(Number(s.P_windage_W))
                          ? { loss_mech_w: Number(s.P_bearings_W ?? 0)
                                         + Number(s.P_windage_W ?? 0) } : {}),
                      p_core_w: s.P_core_W, p_stranded_w: s.P_stranded_W,
                      p_solid_w: s.P_solid_W,
                      v_phase_peak_v: Number(s.V_phase_peak_V) * (k3d ?? 1),
                      j_coil_a_mm2: s.J_coil_A_per_mm2,
                      ...(k3d ? { end3d_k: k3d } : {}),
                      ...(vw && Number.isFinite(Number(vw.KV_rpm_per_V_line))
                        // stored under the ONE stamp `end3d_k`, like the voltages above: a loaded KV leaves its own factor
                        // for the stamp's, so that reader (voltage_3d.kv) gets the 2-D value back exactly
                        ? { kv_rpm_per_v: Number(vw.KV_rpm_per_V_line)
                              * (k3d && vw.view_flags?.kv !== 'no-load' && vw._apply3d_kv ? Number(vw._apply3d_kv) / k3d : 1),
                            kv_is_noload: vw.view_flags?.kv === 'no-load' ? 1 : 0 }
                        : {}) } }),
        });
        extra += rr.ok
          ? (k3d ? ` + run results (3D ×${k3d.toFixed(3)})` : ' + run results')
          : ' (result recording failed)';
        // ── the WAVEFORMS ────────────────────────────────────────────────────
        // Stored so this run can be LOADED again instead of re-solved — twelve
        // minutes for a PWM point.  The per-element arrays no chart reads
        // (animation frames, the field, the demagnetisation map) are dropped
        // here rather than shipped and dropped server-side: a 700 MB request is
        // one nobody wants to see attempted.
        if (tOfRun) {
          try {
            const HEAVY = ['frames', 'field', 'demag_field', 'demag_coef_per_tri'];
            const payload: Record<string, unknown> = {};
            for (const [k, v] of Object.entries(tOfRun)) {
              if (!HEAVY.includes(k)) payload[k] = v;
            }
            const pr = await fetch(`${API}/api/family/duty_run`, {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ die: tDie, config: cfgName, duty: tDuty,
                drive, settings: dutyBody.mesh, summary: s,
                assignment_sig: dutyBody.assignment_sig, payload }),
            });
            if (!pr.ok) {
              let why = `HTTP ${pr.status}`;
              try { why = (await pr.json()).detail ?? why; } catch { /* no body */ }
              extra += ` (waveforms NOT stored: ${why})`;
            }
          } catch (pe: any) {
            extra += ` (waveforms NOT stored: ${pe?.message ?? pe})`;
          }
        } else {
          // SAY IT.  A save that files the numbers and drops the charts used to
          // look exactly like a complete one, and the report's torque / phase
          // current / line voltage figures were simply missing hours later
          // (user 2026-09-13).  The backend drops the duty's sidecar pointer in
          // this case rather than keep a foreign run's waveforms — correct, and
          // worth one line on screen.
          extra += ' (waveforms NOT stored — this run\'s transient is neither in '
                 + 'this browser nor the backend\'s last run; press Run, then save again)';
        }
      } else {
        extra += ' (no matching run to record — Run, then save again)';
      }
      // WHERE the save went.  A PWM save that correctly leaves the sine numbers
      // standing is indistinguishable from one that did nothing unless it says
      // so — and "why didn't my result change?" is the question this answers.
      // `rj.primary` is the backend's own verdict — a duty with no result yet
      // ADOPTS the first run it is given, whatever ran it, and saying "sine
      // result kept" there would name a result that does not exist.
      const where = (runMatches && drive !== 'current')
        ? (rj?.primary
            ? ` (${driveLabel(drive)} run stored — now this duty's primary)`
            : ` (${driveLabel(drive)} run stored; primary sine result kept)`)
        : '';
      // a save the backend accepted WITH a warning (the configuration's slot is not its die's) says so
      const slotWarn = (Array.isArray(rj?.warnings) ? rj.warnings : [])
        .find((w: any) => w?.code === 'slot_width_differs_from_die');
      setMsg(`✓ saved to ${tDie} / ${cfgName} / ${tDuty}${extra}${where}`
        + (slotWarn ? ` — ⚠ ${slotMismatchLine(slotWarn)}` : ''));
      setBuildClash(null); setSaveFailed(false);
      // The run is in the duty now: nothing finished on screen is unsaved any more
      // (lib/unsavedWork - what the load guard asks about).
      if (runMatches) markRunsSaved();
      window.dispatchEvent(new CustomEvent('family-changed'));
    } catch (e: any) {
      const m = String(e?.message ?? e);
      outcome = m;
      setMsg(`✗ ${m}`);
      setSaveFailed(true);
      if (e instanceof SaveRefusedError && !e.refusal.quiet) setRefused(e.refusal);   // a refused save is a dialog, not only a line of text
      // A BUILD clash is not a dead end — it means "this is a different
      // product".  Offer the one legal way forward right here (user
      // 2026-08-25, third time hitting the wall: "this problem happened before,
      // it needs to be solved"): a new configuration under the same die, built
      // from the machine on screen.
      setBuildClash(buildClashOf(m));
    }
    setBusy(false);
    return outcome;
  };

  /** Save the ON-SCREEN build as a NEW configuration of the same die, then
   *  put this duty into it — the escape hatch from a build clash. */
  const saveAsNewConfig = async (name: string, target?: { die: string; duty: string }) => {
    const die = String(target?.die || ctx?.die || '');
    const duty = String(target?.duty || ctx?.duty || '');
    if (!die || !duty) return 'no duty is loaded';
    setBusy(true); setMsg(null);
    let outcome: string | null = null;
    try {
      // A fresh configuration has NO stored build, so the duty save below
      // DEFINES it from the live machine (family.py's `_defined_build` path).
      const r = await fetch(`${API}/api/family/config`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ die, name }),
      });
      if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
      const rj = await r.json().catch(() => ({} as any));
      // The API returns the canonical name in `config` (for example an entered
      // L12 becomes L15 when the live stack is 15 mm).  Keep `name` only for
      // compatibility with older servers.
      const created = String(rj?.config || rj?.name || name);
      // On a RELEASED context this is also the re-attach: the die becomes
      // active again, on the new configuration, with the live geometry
      // untouched (activate loads nothing — ▶ does).
      const activated = await fetch(`${API}/api/family/activate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // keep_die: a re-attach loads nothing and writes no geometry, so a
        // duty whose old stamp differs must not block it (409) either.
        body: JSON.stringify({ die, config: created, duty, geometry_choice: 'keep_die' }),
      });
      if (!activated.ok) {
        throw new Error((await activated.json()).detail ?? `HTTP ${activated.status}`);
      }
      setBuildClash(null);
      // The duty moved to a new configuration: its per-duty operating-point
      // memory has to follow, or the panel keeps filing edits under the
      // configuration the duty no longer lives in.
      try { setActiveDuty(die, created, duty); }
      catch { /* memory is a convenience, never a blocker */ }
      window.dispatchEvent(new CustomEvent('family-changed'));
      setMsg(`✓ configuration '${created}' created — saving the duty…`);
      // Save with the server's canonical names.  Updating React state alone is
      // insufficient here because this function still closes over the old ctx.
      setCtx((c) => (c ? { ...c, active: true, die, config: created, duty } : c));
      outcome = await save({ die, config: created, duty });
    } catch (e: any) { outcome = String(e?.message ?? e); setMsg(`✗ ${outcome}`); }
    setBusy(false);
    return outcome;
  };

  /** RELEASED context, the machine on screen is a NEW lamination: keep it as
   *  a new die (backend: die from the live geometry + one configuration from
   *  the live build + one duty at the live point, context made active), then
   *  record the last run's results into that duty exactly as "Save to duty"
   *  does.  The released die is untouched. */
  const saveAsNewDie = async (name: string, keep?: { config?: string; duty?: string }) => {
    setBusy(true); setMsg(null);
    try {
      // `keep`: an ACTIVE context's refused save keeps its configuration and duty names
      // (a released one takes them from the released record, server side).
      const r = await fetch(`${API}/api/family/save_as_new_die`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, ...(keep?.config ? { config: keep.config } : {}),
                               ...(keep?.duty ? { duty: keep.duty } : {}) }),
      });
      if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
      const rj = await r.json();
      const die = String(rj.die), config = String(rj.config), duty = String(rj.duty);
      try { setActiveDuty(die, config, duty); } catch { /* convenience */ }
      window.dispatchEvent(new CustomEvent('family-changed'));
      setMsg(`✓ new die '${die}' saved (${config} / ${duty}) — recording the last run…`);
      setCtx((c) => ({ ...(c ?? { active: true }), active: true, die, config, duty,
                       can_write: true, die_locked: false, config_locked: false }));
      setBuildClash(null);
      await save({ die, config, duty });
    } catch (e: any) { setMsg(`✗ ${e?.message ?? e}`); }
    setBusy(false);
  };

  /** RELEASED context, the live machine IS the die's lamination again: make
   *  the released triple active WITHOUT loading anything (backend
   *  POST /reattach — no geometry PUT, no point overwrite), so "Save to
   *  <duty>" works on the optimised geometry on screen. */
  const reattachReleased = async (die: string, config: string, duty: string | null) => {
    setBusy(true); setMsg(null);
    try {
      const r = await fetch(`${API}/api/family/reattach`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ die, config, duty }),
      });
      if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
      const rj = await r.json();
      if (duty) { try { setActiveDuty(die, config, duty); } catch { /* convenience */ } }
      setCtx((c) => ({ ...(c ?? { active: true }), active: true, die, config, duty,
                       can_write: true, die_locked: rj?.die_locked === true,
                       config_locked: rj?.config_locked === true }));
      setMsg(`✓ re-attached to ${die} / ${config}${duty ? ` / ${duty}` : ''} — machine on screen kept`
        + (rj?.die_synced ? ' (die snapshot updated)' : ''));
      window.dispatchEvent(new CustomEvent('family-changed'));
    } catch (e: any) { setMsg(`✗ re-attach: ${e?.message ?? e}`); }
    setBusy(false);
  };

  /** RELEASED context: throw the live changes away and load the released
   *  duty again — the very ▶ the Motors catalog runs (lib/dutyApply). */
  const reloadReleased = async (die: string, config: string, duty: string) => {
    setBusy(true); setMsg(null);
    try {
      // The "discard and reload" confirmation already covered the unsaved work: only a running job is asked about.
      const done = await applyDutyEverywhere(die, config, duty, true, null, { released: true });
      if (done.declined) { setBusy(false); return; }
      setMsg(`✓ reloaded ${die} / ${config} / ${duty} — ${done.message}`);
      window.dispatchEvent(new CustomEvent('family-changed'));
    } catch (e: any) { setMsg(`✗ reload: ${e?.message ?? e}`); }
    setBusy(false);
  };

  // What the load guard's "Save and load" calls (lib/loadGuard): the strip owns the save flows
  // and their state, the guard only asks.  Re-registered every render so it holds the live closures.
  useEffect(() => {
    const writer = !!(ctx?.active && ctx.can_write && ctx.duty);
    registerSavers({
      canSaveResults: writer,
      canSaveEdits: writer,
      saveResults: () => save(),
      saveEditsAsNewConfig: (name) => saveAsNewConfig(name),
      defaultConfigName: () => {
        const L = Number((useMotorStore.getState().geometry as any)?.motor_length);
        return Number.isFinite(L) ? `L${Math.round(L)}` : 'L-new';
      },
    });
    return () => registerSavers(null);
  });

  if (stripCtx.kind !== 'live') {
    return <TabContextStrip ctx={stripCtx} />;
  }

  if (viewedModel) {
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.25,
                 color: 'var(--text-2)', borderBottom: '1px solid var(--line-soft)' }}>
        <Typography sx={{ fontSize: 12 }}>{tc('model3dViewed', { name: viewedModel })}</Typography>
      </Box>
    );
  }

  if (!ctx?.active) {
    // RELEASED context (the identity guard, a Compare / My-motors / preset
    // load): never a dead end (2026-09-20).  One line saying WHAT changed,
    // and the ways to keep the work — lib/releasedContext decides which.
    const offers = releasedOffers(ctx as ReleasedCtxLike | null);
    if (!offers) return null;
    const btnSx = { textTransform: 'none', fontSize: 11, py: 0, minHeight: 22 } as const;
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.25,
                 fontSize: 11, color: '#f59e0b', borderBottom: '1px solid var(--line)',
                 flexWrap: 'wrap' }}>
        <Tooltip title={tc(`releasedStrip.tip.${offers.kind}`, { ...offers.vars, reason: String((ctx as { reason?: string } | null)?.reason ?? '') })}>
          <span style={{ cursor: 'help' }}>{tc(`releasedStrip.line.${offers.kind}`, offers.vars)}</span>
        </Tooltip>
        <Box sx={{ flex: 1 }} />
        {msg && (
          <Typography sx={{ fontSize: 11,
            color: msg.startsWith('✗') ? '#fca5a5' : '#34d399' }}>{msg}</Typography>
        )}
        {offers.saveNewDie && (
          <Button size="small" variant={offers.saveNewDie.primary ? 'contained' : 'outlined'} disabled={busy}
            onClick={async () => {
              // "<family base of the released die> <your suffix> <n>", editable (owner 2026-10-26)
              const src = String((ctx as { released_from?: string } | null)?.released_from ?? '');
              const initial = (await suggestDieName(src)) || offers.saveNewDie!.initialName;
              setAskDie({
                title: 'Save the machine on screen as a NEW die',
                label: 'Die name',
                initial,
                hint: offers.saveNewDie!.hint,
                onSubmit: (n) => { void saveAsNewDie(n.trim()); },
              });
            }}
            sx={offers.saveNewDie.primary
              ? { ...btnSx, bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' } } : btnSx}>
            {busy ? <CircularProgress size={11} /> : tc('releasedStrip.btn.saveDie')}
          </Button>
        )}
        {offers.reattach && (
          <Button size="small" variant="contained" disabled={busy}
            onClick={() => void reattachReleased(offers.reattach!.die, offers.reattach!.config,
                                                 offers.reattach!.duty)}
            sx={{ ...btnSx, bgcolor: '#047857', '&:hover': { bgcolor: '#059669' } }}>
            {tc('releasedStrip.btn.reattach', { die: offers.reattach.die, config: offers.reattach.config })}
          </Button>
        )}
        {offers.saveNewConfig && (
          <Button size="small" variant="contained" disabled={busy}
            onClick={() => setAskCfg({
              title: `Save the machine on screen as a NEW configuration of ${offers.saveNewConfig!.die}`,
              label: 'Configuration name',
              initial: (() => {
                try {
                  const L = Number((useMotorStore.getState().geometry as any)?.motor_length);
                  return Number.isFinite(L) ? `L${Math.round(L)}` : 'L-new';
                } catch { return 'L-new'; }
              })(),
              hint: `The current build (stack, wire, turns, winding, materials) defines it; duty '${offers.saveNewConfig!.duty}' is saved into it and the die becomes active again`,
              onSubmit: (n) => { void saveAsNewConfig(n.trim(), offers.saveNewConfig!); },
            })}
            sx={btnSx}>
            {tc('releasedStrip.btn.saveConfig', { die: offers.saveNewConfig.die })}
          </Button>
        )}
        {offers.reload && (
          <Button size="small" variant={offers.kind === 'same' ? 'contained' : 'outlined'}
            color={offers.kind === 'same' ? 'primary' : 'warning'} disabled={busy}
            onClick={() => setAskReload({
              title: 'Discard the live changes?',
              body: `The geometry on screen is replaced by ${offers.reload!.die} / ${offers.reload!.config} / ${offers.reload!.duty} as saved in the catalog. Nothing of the current machine is kept — save it as a new die first if you want it.`,
              confirmLabel: 'Discard & reload',
              onConfirm: () => { void reloadReleased(offers.reload!.die, offers.reload!.config, offers.reload!.duty); },
            })}
            sx={btnSx}>
            {tc(offers.kind === 'same' ? 'releasedStrip.btn.reload' : 'releasedStrip.btn.discardReload', { config: offers.reload.config })}
          </Button>
        )}
        <TextPromptDialog state={askDie} onClose={() => setAskDie(null)} />
        <TextPromptDialog state={askCfg} onClose={() => setAskCfg(null)} />
        <ConfirmDialog state={askReload} onClose={() => setAskReload(null)} />
      </Box>
    );
  }

  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.5, py: 0.35, '@media (max-width:767.95px)': { flexWrap: 'wrap', rowGap: 0.5 },
               bgcolor: 'var(--panel-2)', borderBottom: '1px solid var(--line-soft)',
               flexShrink: 0, minHeight: 28 }}>
      {ctx?.can_write === true && (
        <Tooltip title={lockTip}>
          <Typography component="span" sx={{ fontSize: 12, cursor: 'help' }}>
            {lockGlyph}
          </Typography>
        </Tooltip>
      )}
      {(() => {
        // EFFECTIVE config name from the LIVE geometry: change the stack in
        // Geometry and the strip reads M1-L220 (amber = unsaved) at once —
        // the catalog keeps the saved name until Save (user rule).
        const liveL = Number(liveGeometry?.motor_length);
        const savedL = Number(ctx.build?.stack_mm);
        const liveTurns = Number(liveGeometry?.num_wires_per_slot);
        const savedTurns = Number(ctx.build?.turns);
        const liveWh = Number(liveGeometry?.wire_height);
        const savedWh = Number(ctx.build?.wire_height_mm);
        const lDrift = Number.isFinite(liveL) && Number.isFinite(savedL)
          && Math.abs(liveL - savedL) > 1e-6;
        const otherDrift = (Number.isFinite(liveTurns) && Number.isFinite(savedTurns)
            && Math.abs(liveTurns - savedTurns) > 1e-6)
          || (Number.isFinite(liveWh) && Number.isFinite(savedWh)
            && Math.abs(liveWh - savedWh) > 1e-6);
        let cfgLabel = ctx.config ?? '';
        if (lDrift) {
          const lTxt = `L${Number(liveL.toFixed(1))}`;
          cfgLabel = /-L\d+(\.\d+)?/.test(cfgLabel)
            ? cfgLabel.replace(/-L\d+(\.\d+)?/, `-${lTxt}`)
            : `${cfgLabel} (${lTxt})`;
        }
        const drifted2 = lDrift || otherDrift;
        const tip = drifted2
          ? `Live build differs from the saved configuration:`
            + (lDrift ? ` stack ${savedL} → ${liveL} mm;` : '')
            + (Number.isFinite(liveTurns) && Number.isFinite(savedTurns) && liveTurns !== savedTurns
               ? ` turns ${savedTurns} → ${liveTurns};` : '')
            + (Number.isFinite(liveWh) && Number.isFinite(savedWh) && Math.abs(liveWh - savedWh) > 1e-6
               ? ` wire h ${savedWh} → ${liveWh} mm;` : '')
            + ' Save to duty re-snapshots the build (siblings will flag stale).'
          : '';
        const cfgEl = (
          <b style={{ color: drifted2 ? '#fbbf24' : 'var(--text-1)' }}>{cfgLabel}</b>
        );
        // The DIE name never tracks the stack — it names the stamped
        // lamination and does not depend on the lamination LENGTH (user
        // rule); only the configuration part follows the live build.
        return (
          <Typography sx={{ fontSize: 12, color: 'var(--text-2)',
                            fontVariantNumeric: 'tabular-nums' }}>
            {/* the die name is the way UP to the catalog (mobile audit 2026-11: configuration -> die -> catalog); a motor
                with a complete designation is shown by it, the stored names in the tooltip (owner 2026-11-17) */}
            {desig && !drifted2 ? (
              <Tooltip title={`${ctx.die} / ${ctx.config} · Motors catalog`}>
                <b role="link" tabIndex={0} data-testid="strip-die-to-catalog" style={{ color: 'var(--text-1)', cursor: 'pointer', fontFamily: 'monospace', textDecoration: 'underline dotted', textUnderlineOffset: 3 }}
                  onClick={() => useUIStore.getState().setActiveTab('motors' as never)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); useUIStore.getState().setActiveTab('motors' as never); } }}>{desig}</b>
              </Tooltip>
            ) : (<>
            <Tooltip title="Motors catalog">
              <b role="link" tabIndex={0} data-testid="strip-die-to-catalog" style={{ color: 'var(--text-1)', cursor: 'pointer', textDecoration: 'underline dotted', textUnderlineOffset: 3 }}
                onClick={() => useUIStore.getState().setActiveTab('motors' as never)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); useUIStore.getState().setActiveTab('motors' as never); } }}>{ctx.die}</b>
            </Tooltip>
            {' / '}{drifted2
              ? <Tooltip title={tip}><span style={{ cursor: 'help' }}>{cfgEl}</span></Tooltip>
              : cfgEl}
            </>)}
            {ctx.duty && !ctx.can_write ? <>{' / '}<b style={{ color: '#60a5fa' }}>{ctx.duty}</b></> : null}
            {ctx.duty && ctx.can_write ? <>{' / '}
              <Tooltip title={tc('modeStrip.modeTip')}>
                <select value={ctx.duty} disabled={busy}
                  onChange={(e) => { if (e.target.value === '__new__') newMode(); else switchMode(e.target.value); }}
                  style={{ fontSize: 12, fontWeight: 700, color: '#60a5fa', background: 'transparent',
                           border: '1px solid var(--line-soft)', borderRadius: 4, padding: '0 2px' }}>
                  {(modes.includes(ctx.duty) ? modes : [ctx.duty, ...modes]).map((m) => (
                    <option key={m} value={m}>
                      {m.trim().toLowerCase() !== 'rated' && isShortTime(ctx.duty_classes?.[m]) ? `${m}, ${tc('modeStrip.shortTime')}` : m}
                    </option>
                  ))}
                  <option value="__new__">{`＋ ${tc('modeStrip.newMode')}`}</option>
                </select>
              </Tooltip></> : null}
            {/* SHORT-TIME (owner 2026-10-19): the loaded duty cannot be held
                for ever — say for how long it runs, wherever it is named. */}
            {ctx.duty && ctx.duty.trim().toLowerCase() !== 'rated' && isShortTime(ctx.duty_classes?.[ctx.duty]) ? (
              <span style={{ marginLeft: 6, fontSize: 11, color: '#f59e0b' }}>
                {ctx.duty_classes?.[ctx.duty]?.short_time?.words
                  ?? dutyLabel(ctx.duty, ctx.duty_classes?.[ctx.duty])}
              </span>
            ) : null}
          </Typography>
        );
      })()}
      {/* Auto-transition (2026-09-20): a die-defining edit moved this
          configuration/duty here from another die.  One short line + HelpTip
          (the UI rule) — the answer to "why did the strip's name change?". */}
      {ctx.transitioned_from?.die && (
        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.25 }}>
          <Typography component="span" sx={{ fontSize: 11, color: '#38bdf8' }}>
            {ctx.transitioned_from.reason === 'shared_die' || ctx.transitioned_from.reason === 'build_differs'
              ? '↷ moved to its own die' : '↷ moved'}
          </Typography>
          <HelpTip title={`Moved to '${ctx.die}'`
            + (ctx.transitioned_from.diffs?.length
                ? ` (${diffText(ctx.transitioned_from.diffs)})` : '')
            + (ctx.transitioned_from.reason === 'shared_die'
                ? `: '${ctx.transitioned_from.die}' also carries `
                  + `${(ctx.transitioned_from.others || []).join(', ') || 'other configurations'}`
                  + `, so your edit got its own die`
                : ctx.transitioned_from.reason === 'build_differs'
                  ? `: the build you saved is another lamination than '${ctx.transitioned_from.die}' `
                    + `(its die keeps its own cross-section), so the duty was saved on the die it is`
                  : '')
            + `; the original die '${ctx.transitioned_from.die}' is untouched.`} />
        </Box>
      )}
      {/* The configuration's wire stack asks for a slot its die does not have (owner
          2026-11-13).  One short line + HelpTip (the UI rule). */}
      {ctx.slot_mismatch && (
        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.25 }}>
          <Typography component="span" sx={{ fontSize: 11, color: '#f59e0b' }}>
            {`⚠ ${slotMismatchLine(ctx.slot_mismatch)}`}
          </Typography>
          <HelpTip title={ctx.slot_mismatch.message} />
        </Box>
      )}
      {/* This browser's panel was CAUGHT UP with a duty loaded somewhere else.
          One short line + tooltip (the UI rule) — the answer to "why did my
          current change while I was on another tab?". */}
      {adopted && adopted.config === ctx.config && adopted.duty === ctx.duty && (
        <Tooltip title={`The active machine was loaded in another window at `
          + `${hhmm(adopted.at)}, so this panel adopted that duty's operating `
          + `point, its saved panel settings and its materials — the point it `
          + `held belonged to the machine that was replaced. Nothing was solved `
          + `and nothing was written to the server; the point you were on is `
          + `filed under the duty you left and comes back with it.`}>
          <Typography component="span" sx={{ fontSize: 11, color: '#38bdf8',
                                             cursor: 'help' }}>
            ⟳ point taken from {adopted.config} / {adopted.duty}, loaded {hhmm(adopted.at)}
          </Typography>
        </Tooltip>
      )}
      {p && (
        <Tooltip title={drifted
          ? tc('modeStrip.changedTip', { point: `${p.current_arms} A, ${p.rpm} rpm, γ ${p.gamma_deg}°, ${p.mode}` })
          : tc('modeStrip.onPointTip')}>
          <Typography component="span" sx={{ fontSize: 11, cursor: 'help',
            color: drifted ? '#fbbf24' : '#34d399' }}>
            {drifted ? `≠ ${tc('modeStrip.changed')}` : `= ${tc('modeStrip.onPoint')}`}
          </Typography>
        </Tooltip>
      )}
      <Box sx={{ flex: 1 }} />
      {/* A refused save stays ON the Save button (owner 2026-10-30: three
          refused "Save to peak" read as saved): one short red line, the
          server's whole refusal in the tooltip, and the one action that
          resolves it right beside it. */}
      {msg && !buildClash && (
        <Typography sx={{ fontSize: 11,
          color: msg.startsWith('✗') ? '#fca5a5' : '#34d399' }}>{msg}</Typography>
      )}
      {buildClash && (
        <Tooltip title={buildClash.full}>
          <Typography noWrap sx={{ fontSize: 11, color: '#fca5a5', cursor: 'help', maxWidth: 420 }}>
            {buildClash.short}
          </Typography>
        </Tooltip>
      )}
      {/* Build clash → the way out, right where the refusal is (user
          2026-08-25): one click creates a new configuration of the SAME die
          from the machine on screen and saves this duty into it.  A DIE-level
          difference (another lamination - a wider slot) cannot live on this
          die at all: then the machine on screen becomes a new die with this
          configuration and duty (owner 2026-10-30). */}
      {buildClash?.kind === 'die' && ctx.can_write && ctx.duty && (
        <Button size="small" variant="contained" disabled={busy}
          onClick={async () => {
            const initial = (await suggestDieName(String(ctx.die || ''))) || `${ctx.die} new`;
            setAskDie({
              title: 'Save as a new configuration on a NEW die',
              label: 'Die name',
              initial,
              hint: `The machine on screen is another lamination than '${ctx.die}'. A new die is made from it, with configuration '${ctx.config}' and duty '${ctx.duty}'; '${ctx.die}' is untouched`,
              onSubmit: (n) => { void saveAsNewDie(n.trim(), { config: String(ctx.config || ''), duty: String(ctx.duty || '') }); },
            });
          }}
          sx={{ textTransform: 'none', fontSize: 11, py: 0, minHeight: 22,
                bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' } }}>
          ＋ Save as new configuration on a new die
        </Button>
      )}
      {buildClash?.kind === 'config' && ctx.can_write && ctx.duty && (
        <Button size="small" variant="contained" disabled={busy}
          onClick={() => setAskCfg({
            title: 'Save the machine on screen as a NEW configuration',
            label: 'Configuration name',
            initial: (() => {
              try {
                const L = Number((useMotorStore.getState().geometry as any)?.motor_length);
                return Number.isFinite(L) ? `L${Math.round(L)}` : 'L-new';
              } catch { return 'L-new'; }
            })(),
            hint: 'The current build (stack, wire, turns, winding, materials) defines it; the duty is saved into it',
            onSubmit: (n) => { void saveAsNewConfig(n.trim()); },
          })}
          sx={{ textTransform: 'none', fontSize: 11, py: 0, minHeight: 22,
                bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' } }}>
          ＋ Save as new configuration
        </Button>
      )}
      {ctx.can_write && ctx.duty && (
        <Button size="small" variant="outlined" disabled={busy} onClick={() => void save()}
          color={buildClash || saveFailed ? 'error' : 'primary'}
          sx={{ textTransform: 'none', fontSize: 11, py: 0, minHeight: 22, maxWidth: '100%' }}>
          {busy ? <CircularProgress size={11} />
            : buildClash || saveFailed ? `✗ ${tc('modeStrip.notSaved', { duty: ctx.duty })}` : `💾 ${tc('modeStrip.save', { duty: ctx.duty })}`}
        </Button>
      )}
      <TextPromptDialog state={askCfg} onClose={() => setAskCfg(null)} />
      <TextPromptDialog state={askDie} onClose={() => setAskDie(null)} />
      <ConfirmDialog state={askSwitch} onClose={() => setAskSwitch(null)} />
      <SaveRefusedDialog refusal={refused} onClose={() => setRefused(null)} canWriteSheet={!!ctx?.can_write && canWriteServer()}
        onSheetWritten={() => { setMsg('✓ sheet written, saving again…'); void save(); }} />
    </Box>
  );
};

export default ActiveFamilyStrip;
