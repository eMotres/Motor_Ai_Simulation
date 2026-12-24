import { noteDieSync } from '../lib/dieSyncNote';
import { sweepContentKey, isRealEdit, sweepPutUrl, sweepKeepConflictCopy } from '../lib/sweepSync';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { syncActiveMotor } from '../components/common/motorSettings';
import { setGeoGetter } from '../lib/apiAuth';
import { geoOverrideBody } from '../lib/geometryFlag';
import { mergeMachine } from '../lib/mergeMachine';
import { canWriteServer, getStoredUser } from '../lib/localAuth';
import { autoSaveAppliedDesign } from '../lib/appliedAutoSave';
import type { AppliedSaveResult, ApplyMode } from '../lib/appliedAutoSave';
import { baselineBody } from '../lib/runSettings';
import type { RunRequest, RunResolved } from '../lib/runSettings';
import { geoSignature, geoSigsDiffer, setGeoSigGetter } from '../components/common/geoSig';
import { activeDuty } from '../lib/dutySettings';
import { geometryApplyOutcome, isOutage } from '../lib/geometryApplyOutcome';
import { refusalMessage } from '../lib/takes';
import { dutyApplyInProgress } from '../lib/familyFollow';
import type { GeometryApplyOutcome } from '../lib/geometryApplyOutcome';
import { designNotOnServer, writeOptimizerGeometry } from '../lib/optimizerApply';
import type { OptimizerApplyResult } from '../lib/optimizerApply';
import { releaseFamilyContext } from '../lib/familyContext';
import type {
  MotorGeometryParams,
  MaterialAssignments,
  MeshSettings,
  MotorConfig,
  ParameterSchema,
  ParameterGroup,
  GeometrySchemaResponse,
  SweepConfig,
  VariationConfig,
  OperatingPoint,
  ParameterVariation,
  GeometryValidation,
  GeometryParamError,
} from '../types/motor';
import {
  defaultGeometryParams,
  defaultMaterialAssignments,
  defaultMeshSettings,
} from '../types/motor';
import { storedGapLayers } from '../lib/meshSettings';
import { endWindingPin } from '../lib/endWindingPin';
import { invertedRangeNames } from '../lib/optVarRanges';
import { nsT } from '../i18n/nsT';

const API_BASE_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';
const storedIdentity = () => (getStoredUser()?.email ?? '').trim().toLowerCase();

// Restore the eval parameters a descent run used into the Simulation tab's sources,
// so re-running the Simulation on an applied design REPRODUCES it (the optimizer eval
// is byte-identical to Simulation, so identical params => identical numbers). Mesh
// params are read fresh from localStorage at request time; the persisted-state Sim
// fields (steps, coil temp, …) are nudged live via the 'descent-eval-params' event.
function restoreDescentEvalParams(st: any): void {
  const ep = st?.eval_params;
  if (!ep || typeof ep !== 'object') return;
  const put = (k: string, v: unknown) => { if (v != null) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* quota */ } } };
  // NOT written any more (owner 2026-11-24): the run's steps per period, gap rows, sector count and mesh sizes. Applying a
  // geometry or a result must not change the fidelity of the user's ordinary runs (108 steps / 2 gap rows stayed 48 / 1 after
  // an Apply).  The other fields below were restored before and still are.
  put('sim.coilTemp', ep.coil_temp_c);
  put('mesh.poleCopy', ep.pole_copy);       put('sim.torqueFilter', ep.torque_filter);
  put('sim.fieldLosses', ep.rotor_eddy);
  // k_end: 0 in a descent means "auto" — the solver recomputes it from each
  // candidate's own geometry.  Pinning that 0 here blanked the Simulation cell and
  // every consumer reading `sim.endWinding`.  The applied design's geometry re-seeds
  // the real factor, so only carry an EXPLICIT override across.
  if (Number(ep.end_winding_factor) > 0) put('sim.endWinding', ep.end_winding_factor);
  // the live event carries the same restore, without the fidelity keys, so no panel adopts them from it either
  const { steps_per_period: _s, gap_layers: _g, n_sectors: _n, mesh_size_mm: _m, min_size_mm: _mm, ...rest } = ep;
  void _s; void _g; void _n; void _m; void _mm;
  try { window.dispatchEvent(new CustomEvent('descent-eval-params', { detail: rest })); } catch { /* SSR */ }
}

// k_end follows the geometry (masses.end_winding_factor is the SINGLE SOURCE) and the
// transient reads it straight from localStorage, so refresh it BEFORE asking for a
// recompute — otherwise the first solve after an apply scales the copper loss by the
// PREVIOUS design's end-turn length.
async function refreshEndWindingFactor(): Promise<void> {
  try {
    const r = await fetch(`${API_BASE_URL}/api/config`);
    const d = await r.json();
    const k = Number(d?.end_winding_factor);
    if (Number.isFinite(k) && k > 0) localStorage.setItem('sim.endWinding', JSON.stringify(+k.toFixed(3)));
  } catch { /* non-fatal: the Simulation panel also re-seeds on the geometry change */ }
}

// WHICH search produced the design being applied — the word that ends up in the
// saved motor's name and in its provenance.  A run launched from the one-click
// card carries `auto` (with its own mode); a manual optimizer run carries none,
// and 'descent' is the honest label for it rather than borrowing 'auto'.
function descentApplyMode(st: any, picked: boolean): ApplyMode {
  if (picked) return 'picked';
  const m = String(st?.auto?.mode ?? '').toLowerCase();
  if (m === 'screen') return 'screen';
  if (m === 'cmaes') return 'auto';
  return 'descent';
}

// The provenance of an applied optimizer design: mode, run, operating point,
// ripple gate, F and the point's own metrics.  Read from the SAME descent state
// the cards read, so a saved motor's description cannot disagree with the card
// that was on screen when it was applied.
function descentProvenance(st: any, pt: any | null) {
  const picked = !!pt;
  const m = picked ? pt : (st?.best?.metrics || st?.result?.best || {});
  const op = st?.auto?.operating_point ?? st?.operating_point ?? {};   // every run publishes it; only a one-click run has `auto`
  const I = Number(picked ? pt?.current_a : m?.current_a);
  const g = Number(
    picked ? pt?.gamma_deg
      : (typeof st?.mtpa_gamma_deg === 'number' ? st.mtpa_gamma_deg : m?.gamma_deg));
  const rpm = Number(op?.rpm);
  return {
    mode: descentApplyMode(st, picked),
    runId: String(st?.run_id ?? ''),
    objective: String(st?.auto?.objective ?? ''),
    operatingPoint: {
      current_a: Number.isFinite(I) ? I : Number(op?.current_a),
      rpm: Number.isFinite(rpm) ? rpm : undefined,
      gamma_deg: Number.isFinite(g) ? g : Number(op?.gamma_deg),
    },
    rippleMaxPct: Number(st?.auto?.max_ripple_pct),
    // A picked point is not the run's best, so it does not carry the run's F.
    F: picked ? undefined : Number(st?.best?.F),
    // the shaft-power convention of these numbers travels with them (1 = core loss on the shaft; Compare ranks one at a time)
    metrics: picked
      ? { T_avg_Nm: pt?.torque, T_ripple_pct: pt?.ripple, efficiency: pt?.eff,
          torque_per_mass: pt?.td, mass_total_kg: pt?.mass,
          ...(pt?.shaft_conv === 1 ? { shaft_conv: 1 } : {}) }
      : { T_avg_Nm: m?.T_em_Nm, T_ripple_pct: m?.T_ripple_pct,
          efficiency: m?.efficiency, torque_per_mass: m?.torque_per_mass,
          mass_total_kg: m?.mass_total_kg,
          ...(m?.shaft_convention === 'fe_on_shaft_k3d_v1' ? { shaft_conv: 1 } : {}) },
    overrides: (picked ? pt?.overrides : (st?.best?.x || st?.result?.best?.overrides)) || {},
  };
}

// The archive snapshots the SERVER's geometry; while the design still waits in the offline queue that is the previous one.
const NOT_ON_SERVER: AppliedSaveResult = {
  ok: false, error: 'the design is not on the server yet, it is written when the server answers again',
};

const read = async (path: string) => {
  try { const r = await fetch(`${API_BASE_URL}${path}`); return r.ok ? await r.json() : null; } catch { return null; }
};

const savedRunPath = (r: OpenedRun) =>
  `/api/optimization/runs/${encodeURIComponent(r.run_id)}?${new URLSearchParams({ die: r.die, config: r.config })}`;

/**
 * Why the run on screen must not be applied to the machine on screen; null = no objection.
 *
 * A design is a few dimensions of ONE motor.  The charts of a run stay on the page when another motor is loaded, and Apply wrote the
 * teeth and magnets of the old motor into the new one.  Known here: the motor a saved run is filed under.  Everything else only the
 * server can tell (`matches_loaded_machine`, asked at this moment); a server that does not say it is not an objection.
 */
async function runOfAnotherMotor(): Promise<string | null> {
  const { openedRun, descentState } = useMotorStore.getState();
  const on = activeDuty();
  if (openedRun && on && (on.die !== openedRun.die || on.config !== openedRun.config)) {
    return `this run belongs to ${openedRun.die} / ${openedRun.config}; load that motor first`;
  }
  const now = await read(openedRun ? savedRunPath(openedRun) : '/api/optimization/descent/progress');
  if (!openedRun && now?.run_id && now.run_id !== (descentState as any)?.run_id) {
    return 'another run took the place of this one; look at the charts again';
  }
  // (an account on its own copy has another machine on screen than the server's: the word says nothing about it)
  return now?.matches_loaded_machine === false && canWriteServer()
    ? 'the motor on screen is not the one this run was made on, or its winding, materials or speed changed since; load that motor or run again'
    : null;
}

/** The geometry of a design of the run on screen; remembers what was applied (designApplied). */
async function applyRunGeometry(overrides: Record<string, number>, best: boolean): Promise<OptimizerApplyResult> {
  const foreign = await runOfAnotherMotor();
  if (foreign) return { ok: false, error: foreign };
  const wrote = await applyOptimizerGeometry(overrides);
  if (wrote.ok) {
    const s = useMotorStore.getState();
    useMotorStore.setState({ appliedDesign: { best, run_id: String((s.descentState as any)?.run_id ?? ''),
      sig: geoSignature(s.geometry as unknown as Record<string, unknown>) } });
  }
  return wrote;
}

// The geometry of an optimiser design through the store (lib/optimizerApply.ts): a refusal stops the whole apply.
async function applyOptimizerGeometry(overrides: Record<string, number>): Promise<OptimizerApplyResult> {
  // Also while the server is away: the store then shows the design AND queues it, so the reconnect does not take it back.
  const { updateGeometryViaApi } = useMotorStore.getState();
  return writeOptimizerGeometry(overrides, {
    write: (o) => updateGeometryViaApi(o),
    context: () => read('/api/family/context'),
    sweepRunning: async () => (await read('/api/optimization/scan/progress'))?.running === true,
    release: releaseFamilyContext,
  });
}

// Applying a design swaps the geometry under the Simulation tab: drop the previous
// design's numbers ('sim-design-applied').  It does NOT solve.
//
// It used to also fire 'sim-rerun'.  That was wrong twice over: the design being
// applied WAS ALREADY SOLVED — its numbers are what the user picked it on, and
// they are pushed here via 'sim-apply-summary' — so the recompute spent minutes
// re-deriving them, and when it finished it REPLACED them.  On 2026-08-07 that
// replacement put 12.65 N·m on screen for a point the sweep had measured at
// 27.33, and nothing said which number belonged to what.  A solve is now
// something the user asks for with the Run button; when they do, the panel
// reports the delta against the applied point instead of quietly overwriting it.
function announceAppliedDesign(): void {
  try {
    window.dispatchEvent(new CustomEvent('sim-design-applied'));
  } catch { /* SSR/no-window */ }
}

// Material PROPERTIES (Br, μr, σ, …) are not edited in the UI — material
// selection is library-based, assigned per part on the Materials tab via
// /api/materials (see useMotorAssignments).  The old editable materialConfig
// (and its MaterialsPanel) were dead code and have been removed.

// View mode for 3D visualization
type ViewMode = 'solid' | 'pointcloud' | 'hybrid' | 'stl';

interface MotorState {
  // State
  geometry: MotorGeometryParams;
  materials: MaterialAssignments;
  meshSettings: MeshSettings;
  parameterSchema: ParameterSchema[];
  parameterGroups: ParameterGroup[];
  isLoading: boolean;
  isGeometryUpdating: boolean;
  error: string | null;
  connectedToApi: boolean;
  viewMode: ViewMode;
  pointCloudData: any | null;
  
  // Pipeline state
  pipelineStatus: {
    fusion360: boolean;
    modulus: boolean;
  } | null;
  stlMeshes: Record<string, { vertices: number[]; faces: number[] }>;
  validationData: any | null;
  geometryMismatch: boolean;

  /** Region-level geometry validation of the CURRENT cross-section: which
   *  domains overlap, where, and by how much.  Filled from PUT /api/geometry
   *  (returned as `geometry_validation`) and from GET /api/geometry/validation.
   *  Errors here mean a solve is refused with HTTP 422 — the Geometry tab shows
   *  them in red so the user can see WHAT intersects WHERE before pressing Run. */
  geometryValidation: GeometryValidation | null;
  /** Field-level rejections from a PUT that came back 422 (negative dimension,
   *  a bore radius that works out negative, …).  Nothing was saved. */
  geometryParamErrors: GeometryParamError[] | null;
  /** Edits typed while the backend was unreachable (PUT died on the network —
   *  NOT a 422/423 refusal, those never queue).  Applied to the local copy so
   *  the form and viewers show what was typed, and replayed by
   *  fetchGeometryFromApi's reconnect barrier BEFORE the server copy is
   *  adopted.  Without this queue the 5 s retry loop's first successful GET
   *  silently reverted the typed value to the server's stale geometry. */
  pendingGeometryEdits: Record<string, number | string> | null;
  fetchGeometryValidation: () => Promise<void>;

  // Actions
  setGeometryUpdating: (v: boolean) => void;
  updateGeometry: (params: Partial<MotorGeometryParams>) => void;
  updateMaterials: (materials: Partial<MaterialAssignments>) => void;
  updateMeshSettings: (settings: Partial<MeshSettings>) => void;
  setViewMode: (mode: ViewMode) => void;
  fetchPointCloudFromApi: (nPoints?: number) => Promise<void>;
  resetToDefaults: () => void;
  loadConfig: (config: MotorConfig) => void;
  getConfig: () => MotorConfig;
  
  // API Actions
  fetchGeometryFromApi: () => Promise<void>;
  fetchSchemaFromApi: () => Promise<void>;
  // Returns whether every requested field actually landed (a 422/423/500
  // refuses SILENTLY as far as the Promise is concerned — no throw, no
  // rejected fields in the resolved value's absence — so a caller that acts
  // on "did this apply?" must read this, not just await the call. See
  // lib/geometryApplyOutcome.ts.
  //
  // `opts.winding` makes the write a whole-MACHINE LOAD: the winding travels
  // with the geometry (PUT /api/geometry/load) and the server writes both as
  // one change, so the previous machine's winding is never validated against
  // the incoming slot count.
  //
  // `opts.whole` says the same about a load without a winding, for the copy of
  // an account that does not write the server's machine (lib/mergeMachine).
  updateGeometryViaApi: (params: Partial<MotorGeometryParams>,
                         opts?: { winding?: Record<string, unknown>; whole?: boolean }) => Promise<GeometryApplyOutcome>;
  resetGeometryViaApi: () => Promise<void>;
  fetchFullConfigFromApi: () => Promise<void>;
  
  // Pipeline Actions
  fetchPipelineStatus: () => Promise<void>;
  runPipeline: (params: MotorGeometryParams) => Promise<void>;
  runPipelineStream: (onProgress: (stage: string, progress: number) => void) => Promise<void>;
  clearStlCache: () => Promise<void>;
  loadStlMesh: (component: string) => Promise<void>;
  validateGeometry: () => Promise<void>;

  // Sweep / Optimization
  sweepConfig: SweepConfig;
  updateVariation: (paramName: string, variation: Partial<ParameterVariation>) => void;
  setVariations: (variations: SweepConfig['variations']) => void;
  updateOperatingPoint: (index: 0 | 1, point: Partial<OperatingPoint>) => void;
  updateRippleThreshold: (threshold: number) => void;
  updateSweepConstraints: (patch: Partial<SweepConfig>) => void;
  initVariationsFromSchema: () => void;

  // Gradient / coordinate descent (fixed current+rpm, vary whitelisted vars)
  descentRunning: boolean;
  descentState: any | null;           // raw /descent/progress payload
  descentError: string | null;
  baselineLine: any | null;           // standalone current-only line (drawn before a run)
  baselineBusy: boolean;
  baselineError: string | null;
  // Snapshot of the optimization INPUTS at the last launch — used to detect what
  // changed since (materials, rpm, ripple, winding, …) and suggest re-optimizing.
  lastOptSnapshot: Record<string, any> | null;
  setLastOptSnapshot: (s: Record<string, any> | null) => void;
  runDescent: (opts: { rippleMax: number; maxIters: number; wEff: number;
                       wTd: number; steps: number;
                       algorithm: string; nSectors: number;
                       targetTorque?: number; vPeakLimit?: number;
                       optimizeGamma?: boolean; autoExpand?: boolean;
                       maxRounds?: number; surrogateSeed?: boolean;
                       objective?: string; currentBumpPct?: number;
                       ripplePenaltyLambda?: number;
                       thdPenaltyLambda?: number; thdMaxPct?: number;
                       runSettings?: { preset: string; overrides: Record<string, unknown>; expect_sig?: number; expect_token?: string } }) => Promise<void>;
  cancelDescent: () => Promise<void>;
  /** Both answer what really happened: `ok: false` = the server refused the geometry and NOTHING of the design was written
   *  (no operating point, no archive).  A panel may say "applied" only on `ok`. */
  applyDescentBest: () => Promise<OptimizerApplyResult>;
  applyDescentPoint: (pt: any) => Promise<OptimizerApplyResult>;   // apply a USER-PICKED scatter point
  /** Re-solve a stored optimizer point (the run's best, or a picked cloud
   *  point) at standard 6× on the server; on success apply the VERIFIED
   *  point.  The only Apply path for a preliminary point. */
  verifyAndApplyDescentPoint: (target: 'best' | 'point', pt?: any) =>
    Promise<OptimizerApplyResult & { provenance?: string }>;
  /** Outcome of the AUTO-ARCHIVE that every apply performs (see
   *  lib/appliedAutoSave): the new motor's name, or the reason it was not
   *  saved.  The panels show it as one line — an apply whose archiving failed
   *  must never look like an apply that was archived. */
  appliedSave: (AppliedSaveResult & { busy?: boolean }) | null;
  loadLastDescent: () => Promise<void>;   // re-hydrate the last run's charts from the backend
  /** The saved run shown in the optimiser's charts; null = the last run of this workspace. */
  openedRun: OpenedRun | null;
  openSavedRun: (run: OpenedRun) => Promise<void>;   // throws with the server's sentence
  closeSavedRun: () => Promise<void>;                // back to the last run
  /** The design an Apply put on the screen; the cards say "Applied" through designApplied(). */
  appliedDesign: AppliedDesign | null;
  computeBaselineLine: (opts: { currentBumpPct: number; request: RunRequest; resolved: RunResolved }) => Promise<{ stale: boolean }>;

  /** Hydrate sweepConfig from the backend so the selected variables follow the
   *  user across browsers; seeds the server if it has none yet but this browser does. */
  loadServerSweepConfig: () => Promise<void>;
}

/** A saved optimisation run and the motor it is filed under (GET /api/optimization/runs). */
export interface OpenedRun { run_id: string; die: string; config: string }

/** What an Apply wrote: the run, its best design or a picked point, and the geometry that was on screen afterwards. */
export interface AppliedDesign { run_id: string; best: boolean; sig: string }

/** Is the BEST design of the run on screen the machine on screen?  Another run, another motor or an edit ends it. */
export const designApplied = (s: Pick<MotorState, 'appliedDesign' | 'descentState' | 'geometry'>): boolean =>
  !!s.appliedDesign?.best && s.appliedDesign.run_id === String((s.descentState as any)?.run_id ?? '')
  && !geoSigsDiffer(s.appliedDesign.sig, geoSignature(s.geometry as unknown as Record<string, unknown>));

// Sweep-config ↔ backend sync state (see loadServerSweepConfig + the subscription
// after the store): _sweepHydrating suppresses echoing a server-driven hydrate
// back to the server; _sweepSaveTimer debounces saves while the user edits.
let _sweepHydrating = false;
// The content (see lib/sweepSync) and edit stamp of the copy this browser last LOADED from, or PUSHED to, the server.
let _sweepKnownKey: string | null = null;
let _sweepBaseAt = 0;
// The SERVER-ISSUED revision of that copy (null = never seen: a failed read is unknown, not zero).  A push states it, and
// the server refuses (409) when the stored copy has moved on.
let _sweepBaseRev: number | null = null;
const _sweepMarkSynced = (cfg: { updatedAt?: number } | null | undefined) => {
  _sweepKnownKey = sweepContentKey(cfg as never);
  _sweepBaseAt = Number(cfg?.updatedAt) || 0;
};
let _sweepSaveTimer: ReturnType<typeof setTimeout> | undefined;
// A config counts as "real" only if ≥1 variable is actually selected
// (mode !== 'fixed').  A fresh browser carries all schema params as 'fixed', so
// guarding on this prevents an empty/just-loaded browser from seeding or saving
// an all-'fixed' config that would clobber another browser's real selections.
const _sweepSelected = (vars?: Record<string, { mode?: string }>) =>
  vars ? Object.values(vars).filter((v) => v && v.mode && v.mode !== 'fixed').length : 0;

// Guards the offline-edit replay in fetchGeometryFromApi: the retry loop fires
// every 5 s, and a re-PUT slower than that would otherwise be raced by a second
// fetch that adopts the server's stale copy mid-replay.  While a replay is in
// flight every other fetch returns without touching geometry.
let _pendingReplayInFlight = false;

export const useMotorStore = create<MotorState>()(
  persist(
    (set, get) => ({
      // Initial state
      geometry: { ...defaultGeometryParams },
      materials: defaultMaterialAssignments,
      meshSettings: defaultMeshSettings,
      parameterSchema: [],
      parameterGroups: [],
      isLoading: false,
      isGeometryUpdating: false,
      error: null,
      connectedToApi: false,
      viewMode: 'solid',
      pointCloudData: null,
      
      // Pipeline state
      pipelineStatus: null,
      stlMeshes: {},
      validationData: null,
      geometryValidation: null,
      geometryParamErrors: null,
      pendingGeometryEdits: null,
      geometryMismatch: false,

      // Sweep config initial state — two operating points ~10 % apart in
      // current (local load sensitivity), at the rated speed.
      sweepConfig: {
        variations: {},
        operatingPoints: [
          { current_a: 80, rpm: 3950, gamma_deg: 0 },
          { current_a: 88, rpm: 3950, gamma_deg: 0 },
        ],
        rippleThreshold: 0.05,
        ratedTorqueNm: 30.5,
        vBusV: 140,
        modulation: 'svpwm',
      },

      setGeometryUpdating: (v) => set({ isGeometryUpdating: v }),

      // Local Actions
      updateGeometry: (params) => set((state) => ({
        geometry: { ...state.geometry, ...params } as MotorGeometryParams,
      })),
      
      updateMaterials: (materials) => set((state) => ({
        materials: { ...state.materials, ...materials },
      })),
      
      updateMeshSettings: (settings) => set((state) => ({
        meshSettings: { ...state.meshSettings, ...settings },
      })),
      
      setViewMode: (mode) => set({ viewMode: mode }),
      
      fetchPointCloudFromApi: async (nPoints = 10000) => {
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/geometry/pointcloud?n_points=${nPoints}`);
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          set({ 
            pointCloudData: data,
            isLoading: false,
            connectedToApi: true,
          });
        } catch (error) {
          console.error('Failed to fetch point cloud from API:', error);
          set({ 
            isLoading: false, 
            error: error instanceof Error ? error.message : 'Failed to fetch point cloud',
            connectedToApi: false,
          });
        }
      },
      
      resetToDefaults: () => set({
        geometry: { ...defaultGeometryParams },
        materials: defaultMaterialAssignments,
        meshSettings: defaultMeshSettings,
      }),
      
      loadConfig: (config) => set({
        geometry: config.geometry,
        materials: config.materials,
        meshSettings: config.mesh,
      }),
      
      getConfig: () => ({
        geometry: get().geometry,
        materials: get().materials,
        mesh: get().meshSettings,
      }),
      
      // API Actions
      fetchGeometryFromApi: async () => {
        const requestedIdentity = storedIdentity();
        // RECONNECT BARRIER: edits queued while the backend was down (see
        // updateGeometryViaApi's catch) must reach the server BEFORE its copy
        // is adopted, or the first successful GET after an outage reverts the
        // typed values.  Every caller funnels through here (boot probe, 5 s
        // retry loop in App.tsx, GeometryForm's reconnect effect), so this is
        // the single choke point.  Outcomes of the re-PUT:
        //   still down  → connectedToApi stays false, queue kept, no adoption;
        //   accepted    → PUT response already delivered the merged geometry
        //                 and cleared the queue — skip the redundant GET;
        //   422/423     → refusal path cleared the queue and filled
        //                 geometryParamErrors (the user sees WHY the value is
        //                 gone) — fall through and adopt the server's truth.
        const pending = get().pendingGeometryEdits;
        if (pending && Object.keys(pending).length > 0 && canWriteServer()) {
          if (_pendingReplayInFlight) return;   // a replay is racing this fetch — never adopt over it
          _pendingReplayInFlight = true;
          try {
            await get().updateGeometryViaApi(pending);
          } finally {
            _pendingReplayInFlight = false;
          }
          if (!get().connectedToApi) return;            // backend still down — retry later
          if (get().pendingGeometryEdits === null && !get().geometryParamErrors) return; // accepted
        } else if (pending && !canWriteServer()) {
          // Signed out mid-outage: this client can no longer PUT — its copy is
          // local-only by design (?geo= carries it), so the queue is moot.
          set({ pendingGeometryEdits: null });
        }
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/geometry`);
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          // A request issued for the previous signed-in account must never
          // replace the new account's locally restored geometry.
          if (storedIdentity() !== requestedIdentity) return;
          // A motor load is rewriting the live machine right now (the target tab opens
          // BEFORE it finishes and mounts its own geometry fetch): this answer may predate
          // the load's PUT, and adopting it would put the OLD machine back over the new one.
          // The load's own PUT answer is the truth; it sets the geometry itself.
          if (dutyApplyInProgress()) { set({ isLoading: false, connectedToApi: true }); return; }
          set({
            geometry: data as MotorGeometryParams,
            isLoading: false,
            connectedToApi: true,
            // GET-only: geometry is not rebuilt, no timer needed.
            // isGeometryUpdating is only set via updateGeometryViaApi (PUT).
            isGeometryUpdating: false,
          });
        } catch (error) {
          if (storedIdentity() !== requestedIdentity) return;
          console.error('Failed to fetch geometry from API:', error);
          set({
            isLoading: false,
            error: error instanceof Error ? error.message : 'Failed to fetch geometry',
            connectedToApi: false,
          });
        }
      },
      
      fetchSchemaFromApi: async () => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/geometry/schema`);
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data: GeometrySchemaResponse = await response.json();
          set({ 
            parameterSchema: data.parameters,
            parameterGroups: data.groups,
            connectedToApi: true,
          });
        } catch (error) {
          console.error('Failed to fetch schema from API:', error);
          set({ 
            connectedToApi: false,
          });
        }
      },
      
      updateGeometryViaApi: async (params, opts) => {
        // Ordinary user on an enforced backend: the shared config is the
        // owner's — edits land on THIS CLIENT'S COPY only.  Every compute
        // request already carries the copy (?geo= via the fetch interceptor),
        // so the solves, meshes and viewers all follow it; deep validation
        // happens at compute time server-side.
        if (!canWriteServer()) {
          set((s) => ({
            geometry: mergeMachine(s.geometry, params, opts?.whole || opts?.winding ? true : undefined),
            geometryParamErrors: null,
            isLoading: false,
            isGeometryUpdating: true,
            error: null,
          }));
          // same acknowledgement pulse the server path gives the viewers
          setTimeout(() => set({ isGeometryUpdating: false }), 400);
          return { ok: true, refused: [] };
        }
        set({ isLoading: true, isGeometryUpdating: true, error: null });
        try {
          const response = await fetch(
            `${API_BASE_URL}/api/geometry${opts?.winding ? '/load' : ''}`, {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(opts?.winding
                ? { geometry: params, winding: opts.winding } : params),
            });
          // A machine LOAD refused for its WINDING (400: a connection the
          // incoming slot count does not have; 422: the six-phase split does
          // not wire).  Nothing is re-picked and nothing queued for replay: the
          // reason is the one line the server gave.
          if (opts?.winding && (response.status === 400
              || (response.status === 422 && !(await response.clone().json().then(
                  (b) => typeof b?.detail === 'object', () => true))))) {
            let why = `HTTP ${response.status}`;
            try { why = String((await response.json())?.detail ?? why); } catch { /* non-JSON */ }
            set({
              isLoading: false, isGeometryUpdating: false, connectedToApi: true,
              pendingGeometryEdits: null, error: why,
              geometryParamErrors: [{ field: 'winding', value: null, kind: 'field', message: why }],
            });
            return { ok: false, refused: [{ field: 'winding', reason: why }] };
          }
          // 422 = the VALUE itself (negative dimension, a bore
          // radius that works out negative, …).  Nothing was written; surface
          // the named fields instead of the generic "HTTP error" so the user
          // knows which box to fix.
          if (response.status === 422) {
            let bad: GeometryParamError[] = [];
            try {
              const body = await response.json();
              bad = (body?.detail?.invalid_parameters ?? []) as GeometryParamError[];
            } catch { /* non-JSON body */ }
            set({
              isLoading: false,
              isGeometryUpdating: false,
              connectedToApi: true,
              geometryParamErrors: bad.length ? bad : [{
                field: '', value: null, kind: 'field',
                message: 'The value was rejected by the server and not saved.',
              }],
              // A refusal also answers a replayed offline queue: the server
              // said WHY, the list above shows it — nothing left to sync.
              pendingGeometryEdits: null,
            });
            return geometryApplyOutcome(422, Object.keys(params), bad);
          }
          // 423 = the field is LOCKED by the active die/configuration (family
          // catalog).  Same surfacing as 422: name the fields and the lock, so
          // the user sees WHY the box refuses instead of a silent revert.
          if (response.status === 423) {
            let det: any = null;
            try { det = (await response.json())?.detail; } catch { /* non-JSON */ }
            const bad = (det?.invalid_parameters ?? []) as GeometryParamError[];
            set({
              isLoading: false,
              isGeometryUpdating: false,
              connectedToApi: true,
              geometryParamErrors: bad.length ? bad : [{
                field: '(geometry)', reason: String(det?.hint ?? 'locked'),
              } as GeometryParamError],
              pendingGeometryEdits: null,   // same as 422 — refusal resolves the queue
            });
            return geometryApplyOutcome(423, Object.keys(params), bad);
          }
          // Any other ANSWER that is not a write: 500 (the route blew up), 401 /
          // 403 (not signed in, not allowed), 409 (held by somebody), 400, 429.
          // It is not an outage, so it must not go down the network path below:
          // that one marks the backend disconnected and queues the edit, App's
          // 5 s reconnect loop replays the queue, the PUT is refused again, the
          // edit is re-applied locally … forever.  Live on production 2026-09-16
          // the Geometry tab BLINKED at ~6 s (nginx: a wall of `PUT
          // /api/geometry → 500 [Errno 13] Permission denied:
          // 'cadquery_cache'`), because every replay rewrote the geometry object
          // and rebuilt the viewer.  A refusal gets ONE red line naming it, and
          // no retry.
          // 502/503/504 stay on the outage path on purpose — those come from
          // nginx while the API restarts, and replaying then is exactly right.
          if (!response.ok && !isOutage(response.status)) {
            const detail = refusalMessage(await response.json().catch(() => null), '');
            const why = (response.status >= 500 ? `The server could not save this edit (${response.status})`
              : `The server refused this edit (${response.status})`) + (detail ? ` — ${detail}` : '');
            set({
              isLoading: false,
              isGeometryUpdating: false,
              connectedToApi: true,           // it answered — the backend is up
              pendingGeometryEdits: null,     // never replay into a refusal
              error: why,
              geometryParamErrors: [{ field: '', value: null, kind: 'field', message: `${why}. Nothing was written.` }],
            });
            return geometryApplyOutcome(response.status, Object.keys(params), null, why);
          }
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          noteDieSync(data?.die_sync_skipped);       // the "Not saved" dialog names why the sheet did not follow
          const viewMode = get().viewMode;
          // A knob the backend had to pull back to its feasibility bound (a
          // winding that will not fit the slot, …) comes back under
          // `constraints_applied`.  Nothing read it, so typing wire_height 0.6
          // into a 6.6 mm slot with 10 conductors silently stored 0.52 and the
          // field just showed a different number than the one that was typed.
          // Surface it in the same list the user already watches for input
          // problems — the value WAS refused, they need to see why.
          const clamped = (data?.constraints_applied ?? []) as Array<{
            target?: string; clamped_to?: number; label?: string; why?: string;
          }>;
          // Keys this PUT carried are on the server now — drop exactly those
          // from the offline queue (a replay sends the whole queue, so this
          // empties it; an ordinary edit racing a non-empty queue must not
          // discard the still-unsent keys).
          const remaining = { ...(get().pendingGeometryEdits ?? {}) };
          for (const k of Object.keys(params)) delete remaining[k];
          set({
            geometry: data as MotorGeometryParams,
            pendingGeometryEdits: Object.keys(remaining).length ? remaining : null,
            geometryParamErrors: clamped.length
              ? clamped.map(c => ({
                  field: String(c.target ?? '(geometry)'),
                  reason: `does not fit — stored as ${c.clamped_to}`
                    + (c.label ? ` (${c.label})` : ''),
                })) as GeometryParamError[]
              : null,
            // The PUT already ran the region check on the saved cross-section,
            // so the red list updates without a second round-trip.
            geometryValidation: (data?.geometry_validation ?? null) as GeometryValidation | null,
            isLoading: false,
            connectedToApi: true,
            // In STL mode the mesh won't auto-reload, so clear indicator immediately
            isGeometryUpdating: viewMode !== 'stl',
          });
          // STL mode: clear after a short acknowledgement delay
          if (viewMode === 'stl') {
            await new Promise(r => setTimeout(r, 600));
            set({ isGeometryUpdating: false });
          }
          syncActiveMotor();   // auto-save the geometry edit into "my" motor
          return geometryApplyOutcome(response.status, Object.keys(params), null);
        } catch (error) {
          // NETWORK death only — an answered refusal returned above and never
          // lands here.  The edit is kept twice: applied to the local copy so
          // the form and every ?geo=-carrying solve show what was typed, AND
          // queued in pendingGeometryEdits for fetchGeometryFromApi's
          // reconnect barrier to re-PUT before the server copy is adopted.
          // Before the queue existed the first GET after an outage silently
          // reverted the typed value and no PUT ever carried it to the server.
          console.error('Failed to update geometry via API:', error);
          const pending = {
            ...(get().pendingGeometryEdits ?? {}),
            ...(params as Record<string, number | string>),
          };
          const n = Object.keys(pending).length;
          set({
            isLoading: false,
            isGeometryUpdating: false,
            error: `${n} geometry edit${n === 1 ? '' : 's'} pending — will sync when the backend returns`,
            connectedToApi: false,
            pendingGeometryEdits: pending,
            // A red 422 list from BEFORE the outage names values that are no
            // longer on screen — stale next to the fresh local apply below.
            geometryParamErrors: null,
          });
          get().updateGeometry(params);
          return geometryApplyOutcome(0, Object.keys(params), null);
        }
      },

      fetchGeometryValidation: async () => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/geometry/validation`);
          if (!response.ok) return;
          set({ geometryValidation: (await response.json()) as GeometryValidation });
        } catch {
          /* the validator is advisory in the form — never break the tab over it */
        }
      },

      resetGeometryViaApi: async () => {
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/geometry/reset`, {
            method: 'POST',
          });
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          set({
            geometry: data as MotorGeometryParams,
            isLoading: false,
            connectedToApi: true,
            // Everything queued or flagged before the reset referred to the
            // pre-reset geometry — a reset resolves it all.
            pendingGeometryEdits: null,
            geometryParamErrors: null,
          });
        } catch (error) {
          console.error('Failed to reset geometry via API:', error);
          // OFFLINE: no resetToDefaults() fallback — the frontend's compiled
          // defaults need not match the backend's reset target
          // (motor_config.yaml), so a local "reset" showed a geometry the
          // server never held and the next reconnect snapped it to something
          // else again.  Leave the geometry untouched and say why the button
          // did nothing.
          set({
            isLoading: false,
            error: 'Reset needs the backend — it restores the server-side defaults. Nothing was changed.',
            connectedToApi: false,
          });
        }
      },
      
      fetchFullConfigFromApi: async () => {
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/config`);
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          set({ 
            geometry: data.geometry as MotorGeometryParams,
            materials: data.materials as MaterialAssignments,
            meshSettings: data.mesh as MeshSettings,
            isLoading: false,
            connectedToApi: true,
          });
        } catch (error) {
          console.error('Failed to fetch config from API:', error);
          set({ 
            isLoading: false, 
            error: error instanceof Error ? error.message : 'Failed to fetch config',
            connectedToApi: false,
          });
        }
      },
      
      // Pipeline Actions
      fetchPipelineStatus: async () => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/pipeline/status`);
          if (!response.ok) return;
          const data = await response.json();
          set({ 
            pipelineStatus: {
              fusion360: data.fusion360_available,
              modulus: data.modulus_bridge_available,
            }
          });
        } catch (error) {
          console.error('Failed to fetch pipeline status:', error);
        }
      },
      
      runPipeline: async (params) => {
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/pipeline/generate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(params),
          });
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          
          // Load all STL meshes
          const components = data.components || [];
          const stlMeshes: Record<string, { vertices: number[]; faces: number[] }> = {};
          
          for (const comp of components) {
            try {
              const meshResponse = await fetch(`${API_BASE_URL}/api/pipeline/stl/${comp}`);
              if (meshResponse.ok) {
                const meshData = await meshResponse.json();
                stlMeshes[comp] = {
                  vertices: meshData.vertices,
                  faces: meshData.faces,
                };
              }
            } catch (e) {
              console.warn(`Failed to load STL for ${comp}:`, e);
            }
          }
          
          set({ 
            stlMeshes,
            validationData: data.validation,
            isLoading: false,
            viewMode: 'stl',
          });
          
          // Run validation
          get().validateGeometry();
          
        } catch (error) {
          console.error('Failed to run pipeline:', error);
          set({ 
            isLoading: false, 
            error: error instanceof Error ? error.message : 'Failed to run pipeline',
          });
        }
      },
      
      runPipelineStream: (onProgress) =>
        new Promise((resolve, reject) => {
          set({ isLoading: true, error: null });
          const es = new EventSource(`${API_BASE_URL}/api/pipeline/stream`);

          es.onmessage = async (event) => {
            const data = JSON.parse(event.data);
            onProgress(data.stage, data.progress);

            if (data.stage === 'complete') {
              es.close();
              const components: string[] = data.components ?? [];
              const stlMeshes: Record<string, { vertices: number[]; faces: number[] }> = {};

              for (const comp of components) {
                try {
                  const r = await fetch(`${API_BASE_URL}/api/pipeline/stl/${comp}`);
                  if (r.ok) {
                    const m = await r.json();
                    stlMeshes[comp] = { vertices: m.vertices, faces: m.faces };
                  }
                } catch { /* skip failed component */ }
              }

              set({ stlMeshes, validationData: data.validation, isLoading: false, viewMode: 'stl' });
              resolve();
            }

            if (data.stage === 'error') {
              es.close();
              set({ isLoading: false, error: data.message ?? 'Pipeline failed' });
              reject(new Error(data.message));
            }
          };

          es.onerror = () => {
            es.close();
            set({ isLoading: false, error: 'Pipeline connection lost' });
            reject(new Error('SSE connection failed'));
          };
        }),

      clearStlCache: async () => {
        set({ isLoading: true, error: null });
        try {
          const response = await fetch(`${API_BASE_URL}/api/pipeline/clear-cache`, {
            method: 'POST',
          });
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          console.log('Cache cleared:', data);
          set({ isLoading: false });
        } catch (error) {
          console.error('Failed to clear cache:', error);
          set({ 
            isLoading: false, 
            error: error instanceof Error ? error.message : 'Failed to clear cache',
          });
        }
      },
      
      loadStlMesh: async (component) => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/pipeline/stl/${component}`);
          if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
          }
          const data = await response.json();
          set((state) => ({
            stlMeshes: {
              ...state.stlMeshes,
              [component]: {
                vertices: data.vertices,
                faces: data.faces,
              },
            },
          }));
        } catch (error) {
          console.error(`Failed to load STL mesh for ${component}:`, error);
        }
      },
      
      validateGeometry: async () => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/pipeline/validate?n_points=50000`);
          if (!response.ok) return;
          const data = await response.json();
          
          // Check for geometry mismatch (AI geometry vs CAD)
          const validation = data.validation;
          let mismatch = false;
          
          // Simple heuristic: check if bounding boxes differ significantly
          if (validation && validation.bounding_box) {
            const bb = validation.bounding_box;
            const size = Math.max(
              bb.max[0] - bb.min[0],
              bb.max[1] - bb.min[1],
              bb.max[2] - bb.min[2]
            );
            // If volume is near zero, something is wrong
            if (validation.approximate_volume < size * size * size * 0.01) {
              mismatch = true;
            }
          }
          
          set({
            validationData: data,
            geometryMismatch: mismatch,
          });
        } catch (error) {
          console.error('Failed to validate geometry:', error);
        }
      },

      // ── Sweep actions ────────────────────────────────────────────────────────
      updateVariation: (paramName, variation) =>
        set((state) => ({
          sweepConfig: {
            ...state.sweepConfig,
            variations: {
              ...state.sweepConfig.variations,
              [paramName]: {
                ...state.sweepConfig.variations[paramName],
                ...variation,
              },
            },
          },
        })),

      // Replace the whole variations map at once — used to swap the per-algorithm
      // variable sets (each sub-tab keeps its own selection in localStorage).
      setVariations: (variations) =>
        set((state) => ({ sweepConfig: { ...state.sweepConfig, variations } })),

      updateOperatingPoint: (index, point) =>
        set((state) => {
          const pts: [OperatingPoint, OperatingPoint] = [...state.sweepConfig.operatingPoints] as [OperatingPoint, OperatingPoint];
          pts[index] = { ...pts[index], ...point };
          return { sweepConfig: { ...state.sweepConfig, operatingPoints: pts } };
        }),

      updateRippleThreshold: (threshold) =>
        set((state) => ({
          sweepConfig: { ...state.sweepConfig, rippleThreshold: threshold },
        })),

      updateSweepConstraints: (patch) =>
        set((state) => ({
          sweepConfig: { ...state.sweepConfig, ...patch },
        })),

      initVariationsFromSchema: () => {
        const { parameterSchema, geometry, sweepConfig } = get();
        const existing = sweepConfig.variations;
        const variations: VariationConfig = {};
        for (const param of parameterSchema) {
          if (param.type === 'string') continue;
          const current = Number(geometry[param.name] ?? 0);
          // Default a freshly-seen variable's range to its CURRENT value in
          // both Min and Max (the user widens it after selecting).
          variations[param.name] = existing[param.name] ?? {
            mode: 'fixed',
            min: current,
            max: current,
            step: param.step ?? (current !== 0 ? Math.abs(current) * 0.1 : 1),
          };
        }
        // Preserve ALL non-schema variables (load angle γ, phase current, …) — they
        // aren't in parameterSchema but MUST survive re-init.  This effect runs on
        // every mount, and a tab switch remounts the panel, so keeping only γ here
        // (the old behaviour) made a phase-current (or any non-schema) variable
        // vanish when you left the Optimization tab and came back.
        for (const k of Object.keys(existing)) {
          if (!(k in variations)) variations[k] = existing[k];
        }
        set((state) => ({
          sweepConfig: { ...state.sweepConfig, variations },
        }));
      },

      // (Legacy Pareto FEM-scan + front-refine + saved-scan-runs were removed —
      //  the torque-driven descent below is now the sole optimizer.)

      // ── Gradient / coordinate descent ───────────────────────────────────────
      descentRunning: false,
      descentState: null,
      openedRun: null,
      appliedDesign: null,
      descentError: null,
      baselineLine: null,
      baselineBusy: false,
      baselineError: null,
      lastOptSnapshot: null,
      appliedSave: null,
      setLastOptSnapshot: (s) => set({ lastOptSnapshot: s }),
      runDescent: async ({ rippleMax, maxIters, wEff, wTd, steps, algorithm, nSectors, targetTorque, vPeakLimit, optimizeGamma, autoExpand, maxRounds, surrogateSeed, objective, currentBumpPct, ripplePenaltyLambda, thdPenaltyLambda, thdMaxPct, runSettings }) => {
        const { sweepConfig } = get();
        const _inv = invertedRangeNames(sweepConfig.variations as never);
        if (_inv.length) {
          set({ descentError: nsT('simulation')('optRunBlockedInverted', { names: _inv.join(', ') }) });
          return;
        }
        // Fixed operating point = Sweep "Point 1" (γ/current from Simulation).
        const op0 = sweepConfig.operatingPoints[0] || ({} as any);
        // Variables = every active (non-fixed) entry; each card sets its explicit
        // [min, max] + step — the single shared variable interface used by every
        // algorithm (Optimize searches [min,max]; Sweep grids it; DOE screens it).
        const variables = Object.entries(sweepConfig.variations)
          .filter(([, v]) => v.mode !== 'fixed')
          .map(([name, v]) => ({ name, min: Number(v.min), max: Number(v.max),
                                 mode: v.mode, step: Number(v.step) }));
        // Mesh settings — all from the Mesh tab (single source), so the optimizer
        // meshes EXACTLY like Simulation (incl. the Periodic pole/slot toggle).
        let mesh_size_mm = 4.0, min_size_mm = 0.3, pole_copy = false, torque_filter = false;
        try { mesh_size_mm = Number(JSON.parse(localStorage.getItem('mesh.meshSize') ?? '4')) || 4.0; } catch { /* default */ }
        try { min_size_mm  = Number(JSON.parse(localStorage.getItem('mesh.minSize')  ?? '0.3')) || 0.3; } catch { /* default */ }
        try { pole_copy    = JSON.parse(localStorage.getItem('mesh.poleCopy') ?? 'false') === true; } catch { /* default */ }
        try { torque_filter = JSON.parse(localStorage.getItem('sim.torqueFilter') ?? 'false') === true; } catch { /* default */ }
        // Loss model — SINGLE SOURCE: Simulation, so Optimize's efficiency matches the
        // Simulation tab (same keys Sweep reads). Without these the eval drops the
        // field magnet/shaft eddy + end-winding copper → η reads several points high.
        let rotor_eddy = true, end_winding_factor = 0;
        try { rotor_eddy = JSON.parse(localStorage.getItem('sim.fieldLosses') ?? 'true') !== false; } catch { /* default true */ }
        // k_end: only a TYPED value is pinned on every candidate; 0 = each
        // candidate's own built coil (a stack-length step moves its k_end).
        end_winding_factor = endWindingPin(get().geometry).k;
        // Air-gap mesh layers + coil temperature — SINGLE SOURCE: Mesh/Simulation tabs,
        // so the optimizer meshes the air gap (dominant torque/ripple driver) and sets
        // copper resistance EXACTLY like Simulation, else a selected design won't
        // reproduce when re-run in the Simulation tab.
        // gap layers: the Mesh tab's, or undefined = the machine's saved setting
        const gap_layers = storedGapLayers();
        let coil_temp_c = 120, structured_gap = false;
        try { coil_temp_c = Number(JSON.parse(localStorage.getItem('sim.coilTemp')  ?? '120')) || 120; } catch { /* default */ }
        // Belt (mapped) gap mesh — SINGLE SOURCE: the Mesh tab "Structured" toggle.
        // Honest ripple (quarter == full disk), same build as Simulation.
        try { structured_gap = JSON.parse(localStorage.getItem('mesh.structuredGap') ?? 'false') === true; } catch { /* default */ }
        let airgap_macro = false;
        try { airgap_macro = JSON.parse(localStorage.getItem('mesh.harmonicGap') ?? 'false') === true; } catch { /* default */ }
        let iron_template = true;
        try { iron_template = JSON.parse(localStorage.getItem('mesh.ironTemplate') ?? 'true') !== false; } catch { /* default */ }
        if (iron_template) structured_gap = true;  // template needs the belt
        // Geometry-driven CDT mesh — SINGLE SOURCE: Mesh tab (same build as Simulation).
        let geo_mesh = true;
        try { geo_mesh = JSON.parse(localStorage.getItem('mesh.geoMesh') ?? 'true') !== false; } catch { /* default */ }
        // P2 — the only basis. Scores every candidate on the honest P2 ripple
        // (the retired P1 basis reported a mesh staircase as ripple and
        // over-read the mean torque ~35 %, so the optimizer ranked designs on
        // a number that did not exist).
        const element_order = 2;

        set({ descentRunning: true, descentError: null, descentState: null, openedRun: null });
        try {
          const res = await fetch(`${API_BASE_URL}/api/optimization/descent/start`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              variables,
              operating_point: { gamma_deg: op0.gamma_deg ?? 0, current_a: op0.current_a, rpm: op0.rpm },
              ripple_max_pct: rippleMax, w_eff: wEff, w_td: wTd,
              max_iters: maxIters, steps_per_period: steps,
              mesh_size_mm, min_size_mm, pole_copy, torque_filter,
              rotor_eddy, end_winding_factor, gap_layers, coil_temp_c, structured_gap, airgap_macro, iron_template, geo_mesh, element_order,
              algorithm, n_sectors: nSectors,
              // the panel's resolved run settings: when present the server takes the count, gap rows, mesh, sectors and
              // rotor eddy from them alone (the fields above are then ignored)
              ...(runSettings ? { run_settings: runSettings } : {}),
              target_torque_nm: targetTorque ?? 0,
              v_peak_limit: vPeakLimit ?? 1e9,
              optimize_gamma: optimizeGamma ?? true,
              auto_expand: autoExpand ?? false,
              max_rounds: maxRounds ?? 5,
              surrogate_seed: surrogateSeed ?? false,
              objective: objective ?? 'baseline_line',
              current_bump_pct: currentBumpPct ?? 10,
              // Ripple gate enforcement in the COST (0 = off, ripple only trimmed on
              // the chart): cost += λ·max(0, ripple% − limit%)/100.
              ripple_penalty_lambda: ripplePenaltyLambda ?? 0,
              // Line-to-line voltage THD gate (FOC waveform quality), same scale.
              thd_penalty_lambda: thdPenaltyLambda ?? 0,
              thd_max_pct: thdMaxPct ?? 5,
              // Consent to vary a DIE-DEFINING key under an active die (the
              // Optimize header's checkbox, localStorage opt.allowNewLamination);
              // without it the backend answers 422 with the reason
              // (routes/family.refuse_die_defining_variables, 2026-09-20).
              allow_new_lamination: ((): boolean => {
                try { return localStorage.getItem('opt.allowNewLamination') === '1'; }
                catch { return false; }
              })(),
            }),
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);
          // eslint-disable-next-line no-constant-condition
          while (true) {
            await new Promise(r => setTimeout(r, 2000));
            const pr = await fetch(`${API_BASE_URL}/api/optimization/descent/progress`);
            const st = await pr.json();
            set({ descentState: st });
            if (!st.running) { if (st.error) set({ descentError: st.error }); break; }
          }
          set({ descentRunning: false });
        } catch (e: any) {
          set({ descentError: String(e?.message ?? e), descentRunning: false });
        }
      },
      computeBaselineLine: async ({ currentBumpPct, request, resolved }) => {
        // Draw the current-only baseline line up-front (2 sims @ I, +bump% I), WITHOUT
        // a full optimization. Same eval params (single sources) as runDescent so the
        // line matches what the optimizer will evaluate against.
        const { sweepConfig } = get();
        const op0 = sweepConfig.operatingPoints[0] || ({} as any);
        // The run's settings (steps, gap rows, mesh sizes, sectors, rotor eddy, element order) are the panel's resolved ones:
        // the request carries them under run_settings and nothing of them is read from the stored Mesh / Simulation tabs.
        let pole_copy = false, torque_filter = false;
        try { pole_copy    = JSON.parse(localStorage.getItem('mesh.poleCopy') ?? 'false') === true; } catch { /* default */ }
        try { torque_filter = JSON.parse(localStorage.getItem('sim.torqueFilter') ?? 'false') === true; } catch { /* default */ }
        let end_winding_factor = 0;
        end_winding_factor = endWindingPin(get().geometry).k;   // typed, or 0 = per-candidate coil
        let coil_temp_c = 120, structured_gap = false;
        try { coil_temp_c = Number(JSON.parse(localStorage.getItem('sim.coilTemp')  ?? '120')) || 120; } catch { /* default */ }
        // Belt (mapped) gap mesh — SINGLE SOURCE: the Mesh tab "Structured" toggle.
        // Honest ripple (quarter == full disk), same build as Simulation.
        try { structured_gap = JSON.parse(localStorage.getItem('mesh.structuredGap') ?? 'false') === true; } catch { /* default */ }
        let airgap_macro = false;
        try { airgap_macro = JSON.parse(localStorage.getItem('mesh.harmonicGap') ?? 'false') === true; } catch { /* default */ }
        let iron_template = true;
        try { iron_template = JSON.parse(localStorage.getItem('mesh.ironTemplate') ?? 'true') !== false; } catch { /* default */ }
        if (iron_template) structured_gap = true;  // template needs the belt
        // Geometry-driven CDT mesh — SINGLE SOURCE: Mesh tab (same build as Simulation).
        let geo_mesh = true;
        try { geo_mesh = JSON.parse(localStorage.getItem('mesh.geoMesh') ?? 'true') !== false; } catch { /* default */ }
                let stale = false;     // the server refused the held answer (409): the caller refreshes it
        set({ baselineBusy: true, baselineError: null });
        try {
          const res = await fetch(`${API_BASE_URL}/api/optimization/descent/baseline`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              ...baselineBody({
                operating_point: { gamma_deg: op0.gamma_deg ?? 0, current_a: op0.current_a, rpm: op0.rpm },
                current_bump_pct: currentBumpPct,
              }, request, resolved),
              pole_copy, torque_filter, end_winding_factor, coil_temp_c, structured_gap, airgap_macro, iron_template, geo_mesh,
            }),
          });
          if (res.status === 409) stale = true;
          if (!res.ok) throw new Error(`HTTP ${res.status}: ${(await res.text()).slice(0, 200)}`);
          const j = await res.json();
          set({ baselineLine: j.baseline_line ?? null });
        } catch (e: any) {
          set({ baselineError: String(e?.message ?? e) });
        } finally {
          set({ baselineBusy: false });
        }
        return { stale };
      },
      cancelDescent: async () => {
        try { await fetch(`${API_BASE_URL}/api/optimization/descent/cancel`, { method: 'POST' }); }
        catch { /* ignore */ }
      },
      applyDescentBest: async () => {
        const st: any = get().descentState;
        if (st?.running || st?.final_validation_status !== 'certified' ||
            st?.apply_eligible !== true ||
            st?.best?.metrics?.cogging_sampling_final_quality_sufficient !== true) {
          return { ok: false, error: 'the best design of this run is not validated' };
        }
        const overrides = st?.best?.x || st?.result?.best?.overrides;
        if (!overrides || !Object.keys(overrides).length) return { ok: false, error: 'this run has no geometry to apply' };
        const wrote = await applyRunGeometry(overrides, true);
        if (!wrote.ok) { set({ appliedSave: null }); return wrote; }
        restoreDescentEvalParams(st);   // pin the run's eval params into the Simulation tab
        // Persist the OPERATING POINT the design was found at (solved current +
        // MTPA γ).  Without this, simulating the saved geometry runs at the
        // Simulation panel's idle current → low torque → inflated ripple% (the
        // 55% the user hit).  max_current is the solver's I_phase_rms — the same
        // quantity the optimizer solved as current_a.
        const m = st?.best?.metrics || st?.result?.best;
        const I = (typeof m?.current_a === 'number') ? m.current_a : undefined;
        const g = (typeof st?.mtpa_gamma_deg === 'number') ? st.mtpa_gamma_deg
                : (typeof m?.gamma_deg === 'number' ? m.gamma_deg : undefined);
        if (I !== undefined || g !== undefined) {
          if (get().connectedToApi) {
            try {
              await fetch(`${API_BASE_URL}/api/simulation/config`, {
                method: 'PATCH', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  ...(I !== undefined ? { max_current: I } : {}),
                  ...(g !== undefined ? { phase_offset_deg: g } : {}),
                }),
              });
            } catch { /* non-fatal: live event below still updates the panel */ }
          }
          // SimulationPanel is ALWAYS mounted (hidden when inactive), so it won't
          // re-read on a tab switch — nudge it to adopt the operating point live.
          try {
            window.dispatchEvent(new CustomEvent('sim-operating-point', { detail: { current: I, gamma: g } }));
          } catch { /* SSR/no-window */ }
        }
        await refreshEndWindingFactor();
        announceAppliedDesign();
        // ARCHIVE IT.  An applied design that lives only in the editor is one
        // backend restart from gone — that is how a day of optimization was
        // lost.  Saved as a NEW motor; the source motor is not touched.
        set({ appliedSave: { ok: false, busy: true } });
        set({ appliedSave: designNotOnServer(overrides, get().pendingGeometryEdits)
          ? NOT_ON_SERVER : await autoSaveAppliedDesign(descentProvenance(st, null)) });
        return wrote;
      },
      // Apply a USER-PICKED scatter point (click-to-select on the descent chart) —
      // same geometry + operating-point write as applyDescentBest, but for an
      // arbitrary evaluated design instead of the optimiser's auto-best.
      applyDescentPoint: async (pt: any) => {
        const st: any = get().descentState;
        // A standard-quality point of a certified run, or one the server has
        // just re-checked at 6× on demand (apply_eligible) — nothing else.
        if (st?.running || pt?.sampling_quality !== 'standard' ||
            (st?.final_validation_status !== 'certified' && pt?.apply_eligible !== true)) {
          return { ok: false, error: 'the picked point is not validated' };
        }
        const overrides = pt?.overrides;
        if (!overrides || !Object.keys(overrides).length) return { ok: false, error: 'the picked point has no geometry to apply' };
        const wrote = await applyRunGeometry(overrides, pt?.recheck_target === 'best');
        if (!wrote.ok) { set({ appliedSave: null }); return wrote; }
        restoreDescentEvalParams(get().descentState);   // pin the run's eval params into the Simulation tab
        const I = (typeof pt?.current_a === 'number') ? pt.current_a : undefined;
        const g = (typeof pt?.gamma_deg === 'number') ? pt.gamma_deg : undefined;
        if (I !== undefined || g !== undefined) {
          if (get().connectedToApi) {
            try {
              await fetch(`${API_BASE_URL}/api/simulation/config`, {
                method: 'PATCH', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  ...(I !== undefined ? { max_current: I } : {}),
                  ...(g !== undefined ? { phase_offset_deg: g } : {}),
                }),
              });
            } catch { /* non-fatal */ }
          }
          try {
            window.dispatchEvent(new CustomEvent('sim-operating-point', { detail: { current: I, gamma: g } }));
          } catch { /* SSR/no-window */ }
        }
        await refreshEndWindingFactor();
        announceAppliedDesign();
        // Same archive as the best-point apply: a hand-picked design is exactly
        // as easy to lose, and it is usually the one the engineer chose on purpose.
        set({ appliedSave: { ok: false, busy: true } });
        set({ appliedSave: designNotOnServer(overrides, get().pendingGeometryEdits)
          ? NOT_ON_SERVER : await autoSaveAppliedDesign(descentProvenance(get().descentState, pt)) });
        return wrote;
      },
      verifyAndApplyDescentPoint: async (target: 'best' | 'point', pt?: any) => {
        const st: any = get().descentState;
        if (!st || st.running) return { ok: false, error: 'The optimization is still running' };
        const foreign = await runOfAnotherMotor();      // before the long solve, not after it
        if (foreign) return { ok: false, error: foreign };
        try {
          // The server looks the point up in the STORED run and re-solves it
          // with the run's pinned settings; the body only names which point.
          const r = await fetch(`${API_BASE_URL}/api/optimization/descent/validate_point`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              run_id: st.run_id ?? '', target,
              ...(target === 'point' ? { overrides: pt?.overrides ?? {}, current_a: pt?.current_a } : {}),
            }),
          });
          const d = await r.json().catch(() => null);
          if (!r.ok) return { ok: false, error: String(d?.detail ?? `HTTP ${r.status}`) };
          const v = d?.point;
          if (v?.apply_eligible !== true || v?.sampling_quality !== 'standard'
              || d?.res?.cogging_sampling_final_quality_sufficient !== true
              || d?.res?.nonlinear_converged !== true) {
            return { ok: false, error: 'Standard 6× convergence or angular-quality stamp is missing' };
          }
          const wrote = await get().applyDescentPoint(v);
          return wrote.ok ? { ...wrote, provenance: d?.provenance } : wrote;
        } catch (e: any) {
          return { ok: false, error: String(e?.message ?? e) };
        }
      },
      loadLastDescent: async () => {
        // The backend keeps the last descent in memory — re-hydrate it so the
        // charts survive a page reload (without re-running the optimization).
        try {
          const r = await fetch(`${API_BASE_URL}/api/optimization/descent/progress`);
          if (!r.ok) return;
          const st = await r.json();
          // Both cards ask every few seconds.  A saved run the user opened stays until it is closed or a run starts.
          if (get().openedRun && !st?.running) return;
          if (st && (st.running || ((st.history?.length ?? 0) > 0) || ((st.points?.length ?? 0) > 0))) {
            set({ descentState: st, descentRunning: !!st.running, openedRun: null });
          }
        } catch { /* ignore */ }
      },
      openSavedRun: async (run) => {
        const r = await fetch(`${API_BASE_URL}${savedRunPath(run)}`);
        const d = await r.json().catch(() => null);
        if (!r.ok || !d?.state) throw new Error(typeof d?.detail === 'string' ? d.detail : `HTTP ${r.status}`);
        set({ openedRun: run, descentState: d.state, descentRunning: false, descentError: null, appliedSave: null });
      },
      closeSavedRun: async () => {
        set({ openedRun: null, descentState: null, appliedSave: null });
        await get().loadLastDescent();
      },
      loadServerSweepConfig: async () => {
        // Server-side sweep config so the selected variables follow the user
        // across browsers (not trapped in one browser's localStorage).  The
        // server wins on load; if the server has none yet but THIS browser has a
        // config, seed the server so it then shows everywhere.
        try {
          // An anonymous/non-writer session must neither ADOPT the server copy
          // (it is the owner's, possibly stale for this browser) nor try to
          // mirror to it (403). Its sweep setup lives in localStorage alone —
          // this is exactly how "my ranges reverted after a reload" happened
          // while signed out (live 2026-08-21).
          if (!canWriteServer()) return;
          const r = await fetch(`${API_BASE_URL}/api/sweep/config`);
          if (!r.ok) return;
          const { config, revision } = await r.json();
          const srvRev = Number.isFinite(Number(revision)) ? Number(revision) : null;
          if (srvRev !== null) _sweepBaseRev = srvRev;   // the revision this browser has now SEEN
          const local = get().sweepConfig;
          const srvVars = config?.variations && typeof config.variations === 'object'
            ? config.variations : null;
          // NEWEST COPY WINS when both sides carry an edit stamp (2026-09-08).
          // The selection-kind heuristic below cannot tell "this browser's old
          // geometry study" from "the study the user made ten minutes ago in
          // another browser": a Chrome profile still holding rotor_house_height
          // won on reload and PUSHED it over the γ × current sweep the user had
          // just configured and run elsewhere.  With stamps the question is
          // simply which edit is more recent; the heuristic stays as the
          // fallback for copies written before the stamp existed.
          const srvAt = Number(config?.updatedAt) || 0;
          const locAt = Number(local.updatedAt) || 0;
          if (srvVars && (srvAt || locAt) && srvAt !== locAt) {
            if (srvAt > locAt) {
              const ops = Array.isArray(config.operatingPoints) && config.operatingPoints.length === 2
                ? config.operatingPoints : local.operatingPoints;
              _sweepHydrating = true;
              set({ sweepConfig: {
                ...local,
                variations: srvVars,
                operatingPoints: ops as [OperatingPoint, OperatingPoint],
                rippleThreshold: typeof config.rippleThreshold === 'number'
                  ? config.rippleThreshold : local.rippleThreshold,
                ratedTorqueNm: typeof config.ratedTorqueNm === 'number' ? config.ratedTorqueNm : local.ratedTorqueNm,
                vBusV: typeof config.vBusV === 'number' ? config.vBusV : local.vBusV,
                modulation: config.modulation ?? local.modulation,
                updatedAt: srvAt,
              } });
              _sweepMarkSynced(get().sweepConfig);
              _sweepBaseRev = srvRev;
              _sweepHydrating = false;
            } else if (_sweepSelected(local.variations) > 0) {
              // This browser's copy is the newer one → it becomes the server's - but only over the revision just read.
              fetch(sweepPutUrl(API_BASE_URL, srvRev), {
                method: 'PUT', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(local),
              }).then(async (pr) => {
                if (pr.ok) {
                  _sweepMarkSynced(local);
                  const j = await pr.json().catch(() => null);
                  if (Number.isFinite(Number(j?.revision))) _sweepBaseRev = Number(j.revision);
                }
              }).catch(() => {});
            }
            return;
          }
          // "No selection yet" must not count the two OPERATING-POINT cards the
          // panel seeds by default (γ, phase current): a reset browser profile
          // had exactly those, "won" against the server copy and PUSHED it,
          // wiping the four geometry variables of the user's last sweep off
          // the server (2026-09-04: "after a crash only the angle and current remain").
          // Geometry variables are the selection that matters here.
          const _geoSel = (vs: Record<string, any> | null) => !vs ? 0
            : Object.entries(vs).filter(([k, v]) => v?.mode !== 'fixed'
                && k !== 'gamma_deg' && k !== 'current_a').length;
          if (srvVars && _geoSel(srvVars) > 0 && _geoSel(local.variations) === 0) {
            // Adopt the server's config ONLY when THIS browser has no selection yet
            // (fresh load).  If this browser already has variables, they win (handled
            // below) — so a reload never clobbers your selections with a server copy
            // that may be stale (e.g. a var added <600 ms before reload hadn't synced).
            const ops = Array.isArray(config.operatingPoints) && config.operatingPoints.length === 2
              ? config.operatingPoints : local.operatingPoints;
            _sweepHydrating = true;
            set({ sweepConfig: {
              ...local,                       // keep any local-only fields
              variations: srvVars,
              operatingPoints: ops as [OperatingPoint, OperatingPoint],
              rippleThreshold: typeof config.rippleThreshold === 'number'
                ? config.rippleThreshold : local.rippleThreshold,
              // rated-duty constraints follow the server too (cross-browser)
              ratedTorqueNm: typeof config.ratedTorqueNm === 'number' ? config.ratedTorqueNm : local.ratedTorqueNm,
              vBusV: typeof config.vBusV === 'number' ? config.vBusV : local.vBusV,
              modulation: config.modulation ?? local.modulation,
            } });
            _sweepMarkSynced({ ...get().sweepConfig, updatedAt: srvAt });
            _sweepBaseRev = srvRev;
            _sweepHydrating = false;
          } else if (_geoSel(local.variations) > 0
                     || (_sweepSelected(local.variations) > 0 && _sweepSelected(srvVars) === 0)) {
            // THIS browser has GEOMETRY selections → they win on reload; push
            // them to the server so they sync out (covers server-empty AND
            // server-stale).  Default op-point cards alone never overwrite a
            // server copy that has anything.
            fetch(sweepPutUrl(API_BASE_URL, srvRev), {
              method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(local),
            }).then(async (pr) => {
              if (pr.ok) {
                _sweepMarkSynced(local);
                const j = await pr.json().catch(() => null);
                if (Number.isFinite(Number(j?.revision))) _sweepBaseRev = Number(j.revision);
              }
            }).catch(() => {});
          }
        } catch { /* ignore */ }
      },
    }),
    {
      name: 'motor-config-storage',
      // Don't persist schema - always fetch fresh from API
      partialize: (state) => ({
        geometry: state.geometry,
        materials: state.materials,
        meshSettings: state.meshSettings,
        sweepConfig: state.sweepConfig,
        lastOptSnapshot: state.lastOptSnapshot,
        // Offline-typed edits must survive a reload during the outage — the
        // boot fetch runs the same reconnect barrier and replays them.
        pendingGeometryEdits: state.pendingGeometryEdits,
      }),
    }
  )
);

// Mirror sweepConfig to the backend on every change (debounced) so the selected
// variables / operating points / ripple limit follow the user across browsers,
// not just the one that holds localStorage.  Hydrate is suppressed via the flag
// so a server-driven load isn't echoed straight back.
let _prevSweepConfig = useMotorStore.getState().sweepConfig;
_sweepMarkSynced(_prevSweepConfig);   // the copy this browser booted with is the baseline
let _sweepStamping = false;
useMotorStore.subscribe((state) => {
  if (state.sweepConfig === _prevSweepConfig) return;
  _prevSweepConfig = state.sweepConfig;
  if (_sweepHydrating || _sweepStamping) return;
  // Not an edit: the content is the one already known (an automatic re-apply of the operating point on mount, a schema
  // init that changed nothing) - never stamped "now", never pushed (bug 2026-11-19).
  if (!isRealEdit(_sweepKnownKey, state.sweepConfig)) return;
  // Never persist an all-'fixed' config — that's a fresh/just-loaded browser
  // (e.g. right after the schema populates every param as 'fixed'), and saving
  // it would wipe another browser's real selections off the server.
  if (_sweepSelected(state.sweepConfig.variations) === 0) return;
  // A genuine local edit: stamp it, so the copy that reaches the server (and
  // this browser's own persisted copy) says WHEN the user last touched it.
  _sweepStamping = true;
  try {
    useMotorStore.setState({ sweepConfig: { ...state.sweepConfig, updatedAt: Date.now() } });
  } finally {
    _sweepStamping = false;
  }
  _prevSweepConfig = useMotorStore.getState().sweepConfig;
  if (!canWriteServer()) return;   // non-writers keep sweep setup local-only
  clearTimeout(_sweepSaveTimer);
  _sweepSaveTimer = setTimeout(async () => {
    try {
      // The server decides (compare-and-swap on its own revision, one atomic step): a copy loaded before somebody
      // else's save is refused with 409.  A browser that has never read the server copy (a failed read is UNKNOWN,
      // not zero) does not push at all: its edit stays in localStorage and the next load reconciles it.
      if (_sweepBaseRev === null) return;
      const mine = useMotorStore.getState().sweepConfig;
      const r = await fetch(sweepPutUrl(API_BASE_URL, _sweepBaseRev), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(mine),
      });
      if (r.ok) {
        _sweepKnownKey = sweepContentKey(mine); _sweepBaseAt = Number(mine.updatedAt) || _sweepBaseAt;
        const j = await r.json().catch(() => null);
        if (Number.isFinite(Number(j?.revision))) _sweepBaseRev = Number(j.revision);
      } else if (r.status === 409) {
        // Somebody else saved first.  Keep THIS edit recoverable, then adopt the stored copy - without calling the
        // loader that can write (it used to push the stale copy straight back over the refused save).
        const j = await r.json().catch(() => null);
        sweepKeepConflictCopy(mine);
        if (j?.config && typeof j.config === 'object') {
          _adoptSweepCopy(j.config as SweepConfig);
          _sweepBaseRev = Number.isFinite(Number(j.revision)) ? Number(j.revision) : null;
        } else {
          _sweepBaseRev = null;
        }
      }
    } catch { /* offline / backend down — localStorage still holds it */ }
  }, 600);
});

// Keep every open tab and every browser on the NEWEST sweep copy (user
// 2026-09-08: "need to fix this glitch, it keeps happening").  Two
// leaks remained after the edit stamp above:
//   1. a second TAB of the same browser keeps its own in-memory store — the
//      persist middleware writes localStorage but never reads it back — so an
//      edit made there would be stamped "now" and pushed over the study made in
//      the first tab.  The `storage` event is fired in every OTHER tab when the
//      persisted key changes: adopt the newer copy the moment it lands.
//   2. a window that was idle while the study was made elsewhere (another
//      browser, the in-app pane) still holds the copy it booted with: re-read
//      the server when it regains focus, and the load rule (newest wins) does
//      the rest.
const _adoptSweepCopy = (cfg: SweepConfig) => {
  _sweepHydrating = true;
  try {
    useMotorStore.setState({ sweepConfig: cfg });
    _prevSweepConfig = useMotorStore.getState().sweepConfig;
    _sweepMarkSynced(cfg);
  } finally {
    _sweepHydrating = false;
  }
};
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (e: StorageEvent) => {
    if (e.key !== 'motor-config-storage' || !e.newValue) return;
    try {
      const cfg = JSON.parse(e.newValue)?.state?.sweepConfig as SweepConfig | undefined;
      const mine = useMotorStore.getState().sweepConfig;
      if (cfg && (Number(cfg.updatedAt) || 0) > (Number(mine.updatedAt) || 0)) _adoptSweepCopy(cfg);
    } catch { /* a foreign or malformed write — ignore */ }
  });
  let _sweepFocusAt = 0;
  window.addEventListener('focus', () => {
    const now = Date.now();
    if (now - _sweepFocusAt < 2000) return;      // a burst of focus events is one check
    _sweepFocusAt = now;
    void useMotorStore.getState().loadServerSweepConfig();
  });
}

export { useUIStore } from './uiStore';
export type { CompKey } from './uiStore';

// ─── Build timing store (not persisted) ──────────────────────────────────────
interface BuildTimingState {
  mesh3d_s:      number | null;
  mesh_ext_s:    number | null;
  mesh2d_s:      number | null;
  setMesh3dTime:   (s: number) => void;
  setMeshExtTime:  (s: number) => void;
  setMesh2dTime:   (s: number) => void;
}

export const useBuildTimingStore = create<BuildTimingState>()((set) => ({
  mesh3d_s:   null,
  mesh_ext_s: null,
  mesh2d_s:   null,
  setMesh3dTime:  (s) => set({ mesh3d_s: s }),
  setMeshExtTime: (s) => set({ mesh_ext_s: s }),
  setMesh2dTime:  (s) => set({ mesh2d_s: s }),
}));

// Dev affordance: expose the motor store so the Sweep/Optimize flow can be
// driven through the app's OWN actions (same ones the UI buttons call) rather
// than bypassing the frontend. Dev build only.
if (typeof window !== 'undefined' && import.meta.env?.DEV) {
  (window as unknown as { __motorStore?: typeof useMotorStore }).__motorStore = useMotorStore;
}

// P2 (multi-user): feed the live geometry to the fetch interceptor so every
// COMPUTE request carries THIS client's design (?geo=) — stateless per-user
// isolation, no shared global config. See docs/MULTI_USER_PLAN.md.
setGeoGetter(() => {
  try {
    const body = geoOverrideBody(useMotorStore.getState().geometry as Record<string, unknown> | undefined);
    return body ? JSON.stringify(body) : null;      // numbers AND the geometry flags (stator_outer_notches: false must reach the server)
  } catch { return null; }
});

// …and feed the SAME numbers to the stale-stamp checker, so "which machine is
// this result from?" is answered against exactly the geometry that was sent to
// the solver — not against a second reading of the config that can lag it.
setGeoSigGetter(() => geoSignature(
  useMotorStore.getState().geometry as Record<string, unknown> | undefined));
