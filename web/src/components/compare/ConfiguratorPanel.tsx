/**
 * ConfiguratorPanel — the simple tuner ("Configure" tab).
 *
 * Pick a reference motor (a FEM-extracted PASSPORT) and tune only what a
 * plan-1 user is allowed to change — lamination length, turns, wire thickness,
 * the winding connection — plus the operating point (current & speed).
 * Torque / power / voltage / efficiency / mass recompute INSTANTLY from the
 * passport via scaleMotor() — no FEM.  Snapshot configs and compare them.
 *
 * The physics is analytical and FEM-validated (see motorScaling.ts):
 *   length L : T,EMF,iron,magnet,mass ∝ L ; R = R_active·L + R_end
 *   turns  N : T,EMF ∝ N ; R ∝ N
 *   wire   h : area ∝ wire_height → R ∝ 1/h ; Imax ∝ h   (wire_width FIXED)
 *   conn  nP : T,EMF ∝ nP0/nP ; R ∝ (nP0/nP)² ; Imax ∝ nP/nP0
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  Box, Typography, Slider, ToggleButton, ToggleButtonGroup, Button,
  IconButton, Alert, CircularProgress, useMediaQuery, Tooltip,
} from '@mui/material';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import AddIcon from '@mui/icons-material/Add';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import { useMotorStore } from '../../stores/motorStore';
import { useUIStore } from '../../stores/uiStore';
import { TextPromptDialog, type TextPromptState } from '../common/PromptDialogs';
import { HeaderRight } from '../common/PanelHeader';
import { fmt, pctDelta, PANEL, LABEL, MetricTile, LeadCableTile, Tip } from '../common/ResultTiles';
import {
  scaleMotor, maxCurrent, turnsFactor, omitCount, type Passport, type Knobs, type ScaledResult, type PwmVariant,
} from '../../lib/motorScaling';
import {
  EMPTY_REFERENCE, windingConnections, connLabel, fetchCatalogReferencesAnswer, type ReferenceMotor,
} from '../../lib/referencePassports';
import GeometryProjections from './GeometryProjections';
import GreekLabel from './GreekLabel';
import BatteryPanel, { type Battery, defaultBattery } from './BatteryPanel';
import { useAuth } from '../../contexts/AuthContext';
import { referenceOfDefault } from '../../lib/accessUi';
import { readConfigureRefId, writeConfigureRefId, isOwnChoice } from './configureChoice';
import { useLastMotorState } from '../../lib/lastMotor';
import { getStoredUser } from '../../lib/localAuth';
import PerformanceCharts from './PerformanceCharts';
import PropellerLoadChart from './PropellerLoadChart';
import { SHOW_CONFIGURE_CHARTS } from '../../lib/configuratorFlags';
import { coggingDigits, coggingTipText, coggingValue } from '../../lib/coggingTile';
import {
  driveRowTiles, pwmExtraW, pwmMagnetW, lossPartTiles, lossTailTiles, lossDigits, totalLossShown, lossDensityShown, systemEfficiency, motorEfficiency, controllerLossW, lossMapAvailability, pointDisplayGate, tempRowTiles, compactResultTiles, COMPACT_BAR_MAX_PX, type DriveTileSpec, type TempTileSpec,
} from '../../lib/configuratorTiles';
import {
  isPropellerCooled, isRoboticsCooled, hasPropellerCooling, allowedPropellers, effectivePropeller, defaultPropellerFor, readCoolChoice, writeCoolChoice, coolChoiceKey, PROP_CHOICE_LS, DEFAULT_AMBIENT_C,
  seriesAt, currentForTorque, tempLimits, zoneGradient, zoneSamples, modelLabel, vendorLabel,
  type CoolChoice, type PropSeries, type PropSummary,
} from '../../lib/configuratorPropeller';
import { fetchPropellers, fetchSeries, fetchPropellerS1, fetchConfigureLoad, primeSeries, primeS1, seriesCacheKey, s1KnownDrives, noteS1Drives } from '../../lib/propellerApi';
import {
  s1Line, s1BindingKey, s1BoundEnd, s1RangeEndKey, s1DriveRequest, s1CacheKey, s1BoardBuilds, s1BoardBuildKey, s1BoardBuildOfId, s1BoardCoolingKey,
  type S1Binding, type S1BoardBuild, type S1Controller, type S1Result,
} from '../../lib/configuratorPropellerS1';
import { activeDuty } from '../../lib/dutySettings';
import { initialRpmForLoadMode, propellerDutyRpmDefault } from '../../lib/configuratorDutyDefaults';
import { configurePointThermal, configureMotorHeat, type ThermalEstimate } from '../../lib/thermalEstimate';
import { ratedSpeedCap, loadedRatedRpm } from '../../lib/configureRatedCap';
import { s1LoadPoint, s1ThermalAt, type S1ThermalModel } from '../../lib/s1Thermal';
import { anchoredTemperatures, anchorLossRatios, type ThermalAnchorAnswer, type ThermalAnchorRefusal } from '../../lib/thermalAnchor';
import { airH, getCoolingPayload, liqH } from '../thermal/api';
import { configCooling } from '../../lib/configureCooling';
import CoolingControls from '../thermal/CoolingControls';
import ChargePanel from './ChargePanel';
import { canCharge } from '../../lib/generatorCharge';
import { useWireStock } from '../materials/useWireStock';
import {
  batteryFromPack, batteryForMachineConfig, batteryForDisplay, batteryEditKey, readBatteryEditForConfig, writeBatteryEditForConfig, clearBatteryEditForConfig, dropStockEdits, sameBattery, validBatteryNumbers, BATTERY_BY_MACHINE_LS,
} from '../../lib/configuratorBattery';
import { isSizeInStock, nearestStockSizes, formatNearestSizes } from '../../lib/wireStock';
import { listDevices } from '../controller/controllerApi';
import { isRatedPreset, presetKnobs, presetDiff, presetOfBuild, presetMassAnchor, type Preset } from '../../lib/configuratorPresets';
import { buildModePresets, baseModeLabel, matchesMode, presetButtons, type ModePreset } from '../../lib/configuratorModes';
import { seedBase, stampKnobs, readStampedKnobs, restoreMisfit, reconcilePlan, type Misfit } from '../../lib/configureRestore';
import { APPLICATIONS, cleanApplications, coolingForApplication, hasApplicationSwitch, selectedApplication } from '../../lib/applications';
import {
  physicalRanges, narrowRange, availStack, speedLimit, withSpeedCaps, type SpeedLimit, speedRequestAccepted, overflows, lineVoltageWarning,
  readOverrides, writeOverrides, speedLimitNote, propellerCurrentNote, RANGES_LS_V2, WIRE_STEP_MM, DEFAULT_MODULATION,
  sliderCurrentCap, boardMarker, type CurrentCap,
  type KnobKey, type KRange, type Overrides, type PhysRange, type LimitBasis, type BearingSpeed,
} from '../../lib/configuratorLimits';
import {
  fetchConfigureContext, saveLMax, saveRpmMax, catalogIdOf, type ConfigureContext,
} from '../../lib/configureContextApi';
import { ConfigureContextRequestGuard, contextForIdentity } from '../../lib/configureContextRequest';
import { configuratorReferenceTemperatureBasis, configuratorResistanceReferenceTemperature } from '../../lib/configuratorReferenceTemperature';
import { shouldCommitConfigureNumber } from '../../lib/configureNumberInput';
import { catalogCopperBreakdown } from '../../lib/catalogCopperBreakdown';
import { stackCoefficientReferenceOnly } from '../../lib/stackCoefficientBasis.mjs';
import { coldConstantsUnavailableForCard } from '../../lib/coldConstantsGuard.mjs';
import { useTranslation } from 'react-i18next';
import { nsT } from '../../i18n/nsT';
import { slotMouthLimit } from '../../lib/slotMouthFit';
import i18n from '../../i18n';
import {
  usableVariants, variantFacts, readVariantNear, buildTuned, limitProblems, pwmBuildScale, transferPwmReading,
  pwmSplitState, pwmPartsAnchors,
  pickDrive, readDriveChoice, writeDriveChoice, driveText, DRIVE_LS,
  variantDevices, variantCarriers, switchDevice, switchCarrier, resolveVariant, pairKey, carrierLabel,
  type DriveRecord, type DeviceLimits, type VariantReading,
} from '../../lib/configuratorDrive';
import { selectConfigureVariants } from '../../lib/referenceOnlyPassport';
import { resolveConfigureSelectionReference } from '../../lib/resolveConfigureSelectionReference';
import { getDraft, patchDraft, draftIdFromUrl, bestDraftResult, type AgentDraft } from '../../lib/agentDrafts';
import { resolveDraftTarget, modelState, pickReference } from '../../lib/configuratorGuard';
import MyAgentDraftsBlock from './MyAgentDraftsBlock';
import { useConfigureSnapshot } from '../support/useConfigureSnapshot';

const tx = nsT('controller');   // every user-visible string (EN source, ZH mirror — docs/I18N.md)
/** In Chinese the captions keep their unit symbols as written (mm, rpm, ns), not MM / RPM. */
const unitCase = () => (i18n.language?.startsWith('zh') ? { textTransform: 'none' as const } : undefined);
const n0f = (x: number) => String(Number(x.toFixed(0)));

/** The application the user switched to, per machine + configuration (only used when a
 *  configuration lists more than one application). */
const APP_CHOICE_LS = 'configurator.application.v1';
const readAppChoices = (): Record<string, string> => {
  try { return JSON.parse(localStorage.getItem(APP_CHOICE_LS) || '{}') || {}; } catch { return {}; }
};

/** The machine's remembered drive choice (Sine | PWM + variant), laid over
 *  `k`.  Nothing remembered = `k` itself, so Sine stays exactly as it was. */
const withDrive = (k: Knobs, refId: string): Knobs => {
  let raw: string | null = null;
  try { raw = localStorage.getItem(DRIVE_LS); } catch { /* ignore */ }
  const c = readDriveChoice(raw, refId);
  return c ? { ...k, ...c } : k;
};

const baseKnobs = (p: Passport): Knobs => ({
  N: p.N0, L_mm: p.L0_mm, wireH_mm: p.wireH0_mm, nP: p.nP0, I_A: p.I0_A, rpm: p.rpm0,
  // The passport's own split until a machine is loaded — the base point IS the
  // measured machine, so the turns ratio starts at 1 (absent = 1 either way).
  split: p.wire_split0 ?? 1,
  omit: p.wire_omit0 ?? 0,
});

interface SavedConfig {
  id: string;
  name: string;
  refId: string;
  knobs: Knobs;
  result: ScaledResult;
  iMax: number;
  battery?: Battery;   // snapshot of the battery this config was saved with
  /** the preset (die configuration) it was made from, when it had one */
  presetConfig?: string | null;
  /** the propeller it was saved with (id + the label to show), for a propeller-cooled machine */
  propeller?: { id: string; label: string } | null;
  /** the drive (Sine | PWM + device + carrier) it was saved with */
  drive?: DriveRecord;
}

const LS_KEY = 'configurator.configs.v1';
const TH = { px: 1.25, py: 0.7, fontSize: 10, color: 'var(--text-3)', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.03em', whiteSpace: 'nowrap', textAlign: 'right', borderBottom: '1px solid var(--line-soft)', bgcolor: 'var(--panel-2)' } as const;
const TD = { px: 1.25, py: 0.5, fontSize: 12, whiteSpace: 'nowrap', textAlign: 'right', borderBottom: '1px solid var(--app-bg)', fontFamily: 'monospace', color: 'var(--text-1)' } as const;

// The slider RANGES are physical limits now (lib/configuratorLimits.ts, owner
// 2026-10-05); an admin's local edit can only NARROW them, per machine.
const KNOBS_LS  = 'configurator.knobs.v1';

// a small editable range endpoint (the min / max flanking a slider)
const RangeEnd: React.FC<{ value: number; d: number; title: string; name: string; onCommit: (v: number) => void }> = ({ value, d, title, name, onCommit }) => {
  const [t, setT] = React.useState<string | null>(null);
  return (
    <input title={title} aria-label={name} type="number" value={t ?? fmt(value, d)}
      onChange={(e) => setT(e.target.value)}
      onBlur={(e) => { const v = parseFloat(e.target.value); if (Number.isFinite(v)) onCommit(v); setT(null); }}
      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
      style={{ width: 44, flexShrink: 0, background: 'transparent', border: '1px solid #233149', borderRadius: 4, color: 'var(--text-3)', fontSize: 10, fontWeight: 600, fontFamily: 'monospace', textAlign: 'center', padding: '1px 2px' }} />
  );
};

// ── one tunable knob row: label + live value (+ Δ vs reference) + slider ──
const KnobSlider: React.FC<{
  label: string; unit?: string; value: number; base: number;
  min: number; max: number; step: number; d?: number;
  onChange: (v: number) => void; onRangeChange?: (min: number, max: number) => void; warn?: boolean;
  /** small grey caption after the unit — e.g. the peak value of an rms field */
  sub?: string;
  /** what the knob is (hover on the label) */
  tip?: string;
  /** where its maximum comes from — set on the TITLE row, right after the title, in
   *  the title's own style (owner 2026-10-05: no small print); tooltip for details */
  limitNote?: { text: string; tip: string; hand?: boolean };
  /** admin: clear a hand-set maximum (the "default" rule applies again) */
  onClearHand?: () => void;
  /** CSS background of the slider rail: the thermal zones (green below the temperature limits, red beyond) */
  zone?: string | null;
  /** a value derived from something else (the current that the propeller needs): shown, not editable */
  disabled?: boolean;
  /** Keep the numeric request editable while withholding an unavailable derived range. */
  hideRange?: boolean;
  /** a CONTINUOUS limit inside the range (the controller board's current): a tick on the rail and, when the
   *  value is above it, one amber line under the slider - a warning, never a cap and never a block */
  marker?: { at: number; text: string; tip: string; over: boolean };
}> = ({ label, unit, value, base, min, max, step, d = 1, onChange, onRangeChange, warn, sub, tip, limitNote, onClearHand, zone, disabled, hideRange, marker }) => {
  const delta = pctDelta(value, base);
  const [txt, setTxt] = React.useState<string | null>(null);   // non-null while the field is being typed in
  return (
    <Box sx={{ mb: 1.25 }}>
      {/* header: label left · value box centred over the track · limit note flush right.
          Narrow container (< 400 px): the note drops under the row, right-aligned. */}
      <Box sx={{ containerType: 'inline-size', mb: 0.25 }}>
      <Box sx={{
        display: 'grid', alignItems: 'baseline', columnGap: 0.75, rowGap: 0.25,
        gridTemplateColumns: 'minmax(0, 1fr) auto minmax(0, 1fr)',
        gridTemplateAreas: '"label value note"',
        '@container (max-width: 400px)': {
          gridTemplateColumns: 'minmax(0, 1fr) auto',
          gridTemplateAreas: '"label value" "note note"',
        },
      }}>
        <Tip title={tip}>
        <Typography sx={{ ...LABEL, gridArea: 'label', minWidth: 0 }}>
          {label}
        </Typography>
        </Tip>
        <Tip title={limitNote?.tip}>
        <Typography component="div" sx={{ ...LABEL, gridArea: 'note', minWidth: 0, textAlign: 'right' }}>
          {/* in Chinese the caption keeps its unit symbols as written (mm, rpm), not MM / RPM */}
          {limitNote?.text && <Box component="span" sx={unitCase()}>{limitNote.text}</Box>}
          {limitNote?.hand && onClearHand && (
            <Box component="span" onClick={onClearHand} title={tx('configureLimits.clearHandTip')}
              sx={{ ml: 0.75, color: '#60a5fa', cursor: 'pointer', '&:hover': { textDecoration: 'underline' } }}>
              {tx('configureLimits.clearHand')}
            </Box>
          )}
        </Typography>
        </Tip>
        <Box sx={{ gridArea: 'value', display: 'flex', alignItems: 'baseline', gap: 0.75, flexShrink: 0, justifySelf: 'center' }}>
        <input value={txt ?? fmt(value, d)} type="number" step={step} readOnly={disabled}
          aria-label={label}
          onChange={(e) => { setTxt(e.target.value); const v = parseFloat(e.target.value); if (Number.isFinite(v) && v >= min && v <= max) onChange(v); }}
          onBlur={(e) => { if (shouldCommitConfigureNumber(txt !== null, !!disabled)) { const v = parseFloat(e.target.value); if (Number.isFinite(v)) onChange(Math.min(max, Math.max(min, v))); } setTxt(null); }}
          onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
          style={{ width: 66, background: 'transparent', border: '1px solid var(--line)', borderRadius: 4, color: warn ? '#f87171' : 'var(--text-0)', fontSize: 14, fontWeight: 700, fontFamily: 'monospace', textAlign: 'right', padding: '1px 5px' }} />
        {unit ? <Box component="span" sx={{ fontSize: 11, color: 'var(--text-3)' }}>{unit}</Box> : null}
        {sub ? <Box component="span" sx={{ fontSize: 11, color: 'var(--text-3)', fontFamily: 'monospace' }}>{sub}</Box> : null}
        {Math.abs(delta) >= 0.5 && (
          <Typography sx={{ fontSize: 11, color: delta > 0 ? '#60a5fa' : 'var(--text-2)', fontFamily: 'monospace', width: 50, textAlign: 'right' }}>
            {delta > 0 ? '+' : ''}{fmt(delta, 0)}%
          </Typography>
        )}
        </Box>
      </Box>
      </Box>
      {!hideRange && <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
        {onRangeChange && <RangeEnd value={min} d={d} title={tx('configureLimits.rangeMinTip')} name={tx('configureLimits.rangeMin', { label })} onCommit={(v) => onRangeChange(Math.min(v, max - step), max)} />}
        <Slider value={value} min={min} max={max} step={step} aria-label={label} title={marker?.over ? undefined : marker?.text}
          onChange={(_, v) => onChange(v as number)} size="small" disabled={disabled}
          marks={marker && marker.at > min && marker.at < max ? [{ value: marker.at }] : undefined}
          sx={{ flex: 1, color: warn ? '#f87171' : '#3b82f6', py: 0.5, '& .MuiSlider-thumb': { width: 13, height: 13 },
                ...(marker ? { '& .MuiSlider-mark': { width: 3, height: 12, borderRadius: 1, bgcolor: '#f59e0b', opacity: 1, transform: 'translate(-50%, -50%)' } } : {}),
                ...(zone ? { '& .MuiSlider-rail': { background: zone, opacity: 0.9, height: 4 } } : {}) }} />
        {onRangeChange && <RangeEnd value={max} d={d} title={tx('configureLimits.rangeMaxTip')} name={tx('configureLimits.rangeMax', { label })} onCommit={(v) => onRangeChange(min, Math.max(v, min + step))} />}
      </Box>}
      {marker && marker.over && (
        <Tip title={marker.tip}>
        <Typography component="div"
          sx={{ fontSize: 11, color: marker.over ? '#f59e0b' : 'var(--text-3)', fontWeight: marker.over ? 700 : 400, textAlign: 'right', mt: -0.25 }}>
          {marker.text}
        </Typography>
        </Tip>
      )}
    </Box>
  );
};

// The tile itself (MetricTile), the row wrapper and the lead-cable tile live in
// ../common/ResultTiles.tsx — shared with the Electromagnetic tab (owner 2026-10-12).

/** Tooltip of the torque / Kt / Km tiles (owner 2026-09-30): which 3-D factor
 *  they carry — one factor for all of them, so torque and Kt agree. */
const KT_BASIS_TIP = (basis: string) => (basis === '3-D'
  ? tx('configure.ktTip3d')
  : basis === '3-D link'
    ? tx('configure.ktTipLink')
    : basis === '3-D flux'
      ? tx('configure.ktTipFlux')
      : tx('configure.ktTip2d'));

const ConfiguratorPanel: React.FC = () => {
  const { user, enforced, isAdmin, defaultMotor, resolved: authResolved } = useAuth();   // editing the slider ranges is admin-only
  const identity = user?.email?.trim().toLowerCase() ?? null;
  const lastMotor = useLastMotorState();
  const isOrdinaryAccount = !!(enforced && identity && !isAdmin);
  // FEM-characterised catalog motors (fetched from the server); the client bundle carries no
  // built-in machine (public-bundle rule), only the inert EMPTY_REFERENCE stand-in.
  const [catalogRefs, setCatalogRefs] = useState<ReferenceMotor[]>([]);
  // Has the references fetch been ANSWERED (an empty list included)?  Until it has, and
  // until the loaded machine has been matched against the answer, the panel says it is
  // loading — it never shows "no configurator model" for a machine it has not looked up.
  const [refsAnswered, setRefsAnswered] = useState(false);
  const [matchChecked, setMatchChecked] = useState(false);
  // Retry until the catalog answers, and refetch on catalog changes — a
  // single failed fetch (server restart window) left the panel with ONLY the
  // built-in reference forever, so no loaded motor could ever match
  // (user 2026-08-25: "200 mm again").  Same illness as the Motors-tab
  // canWrite freeze, same cure.
  useEffect(() => {
    let dead = false;
    setCatalogRefs([]);
    setRefsAnswered(false);
    setMatchChecked(false);
    const load = () => fetchCatalogReferencesAnswer()
      .then((a) => {
        if (dead) return;
        if (a.ok) { setCatalogRefs(a.refs); setRefsAnswered(true); }
        else setTimeout(load, 3000);              // the server did not answer: still loading
      })
      .catch(() => { if (!dead) setTimeout(load, 3000); });
    load();
    const on = () => load();
    window.addEventListener('family-changed', on);
    return () => { dead = true; window.removeEventListener('family-changed', on); };
  }, [identity]);
  const [liveMatched, setLiveMatched] = useState(false);
  // Signature of the LOADED build — the knobs adopt it whenever it changes
  // (machine loaded / rebuilt), and never while the user is tuning.
  const liveSigRef = React.useRef<string>('');
  const propRpmSeedRef = React.useRef<string>('');
  const propRpmManualEditRef = React.useRef<string>('');
  // "Rated must always work, for any propeller - find rated for each propeller with its cooling air" (owner 2026-10-18):
  // with a propeller as the load, the RATED speed is this propeller's motor continuous (S1) limit, lowered until the
  // page's own thermal verdict is green (owner 2026-10-19: no overheat at all on a loaded preset).  After a rated preset
  // is applied the speed is SET there ('set'); after another preset it is only capped there ('cap').  Held until the
  // user sets a speed himself (setRpm); never carried over to another machine (cleared on every machine switch).
  const clampToS1Ref = React.useRef<'set' | 'cap' | null>(null);
  // true from a rated-preset load until the user picks another propeller / sets a speed / switches machine: the loaded
  // rated point keeps its own speed EXACTLY (owner 2026-10-20: current point == rated on first load)
  const ratedExactRef = React.useRef(false);
  /** The knobs the panel opened with for THIS machine — the "ref" every
   *  percentage is measured against, and what Reset returns to. */
  const [refKnobs, setRefKnobs] = useState<Knobs | null>(null);
  const allRefs = catalogRefs;
  const seedRefId = EMPTY_REFERENCE.id;
  const [refChoice, setRefChoice] = useState(() => ({
    email: identity, id: readConfigureRefId(identity) ?? seedRefId,
  }));
  const refId = refChoice.email === identity ? refChoice.id : (readConfigureRefId(identity) ?? seedRefId);
  const setRefId: React.Dispatch<React.SetStateAction<string>> = (next) => {
    setRefChoice((prev) => {
      const base = prev.email === identity ? prev.id : (readConfigureRefId(identity) ?? seedRefId);
      return { email: identity, id: typeof next === 'function' ? next(base) : next };
    });
  };
  useEffect(() => {
    if (refChoice.email !== identity) {
      setRefChoice({ email: identity, id: readConfigureRefId(identity) ?? seedRefId });
    }
  }, [identity, refChoice.email, seedRefId]);
  useEffect(() => {
    if (refChoice.email === identity) writeConfigureRefId(identity, refChoice.id);
  }, [identity, refChoice]);
  const catId = catalogIdOf(refId);
  const [ctxState, setCtxState] = useState<{ identity: string | null; value: ConfigureContext | null }>(
    { identity: null, value: null },
  );
  const ctx = contextForIdentity(ctxState.identity, identity, ctxState.value);
  const currentContext = ctx?.motor_id === catId ? ctx : null;
  const contextRequestGuard = React.useRef(new ConfigureContextRequestGuard());
  const contextScopeRef = React.useRef({ motorId: catId, identity });
  contextScopeRef.current = { motorId: catId, identity };
  // ── Follow the LOADED machine (user 2026-08-25: loading CIANO28 150_35 new
  //    still showed the 200 mm reference).  On every machine load the catalog
  //    dispatches 'sim-operating-point'; match the live geometry against the
  //    references (names differ between the family catalog and the cards, so
  //    match by the machine itself: slots, poles, OD, magnet height) and
  //    auto-select the matching passport.  No match → keep the current pick.
  const liveGeoRaw = useMotorStore((s) => s.geometry) as Record<string, unknown> | null;
  const restoreMatchesIdentity = lastMotor.email === identity;
  const liveGeo = isOrdinaryAccount
    && (!restoreMatchesIdentity || lastMotor.status !== 'loaded') ? null : liveGeoRaw;
  // DEFAULT MOTOR (owner 2026-10-05): an admin can name the die + configuration
  // Configure opens on for an account.  While that choice is "pinned", the
  // live-geometry auto-match below stays out of the way - the live geometry is the
  // workspace's leftover, not something the user loaded.  The first machine the
  // user LOADS (the 'sim-operating-point' event) unpins it.
  const defaultPinned = React.useRef(false);
  const hadOwnChoice = isOwnChoice(readConfigureRefId(identity))
    || (restoreMatchesIdentity && (lastMotor.status === 'loaded' || lastMotor.status === 'unavailable'));
  useEffect(() => {
    const pick = (fromEvent = false) => {
      const g = useMotorStore.getState().geometry as Record<string, any> | null;
      let savedReference: ReferenceMotor | null = null;
      if (isOrdinaryAccount) {
        if (!restoreMatchesIdentity || lastMotor.status === 'loading' || lastMotor.status === 'idle') {
          if (refsAnswered) setMatchChecked(true);
          setLiveMatched(false);
          return;
        }
        if (lastMotor.status === 'none') {
          if (refsAnswered) setMatchChecked(true);
          setLiveMatched(false);
          return;
        }
        if (lastMotor.status === 'unavailable') {
          if (refsAnswered) setMatchChecked(true);
          setLiveMatched(false);
          return;
        }
        if (lastMotor.status === 'loaded' && lastMotor.selection) {
          if (!refsAnswered) return;
          const savedRef = resolveConfigureSelectionReference(lastMotor.selection, catalogRefs, g);
          if (!savedRef) {
            setMatchChecked(true);
            setLiveMatched(false);
            return;
          }
          savedReference = savedRef;
          setRefId((cur) => cur === savedRef.id ? cur : savedRef.id);
          setMatchChecked(true);
        }
      }
      if (!g) return;
      if (refsAnswered) setMatchChecked(true);   // looked up against the ANSWER, not the seed
      if (fromEvent) defaultPinned.current = false;
      else if (defaultPinned.current) return;
      const near = (a: unknown, b: unknown, tol: number) =>
        Number.isFinite(Number(a)) && Number.isFinite(Number(b))
        && Math.abs(Number(a) - Number(b)) <= tol;
      // Cross-section match FIRST (the stamped lamination) …
      const sameSection = allRefs.filter((r) =>
        Number(r.geo?.numSlots) === Number(g.num_slots)
        && Number(r.geo?.numPoles) === Number(g.num_poles)
        && near(r.geo?.statorOR_mm, Number(g.stator_outer_radius), 0.5)
        && near(r.geo?.magnetHeight_mm, Number(g.magnet_height), 0.3));
      // … then the closest BUILD.  A die can carry many configurations (the
      // CILN28 series: 40 / 160 / 220 mm stacks on one lamination), and they
      // all match the section — picking the first one made Configure scale a
      // 220 mm passport down to a 40 mm machine and every number came out
      // wrong (user 2026-08-26: "I load the motor — I get different data").
      const dist = (r: ReferenceMotor) => {
        const p0 = r.passport;
        const rel = (a: number, b: number) =>
          (a > 0 && b > 0) ? Math.abs(Math.log(a / b)) : 5;
        return rel(p0.L0_mm, Number(g.motor_length))
             + rel(p0.N0, Number(g.num_wires_per_slot))
             + rel(p0.wireH0_mm, Number(g.wire_height));
      };
      // Same build -> closest magnet / outer-radius geometry -> a card that IS a catalogue machine
      // (a legacy duplicate of the geometry has no pack, controller or variants).
      const geoDist = (r: ReferenceMotor) =>
        Math.abs(Number(r.geo?.magnetHeight_mm) - Number(g.magnet_height) || 0)
        + Math.abs(Number(r.geo?.statorOR_mm) - Number(g.stator_outer_radius) || 0);
      const m = savedReference ?? (isOrdinaryAccount ? null : pickReference(sameSection, dist, geoDist));
      setLiveMatched(!!m);
      if (m) setRefId((cur) => (cur === m.id ? cur : m.id));
      // ── Open on the LOADED BUILD, not on the passport's base point ───────
      // (user 2026-08-25: loading CILN28 / G2-L40 showed 45 mm / 12 turns —
      // the passport's calibration point — instead of the machine's own
      // 40 mm / 21 turns.)  The passport calibrates the physics; the knobs
      // must start where the user's machine actually is.  Only re-adopted
      // when the live build CHANGES, so tuning inside the panel is never
      // clobbered.
      const readLS = (k: string, d: number) => {
        try { const v = localStorage.getItem('sim.' + k); return v == null ? d : Number(JSON.parse(v)); }
        catch { return d; }
      };
      const conn = (() => {
        try { return String(JSON.parse(localStorage.getItem('sim.connection') || '""')); }
        catch { return ''; }
      })();
      const live = {
        L_mm: Number(g.motor_length),
        N: Number(g.num_wires_per_slot),
        // STRIPS PER WIRE ROW of the loaded build.  Not a slider: the strips
        // are SERIES turns, so a machine split S ways has S× the turns of the
        // same rows unsplit, and a reference passport measured UNSPLIT (they
        // are matched by cross-section, not by build) would otherwise be scaled
        // with a turns ratio short by exactly S.
        split: Math.max(1, Math.round(Number(g.wire_split) || 1)),
        omit: omitCount(g.wire_omit),
        wireH_mm: Number(g.wire_height),
        nP: (() => {
          const mm = conn.match(/(\d+)\s*P/i);          // "2S-2P" -> 2, "4P" -> 4
          return mm ? Number(mm[1]) : 1;
        })(),
        I_A: readLS('current', NaN),
        rpm: readLS('rpm', NaN),
      };
      const loadedDuty = activeDuty();
      const matchingCtx = ctx?.motor_id === catalogIdOf(savedReference?.id ?? refId) ? ctx : null;
      const buildPreset = matchingCtx?.presets?.length
        ? presetOfBuild(matchingCtx.presets, { N: live.N, L_mm: live.L_mm, wireH_mm: live.wireH_mm, nP: live.nP })
        : null;
      const propRpmDefault = propellerDutyRpmDefault(buildPreset, loadedDuty);
      let propLoadForMotor = false;
      try {
        const rawChoice = localStorage.getItem(PROP_CHOICE_LS);
        const choiceKey = coolChoiceKey(identity, m?.id ?? refId, buildPreset?.config);
        const savedChoice = readCoolChoice(rawChoice, choiceKey);
        // the SAME load rule as `propLoad` below (owner 2026-10-12: one identical Configure
        // template for every motor, differences only from data): the propeller is the load
        // whenever its cooling is ACTIVE — a mixed Robotics/propeller machine included
        // the machine's application gates the propeller first (a robot has none)
        const appCooling = coolingForApplication(matchingCtx?.cooling,
          selectedApplication(buildPreset?.applications?.length ? buildPreset.applications : matchingCtx?.applications));
        const propCoolingActiveHere = isPropellerCooled(appCooling)
          || (hasPropellerCooling(appCooling) && (savedChoice.cooling ?? 'robotics') === 'propeller');
        propLoadForMotor = propCoolingActiveHere && (savedChoice.load ?? 'prop') === 'prop';
      } catch { propLoadForMotor = isPropellerCooled(matchingCtx?.cooling); }
      const useCatalogPropRpm = propLoadForMotor && propRpmDefault.rpm != null && propRpmDefault.rpm > 0;
      const matchedId = m?.id ? (catalogIdOf(m.id) ?? m.id) : refId;
      const propSeedKey = useCatalogPropRpm ? `${matchedId}|${propRpmDefault.key}` : '';
      const sig = `${live.L_mm}|${live.N}|${live.split}|${live.omit}|${live.wireH_mm}|${live.nP}|${live.I_A}|${live.rpm}|${propSeedKey}`;
      if (liveSigRef.current !== sig
          && Number.isFinite(live.L_mm) && Number.isFinite(live.N)) {
        // Only adopt the live build onto a passport that GENUINELY matches its
        // cross-section (m).  Grafting these raw slider values onto some other
        // ref's passport (the previous pick, or the empty stand-in) produced
        // numbers for a machine that does not exist — e.g. one machine's passport
        // computed with another loaded build's turns/current
        // (owner 2026-09-29: "three different motors on one page").  With no
        // match, leave the knobs/ranges alone; the render layer shows the
        // "no configurator model" empty state instead of a wrong-machine result.
        if (m) {
          // The build counts as ADOPTED only once a reference matched it.  Recording it
          // earlier made the references' late arrival a no-op: Configure remounts with the
          // tab and fetches them again, so a machine loaded in Motors was "seen" before any
          // reference existed and the knobs stayed on the previous machine's values.
          liveSigRef.current = sig;
          const adopt = (k0: Knobs): Knobs => ({
            N: live.N || k0.N,
            split: live.split,
            omit: live.omit,
            L_mm: live.L_mm || k0.L_mm,
            wireH_mm: live.wireH_mm || k0.wireH_mm,
            nP: live.nP || k0.nP,
            I_A: Number.isFinite(live.I_A) && live.I_A > 0 ? live.I_A : k0.I_A,
            rpm: initialRpmForLoadMode(propLoadForMotor ? 'prop' : 'manual', live.rpm,
              k0.rpm, useCatalogPropRpm ? propRpmDefault.rpm : null),
          });
          if (useCatalogPropRpm) {
            propRpmSeedRef.current = propSeedKey;
            propRpmManualEditRef.current = '';
          }
          setKnobs((k0) => { const k2 = withDrive(adopt(k0), m.id); setRefKnobs(k2); return k2; });
        }
      }
    };
    const onLoaded = () => pick(true);
    window.addEventListener('sim-operating-point', onLoaded);
    pick();   // also on mount / after the references arrive
    return () => window.removeEventListener('sim-operating-point', onLoaded);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allRefs, refsAnswered, liveGeo, ctx, refId, isOrdinaryAccount,
      restoreMatchesIdentity, lastMotor, identity]);
  // No machine loaded at all: after a short wait say so (instead of loading forever).
  useEffect(() => {
    if (!refsAnswered || liveGeo || matchChecked) return;
    const t = setTimeout(() => setMatchChecked(true), 4000);
    return () => clearTimeout(t);
  }, [refsAnswered, liveGeo, matchChecked]);
  const ref: ReferenceMotor = useMemo(
    () => allRefs.find((r) => r.id === refId) ?? allRefs[0] ?? EMPTY_REFERENCE,
    [refId, allRefs],
  );
  const referenceTemperatureBasis = configuratorReferenceTemperatureBasis(ref.referenceBasis);
  const resistanceReferenceC = configuratorResistanceReferenceTemperature(
    ref.referenceBasis, ref.passport.extraction_rev, ref.passport.R0_temp_C,
  );
  // The server flags the audited cards (reference_basis.required); no card id lives in the bundle.
  const referenceBasisRequired = ref.referenceBasis?.required === true;
  // Exact D85 reference cards fail closed when their audited cold provenance is
  // absent or malformed; otherwise scaleMotor would expose hot passport values
  // as if they were 20 °C constants. Legacy cards retain their prior behavior.
  const coldConstantsUnavailable = coldConstantsUnavailableForCard(referenceBasisRequired, referenceTemperatureBasis);
  const coldBasisLabel = resistanceReferenceC != null
    ? tx('configure.rPhaseAtReferenceTemp', { temp: resistanceReferenceC })
    : tx('configure.rPhaseReferenceUnknown');
  const coldLineBasisLabel = resistanceReferenceC != null
    ? tx('configure.rLineLineAtReferenceTemp', { temp: resistanceReferenceC })
    : tx('configure.rLineLine');
  const p = ref.passport;
  const lossAvailability = lossMapAvailability(p);
  const motorLossesComputed = lossAvailability.complete;
  const [knobs, setKnobs] = useState<Knobs>(() => {
    // the remembered tuning is restored only for the machine it was made on (owner 2026-10-15)
    try { const k = readStampedKnobs<Knobs>(localStorage.getItem(KNOBS_LS), refId); if (k) return k; } catch { /* ignore */ }
    return baseKnobs(p);
  });
  const stackCoefficientsUnavailable = stackCoefficientReferenceOnly(
    referenceBasisRequired, knobs.L_mm, referenceTemperatureBasis,
  );
  // remember the user's tuning across reloads
  useEffect(() => { try { localStorage.setItem(KNOBS_LS, stampKnobs(knobs, refId)); } catch { /* ignore */ } }, [knobs]); // eslint-disable-line react-hooks/exhaustive-deps
  const skipReset = React.useRef(false);
  const lastRefId = React.useRef(refId);
  // reset knobs only when the reference ACTUALLY changes — compare to the last
  // refId (robust to mount + StrictMode double-invoke, which would otherwise wipe
  // the restored tuning) and skip while loading a saved config.
  useEffect(() => {
    if (lastRefId.current === refId) return;   // mount / replay — not a real change
    lastRefId.current = refId;
    // nothing of the previous machine survives: no held rated speed, no propeller seed
    clampToS1Ref.current = null; ratedExactRef.current = false;
    propRpmSeedRef.current = ''; propRpmManualEditRef.current = '';
    if (skipReset.current) { skipReset.current = false; return; }
    // A different machine → its own base point AND its own slider ranges.
    { const kb = withDrive(baseKnobs(ref.passport), refId); setKnobs(kb); setRefKnobs(kb); }
  }, [refId]); // eslint-disable-line react-hooks/exhaustive-deps
  // First paint after the references arrive: if the stored knobs/ranges belong
  // to another machine (they are persisted globally), adopt this one's.
  const rangedFor = React.useRef<string>('');
  useEffect(() => {
    if (!ref || rangedFor.current === refId) return;
    rangedFor.current = refId;
    const p0 = ref.passport;
    const off = (a: number, b: number) => !(b > 0) || Math.abs(a - b) / b > 1.5;
    if (off(knobs.L_mm, p0.L0_mm) || off(knobs.I_A, p0.I0_A)) {
      { const kb = withDrive(baseKnobs(p0), refId); setKnobs(kb); setRefKnobs(kb); }
    }
  }, [refId, ref]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── MCP Stage 3: an AGENT DRAFT as a simplified machine ──────────────────
  // …/?tab=configure&design=d-… (or Motors → Agent drafts → Configure) shows a
  // banner; nothing changes until the engineer clicks Open, and even then only
  // this client-side tuner moves — the server's open machine is not touched.
  const [draft, setDraft] = useState<AgentDraft | null>(null);
  const [draftMsg, setDraftMsg] = useState<string | null>(null);
  const [draftOpen, setDraftOpen] = useState(false);
  const pendingDraft = React.useRef<Knobs | null>(null);
  useEffect(() => {
    const load = (id: string | null) => {
      if (!id) return;
      getDraft(id).then((d) => { setDraft(d); setDraftOpen(false); setDraftMsg(null); })
        .catch(() => setDraftMsg(tx('configure.draftLoadFailed', { id })));
    };
    load(draftIdFromUrl());
    const on = (e: Event) => load((e as CustomEvent<{ id: string }>).detail?.id ?? null);
    window.addEventListener('agent-draft', on);
    return () => window.removeEventListener('agent-draft', on);
  }, []);
  // declared AFTER the reference effects above so it runs after them and wins
  useEffect(() => {
    const k1 = pendingDraft.current;
    if (!k1) return;
    pendingDraft.current = null;
    setKnobs(k1); setRefKnobs(k1);
  }, [refId]); // eslint-disable-line react-hooks/exhaustive-deps
  // The draft's OWN reference card — resolved the same way the backend
  // matched it (starting_point die/config), never substituted for another
  // machine's passport.  A slots/poles mismatch against that card (should
  // never happen, but the guard is cheap) is treated the same as "no card":
  // refuse the model rather than compute with the wrong one.
  const draftTarget = useMemo(() => (
    draft ? resolveDraftTarget(allRefs, draft.reference_motor_id, draft.starting_point) : undefined
  ), [draft, allRefs]);
  const openDraft = () => {
    if (!draft) return;
    setDraftOpen(true);
    if (!draftTarget) {
      // No FEM-characterised passport for THIS draft's own machine — never
      // fall back to whatever reference happened to be selected (owner
      // 2026-09-29: that produced a 200 mm passport's numbers for a 40 mm
      // draft).  The knobs/refId stay untouched; the render layer shows the
      // "no configurator model" empty state instead of any result tiles.
      setDraftMsg(tx('configure.draftNoModel'));
      return;
    }
    const pr = draft.params;
    const base = baseKnobs(draftTarget.passport);
    const n1 = draft.build?.conductors_per_slot;
    const k1: Knobs = {
      ...base, L_mm: pr.stack_mm, I_A: pr.current_a_rms, rpm: pr.speed_rpm,
      nP: pr.parallel_paths ?? base.nP,
      N: n1 && n1 > 0 ? n1 : Math.max(1, Math.round(base.N * (pr.turns_factor || 1))),
    };
    if (draftTarget.id !== refId) {
      pendingDraft.current = k1; skipReset.current = true; setRefId(draftTarget.id);
    } else { setKnobs(k1); setRefKnobs(k1); }
    setDraftMsg(null);
  };
  const saveDraft = async () => {
    if (!draft) return;
    const n0 = draft.build?.base_conductors_per_slot;
    try {
      const d = await patchDraft(draft.design_id, {
        stack_mm: knobs.L_mm, current_a_rms: knobs.I_A, speed_rpm: knobs.rpm,
        parallel_paths: knobs.nP,
        ...(n0 && n0 > 0 ? { turns_factor: knobs.N / n0 } : {}),
      });
      setDraft(d); setDraftMsg(tx('configure.draftSaved'));
    } catch { setDraftMsg(tx('configure.draftSaveFailed')); }
  };
  // The draft's own last FEM run, if it has one (get_design_result's headline,
  // already carried on the draft by GET /api/agent_designs/{id}) — shown
  // beside the scaled tuner numbers, never in place of them.
  const draftHeadline = useMemo(() => (draft ? bestDraftResult(draft) : null), [draft]);

  // ── ONE machine at a time (owner 2026-09-29: "a complete mess — three
  //    different motors on one page").  The reference name, the sliders and
  //    the result tiles must always describe the SAME machine; if the panel
  //    is showing an opened draft, that machine is the draft's; otherwise
  //    it is the currently loaded/open machine.  With no matching passport
  //    for that machine, refuse to compute rather than borrow another
  //    machine's model.
  const mState = modelState({ refsAnswered, matchChecked, draftOpen, hasDraftTarget: !!draftTarget, liveMatched });
  const restorePending = isOrdinaryAccount && (!restoreMatchesIdentity
    || lastMotor.status === 'idle' || lastMotor.status === 'loading');
  const restoreUnavailable = isOrdinaryAccount
    && (lastMotor.status === 'none' || lastMotor.status === 'unavailable');
  const loadingModel = restorePending || mState === 'loading';
  const blocked = restoreUnavailable || mState === 'blocked';
  const blockedLabel = restoreUnavailable
    ? (lastMotor.status === 'unavailable'
      ? tx('configure.savedMotorUnavailable', { selection: lastMotor.selection
        ? `${lastMotor.selection.die} / ${lastMotor.selection.config}` : '' })
      : tx('configure.noSavedMotor'))
    : draftOpen && draft
    ? `${draft.starting_point.die} / ${draft.starting_point.config}`
    : (() => {
        const g = liveGeo as Record<string, unknown> | null;
        const slots = Number(g?.num_slots), poles = Number(g?.num_poles);
        const od = Number(g?.stator_outer_radius) * 2;
        if (!Number.isFinite(slots) || !Number.isFinite(poles)) return tx('configure.loadedMotor');
        return tx('configure.loadedMotorDetail', {
          slots, poles, od: Number.isFinite(od) ? tx('configure.loadedOd', { od: od.toFixed(0) }) : '' });
      })();

  // battery the user runs the motor from (persisted; snapshotted into each saved config)
  const [battery, setBattery] = useState<Battery>(() => defaultBattery());
  const [configs, setConfigs] = useState<SavedConfig[]>(() => {
    try { const r = localStorage.getItem(LS_KEY); const a = r ? JSON.parse(r) : null; return Array.isArray(a) ? a : []; }
    catch { return []; }
  });
  useEffect(() => { try { localStorage.setItem(LS_KEY, JSON.stringify(configs)); } catch { /* ignore */ } }, [configs]);

  // ── PRESETS: the configurations of this machine's die (owner 2026-10-05), read from the
  //    machines themselves by the server; `baseConfig` is the one the knobs are measured against.
  const [baseConfig, setBaseConfig] = useState<string | null>(null);
  // the MODE (rated, peak ...) the base was taken at: presets are configuration x mode
  const [baseMode, setBaseMode] = useState<string | null>(null);
  // a restored state that did not fit its pack was replaced by the reference: say so, once
  const [reconciledKey, setReconciledKey] = useState('');
  // the base of THIS machine was named from the loaded selection (a key is `${refId}|...`)
  const reconciledHere = !!reconciledKey && reconciledKey.startsWith(`${refId}|`);
  const [restoreMisfitNote, setRestoreMisfitNote] = useState<{ what: Misfit[]; line: number; nominal: number | null;
    rpm: number; max: number | null; mode: string; speedBasis?: SpeedLimit['basis'] } | null>(null);
  const [limitMsg, setLimitMsg] = useState<string | null>(null);
  // `ctxDone`: the context has been ANSWERED (or there is none to ask for) — blocks that depend on
  // it (the Thermal block for a die that is not propeller-cooled) wait for it instead of flashing.
  const [ctxDone, setCtxDone] = useState(false);
  const loadCtx = React.useCallback(async () => {
    const request = contextRequestGuard.current.begin({ motorId: catId, identity });
    const next = catId ? await fetchConfigureContext(catId) : null;
    const currentIdentity = getStoredUser()?.email?.trim().toLowerCase() ?? null;
    if (!contextRequestGuard.current.accepts(
      request, contextScopeRef.current, currentIdentity, next?.motor_id ?? null,
    )) return;
    setCtxState({ identity, value: next });
    setCtxDone(true);
  }, [catId, identity]);
  useEffect(() => {
    setCtxState({ identity, value: null }); setCtxDone(false); setLimitMsg(null); setBaseConfig(null); setBaseMode(null);
    void loadCtx();
    return () => contextRequestGuard.current.invalidate();
  }, [loadCtx]);
  // A family save from this or another session refreshes the selected motor's
  // catalog context, but does not apply a new preset or overwrite draft knobs.
  useEffect(() => {
    const refresh = () => { void loadCtx(); };
    window.addEventListener('family-changed', refresh);
    window.addEventListener('family-catalog-refreshed', refresh);
    return () => {
      window.removeEventListener('family-changed', refresh);
      window.removeEventListener('family-catalog-refreshed', refresh);
    };
  }, [loadCtx]);
  const presets: Preset[] = currentContext?.presets ?? [];
  const basePreset: Preset | null = presets.find((x) => x.config === baseConfig) ?? null;
  // THE SPEED CAPS beside the pack's (owner 2026-10-28): the loaded configuration's own bearings (the machine's, when the
  // server states no preset for it) and the maximum an admin set by hand for this motor
  const bearingSpeed: BearingSpeed | null = basePreset?.speed?.bearing ?? currentContext?.speed?.bearing ?? null;
  const handRpm: number | null = currentContext?.limits.rpm_max ?? null;
  // THE MASSES OF THE LOADED BUILD ARE THE SERVER'S (owner 2026-10-19): the loaded configuration's full / active mass anchor
  // the mass model, so the tiles show exactly those at that build and scale from them only when the build moves
  const massPreset = basePreset ?? presetOfBuild(presets, refKnobs ?? baseKnobs(p));
  const massAnchor = useMemo(() => presetMassAnchor(baseKnobs(p), massPreset), [p, massPreset]);
  const pMass = useMemo(() => (massAnchor ? { ...p, mass_anchor: massAnchor } : p), [p, massAnchor]);
  // One button per configuration x mode that has data (lib/configuratorModes); the build is the
  // configuration's, the current and speed are the mode's.
  const modePresets: ModePreset[] = useMemo(() => buildModePresets(presets), [presets]);
  // The base is the configuration whose build the REFERENCE knobs hold, and it follows them
  // (owner 2026-10-15: on reload the context could answer before the loaded L20 build was adopted;
  // the base was then taken from the passport's L12 point and stayed - L12's pack, "changed from
  // L12").  While a loaded machine is still to be adopted (live geometry, no reference knobs yet)
  // nothing is guessed.  A configuration the user CHOSE (a preset button) is never re-derived.
  const explicitKnobsRef = React.useRef<Knobs | null>(null);
  // (the base of a loaded machine is now named by its ONE load - see `startLoad` below)
  // ── DEFAULT MOTOR: open on it when there is no choice of his own yet, and
  //    "Reset to my default" at any time.  The reference is the catalogue card of
  //    the default die + configuration; the configuration's preset then restores
  //    every knob, its battery pack, its propeller and its default drive.
  const defaultRef = useMemo(() => referenceOfDefault(catalogRefs, defaultMotor), [catalogRefs, defaultMotor]);
  const [pendingDefault, setPendingDefault] = useState<string | null>(null);
  const goDefault = React.useCallback(() => {
    if (!defaultRef || !defaultMotor) return;
    defaultPinned.current = true;
    // a deliberately chosen machine, not a leftover live geometry: it needs no match
    setLiveMatched(true); setMatchChecked(true);
    setRefId(defaultRef.id);
    setPendingDefault(defaultMotor.config);
  }, [defaultRef, defaultMotor]);
  const defaultDecided = React.useRef(false);
  const defaultIdentity = React.useRef(identity);
  useEffect(() => {
    if (defaultIdentity.current !== identity) {
      defaultIdentity.current = identity;
      defaultDecided.current = false;
      defaultPinned.current = false;
    }
  }, [identity]);
  useEffect(() => {
    if (defaultDecided.current || !refsAnswered || !authResolved
        || (isOrdinaryAccount && (!restoreMatchesIdentity
          || lastMotor.status === 'idle' || lastMotor.status === 'loading'))) return;
    defaultDecided.current = true;
    if (!hadOwnChoice && defaultRef) goDefault();
  }, [refsAnswered, authResolved, hadOwnChoice, defaultRef, goDefault,
      isOrdinaryAccount, restoreMatchesIdentity, lastMotor.status]);
  // the default motor opens at its rated mode: ONE load of that configuration (startLoad, below)
  useEffect(() => {
    if (!pendingDefault) return;
    setPendingDefault(null);
    startLoad(pendingDefault, null);
  }, [pendingDefault]); // eslint-disable-line react-hooks/exhaustive-deps
  // ── DRIVE: Sine | PWM (owner 2026-10-05) ──────────────────────────────────
  // PWM lists ONLY the drive variants COMPUTED for this machine (the passport's
  // `pwm_variants`: a device at a carrier, already solved) and reads between
  // their computed points; nothing is calculated live here.  Sine is the
  // default and the whole block is inert unless the user picks PWM: with it
  // off `scaleKnobs === knobs`, so every Sine number is the one it always was.
  const variants = useMemo(
    () => usableVariants(selectConfigureVariants(
      ref.referenceOnly === true,
      basePreset?.pwm_variants,
      p.pwm_variants,
    )),
    [p, basePreset, ref.referenceOnly]);
  const driveOn = knobs.drive === 'pwm' && variants.length > 0;
  const variant = driveOn ? (resolveVariant(variants, knobs) ?? null) : null;
  /** is the motor PWM extra split by part on this machine (owner 2026-11-02)?  Machine-level: the tile names never
   *  change when the drive is switched */
  const pwmSplit = useMemo(() => pwmSplitState(variants), [variants]);
  /** the drive choice that names a variant: its id AND its (transistor, frequency) pair */
  const choiceOf = (v: PwmVariant): Partial<Knobs> =>
    ({ drive: 'pwm', drive_variant: v.id, drive_device: v.device, drive_carrier_hz: Number(v.carrier_hz) });
  // scaleMotor() is the SINE model and never sees the drive; `scaleKnobs` stays as
  // the one name the charts and the result use for "the knobs the model reads".
  const scaleKnobs = knobs;
  const result  = useMemo(() => scaleMotor(pMass, scaleKnobs, ref.poles), [pMass, scaleKnobs, ref.poles]);
  const motorLoss_W = motorLossesComputed ? result.P_loss_W : null;
  const copperBreakdown = catalogCopperBreakdown(scaleKnobs.I_A, result.R_ohm, result.P_cu_W);
  const copperBreakdownTip = copperBreakdown
    ? tx('configure.copperLossTip', { dc: fmt(copperBreakdown.dcW, 1), ac: fmt(copperBreakdown.acProximityW, 1) })
    : tx('configure.copperLossTipPlain');
  // The winding must fit ACROSS the slot (owner 2026-10-15: a wire wider than the slot mouth
  // draws the stator with a lobe).  Wire WIDTH is fixed per machine in Configure (only turns and
  // wire thickness are knobs), so there is nothing to clamp here: the line names the limit, and
  // the cross-section shows "infeasible geometry" instead of drawing the broken stator.
  const slotFit = useMemo(() => {
    const l = slotMouthLimit(liveGeoRaw ? { ...liveGeoRaw, num_wires_per_slot: knobs.N } : null);
    return l && !l.feasible ? l : null;
  }, [liveGeoRaw, knobs.N]);

  // ── RANGES = PHYSICAL LIMITS (owner 2026-10-05) ───────────────────────────
  // Per machine, live with the knobs they depend on (lib/configuratorLimits.ts):
  // stack length (hand-set per motor, else the default rule), wire min 0.2 mm,
  // turns = what fits the slot, current = the machine's inverter device, speed
  // = the pack-maximum voltage envelope.  An admin can only NARROW them.
  const readLs = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
  // ── The Battery block follows the MACHINE (owner 2026-10-05: it showed 100 NMC cells /
  //    300–420 V beside a 6S 18–25.2 V machine).  It opens on the pack the machine was
  //    saved with — the same source the slider ranges read (configure_context, else the
  //    passport's own battery) — or on the user's own edit FOR THIS MACHINE; a machine
  //    that names no pack keeps the stock default.
  const contextMatchesMotor = !!catId && !!currentContext;
  const matchingBasePreset = contextMatchesMotor ? basePreset : null;
  const originalConfig = contextMatchesMotor ? currentContext?.cooling?.config : null;
  const batteryEdit = readBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), refId, baseConfig, originalConfig);
  const batteryEditKeyForState = batteryEditKey(refId, baseConfig);
  const machinePack = useMemo(
    () => batteryForMachineConfig(!!matchingBasePreset, matchingBasePreset?.battery,
      contextMatchesMotor ? currentContext?.battery : null, p.battery as never),
    [matchingBasePreset, contextMatchesMotor, currentContext, p.battery]);
  const batterySeeded = React.useRef<string>('');
  // One-time cleanup: an "edit" equal to the stock 100-cell default was never a user's choice
  // (it shadowed the machine's own pack); drop it before anything reads it.
  useEffect(() => {
    try {
      const raw = localStorage.getItem(BATTERY_BY_MACHINE_LS);
      const clean = dropStockEdits(raw);
      if (clean !== raw && clean != null) localStorage.setItem(BATTERY_BY_MACHINE_LS, clean);
      localStorage.removeItem('configurator.battery.v1');      // the pre-presets global battery
    } catch { /* ignore */ }
  }, []);
  useEffect(() => {
    const edit = readBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), refId, baseConfig, originalConfig);
    const want = batteryForDisplay(edit, machinePack);
    const sig = `${batteryEditKeyForState}|${edit ? 'edit' : 'pack'}|${JSON.stringify(want)}`;
    if (batterySeeded.current === sig) return;
    batterySeeded.current = sig;
    setBattery((cur) => (sameBattery(cur, want) ? cur : want));
  }, [refId, baseConfig, originalConfig, batteryEditKeyForState, machinePack]); // eslint-disable-line react-hooks/exhaustive-deps
  /** a change the USER makes — remembered for this machine only */
  const updateBattery = (b: Battery) => {
    setBattery(b);
    try { localStorage.setItem(BATTERY_BY_MACHINE_LS, writeBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), refId, baseConfig, b)); } catch { /* ignore */ }
  };
  const [overrides, setOverrides] = useState<Overrides>(() => readOverrides(readLs(RANGES_LS_V2), refId));
  useEffect(() => { setOverrides(readOverrides(readLs(RANGES_LS_V2), refId)); }, [refId]);
  // THE PACK THE USER SEES in the Battery block — the machine's own, or what the user changed
  // it to — drives everything that depends on the bus: the full-battery speed, the 2S/2P
  // voltage warning, the PWM bus-range check.  A machine with no pack of its own and no edit
  // has no pack to judge by (the stock 100-cell default is not this machine's pack).
  const batteryKnown = machinePack != null || batteryEdit != null;
  const batteryNumbers = validBatteryNumbers(battery);
  const batteryValid = batteryNumbers != null;
  const packWindow = batteryKnown && batteryNumbers
    ? { min: batteryNumbers.cells * batteryNumbers.min, max: batteryNumbers.cells * batteryNumbers.max } : null;
  const packMaxV: number | null = packWindow?.max ?? null;
  const packNomV: number | null = batteryKnown && batteryNumbers ? batteryNumbers.cells * batteryNumbers.nom : null;
  /** back to the pack the machine was saved with (the user's edit for it is dropped) */
  const resetBattery = () => {
    if (!machinePack) return;
    try { localStorage.setItem(BATTERY_BY_MACHINE_LS,
      clearBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), refId, baseConfig, originalConfig)); } catch { /* ignore */ }
    batterySeeded.current = '';
    setBattery(machinePack);
  };
  const modM = currentContext?.modulation.m ?? DEFAULT_MODULATION;
  const speedLim = useMemo(() => {
    const at0 = scaleMotor(p, { ...knobs, rpm: 0 }, ref.poles);
    const at1k = scaleMotor(p, { ...knobs, rpm: 1000 }, ref.poles);
    const model = Number(p.Vload0_peak_V ?? 0) > 0;
    return withSpeedCaps(speedLimit({
      vMax: packMaxV, m: modM, kvRpmPerV: at1k.KV_rpm_per_Vline,
      v0: model ? at0.Vline_peak_V : null, v1000: model ? at1k.Vline_peak_V : null,
      batteryValid,
    }), { bearing: bearingSpeed, handRpm });
  }, [p, knobs, ref.poles, packMaxV, modM, batteryValid, bearingSpeed, handRpm]);
  const sinePointAccepted = batteryValid && speedRequestAccepted(knobs.rpm, speedLim.rpm);
  // The slider's visual scale is a no-load/build envelope.  The physical
  // current-dependent cap remains available through speedLim for validation;
  // using the live current here made the thumb move when only current changed.
  const speedDisplayLim = useMemo(() => {
    const at0 = scaleMotor(p, { ...knobs, I_A: 0, rpm: 0 }, ref.poles);
    const at1k = scaleMotor(p, { ...knobs, I_A: 0, rpm: 1000 }, ref.poles);
    const model = Number(p.Vload0_peak_V ?? 0) > 0;
    return withSpeedCaps(speedLimit({
      vMax: packMaxV, m: modM, kvRpmPerV: at1k.KV_rpm_per_Vline,
      v0: model ? at0.Vline_peak_V : null, v1000: model ? at1k.Vline_peak_V : null,
      batteryValid,
    }), { bearing: bearingSpeed, handRpm });
  }, [p, knobs, ref.poles, packMaxV, modM, batteryValid, bearingSpeed, handRpm]);
  // PHASE-CURRENT MAXIMUM = THE LOWEST MOTOR LIMIT (owner 2026-10-20: 238 A on 85 L15 had nothing to do with the
  // motor or a real board).  Never the transistor's bare drain-current rating, and NOT the controller board's
  // continuous current either (the board is a marker on the slider, `boardMark` below): the lowest of the saved
  // peak duty, the passport's demagnetisation limit and the top of its measured current grid - ampere-turn limits,
  // moved with the live winding - and never under a duty the loaded configuration saved, so a loaded rated / peak
  // mode always sits inside the slider.  lib/configuratorLimits.ts names it for the label.
  const sAtKnobs = (k: Knobs) => turnsFactor(p, k) * (p.nP0 && k.nP ? p.nP0 / k.nP : 1);
  const currentCap: CurrentCap | null = useMemo(() => {
    const ownPreset = presets.find((x) => x.config === originalConfig) ?? basePreset;
    const sOf = (pre: Preset | null | undefined) => sAtKnobs(pre ? presetKnobs(baseKnobs(p), pre) : baseKnobs(p));
    const cc = p.current;
    return sliderCurrentCap({
      duties: basePreset?.duty_points,
      sDuty: sOf(basePreset),
      demag: { A: currentContext?.current?.caps?.demag?.A ?? null, s: sOf(ownPreset) },
      gridTopA: cc && cc.I_A.length >= 2 ? cc.I_A[cc.I_A.length - 1] : null,
      sLive: sAtKnobs(knobs),
    });
  }, [p, knobs, currentContext, presets, originalConfig, basePreset]); // eslint-disable-line react-hooks/exhaustive-deps
  /** the controller board's CONTINUOUS current: the selected PWM variant's, else the machine's own controller.
   *  A marker and a note on the slider, never a cap and never a block (owner 2026-10-20). */
  const SHOW_BOARD_MARK = false;
  const boardMark = useMemo(() => {
    const caps = currentContext?.current?.caps;
    const vLim = variant?.i_board_limit_A?.favourable;
    const board = variant
      ? (typeof vLim === 'number' && vLim > 0 ? { A: vLim, device: variant.device, n: variant.n_parallel ?? 1 } : null)
      : (caps?.board && caps.board.A > 0 ? { A: caps.board.A, device: caps.board.device ?? null, n: caps.board.n_parallel ?? 1 } : null);
    return boardMarker(board, knobs.I_A);
  }, [currentContext, variant, knobs.I_A]);
  const phys = useMemo(() => physicalRanges({
    p, fit: ref.fit, N: knobs.N, wireH_mm: knobs.wireH_mm,
    lMaxMm: currentContext?.limits.L_max_mm ?? null,
    iCap: currentCap,
    speed: speedLim,
  }), [p, ref.fit, knobs.N, knobs.wireH_mm, currentContext, speedLim, currentCap]);
  const displayPhys = useMemo(() => physicalRanges({
    p, fit: ref.fit, N: knobs.N, wireH_mm: knobs.wireH_mm,
    lMaxMm: currentContext?.limits.L_max_mm ?? null,
    iCap: currentCap,
    speed: speedDisplayLim,
  }), [p, ref.fit, knobs.N, knobs.wireH_mm, currentContext, speedDisplayLim, currentCap]);
  const ranges: Record<KnobKey, KRange> = useMemo(() => ({
    L_mm: narrowRange(phys.L_mm, overrides.L_mm), N: narrowRange(phys.N, overrides.N),
    wireH_mm: narrowRange(phys.wireH_mm, overrides.wireH_mm),
    I_A: narrowRange(phys.I_A, overrides.I_A), rpm: narrowRange(displayPhys.rpm, overrides.rpm),
  }), [phys, displayPhys, overrides]);
  /** an admin's local edit: clamped INSIDE the physical range, so it only narrows */
  const setRange = (k: KnobKey) => (min: number, max: number) => {
    const nr = narrowRange(phys[k], { min, max });
    const next: Overrides = { ...overrides, [k]: nr };
    setOverrides(next);
    try { localStorage.setItem(RANGES_LS_V2, writeOverrides(readLs(RANGES_LS_V2), refId, next)); } catch { /* ignore */ }
    setKnobs((s) => ({ ...s, [k]: Math.min(nr.max, Math.max(nr.min, (s as unknown as Record<string, number>)[k])) }));
  };
  /** the stack-length maximum is the one limit an admin SETS (stored with the motor) */
  const setLRange = (min: number, max: number) => {
    if (catId && Math.abs(max - ranges.L_mm.max) > 1e-9 && max > 0) {
      setLimitMsg(null);
      void saveLMax(catId, max).then(loadCtx).catch(() => setLimitMsg(tx('configureLimits.saveFailed')));
      setOverrides((o) => { const rest = { ...o }; delete rest.L_mm; return rest; });
      return;
    }
    setRange('L_mm')(min, max);
  };
  const clearLMax = () => {
    if (!catId) return;
    setLimitMsg(null);
    void saveLMax(catId, null).then(loadCtx).catch(() => setLimitMsg(tx('configureLimits.saveFailed')));
  };
  /** the speed maximum is the second limit an admin SETS (stored with the motor, beside the stack length) */
  const setRpmRange = (min: number, max: number) => {
    if (catId && Math.abs(max - ranges.rpm.max) > 1e-9 && max > 0) {
      setLimitMsg(null);
      void saveRpmMax(catId, max).then(loadCtx).catch(() => setLimitMsg(tx('configureLimits.saveFailed')));
      setOverrides((o) => { const rest = { ...o }; delete rest.rpm; return rest; });
      return;
    }
    setRange('rpm')(min, max);
  };
  const clearRpmMax = () => {
    if (!catId) return;
    setLimitMsg(null);
    void saveRpmMax(catId, null).then(loadCtx).catch(() => setLimitMsg(tx('configureLimits.saveFailed')));
  };
  /** one short line under a slider: where its maximum comes from (+ tooltip) */
  const limitNote = (k: KnobKey): { text: string; tip: string; hand?: boolean } => {
    // the slider's maximum is the display one: when the bearings (or the hand-set speed) bind it, the note names them
    const dispBasis = displayPhys[k].basis;
    const b: LimitBasis = k === 'rpm' && (dispBasis === 'bearing' || dispBasis === 'hand')
      ? dispBasis : (phys as Record<KnobKey, PhysRange>)[k].basis;
    const mx = fmt(ranges[k].max, k === 'wireH_mm' ? 1 : 0);
    if (k === 'L_mm') {
      return b === 'hand'
        ? { text: tx('configureLimits.lHand', { max: mx }), tip: tx('configureLimits.lHandTip'), hand: true }
        : { text: tx('configureLimits.lDefault', { max: mx }), tip: tx('configureLimits.lDefaultTip') };
    }
    if (k === 'N') {
      return { text: tx('configureLimits.nFit', { max: mx }), tip: tx('configureLimits.nFitTip', {
        wire: fmt(knobs.wireH_mm, 1), avail: fmt(availStack(ref.fit), 2) }) };
    }
    if (k === 'wireH_mm') {
      return { text: tx('configureLimits.wireFit', { min: fmt(ranges.wireH_mm.min, 1), max: mx, n: knobs.N }),
               tip: tx('configureLimits.wireFitTip') };
    }
    if (k === 'I_A') {
      switch (b) {
        case 'motor_peak': return { text: tx('configureLimits.iMotorPeak', { max: mx }), tip: tx('configureLimits.iMotorPeakTip') };
        case 'demag': return { text: tx('configureLimits.iDemag', { max: mx }), tip: tx('configureLimits.iDemagTip') };
        case 'duty': return { text: tx('configureLimits.iDuty', { max: mx }), tip: tx('configureLimits.iDutyTip') };
        case 'grid': return { text: tx('configureLimits.iGrid', { max: mx }), tip: tx('configureLimits.iGridTip') };
        default: return { text: '', tip: tx('configureLimits.iNoLimitTip') };
      }
    }
    if (k === 'rpm' && !batteryValid) return { text: tx('configure.invalidPack'), tip: tx('configure.invalidPackTip') };
    const note = speedLimitNote(tx, { basis: b, max: mx, packV: fmt(packMaxV ?? NaN, 1), m: fmt(modM, 2), bearing: bearingSpeed });
    return b === 'hand' ? { ...note, hand: true } : note;
  };
  const above = (v: number, r: KRange) => v > r.max * 1.0005 + 1e-9;
  /** the connection stays free: only a warning when the winding's line voltage exceeds the pack nominal */
  const connWarn = lineVoltageWarning(result.Vline_peak_V, packNomV);
  /** the picked variant's read-only facts, for the Drive TITLE row (+ provenance tooltip) */
  const driveFacts = (() => {
    if (!driveOn || !variant) return { line: '', tip: '' };
    const f = variantFacts(variant);
    const bus = f.bus;
    const busText = !bus ? null
      : bus.min != null && bus.max != null && bus.nom != null
        ? tx('configureDrive.factBusFull', { min: bus.min, max: bus.max, nom: bus.nom })
        : bus.min != null && bus.max != null
          ? tx('configureDrive.factBusRange', { min: bus.min, max: bus.max })
          : bus.nom != null ? tx('configureDrive.factBusNom', { nom: bus.nom }) : null;
    const bits = [
      variant.technology ? String(variant.technology) : null,
      f.deadTime ? tx('configureDrive.factDead', { value: f.deadTime }) : null,
      f.nParallel ? tx('configureDrive.factParallel', { n: f.nParallel }) : null,
      f.modulationKey ? tx(f.modulationKey) : null, busText,
    ].filter(Boolean);
    return {
      line: bits.join(' · '),
      tip: bits.join(' · '),
    };
  })();
  const driveFactsTip = driveFacts.tip || tx('configureDrive.variantTip');
  // "vs ref" compares against THE MACHINE AS LOADED, not against the
  // passport's calibration point (user 2026-08-26: a freshly loaded motor
  // showed −92.7 % with nothing touched — it was being compared to another
  // configuration's base build).  refKnobs is set when a machine is adopted;
  // it falls back to the passport base when nothing is loaded.
  const baseRes = useMemo(() => scaleMotor(pMass, refKnobs ?? baseKnobs(p), ref.poles),
                          [pMass, p, ref.poles, refKnobs]);
  const iMax    = useMemo(() => maxCurrent(p, knobs), [p, knobs]);

  // ── DRIVE, continued: the choice, its reading, the device limits ──────────
  useTranslation('controller');   // re-render on language change; lazy-loads the namespace
  /** change the drive and remember it for THIS machine (like the other knobs,
   *  it also rides in `knobs` → localStorage and the saved configurations) */
  const setDrive = (patch: Partial<Knobs>) => {
    const n: Knobs = { ...knobs, ...patch };
    setKnobs(n);
    try {
      localStorage.setItem(DRIVE_LS, writeDriveChoice(localStorage.getItem(DRIVE_LS), refId, pickDrive(n)));
    } catch { /* ignore */ }
  };
  // The device cards' published limits (a read of the catalogue, not a
  // calculation) — fetched when PWM is on, so a new card needs no UI change.
  const [devLimits, setDevLimits] = useState<Record<string, DeviceLimits>>({});
  // answered (or failed) at least once: a load waits for it, so a device limit never arrives later
  const [devLimitsDone, setDevLimitsDone] = useState(false);
  useEffect(() => {
    if (!driveOn) return;
    let dead = false;
    listDevices().then((r) => {
      if (dead) return;
      const m: Record<string, DeviceLimits> = {};
      for (const d of r.devices) {
        if (!d.error) m[d.part] = { v_dss_V: d.v_dss_V, i_d_100c_A: d.i_d_100c_A, t_j_max_c: d.t_j_max_c };
      }
      setDevLimits(m); setDevLimitsDone(true);
    }).catch(() => { if (!dead) setDevLimitsDone(true); /* limits unknown: only the envelope checks apply */ });
    return () => { dead = true; };
  }, [driveOn]);
  /** the variants were computed for the loaded build; a moved build keeps PWM, carried from it (never a blank page) */
  const driveBuildMoved = driveOn && buildTuned(knobs, refKnobs ?? baseKnobs(p));
  /** PWM asked for on a machine with no computed drive variant at all: Sine is shown, with one note */
  const pwmWithoutVariant = knobs.drive === 'pwm' && variants.length === 0;
  /** the PWM extra loss's factor from the loaded build to the knobs' build (`pwmBuildScale`; 1 = the loaded build) */
  const pwmScale = driveBuildMoved ? pwmBuildScale(refKnobs ?? baseKnobs(p), knobs) : 1;
  const driveRead = useMemo(() => {
    if (!variant) return null;
    const r = readVariantNear(variant, knobs.rpm, knobs.I_A);
    return r.ok && driveBuildMoved ? { ...r, values: transferPwmReading(r.values, pwmScale), exact: false } : r;
  }, [variant, driveBuildMoved, pwmScale, knobs.rpm, knobs.I_A]);
  const driveProblems = useMemo(
    () => (variant && driveRead && driveRead.ok
      ? limitProblems(variant, driveRead.values, knobs.I_A, devLimits[variant.device] ?? null, packWindow)
      : []),
    [variant, driveRead, knobs.I_A, devLimits, packWindow]);
  /** the numbers to show — null whenever anything is refused */
  const drv = batteryValid && speedRequestAccepted(knobs.rpm, speedLim.rpm)
    && driveRead && driveRead.ok && driveProblems.length === 0 ? driveRead.values : null;
  const driveMode: 'sine' | 'pwm' = driveOn ? 'pwm' : 'sine';
  /** One short line per refusal (text + tooltip), in the order they matter. */
  const driveRefusals: { text: string; tip: string }[] = (() => {
    if (!batteryValid) {
      return [{ text: tx('configureDrive.refuseInvalidPack'), tip: tx('configure.invalidPackTip') }];
    }
    if (!speedRequestAccepted(knobs.rpm, speedLim.rpm)) {
      const k = speedLim.basis === 'bearing' ? 'refuseSpeedBearing' : speedLim.basis === 'hand' ? 'refuseSpeedHand' : 'refuseSpeedPack';
      return [{ text: tx(`configure.${k}`, { rpm: fmt(knobs.rpm, 0), max: fmt(speedLim.rpm ?? NaN, 0) }),
        tip: tx(`configure.${k}Tip`, { rpm: fmt(knobs.rpm, 0), max: fmt(speedLim.rpm ?? NaN, 0) }) }];
    }
    if (!driveOn) return motorLossesComputed ? []
      : [{ text: tx('configure.lossNotComputed'), tip: tx('configure.lossNotComputedTip') }];
    if (!variant || !driveRead) {
      return [{ text: tx('configureDrive.refuseMissingPoint'), tip: tx('configureDrive.refuseMissingPointTip') }];
    }
    if (driveRead && !driveRead.ok) {
      const r = driveRead.refusal;
      const env = tx('configureDrive.refuseEnvelopeTip');
      const n0 = (x: number) => String(Number(x.toFixed(0)));
      const n1c = (x: number) => String(Number(x.toFixed(1)));
      return [{
        tip: env,
        text: r.kind === 'speed'
          ? tx('configureDrive.refuseSpeed', { rpm: n0(r.rpm), lo: n0(r.lo), hi: n0(r.hi) })
          : r.kind === 'current'
            ? tx('configureDrive.refuseCurrent', { amps: n1c(r.I), lo: n1c(r.lo), hi: n1c(r.hi) })
            : r.kind === 'gap' ? tx('configureDrive.refuseGap') : tx('configureDrive.refuseNoCoords'),
      }];
    }
    const tip = tx('configureDrive.refuseLimitTip');
    const dev = variant?.device ?? '';
    const n1 = (x: number) => String(Number(x.toFixed(1)));
    const problemRefusals = driveProblems.map((q) => ({
      tip: q.kind === 'bus' ? tx('configureDrive.refuseBusTip') : tip,
      text: q.kind === 'tj'
        ? tx('configureDrive.refuseTj', { tj: n1(q.tj), limit: n0f(q.limit), device: dev })
        : q.kind === 'rating'
          ? tx('configureDrive.refuseRating', { amps: n1(q.amps), limit: n0f(q.limit), device: dev })
          : q.kind === 'vds'
            ? tx('configureDrive.refuseVds', { device: dev, vdss: n0f(q.vdss), bus: n1(q.bus), max: n1(q.max) })
            : tx('configureDrive.refuseBus', { lo: q.lo != null ? n1(q.lo) : '0', hi: q.hi != null ? n1(q.hi) : '∞', pmin: q.packMin != null ? n1(q.packMin) : '0', pmax: q.packMax != null ? n1(q.packMax) : '∞' }),
    }));
    if (problemRefusals.length) return problemRefusals;
    return motorLossesComputed ? []
      : [{ text: tx('configure.lossNotComputed'), tip: tx('configure.lossNotComputedTip') }];
  })();
  const pointGate = pointDisplayGate({
    batteryValid, speedAccepted: speedRequestAccepted(knobs.rpm, speedLim.rpm),
    driveMode, driveAccepted: driveMode === 'sine' || drv != null, motorLossesComputed,
  });
  const pointBlankTip = driveRefusals[0]
    ? driveRefusals[0].text
    : tx('configureDrive.blankMissing');
  /** the EFFICIENCY tile: system (motor + controller), battery -> shaft */
  const sysEff = pointGate.showMotorLosses
    ? systemEfficiency(driveMode, drv, result.P_mech_W, motorLoss_W)
    : { value: null, blank: 'refused' as const };
  /** …and the reference it is coloured against: the same quantity at the reference knobs (PWM reads the
   *  variant there; if that point is not computed the Sine efficiency stands in) */
  const baseSysEff = (() => {
    if (!motorLossesComputed) return null;
    if (driveMode === 'sine' || !variant) return baseRes.efficiency * 100;
    const k0 = refKnobs ?? baseKnobs(p);
    const r0 = readVariantNear(variant, k0.rpm, k0.I_A);
    const e0 = r0.ok ? systemEfficiency('pwm', r0.values, baseRes.P_mech_W, baseRes.P_loss_W).value : null;
    return e0 ?? baseRes.efficiency * 100;
  })();
  /** one tile of the drive-dependent set, from its spec */
  const renderSpec = (t: DriveTileSpec) => {
    // outside the variant's computed points: read at the nearest one (never a refusal of the loaded point)
    const detail = drv && driveRead && driveRead.ok && 'near' in driveRead && driveRead.near
      ? `\n${tx('configureDrive.readNearTip', { rpm: fmt(driveRead.near.rpm, 0), amps: fmt(driveRead.near.I, 1) })}` : '';
    const shown = pointGate.accepted ? t : { ...t, value: null, blank: 'refused' as const };
    // T_j: which device (and how many in parallel) and the limit it is judged against
    const tjLimit = variant ? (devLimits[variant.device]?.t_j_max_c ?? null) : null;
    const baseTip = t.id === 'tj' && variant && tjLimit != null
      ? tx('configureDrive.tjTipDevice', { device: variant.device, n: variant.n_parallel ?? 1, limit: fmt(tjLimit, 0) })
      : tx(shown.tipKey);
    return (
      <MetricTile key={shown.id} label={tx(shown.labelKey)} value={shown.value} unit={shown.unit} d={shown.d}
        base={shown.value ?? 0} goodHi={shown.goodHi}
        absLevel={shown.level} tip={baseTip + detail}
        blankTip={!pointGate.accepted ? pointBlankTip : shown.blank === 'sine' ? tx('configureDrive.blankSine')
          : shown.blank === 'refused' ? pointBlankTip : tx(t.id === 'tj' ? 'configureDrive.tjBlankMissing' : 'configureDrive.blankMissing')} />
    );
  };
  // ── PROPELLER: the load AND the cooling (owner 2026-10-05) ─────────────────────────────────
  // For a die whose only cooling is the propeller's slipstream (`propeller_air` in
  // config/cooling_options.yaml: the Ø40 drone motors) the propeller sets the shaft torque at
  // the speed knob (so the phase current is DERIVED from the passport), and the same rpm sets the
  // air over the housing (so the temperatures follow).  Every propeller number is the backend's
  // (`/api/propellers/{id}/series`); here it is only interpolated.  "Manual load" gives the
  // current back to the engineer.
  // The configuration's APPLICATION decides whether any propeller control exists (owner
  // 2026-10-13): propeller = today's behaviour; robot / aviation / marine = none of the
  // propeller picker, prop-wash cooling, propeller S1 or thrust (stored propeller data stays,
  // hidden).  A configuration listing two applications gets a switch; the first is the default.
  const appList = cleanApplications(basePreset?.applications?.length ? basePreset.applications : currentContext?.applications);
  const appStoreKey = `${refId}|${baseConfig ?? ''}`;
  const [appChoice, setAppChoice] = useState<string | null>(() => readAppChoices()[appStoreKey] ?? null);
  useEffect(() => { setAppChoice(readAppChoices()[appStoreKey] ?? null); }, [appStoreKey]);
  const pickApplication = (v: string) => {
    setAppChoice(v);
    try { localStorage.setItem(APP_CHOICE_LS, JSON.stringify({ ...readAppChoices(), [appStoreKey]: v })); } catch { /* ignore */ }
  };
  const application = selectedApplication(appList, appChoice);
  const effCooling = useMemo(() => coolingForApplication(currentContext?.cooling, application), [currentContext, application]);
  const propellerOnly = isPropellerCooled(effCooling);
  const hasPropellerOption = hasPropellerCooling(effCooling);
  const hasPropellerControls = propellerOnly || hasPropellerOption;
  // A ROBOT application (server restrict_cooling -> [robotics]): still air + radiation + mount, never a typed air speed.
  const roboticsOnly = !hasPropellerControls && isRoboticsCooled(effCooling);
  const [propList, setPropList] = useState<PropSummary[] | null>(null);
  useEffect(() => {
    if (!hasPropellerControls) return;
    let dead = false;
    const go = () => { void fetchPropellers().then((l) => { if (dead) return; if (l) setPropList(l); else setTimeout(go, 3000); }); };
    go();
    return () => { dead = true; };
  }, [hasPropellerControls]);
  const allowedProps = useMemo(() => allowedPropellers(effCooling, propList ?? []), [effCooling, propList]);
  const coolKey = coolChoiceKey(identity, refId, baseConfig);
  const [coolChoice, setCoolChoice] = useState<CoolChoice>(() => {
    try { return readCoolChoice(localStorage.getItem(PROP_CHOICE_LS), coolKey); } catch { return {}; }
  });
  useEffect(() => { setCoolChoice(readCoolChoice(readLs(PROP_CHOICE_LS), coolKey)); }, [coolKey]);
  const updateCool = (patch: CoolChoice) => {
    setCoolChoice((c) => ({ ...c, ...patch }));
    try { localStorage.setItem(PROP_CHOICE_LS, writeCoolChoice(readLs(PROP_CHOICE_LS), coolKey, patch)); } catch { /* ignore */ }
  };
  /** the propeller a configuration opens on (config/cooling_options.yaml `defaults`; else the first with torque data) */
  const propDefaultFor = (config: string | null) => defaultPropellerFor(currentContext?.cooling, config, allowedProps);
  // The user's own pick wins; with none the picker shows the default of the configuration in use.
  const propellerCoolingMode = propellerOnly ? 'propeller' : (coolChoice.cooling ?? 'robotics');
  const propellerCoolingActive = propellerOnly || (hasPropellerOption && propellerCoolingMode === 'propeller');
  const optionalPropellerCooling = hasPropellerOption && !propellerOnly;
  const cooled = propellerCoolingActive;
  const propId = hasPropellerControls ? effectivePropeller(coolChoice, allowedProps, propDefaultFor(baseConfig)) : null;
  const propSummary = cooled ? (allowedProps.find((x) => x.id === propId) ?? null) : null;
  const ambient = coolChoice.ambient ?? DEFAULT_AMBIENT_C;
  // The propeller is the load whenever the propeller cooling is ACTIVE (owner 2026-10-12:
  // one identical Configure template for every motor — differences only from data, never
  // from the die).  In Robotics / still-air mode the load is the engineer's own current.
  const propLoad = propellerCoolingActive && (coolChoice.load ?? 'prop') === 'prop';
  const selectedDuty = activeDuty();
  const dutyPreset = presetOfBuild(currentContext?.presets ?? [], refKnobs ?? baseKnobs(p));
  const propRpmDefault = propellerDutyRpmDefault(dutyPreset, selectedDuty);
  const propRpmSeedKey = dutyPreset && propRpmDefault.rpm != null
    ? `${catId ?? refId}|${propRpmDefault.key}` : '';
  // A plain catalog reference may have no live Geometry event. Once its matching
  // context answers, seed Propeller mode exactly once for that machine/duty.
  // The loaded-geometry path above normally does this first.
  useEffect(() => {
    if (!propellerCoolingActive || !propLoad || !ctxDone || !currentContext || !dutyPreset
        || !propRpmSeedKey || propRpmDefault.rpm == null || propRpmDefault.rpm <= 0
        || propRpmSeedRef.current === propRpmSeedKey) return;
    propRpmSeedRef.current = propRpmSeedKey;
    propRpmManualEditRef.current = '';
    setKnobs((k) => ({ ...k, rpm: propRpmDefault.rpm! }));
    setRefKnobs((k) => ({ ...(k ?? baseKnobs(p)), rpm: propRpmDefault.rpm! }));
  }, [propellerCoolingActive, propLoad, ctxDone, currentContext, dutyPreset, propRpmSeedKey, propRpmDefault.rpm, p]);
  const propRpmReady = !propLoad || !propRpmSeedKey
    || propRpmSeedRef.current === propRpmSeedKey
    || propRpmManualEditRef.current === propRpmSeedKey;
  // the ambient field: typed text, committed after a short pause (one /series request per value)
  const [ambTxt, setAmbTxt] = useState<string | null>(null);
  useEffect(() => {
    if (ambTxt == null) return;
    const v = parseFloat(ambTxt);
    if (!(v >= -60 && v <= 80)) return;
    const t = setTimeout(() => { if (v !== ambient) updateCool({ ambient: v }); }, 400);
    return () => clearTimeout(t);
  }, [ambTxt]); // eslint-disable-line react-hooks/exhaustive-deps
  const housingMm = ref.geo.statorOR_mm * 2;
  // The series is kept WITH the request it answers: an answer for another propeller, ambient or
  // machine is never read (no stale numbers after a switch, no "—" flash while the next one loads).
  // THE thermal model of the loaded configuration (its server S1 model's thermal side, owner 2026-10-19 "one model
  // only"): the temperature tiles, the red line and the rated cap evaluate it for every knob position (lib/s1Thermal.ts).
  // It comes with the configuration's load; null = the machine has none (the lumped estimate stands in, labelled).
  const [thermalModelState, setThermalModelState] = useState<{ key: string; value: S1ThermalModel | null } | null>(null);
  const calModel = thermalModelState && thermalModelState.key === `${catId ?? ''}|${baseConfig ?? ''}` ? thermalModelState.value : null;
  // ... and where no calibrated network applies, the lumped network anchored to the loaded duty's coupled FEM record
  // or its explicit refusal when external heat / arm conductance cannot be represented.
  const [anchorState, setAnchorState] = useState<{ key: string; value: ThermalAnchorAnswer } | null>(null);
  const thermalAnchor = anchorState && anchorState.key === `${catId ?? ''}|${baseConfig ?? ''}|${baseMode ?? ''}` ? anchorState.value : null;
  const anchorRefusal: ThermalAnchorRefusal | null = thermalAnchor && 'status' in thermalAnchor && thermalAnchor.status === 'refused'
    ? thermalAnchor : null;
  // the air over the housing is the model's own (its fitted slipstream factor) - the S1 limit's air
  const seriesFactor = calModel?.slipstream_factor ?? null;
  const seriesKey = pointGate.showBatteryDerived && propellerCoolingActive && propId
    ? seriesCacheKey(propId, ambient, housingMm, seriesFactor) : '';
  const [seriesState, setSeriesState] = useState<{ key: string; value: PropSeries } | null>(null);
  const series = seriesKey && seriesState?.key === seriesKey ? seriesState.value : null;
  useEffect(() => {
    if (!seriesKey || !propId || seriesState?.key === seriesKey) return;
    let dead = false;
    let retry: ReturnType<typeof setTimeout> | null = null;
    const go = () => {
      if (dead) return;
      void fetchSeries(propId, ambient, housingMm, seriesFactor).then((s) => {
        if (dead) return;
        if (s) setSeriesState({ key: seriesKey, value: s }); else retry = setTimeout(go, 3000);
      });
    };
    go();
    return () => { dead = true; if (retry != null) clearTimeout(retry); };
  }, [seriesKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const propPoint = pointGate.showBatteryDerived && propellerCoolingActive && series ? seriesAt(series, knobs.rpm) : null;
  // The continuous (S1) limit with this propeller, from the backend (motor_ai_sim.propeller_s1): the
  // highest speed whose steady winding / magnet temperature stays inside the limits.  It belongs to
  // the configuration's PASSPORT build, so it is not shown once the build knobs move off it.
  const s1Die = currentContext?.cooling?.die ?? null;
  const s1Config = baseConfig ?? currentContext?.cooling?.config ?? null;
  // ... with the drive picked in the Drive block (Sine, or the PWM variant: its controller's continuous
  // current binds) and the pack the Battery block shows (its minimum voltage binds the voltage)
  // ... or for an EXTERNAL ESC (the one on the bench): no board model, its continuous bus current typed
  // (blank = the model's bench ESC)
  const s1Ctrl: S1Controller = 'drive';   // our drive block, no user choice (owner 2026-10-15)
  const s1EscTxt = '';
  const [s1EscDeb, setS1EscDeb] = useState('');
  /** the drive ids the last S1 answer offered (kept when a later request fails: a remembered
   *  two-device build is never retried blindly on a model that carries none) */
  const [s1Drives, setS1Drives] = useState<{ key: string; drives: string[] } | null>(null);
  useEffect(() => {
    const t = setTimeout(() => setS1EscDeb(s1EscTxt), 400);
    return () => clearTimeout(t);
  }, [s1EscTxt]);
  // the drive's BOARD: its cooling class and its build (the two-device builds are the S1 model's
  // estimate variants of the Drive block's device — offered only where the model carries them)
  const s1BaseDrive = driveOn && variant ? String(variant.id) : 'sine';
  const s1ModelKey = `${s1Die}|${s1Config}`;
  const s1Avail = s1Drives && s1Drives.key === s1ModelKey ? s1Drives.drives : null;
  const s1Builds = s1BoardBuilds(s1Avail, s1BaseDrive);
  const s1BuildWanted: S1BoardBuild = 'as_built'   // no user choice (owner 2026-10-15);
  const s1Build: S1BoardBuild = s1Builds.includes(s1BuildWanted) ? s1BuildWanted : 'as_built';
  // the board's cooling class is not asked of the user or the request: the server decides it
  // from the machine (propeller wash where the board is modelled, else the passport's rating)
  const s1Req = s1DriveRequest(s1Ctrl, s1BaseDrive, s1EscDeb, s1Build);
  // A drive the S1 model does not carry (50 L15 has no PWM variant in its S1 model): the S1 limit, the load chart and the
  // rated cap fall back to Sine with one line saying so - never an empty chart (owner 2026-10-19).
  const s1DrivesNow = s1Avail ?? (s1Die && s1Config ? s1KnownDrives(s1Die, s1Config) : null);
  const s1DriveFellBack = !!s1DrivesNow && s1Req.drive !== 'sine' && s1Req.drive !== 'external_esc'
    && !s1DrivesNow.includes(s1Req.drive);
  const s1Drive = s1DriveFellBack ? 'sine' : s1Req.drive;
  const s1PackMin = packWindow?.min ?? null;
  const s1PackMax = packWindow?.max ?? null;
  // The S1 answer is kept WITH the request it answers (like the series): `s1Answered` = this very
  // request has been answered (its value may be null: no S1 model, refused).
  const s1Pack = s1PackMin != null && s1PackMax != null ? { min: s1PackMin, max: s1PackMax } : null;
  const s1Key = pointGate.showBatteryDerived && propellerCoolingActive && propId && s1Die && s1Config
    ? s1CacheKey(propId, s1Die, s1Config, ambient, s1Drive, s1Pack, s1Req.escBusA) : '';
  const [s1State, setS1State] = useState<{ key: string; value: S1Result | null } | null>(null);
  const s1Answered = !!s1Key && s1State?.key === s1Key;
  const s1 = s1Answered ? s1State!.value : null;
  useEffect(() => {
    if (!s1Key || !propId || !s1Die || !s1Config || s1State?.key === s1Key) return;
    let dead = false;
    void fetchPropellerS1(propId, s1Die, s1Config, ambient, s1Drive, s1Pack, s1Req.escBusA).then((r) => {
      if (dead) return;
      const avail = r?.drives_available;
      if (Array.isArray(avail)) setS1Drives({ key: s1ModelKey, drives: avail });
      else if (r == null && s1Die && s1Config) {
        // refused for a drive the model does not carry: the server named the ones it does - fall back to them
        const known = s1KnownDrives(s1Die, s1Config);
        if (known) setS1Drives({ key: s1ModelKey, drives: known });
      }
      setS1State({ key: s1Key, value: r });
    });
    return () => { dead = true; };
  }, [s1Key]); // eslint-disable-line react-hooks/exhaustive-deps
  // the speed the rated point is capped at for this propeller (see clampToS1Ref)
  const s1CapRpm = s1?.limit_motor && s1.limit_motor.rpm != null && !s1.limit_motor.lower_bound && s1.limit_motor.rpm > 0
    ? Math.floor((s1.limit_motor.rpm * 0.99) / 10) * 10 : null;
  const s1Moved = buildTuned(knobs, refKnobs ?? baseKnobs(p));
  const s1Info = pointGate.showBatteryDerived && propellerCoolingActive && !s1Moved ? s1Line(s1, propId, s1Config) : null;
  // The load chart's two vertical lines (owner 2026-10-18): the MOTOR's own continuous limit and the supply's
  // (controller / ESC / pack current) - the controller does not cut the motor's line; a sine drive has one line.
  const s1Motor = s1Info && s1?.limit_motor && s1.limit_motor.rpm != null ? s1.limit_motor : null;
  const s1Supply = s1Info && s1Drive !== 'sine' && s1?.limit_supply && s1.limit_supply.rpm != null ? s1.limit_supply : null;
  // A side that holds all the way to the top of its scan is a BOUND, not "no limit": the chart still draws its line,
  // labelled as such (owner 2026-10-19: «для этого пропеллера нет ограничения S1 на графике»)
  const boundLabel = (key: string, rpm: number | null) => s1 && rpm != null ? tx(key, { rpm: fmt(Math.round(rpm / 10) * 10, 0),
    why: tx(s1RangeEndKey(s1BoundEnd(rpm, s1))) }) : null;
  const s1MotorBound = !!s1Motor && !!s1Motor.lower_bound;
  const s1MotorRpm = s1Motor ? s1Motor.rpm : (s1Info?.kind === 'limit' && !s1?.limit_motor ? s1Info.rpm : null);
  const s1MotorReason = s1Motor && !s1MotorBound ? tx(s1BindingKey(s1Motor.binding as S1Binding)) : null;
  const s1MotorLabel = s1Motor && s1MotorBound ? boundLabel('propLoad.motorBoundLabel', s1Motor.rpm) : null;
  const s1SupplyBound = !!s1Supply && !!s1Supply.lower_bound;
  const s1SupplyReason = s1Supply && !s1SupplyBound
    ? tx(s1BindingKey(s1Supply.binding as S1Binding)) + (s1Supply.binding === 'controller'
      ? (s1Supply.controller_limit_A ? ` ${Number(s1Supply.controller_limit_A).toFixed(1)} A rms`
        : s1Supply.controller_bus_limit_A ? ` ${Number(s1Supply.controller_bus_limit_A).toFixed(1)} A` : '') : '')
    : null;
  const s1SupplyLabel = s1Supply && s1SupplyBound ? boundLabel('propLoad.supplyBoundLabel', s1Supply.rpm) : null;
  const s1Text: { text: string; tip: string } | null = (() => {
    if (!s1Info) return null;
    const prop = propSummary ? modelLabel(propSummary.model) : (propId ?? '');
    // what the number was computed for: the board's cooling class and its build, one clause
    const drv = s1?.drive;
    const bld = s1BoardBuildOfId(drv?.id);
    const boardTxt = `${tx(s1BoardBuildKey(bld))}${bld !== 'as_built' || drv?.board_cooling === 'slipstream' ? ` ${tx('configurePropeller.s1Estimate')}` : ''}`;
    const boardTip = drv && drv.kind !== 'external'
      ? [tx('configurePropeller.s1TipBoard', { cooling: tx(s1BoardCoolingKey(drv.board_cooling)), build: boardTxt })] : [];
    if (s1Info.kind === 'none') {
      return { text: tx('configurePropeller.s1None', { prop, binding: tx(s1Info.bindingKey) }),
               tip: [tx('configurePropeller.s1NoneTip', { ambient: fmt(ambient, 0) }),
                 ...(s1Info.reasonKey ? [tx(s1Info.reasonKey)] : []),
                 ...(s1Info.angleUnverifiedKey ? [tx(s1Info.angleUnverifiedKey)] : []), ...boardTip].join(' ') };
    }
    const L = s1Info.limit;
    const lim = s1?.limits;
    const n0 = (x: number | null | undefined) => (x == null ? '—' : fmt(x, 0));
    const vals = { prop, rpm: fmt(s1Info.rpm, 0), thrust: fmt(s1Info.thrust_kgf, 2), power: fmt(s1Info.shaft_W, 0) };
    return {
      // a scan that ended still passing is a LOWER bound: "≥ N rpm, limit not reached", never "up to"
      text: s1Info.lowerBound
        ? tx('configurePropeller.s1LineLower', { ...vals, reason: tx(s1Info.rangeEndKey ?? 'configurePropeller.s1EndGrid') })
        : tx('configurePropeller.s1Line', { ...vals, binding: tx(s1Info.bindingKey) }),
      tip: [tx('configurePropeller.s1Tip', { rpm: fmt(s1Info.rpm, 0), tw: n0(L.T_winding_C), tm: n0(L.T_magnet_C),
        th: n0(L.T_housing_C), amps: L.current_A == null ? '—' : fmt(L.current_A, 1), air: fmt(L.air_speed_ms, 1),
        pel: n0(s1Info.electrical_W), wl: n0(lim?.winding_C), ml: n0(lim?.magnet_C), ambient: fmt(ambient, 0) }),
        ...(L.cooling && drv ? [tx('configurePropeller.s1TipSystem', {
          factor: L.cooling.slipstream_factor == null ? '—' : fmt(L.cooling.slipstream_factor, 2),
          position: L.cooling.slipstream_position ?? '—',
          drive: drv.kind === 'sine' ? tx('configurePropeller.s1DriveSine') : drv.kind === 'external' ? (drv.name ?? tx('configurePropeller.s1EscExternal')) : drv.id,
          ictl: drv.I_cont_A == null ? '—' : fmt(drv.I_cont_A, 1) })] : []),
        ...boardTip,
        ...(drv?.kind === 'external' ? [tx('configurePropeller.s1TipEsc', {
          ibus: drv.I_bus_cont_A == null ? '—' : fmt(drv.I_bus_cont_A, 0),
          ibat: L.battery_current_A == null ? '—' : fmt(L.battery_current_A, 1) })] : []),
        ...s1Info.flagKeys.map((k) => tx(k))].join(' '),
    };
  })();
  // no visible S1 line (owner 2026-10-15): the continuous-limit sentence and its tip ride in the
  // tooltip of the propeller label / select
  const s1Tail = s1Text ? `
${s1Text.text}` : '';
  const propTip = tx(propLoad ? 'configurePropeller.pickerTip' : 'configurePropeller.coolingPickerTip') + s1Tail;
  const propSelTip = (propSummary && propSummary.power_data === 'estimated'
    ? tx('configurePropeller.estimatedTip')
    : tx(propLoad ? 'configurePropeller.pickerTip' : 'configurePropeller.coolingPickerTip')) + s1Tail;
  /** the torque of the passport at a current — every other knob as given */
  const torqueAtI = (k: Knobs) => (I: number) => scaleMotor(p, { ...k, I_A: I }, ref.poles).T_Nm;
  // THE thermal model applies to the loaded configuration's own build, in the propeller's wash it was fitted to, with a
  // drive it computed (`undefined` = a PWM variant it does not carry).  Anywhere else the lumped estimate stands in.
  // (a PWM variant the model does not carry falls back to its Sine losses, like the S1 limit - s1DriveFellBack)
  const calDriveId: string | null | undefined = driveOn
    ? (variant && calModel?.drives?.[String(variant.id)] ? String(variant.id) : null) : null;
  const calUsable = !!calModel && propellerCoolingActive && calDriveId !== undefined
    && !buildTuned(knobs, refKnobs ?? baseKnobs(p));
  /** The current the propeller's torque needs at `rpm`: with the configuration's model, the SERVER's S1 current (the torque
   *  map at the magnets' own temperature, the coupled fixed point - propeller_s1.load_point); else the passport scaling. */
  const propCurrentAt = (k: Knobs, rpm: number, pt: { torque_Nm: number | null; h_W_m2K: number | null } | null) => {
    if (calUsable && calModel && pt && pt.torque_Nm != null && pt.h_W_m2K != null) {
      const lp = s1LoadPoint(calModel, rpm, pt.torque_Nm, pt.h_W_m2K, ambient, calDriveId ?? null);
      if (lp) return { ok: true as const, I_A: lp.current_A };
    }
    return currentForTorque(pt?.torque_Nm ?? null, torqueAtI({ ...k, rpm }), ranges.I_A.max);
  };
  const propLoadRes = useMemo(
    () => (propLoad && propRpmReady ? propCurrentAt(knobs, knobs.rpm, propPoint) : null),
    [propLoad, propRpmReady, propPoint?.torque_Nm, propPoint?.h_W_m2K, p, ref.poles, knobs.N, knobs.L_mm, knobs.wireH_mm, knobs.nP, knobs.split, knobs.rpm, ranges.I_A.max, // eslint-disable-line react-hooks/exhaustive-deps
      calUsable, calModel, calDriveId, ambient]);
  // the current knob FOLLOWS the propeller (a refusal parks it at the largest current the motor may carry)
  useEffect(() => {
    if (!propLoadRes || (!propLoadRes.ok && propLoadRes.kind === 'no_prop')) return;
    const I = propLoadRes.I_A;
    if (I !== knobs.I_A) setKnobs((k) => ({ ...k, I_A: I }));
  }, [propLoadRes, knobs.I_A]);
  const loadRefused = !!propLoadRes && !propLoadRes.ok && propLoadRes.kind === 'torque';
  const thermalGeom = useMemo(() => ({
    statorOD_mm: ref.geo.statorOR_mm * 2,
    stackLength_mm: knobs.L_mm,
    numSlots: ref.geo.numSlots,
    slotHeight_mm: ref.fit.slotHeight_mm,
    slotWidth_mm: ref.fit.slotWidth_mm,
    insulation_mm: ref.fit.insulation_mm,
    coreThickness_mm: Math.max(0, ref.geo.statorOR_mm - ref.geo.statorIR_mm - ref.fit.slotHeight_mm),
    airGap_mm: Math.max(0, ref.geo.statorIR_mm - ref.geo.rotorOR_mm),
    magnetOD_mm: ref.geo.rotorOR_mm * 2,
  }), [ref, knobs.L_mm]);
  const tLimits = useMemo(() => tempLimits(currentContext?.thermal_limits), [currentContext]);
  /** the RATED winding temperature the server states (the project constant of PR #327; null = none yet: the rated cap
   *  then aims at the class limit as before) */
  const ratedWindingC = (() => {
    const t = currentContext?.thermal_limits;
    const v = Number(t?.rated_winding_C ?? NaN);
    return Number.isFinite(v) && v > 0 ? v : null;
  })();
  const extraLossW = pwmExtraW(driveMode, drv);
  /** iron / copper / magnet as the tiles show them: the sine value, + its PWM part under a split PWM passport */
  const partTile = Object.fromEntries(lossPartTiles(driveMode, drv, { iron: result.P_fe_W, copper: result.P_cu_W, magnet: result.P_mag_W })
    .map((x) => [x.id, x])) as Record<'iron' | 'copper' | 'magnet', ReturnType<typeof lossPartTiles>[number]>;
  /** one tooltip line: "Sine X W + PWM Y W. 2-D FEM at anchor (…), scaled by modulation." (only when a PWM part is shown) */
  const partTip = (x: ReturnType<typeof lossPartTiles>[number]) => (x.pwmW == null || x.sineW == null ? ''
    : ['', [tx('configureDrive.partTip', { sine: fmt(x.sineW, 1), pwm: fmt(x.pwmW, 1) }),
      tx('configureDrive.partBasis', { anchors: pwmPartsAnchors(variant) || '—' })].join(' ')].join('\n'));
  const motorHeatBase = pointGate.showMotorLosses ? { P_cu_W: result.P_cu_W, P_fe_W: result.P_fe_W, P_mag_W: result.P_mag_W,
    stator_W: result.P_loss_stator_W, rotor_W: result.P_loss_rotor_W } : null;
  // the heat tiles put the PWM magnet part on the rotor (the split by part); the thermal verdict keeps the whole
  // extra on the winding (conservative, `judgePoint`)
  const motorHeat = configureMotorHeat(driveMode, pointGate.accepted, motorHeatBase, extraLossW, pwmMagnetW(driveMode, drv));
  // The typed cooling system (air speed or a liquid jacket) of a machine the registry gives no
  // cooling for: `CoolingControls` persists it to localStorage `sim.cool.*` and fires
  // `cooling:changed` — it is not React state, so read it again on that event.
  const [coolTick, setCoolTick] = useState(0);
  useEffect(() => {
    const bump = () => setCoolTick((n) => n + 1);
    window.addEventListener('cooling:changed', bump);
    return () => window.removeEventListener('cooling:changed', bump);
  }, []);
  const coolPayload = useMemo(() => (hasPropellerControls || roboticsOnly ? null : getCoolingPayload()), [coolTick, hasPropellerControls, roboticsOnly]);
  /** The configuration's OWN cooling (its `thermal_defaults:`, 2026-11-03: a jacket-cooled generator showed the page's
   *  typed 8 m/s air and every temperature red).  It replaces the typed cooling wherever no propeller and no robot rule
   *  decides; a configuration that states none keeps the typed cooling exactly as before. */
  const cfgCooling = useMemo(() => (hasPropellerControls || roboticsOnly ? null
    : configCooling(basePreset?.cooling_defaults, (thermalGeom.statorOD_mm || 150) / 1000, airH, liqH)),
  [hasPropellerControls, roboticsOnly, basePreset, thermalGeom]);
  /** The cooling behind the ONE temperature row — the same lumped estimate in every mode: the
   *  propeller's film h at this rpm, still air at the natural-convection floor, the configuration's own
   *  cooling, or the typed air / liquid system.  (It replaces the removed "Estimated temperatures" block,
   *  owner 2026-10-12.)  null = the point cannot be run and nothing may be shown for it. */
  const cooling = useMemo((): { h_Wm2K: number; ambient_C: number; air_speed_ms: number | null; film?: boolean } | null => {
    const D = (thermalGeom.statorOD_mm || 150) / 1000;
    if (propellerCoolingActive) {
      return propPoint && propPoint.h_W_m2K != null && !loadRefused
        ? { h_Wm2K: propPoint.h_W_m2K, ambient_C: ambient, air_speed_ms: propPoint.air_speed_ms ?? null }
        : null;
    }
    if (optionalPropellerCooling || roboticsOnly) return { h_Wm2K: airH(0, D), ambient_C: ambient, air_speed_ms: 0 };   // still air (Robotics)
    if (cfgCooling) return cfgCooling;
    if (coolPayload) {
      const isAir = coolPayload.cooling_mode === 'air';
      return {
        h_Wm2K: isAir ? airH(Number(coolPayload.air_speed_mps) || 0, D) : liqH(Number(coolPayload.flow_lpm) || 0),
        ambient_C: Number(coolPayload.ambient_temp) || 25,
        air_speed_ms: isAir ? Number(coolPayload.air_speed_mps) || 0 : null,
      };
    }
    return null;
  }, [thermalGeom, propellerCoolingActive, optionalPropellerCooling, roboticsOnly, propPoint, loadRefused, ambient, cfgCooling, coolPayload]);
  /** winding / magnet / housing temperatures at the knobs (null while the cooling data is not
   *  here, or while the load is refused — never numbers for a point that cannot be run) */
  /** ONE verdict for a point: the server's thermal model at (rpm, I) when it applies, else the lumped estimate - for the
   *  tiles, the red line, the rail zones and the rated cap alike.  `heat` gates it: a refused point shows nothing. */
  // The ANCHOR applies where the calibrated network does not: the cooling the record was solved in (still air / robotics,
  // or typed air), the configuration's own build.  Its housing film follows the page's film (h / h at the record's air).
  const anchorCoolingMatch = (() => {
    if (!thermalAnchor || 'status' in thermalAnchor) return false;
    const m = thermalAnchor.cooling_mode;
    const stillAir = !propellerCoolingActive && (optionalPropellerCooling || roboticsOnly);
    if (m === 'robotics' || m === 'still') return stillAir;
    if (m === 'air') return !propellerCoolingActive && !stillAir
      && (cfgCooling ? cfgCooling.air_speed_ms != null : coolPayload?.cooling_mode === 'air');
    // a record solved with a stated film (manual h) anchors a configuration that states its film
    if (m === 'manual') return !propellerCoolingActive && !stillAir && !!cfgCooling
      && basePreset?.cooling_defaults?.kind === 'film' && Number(thermalAnchor.h_W_m2K) > 0;
    return false;
  })();
  const anchorUsable = !!thermalAnchor && !anchorRefusal && !calUsable && anchorCoolingMatch && !buildTuned(knobs, refKnobs ?? baseKnobs(p));
  const anchorHRef = thermalAnchor && !anchorRefusal
    && !('status' in thermalAnchor)
    ? (thermalAnchor.cooling_mode === 'manual' && Number(thermalAnchor.h_W_m2K) > 0 ? Number(thermalAnchor.h_W_m2K)
      : airH(thermalAnchor.cooling_mode === 'air' ? thermalAnchor.air_speed_ms : 0, (thermalGeom.statorOD_mm || 150) / 1000)) : 1;
  /** record / page losses at the record's point: the stored point IS the record, the loss model only carries the change */
  const anchorRatios = useMemo(() => {
    if (!anchorUsable || !thermalAnchor || 'status' in thermalAnchor) return null;
    const r = scaleMotor(p, { ...knobs, rpm: thermalAnchor.point.rpm, I_A: thermalAnchor.point.I_A }, ref.poles);
    return anchorLossRatios(thermalAnchor, { P_cu_W: r.P_cu_W, P_rotor_W: r.P_mag_W, P_total_W: r.P_cu_W + r.P_fe_W + r.P_mag_W });
  }, [anchorUsable, thermalAnchor, p, ref.poles, knobs.N, knobs.L_mm, knobs.wireH_mm, knobs.nP, knobs.split]); // eslint-disable-line react-hooks/exhaustive-deps
  const judgePoint = (mode: 'sine' | 'pwm', accepted: boolean, base: Parameters<typeof configurePointThermal>[2],
                      extraW: number | null, cool: { h_Wm2K: number; ambient_C: number } | null,
                      rpm: number, I: number, L_mm: number) => {
    const lumped = configurePointThermal(mode, accepted, base, extraW, cool, { ...thermalGeom, stackLength_mm: L_mm }, tLimits);
    if (anchorRefusal) return { ...lumped, thermal: null, over: false, windingOver: false, magnetOver: false, basis: 'refused' as const };
    if (anchorUsable && thermalAnchor && !('status' in thermalAnchor) && anchorRatios && lumped.heat && cool && base) {
      // the lumped network anchored to the duty's coupled FEM record (the stored point IS the record)
      const a = anchoredTemperatures(thermalAnchor, base.P_cu_W, base.P_mag_W, base.P_cu_W + base.P_fe_W + base.P_mag_W,
        cool.h_Wm2K, anchorHRef, cool.ambient_C, anchorRatios, extraW ?? 0);
      const th: ThermalEstimate = { ...lumped.thermal!, T_housing_C: a.housing, T_winding_C: a.winding, T_magnet_C: a.magnet,
        dT_conv_C: a.housing - cool.ambient_C, dT_winding_C: a.winding - a.housing, dT_magnet_C: a.magnet - a.housing };
      const windingOver = a.winding > tLimits.winding_C, magnetOver = a.magnet > tLimits.magnet_C;
      return { heat: lumped.heat, thermal: th, over: windingOver || magnetOver, windingOver, magnetOver, basis: 'anchor' as const };
    }
    if (!calUsable || !calModel || !lumped.heat || !cool) return { ...lumped, basis: 'lumped' as const };
    const t = s1ThermalAt(calModel, rpm, I, cool.h_Wm2K, cool.ambient_C, calDriveId ?? null);
    if (!t) return { ...lumped, basis: 'lumped' as const };
    const g = calModel.thermal_geom;
    const D = g.statorOD_mm / 1000, L = g.stackLength_mm / 1000;
    const th: ThermalEstimate = {
      P_total_W: t.losses_W.motor_total, A_surface_m2: Math.PI * D * L + 2 * Math.PI * (D / 2) ** 2,
      h_Wm2K: cool.h_Wm2K, ambient_C: cool.ambient_C,
      T_housing_C: t.T_housing_C, T_winding_C: t.T_winding_C, T_magnet_C: t.T_magnet_C,
      dT_conv_C: t.T_housing_C - cool.ambient_C, dT_winding_C: t.T_winding_C - t.T_housing_C,
      dT_magnet_C: t.T_magnet_C - t.T_housing_C,
    };
    const windingOver = t.T_winding_C > tLimits.winding_C, magnetOver = t.T_magnet_C > tLimits.magnet_C;
    return { heat: lumped.heat, thermal: th, over: windingOver || magnetOver, windingOver, magnetOver, basis: 'model' as const };
  };
  // ONE function judges this point AND every speed the rated cap tries (`pointBadAt` below)
  const pointNow = useMemo(() => judgePoint(driveMode, pointGate.accepted, motorHeatBase, extraLossW,
    cooling ? { h_Wm2K: cooling.h_Wm2K, ambient_C: cooling.ambient_C } : null, knobs.rpm, knobs.I_A, knobs.L_mm),
  [driveMode, pointGate.accepted, motorHeatBase?.P_cu_W, motorHeatBase?.P_fe_W, motorHeatBase?.P_mag_W, motorHeatBase?.stator_W, // eslint-disable-line react-hooks/exhaustive-deps
    motorHeatBase?.rotor_W, extraLossW, cooling, thermalGeom, tLimits, calUsable, calModel, calDriveId, knobs.rpm, knobs.I_A, knobs.L_mm,
    anchorUsable, thermalAnchor, anchorRatios, anchorHRef, anchorRefusal]);
  const thermal = pointNow.thermal;
  const verdict = thermal ? { over: pointNow.over, windingOver: pointNow.windingOver, magnetOver: pointNow.magnetOver } : null;
  const overheats = !!verdict?.over;
  /** the ONE red line above the results (fixed height, so it never moves the grid): the propeller's
   *  own refusals first, and — in EVERY cooling mode — one short line when this point overheats */
  const propLine: { text: string; tip: string } | null = (() => {
    if (anchorRefusal) {
      const sourceNames = anchorRefusal.source_names.length ? anchorRefusal.source_names.join(', ')
        : (anchorRefusal.arm_g_w_per_k > 0 ? tx('configurePropeller.anchorExternalSourceUnknown')
          : tx('configurePropeller.anchorExternalNamesUnavailable'));
      const bearingSeat = anchorRefusal.added_heat.some((row) => row.into === 'bearing_cover_front' || row.into === 'bearing_cover_rear');
      return { text: tx('configurePropeller.anchorExternalHeatRefused'),
               tip: tx('configurePropeller.anchorExternalHeatRefusedTip', { sources: sourceNames,
                 seatNote: bearingSeat ? ` ${tx('configurePropeller.bearingSeatHighSide')}` : '' }) };
    }
    if (propellerCoolingActive && loadRefused && propLoadRes && !propLoadRes.ok && propLoadRes.kind === 'torque') {
      return { text: tx('configurePropeller.refuseTorque', { need: fmt(propLoadRes.need_Nm, 3), rpm: fmt(knobs.rpm, 0), have: fmt(propLoadRes.have_Nm, 3), imax: fmt(ranges.I_A.max, 0) }),
               tip: tx('configurePropeller.refuseTorqueTip') };
    }
    if (overheats && verdict) {
      return { text: tx('configurePropeller.overheat'),
               tip: [verdict.windingOver ? tx('configurePropeller.overWinding', { limit: fmt(tLimits.winding_C, 0), basis: tLimits.windingBasis }) : null,
                     verdict.magnetOver ? tx('configurePropeller.overMagnet', { limit: fmt(tLimits.magnet_C, 0) }) : null].filter(Boolean).join(' ') };
    }
    if (propellerCoolingActive && propList && !allowedProps.length) return { text: tx('configurePropeller.noPropeller'), tip: tx('configurePropeller.noPropellerTip') };
    return null;
  })();
  const propBad = !!anchorRefusal || (!!propLine && (loadRefused || overheats));
  const tempTiles = tempRowTiles(
    thermal && cooling ? { T_winding_C: thermal.T_winding_C, T_magnet_C: thermal.T_magnet_C, T_housing_C: thermal.T_housing_C,
      air_speed_ms: cooling.air_speed_ms, h_W_m2K: cooling.h_Wm2K, surface_cm2: thermal.A_surface_m2 * 1e4,
      ambient_C: cooling.ambient_C } : null, tLimits, !!cfgCooling?.film);
  // Narrow screens (< COMPACT_BAR_MAX_PX): the knobs are on top and the numbers they move far below, so a one-line results
  // bar stays pinned to the bottom edge and follows every slider (the full tiles are unchanged on a wide screen).
  const narrow = useMediaQuery(`(max-width:${COMPACT_BAR_MAX_PX - 0.05}px)`);
  /** a phone (lib/narrowLayout NARROW): the drawings go below the results */
  const phone = useMediaQuery('(max-width:767.95px)');
  const compactTiles = compactResultTiles({
    T_Nm: pointGate.accepted ? result.T_Nm : null,
    P_kW: pointGate.accepted ? result.P_mech_W / 1000 : null,
    eff_pct: pointGate.showMotorLosses ? sysEff.value : null,
    temps: pointGate.accepted ? tempTiles : [],
  });
  const renderTemp = (t: TempTileSpec) => (
    <MetricTile key={t.id} label={tx(t.labelKey)} value={t.value} display={t.display} unit={t.unit} d={t.d} base={t.value ?? 0}
      absLevel={t.level} plain width={t.width}
      tip={tx(t.tipKey, { limit: t.limit != null ? fmt(t.limit, 0) : '',
        air: t.air != null ? fmt(t.air, 1) : '—', h: t.h != null ? fmt(t.h, 0) : '—',
        surface: t.surface != null ? fmt(t.surface, 0) : '—' })}
      blankTip={!pointGate.accepted || !pointGate.showMotorLosses ? pointBlankTip
        : tx(loadRefused ? 'configurePropeller.blankRefused' : 'configurePropeller.blankLoading')} />
  );
  /** thermal zones on the knobs: green = continuous below both limits with this propeller, red = beyond.
   *  Recomputed with wire / turns / length / propeller / ambient (a pure function of them). */
  const zones = useMemo(() => {
    if (!propellerCoolingActive || !series || driveOn || !sinePointAccepted || !motorLossesComputed) return { rpm: null as string | null, I: null as string | null };
    const okAt = (rpm: number, I: number): boolean | null => {
      const pt = seriesAt(series, rpm);
      if (!pt || pt.h_W_m2K == null) return null;
      const r = scaleMotor(p, { ...knobs, rpm, I_A: I }, ref.poles);
      const j = judgePoint('sine', true, { P_cu_W: r.P_cu_W, P_fe_W: r.P_fe_W,
        P_mag_W: r.P_mag_W, stator_W: r.P_loss_stator_W, rotor_W: r.P_loss_rotor_W }, 0,
        { h_Wm2K: pt.h_W_m2K, ambient_C: ambient }, rpm, I, knobs.L_mm);
      return j.thermal ? !j.over : null;
    };
    const okRpm = (r: number): boolean | null => {
      if (!propLoad) return okAt(r, knobs.I_A);
      const pt = seriesAt(series, r);
      if (!pt) return null;
      const ld = propCurrentAt(knobs, r, pt);
      return ld.ok ? okAt(r, ld.I_A) : false;
    };
    const samples = zoneSamples(ranges.rpm.min, ranges.rpm.max);
    const rpmOk = samples.map(okRpm);
    const iOk = propLoad ? [] : zoneSamples(ranges.I_A.min, ranges.I_A.max).map((I) => okAt(knobs.rpm, I));
    return { rpm: zoneGradient(rpmOk), I: zoneGradient(iOk) };
  }, [propellerCoolingActive, series, p, ref.poles, thermalGeom, tLimits, ambient, propLoad, driveOn, motorLossesComputed, ranges.rpm.min, ranges.rpm.max, ranges.I_A.min, ranges.I_A.max,
      sinePointAccepted, knobs.N, knobs.L_mm, knobs.wireH_mm, knobs.nP, knobs.split, propLoad ? 0 : knobs.I_A, propLoad ? 0 : knobs.rpm,
      calUsable, calModel]); // eslint-disable-line react-hooks/exhaustive-deps
  /** Would the page refuse this speed or draw the red line at it?  The SAME chain as the tiles - the propeller's current,
   *  the pack's speed limit at that current, the drive reading and its device limits (PWM), the motor heat of that drive
   *  (`configurePointThermal`) in the propeller's wash - only at another speed.  Propeller load only. */
  const pointBadAt = (rpm: number): boolean => {
    if (!series) return false;
    const pt = seriesAt(series, rpm);
    if (!pt) return true;                                     // off the propeller's grid
    const k: Knobs = { ...knobs, rpm };
    const ld = propCurrentAt(knobs, rpm, pt);
    if (!ld.ok) return true;                                  // the motor cannot carry the propeller here
    const kI: Knobs = { ...k, I_A: ld.I_A };
    const r = scaleMotor(p, kI, ref.poles);
    const at0 = scaleMotor(p, { ...kI, rpm: 0 }, ref.poles);
    const at1k = scaleMotor(p, { ...kI, rpm: 1000 }, ref.poles);
    const model = Number(p.Vload0_peak_V ?? 0) > 0;
    const lim = withSpeedCaps(speedLimit({ vMax: packMaxV, m: modM, kvRpmPerV: at1k.KV_rpm_per_Vline,
      v0: model ? at0.Vline_peak_V : null, v1000: model ? at1k.Vline_peak_V : null, batteryValid }),
      { bearing: bearingSpeed, handRpm });
    const speedOk = batteryValid && speedRequestAccepted(rpm, lim.rpm);
    let dr: VariantReading | null = null;
    if (driveOn) {
      if (!variant) return true;
      const read = readVariantNear(variant, rpm, ld.I_A);
      if (!read.ok || limitProblems(variant, read.values, ld.I_A, devLimits[variant.device] ?? null, packWindow).length) return true;
      dr = driveBuildMoved ? transferPwmReading(read.values, pwmScale) : read.values;
    }
    const gate = pointDisplayGate({ batteryValid, speedAccepted: speedOk, driveMode,
      driveAccepted: driveMode === 'sine' || dr != null, motorLossesComputed });
    if (!gate.accepted) return true;
    const j = judgePoint(driveMode, gate.accepted,
      gate.showMotorLosses ? { P_cu_W: r.P_cu_W, P_fe_W: r.P_fe_W, P_mag_W: r.P_mag_W,
        stator_W: r.P_loss_stator_W, rotor_W: r.P_loss_rotor_W } : null,
      pwmExtraW(driveMode, dr),
      pt.h_W_m2K != null ? { h_Wm2K: pt.h_W_m2K, ambient_C: ambient } : null,
      rpm, ld.I_A, kI.L_mm);
    // RATED aims at the rated winding temperature when the server states one (owner 2026-10-19: the continuous point
    // with the coils at 180 °C; the red line stays on the 200 °C class limit) - read from the answer, never typed here
    return j.over || (!!j.thermal && ratedWindingC != null && j.thermal.T_winding_C > ratedWindingC);
  };
  // The RATED speed for this propeller (owner 2026-10-18 "rated must always work - find the real point for each
  // propeller", 2026-10-19 "no overheat at all"): from the server's motor S1 limit (else the preset's own speed), lowered
  // on `pointBadAt` - the very verdict behind the red line, in Sine AND PWM - 1 % inside, a round number.
  const ratedCapStart = s1CapRpm ?? refKnobs?.rpm ?? null;
  const ratedBisectRpm = useMemo(() => {
    if (!propLoad || !series || ratedCapStart == null) return null;
    return ratedSpeedCap(ratedCapStart, pointBadAt, { floor: Math.max(ranges.rpm.min, 0.05 * ratedCapStart) })
      ?? s1CapRpm;
  }, [propLoad, series, ratedCapStart, s1CapRpm, p, ref.poles, thermalGeom, tLimits, ambient, driveOn, variant, driveBuildMoved, pwmScale, // eslint-disable-line react-hooks/exhaustive-deps
      devLimits, packWindow?.min, packWindow?.max, packMaxV, modM, batteryValid, motorLossesComputed, ranges.I_A.max, ranges.rpm.min,
      knobs.N, knobs.L_mm, knobs.wireH_mm, knobs.nP, knobs.split, calUsable, calModel, calDriveId, ratedWindingC]);
  // FIRST LOAD of a rated preset with a server S1 motor answer: the loaded duty's own speed, exactly (no 1 % offset, no
  // rounding, no bisect; the verdict stays the page's own).  No S1 answer -> the bisect above, as before.
  const loadedRated = loadedRatedRpm({
    presetRpm: refKnobs?.rpm,
    s1MotorRpm: s1?.limit_motor?.rpm,
    s1IsBound: !!s1?.limit_motor?.lower_bound,
    fallbackCap: ratedBisectRpm,
  });
  const ratedExact = propLoad && clampToS1Ref.current === 'set' && ratedExactRef.current && loadedRated.exact;
  const ratedCapRpm = ratedExact ? loadedRated.rpm : ratedBisectRpm;
  const staleWarnRef = React.useRef('');
  useEffect(() => {
    if (!ratedExact || !loadedRated.stale) return;
    const key = `${s1Key}|${loadedRated.rpm}|${s1?.limit_motor?.rpm}`;
    if (staleWarnRef.current === key) return;
    staleWarnRef.current = key;
    console.warn(`Configure: the loaded rated speed ${loadedRated.rpm} rpm is above the S1 motor-limit speed `
      + `${s1?.limit_motor?.rpm} rpm by more than 1 % (stale data); keeping the rated speed as loaded`);
  }, [ratedExact, loadedRated.stale, loadedRated.rpm, s1Key, s1?.limit_motor?.rpm]);
  useEffect(() => {
    const how = clampToS1Ref.current;
    // one step, never two: wait for this request's S1 answer before moving the speed at all
    if (!how || ratedCapRpm == null || (s1Key && !s1Answered)) return;
    const to = (v: number) => (how === 'set' ? ratedCapRpm : Math.min(v, ratedCapRpm));
    setKnobs((k) => (k.rpm === to(k.rpm) ? k : { ...k, rpm: to(k.rpm) }));
    setRefKnobs((k) => (k && k.rpm !== to(k.rpm) ? { ...k, rpm: to(k.rpm) } : k));
    // HELD until the user sets a speed himself (setRpm): a fresh S1 answer or a build change re-applies it, so the rated
    // point stays at the propeller's real continuous point
  }, [ratedCapRpm, knobs.rpm, s1Answered]); // eslint-disable-line react-hooks/exhaustive-deps
  /** the speed the held rated clamp wants now (null = nothing held / nothing to apply yet) */
  const clampWants = (() => {
    const how = clampToS1Ref.current;
    if (!how || !propLoad || ratedCapRpm == null) return null;
    return how === 'set' ? ratedCapRpm : Math.min(knobs.rpm, ratedCapRpm);
  })();

  // STRANDS IN HAND multiply the parallel paths for every current split: k
  // wires wound together each carry 1/k of the turn's current.  It is a
  // property of the BUILD (the passport records what it was measured at), not
  // a knob — the N slider stays PHYSICAL wires per slot, which is what the
  // slot-fit limiter below counts.
  const kPar = Math.max(1, Math.round(p.wire_parallel0 ?? 1));
  // STRIPS PER WIRE ROW of the machine being configured — also a property of
  // the BUILD, and also not a knob.  They are SERIES turns, so they multiply
  // the turn count the same way the strands in hand divide it; the N slider
  // stays wire ROWS either way.
  const kSplit = Math.max(1, Math.round(knobs.split ?? p.wire_split0 ?? 1));
  const rowsLabel = (() => {
    const tags = [kPar > 1 ? tx('configureLimits.inHand', { k: kPar }) : '',
                  kSplit > 1 ? tx('configureLimits.stripsInSeries', { k: kSplit }) : ''].filter(Boolean);
    return tags.length ? tx('configureLimits.wireRowsTagged', { tags: tags.join(', ') }) : tx('configureLimits.turnsPerSlot');
  })();
  // Current density in the conductor (A/mm², RMS) = strand current / wire area;
  // strand current = phase current / (parallel paths × strands in hand), wire
  // area = width × height.
  const J_A_mm2 = (knobs.I_A / Math.max(1, knobs.nP * kPar)) / Math.max(1e-6, ref.fit.wireWidth_mm * knobs.wireH_mm);
  const baseJ   = (p.I0_A / Math.max(1, p.nP0 * kPar)) / Math.max(1e-6, ref.fit.wireWidth_mm * p.wireH0_mm);
  // Phase copper section = strand area × parallel paths × strands in hand
  // (matches the FEM card's A_phase, so J = I_phase / A_phase holds on both
  // sides).
  const A_phase_mm2 = ref.fit.wireWidth_mm * knobs.wireH_mm * Math.max(1, knobs.nP * kPar);
  const baseA_phase = ref.fit.wireWidth_mm * p.wireH0_mm * Math.max(1, p.nP0 * kPar);
  // A wire count that no longer divides the strands in hand is not a machine:
  // the coil would need a fraction of a turn.  Flagged where the number is
  // typed, so the user is not told about it three screens later by the solver.
  const badTurns = kPar > 1 && (Math.round(knobs.N) % kPar) !== 0;
  // winding connections are derived from THIS reference's slot count (C = slots/6)
  const conns = useMemo(() => windingConnections(ref.geo.numSlots), [ref.geo.numSlots]);
  useEffect(() => {
    if (conns.length && !conns.some((c) => c.nP === knobs.nP)) setKnobs((s) => ({ ...s, nP: conns[0].nP }));
  }, [conns]); // eslint-disable-line react-hooks/exhaustive-deps
  // The current knob warns on REAL trouble only: a current density the copper
  // cannot survive, or the passport's measured demagnetisation limit.  The old
  // rule ("wire limit" = the passport's own base current scaled) flagged red
  // the moment the user nudged the base point by 1 A — 38 A "exceeding" 38 A
  // (user 2026-08-26).
  const overCurr = J_A_mm2 > 25 || knobs.I_A > iMax * 1.001;
  // Hard slot-fit limiter — mirrors the backend constraint
  // (geometry_constraints._wire_height_max): N rows of (wire_height + radial
  // spacing) must fit between the two insulation layers.  Each slider's max is
  // derived from the OTHER knob's current value, so the winding can never
  // overflow the slot (which would push coils across the air gap).
  const availStack_mm  = availStack(ref.fit);
  const rowPitch_mm    = knobs.wireH_mm + ref.fit.wireSpacingY_mm;   // one wire row + its radial gap
  const stackHeight_mm = knobs.N * rowPitch_mm;
  const overFit   = overflows(ref.fit, knobs.N, knobs.wireH_mm);
  const atLimit   = knobs.N >= ranges.N.max || knobs.wireH_mm >= ranges.wireH_mm.max - 1e-9;
  // Passive stock hint (owner, 2026-09-20): does not restrict the slider —
  // only names the nearest size actually on the shelf. wire_width is FIXED in
  // this tuner (see the module header), so only the thickness knob moves.
  const { data: wireStockData } = useWireStock();
  const stockSizes = wireStockData?.available_sizes ?? [];
  const wireStockNote = stockSizes.length && !isSizeInStock(knobs.wireH_mm, ref.fit.wireWidth_mm, stockSizes)
    ? tx('configureLimits.notInStock', { nearest: formatNearestSizes(nearestStockSizes(knobs.wireH_mm, ref.fit.wireWidth_mm, stockSizes, 2)) })
    : null;
  // The two winding sliders STOP at the slot (user 2026-09-02): turns at the rows
  // that fit the CHOSEN wire, wire at the thickest that fits the CHOSEN turns, so
  // no slider move can make an overflowing combination.  A typed value clamps to
  // the same cap; only a saved configuration or a machine change can still arrive
  // over the limit, and that is what the red line under the sliders is for.
  const turnsSliderMax = ranges.N.max;
  const wireSliderMax  = ranges.wireH_mm.max;

  const set = (k: keyof Knobs) => (v: number) => { setRestoreMisfitNote(null); setKnobs((s) => ({ ...s, [k]: v })); };
  const setRpm = (v: number) => {
    clampToS1Ref.current = null;          // the user's own speed: no longer held at the rated point
    ratedExactRef.current = false;
    setRestoreMisfitNote(null);
    if (propLoad && propRpmSeedKey) propRpmManualEditRef.current = propRpmSeedKey;
    setKnobs((s) => ({ ...s, rpm: v }));
  };
  // Reset goes back to the machine AS LOADED (the same point the deltas are
  // measured from), falling back to the passport base when nothing is loaded.
  // The drive is a choice of the user, not part of the reference design, so
  // Reset leaves it where it is.
  /** Restore EVERYTHING to a real configuration of the die: every knob, its saved pack, its
   *  default drive.  The user's battery edit for this machine is dropped (the pack is the preset's). */
  const applyPreset = (pr: Preset | ModePreset) => {
    clampToS1Ref.current = isRatedPreset(pr) ? 'set' : 'cap';
    ratedExactRef.current = isRatedPreset(pr);
    // a MODE button carries its own point; only a configuration-level preset takes the catalog duty's speed
    const isMode = 'key' in pr && !!pr.duty;
    const catalogPoint = cooled && propLoad ? propellerDutyRpmDefault(pr, activeDuty()) : null;
    const nk0 = presetKnobs(knobs, pr);
    const nk = { ...nk0, rpm: isMode ? nk0.rpm : initialRpmForLoadMode(propLoad ? 'prop' : 'manual', nk0.rpm,
      nk0.rpm, catalogPoint?.rpm ?? null) };
    explicitKnobsRef.current = nk;
    setKnobs(nk); setRefKnobs(nk); setBaseConfig(pr.config);
    setBaseMode(isMode ? (pr as ModePreset).duty : null);
    setRestoreMisfitNote(null);
    if (cooled && propLoad) {
      // the catalog-duty seed must not move the speed of a point that was just loaded
      propRpmSeedRef.current = `${catId ?? refId}|${catalogPoint?.key ?? propellerDutyRpmDefault(pr, null).key}`;
      propRpmManualEditRef.current = '';
    }
    try { localStorage.setItem(DRIVE_LS, writeDriveChoice(localStorage.getItem(DRIVE_LS), refId, pickDrive(nk))); } catch { /* ignore */ }
    const pk = batteryFromPack(pr.battery);
    try { localStorage.setItem(BATTERY_BY_MACHINE_LS,
      clearBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), refId, pr.config, originalConfig)); } catch { /* ignore */ }
    batterySeeded.current = '';
    if (pk) setBattery(pk);
    // the propeller goes back to the one this configuration opens on (the user's pick is dropped) - for the TARGET
    // configuration too: a signed-in account keeps its pick per configuration (coolChoiceKey), and the page reads the
    // target's key once baseConfig moves, so an older pick there made a fresh load read "changed from L20 · rated"
    // (owner 2026-10-19, 40 L20 + 50 L15)
    if (cooled) {
      updateCool({ propId: null });
      const targetKey = coolChoiceKey(identity, refId, pr.config);
      if (targetKey !== coolKey) {
        try { localStorage.setItem(PROP_CHOICE_LS, writeCoolChoice(readLs(PROP_CHOICE_LS), targetKey, { propId: null })); } catch { /* ignore */ }
      }
    }
  };
  // Which mode button the state IS (every knob and the pack equal) — highlighted.  The drive (Sine/PWM, transistor,
  // carrier) is not part of the operating mode, so changing it keeps the highlight (owner 2026-11-02).
  // (with a propeller as the load the current is the propeller's, not a setting)
  const matchedKey = modePresets.find((pr) => matchesMode(presetDiff(pr, knobs, batteryNumbers, batteryFromPack(pr.battery),
    cooled ? { current: propId, wanted: propDefaultFor(pr.config) } : undefined,
    { ignoreCurrent: propLoad, speedCap: propLoad ? ratedCapRpm : null, speedIsCap: isRatedPreset(pr) })))?.key ?? null;
  // the button the state started from - "changed from L12 · rated" names it
  const baseModePreset = modePresets.find((m) => m.config === baseConfig && m.duty === baseMode) ?? null;
  const baseLabel = baseModeLabel(modePresets, baseConfig, baseMode);
  // The drive is a choice of the user, not part of the reference design, so Reset leaves it
  // where it is — unless a preset is the base: then Reset is "reset to preset" and restores all.
  const reset = () => {
    const target = baseModePreset ?? basePreset;
    if (target) { startLoad(target.config, target.duty ?? null); return; }
    setKnobs((s) => ({ ...(refKnobs ?? baseKnobs(p)), ...pickDrive(s) }));
    if (cooled) updateCool({ propId: null });
  };
  /** Has the user moved anything off the reference design? */
  // "Modified": anything off the BASE — the machine as loaded, or the preset last applied (an
  // applied preset becomes the baseline: refKnobs = its knobs and drive, machinePack = its pack).
  // the drive is the (transistor, frequency) pair: two ids of one pair are the same drive
  const driveOf = (k: Knobs | null) => (k?.drive === 'pwm'
    ? (pairKey(resolveVariant(variants, k)) || (k.drive_variant ?? '')) : '');
  // the propeller is part of the configuration: another one than the base's default is a modification
  const propModified = cooled && propId !== effectivePropeller({}, allowedProps, propDefaultFor(baseConfig));
  const modified = driveOf(knobs) !== driveOf(refKnobs)
    || propModified
    || (!!machinePack && !sameBattery(battery, machinePack))
    || (() => {
    const r0 = refKnobs ?? baseKnobs(p);
    // with a propeller as the load the current FOLLOWS the propeller - not a setting that makes the state "changed"
    return ((propLoad ? ['N', 'L_mm', 'wireH_mm', 'nP', 'rpm'] : ['N', 'L_mm', 'wireH_mm', 'nP', 'I_A', 'rpm']) as ('N' | 'L_mm' | 'wireH_mm' | 'nP' | 'I_A' | 'rpm')[])
      .some((kk) => Math.abs(Number(knobs[kk]) - Number(r0[kk]))
                    > 1e-6 * Math.max(1, Math.abs(Number(r0[kk]))));
  })();
  const tuned = modified;
  // The saved cogging torque is the REFERENCE configuration's, in absolute N·m: it is shown only while the loaded machine IS
  // that configuration, unscaled (a longer stack, other turns or wire would show the reference's number as its own).
  const coggingShown = !modified && !!baseConfig && ref.card?.config === baseConfig && coggingValue(ref.cogging) !== null
    ? ref.cogging : null;

  // ── RELOAD / MOTOR LOAD = ONE CONSISTENT STATE (owner 2026-10-15) ──────────────────────────
  // The configuration the account has loaded IS the reference: once its machine's context has
  // answered, the base (configuration + mode) is named from the selection, and a state that holds
  // another build (the sliders or the reference still on a guess from before the machine arrived)
  // is replaced by that configuration's whole preset - its pack, point and drive.  Once per load.
  const loadedSel = restoreMatchesIdentity && lastMotor.status === 'loaded' ? lastMotor.selection : null;
  // ── ONE LOAD, ONE RENDER (owner 2026-10-19: «всегда грузить только одну и правильную»; «сначала полный пересчет на
  //    сервере, а потом грузить уже одну страницу») ─────────────────────────────────────────────────────────────────
  // Every load - the default motor, a preset button, Reset, a machine loaded or reloaded - resolves ONE target
  // (configuration + duty: the one picked, else rated) and asks the server for everything that point depends on in ONE
  // call (GET configure_load: the context, the propeller it opens on, its series and its S1 limit for the preset's drive
  // and pack).  The answer is applied as the configuration's whole preset; the page holds its numbers (a neutral
  // "loading" line, `settling` below) until the point has settled - the propeller's current and the rated speed cap
  // included - and then shows it once.  An answer for an older load or another machine is dropped.
  const loadSeqRef = React.useRef(0);
  const loadAbortRef = React.useRef<AbortController | null>(null);
  useEffect(() => () => { loadAbortRef.current?.abort(); }, []);
  const refIdNowRef = React.useRef(refId);
  refIdNowRef.current = refId;
  const [load, setLoad] = useState<{ seq: number; phase: 'fetching' | 'apply' | 'applied' | 'done';
    config: string; duty: string | null } | null>(null);
  /** the machine (+ loaded build) an automatic load was last made for - one automatic load per machine load */
  const loadedForRef = React.useRef('');
  const machineLoadKey = `${refId}|${liveSigRef.current}`;
  const startLoad = (config: string, duty: string | null) => {
    const seq = ++loadSeqRef.current;
    const forRef = refId;
    loadedForRef.current = machineLoadKey;
    setRestoreMisfitNote(null);
    setLoad({ seq, phase: catId ? 'fetching' : 'apply', config, duty });
    // ONE configure_load in flight: the previous load's request is cancelled, not left to finish (owner 2026-10-19)
    loadAbortRef.current?.abort();
    loadAbortRef.current = null;
    if (!catId) return;                                   // a built-in reference: no server context to ask
    const ctl = new AbortController();
    loadAbortRef.current = ctl;
    void fetchConfigureLoad(catId, { config, duty, ambientC: ambient, housingMm }, ctl.signal).then((a) => {
      if (loadSeqRef.current !== seq || refIdNowRef.current !== forRef) return;   // a newer load / another machine
      if (a && a.context?.motor_id === catalogIdOf(forRef)) {
        setCtxState({ identity, value: a.context }); setCtxDone(true);
        setThermalModelState({ key: `${catalogIdOf(forRef) ?? ''}|${a.config}`, value: a.thermal_model ?? null });
        setAnchorState({ key: `${catalogIdOf(forRef) ?? ''}|${a.config}|${a.duty ?? ''}`, value: a.thermal_anchor ?? null });
        const pr = a.propeller;
        if (pr?.die && Array.isArray(pr.drives_available)) {
          noteS1Drives(pr.die, pr.config, pr.drives_available);
          setS1Drives({ key: `${pr.die}|${pr.config}`, drives: pr.drives_available });
        }
        if (pr?.series) {
          const f = pr.slipstream_factor ?? null;
          primeSeries(pr.id, pr.ambient_c, pr.housing_d_mm ?? housingMm, f, pr.series);
          setSeriesState({ key: seriesCacheKey(pr.id, pr.ambient_c, pr.housing_d_mm ?? housingMm, f), value: pr.series });
        }
        if (pr && pr.die) {
          // a refused S1 (no model for this configuration) is an answer too: null, exactly as the page's own request gives
          if (pr.s1) primeS1(pr.id, pr.die, pr.config, pr.ambient_c, pr.drive, pr.pack, pr.s1);
          setS1State({ key: s1CacheKey(pr.id, pr.die, pr.config, pr.ambient_c, pr.drive, pr.pack, null), value: pr.s1 ?? null });
        }
        setLoad((l) => (l && l.seq === seq ? { ...l, phase: 'apply', config: a.config, duty: a.duty } : l));
      } else {
        // the server could not answer: the page's own context and requests take over (still one visible step)
        setLoad((l) => (l && l.seq === seq ? { ...l, phase: 'apply' } : l));
      }
    });
  };
  // the answer is applied once the context it brought is the one this render reads (fresh closures, right presets)
  useEffect(() => {
    if (!load || load.phase !== 'apply' || (catId && !currentContext)) return;
    const mps = modePresets;
    const pr = mps.find((m) => m.config === load.config && load.duty != null && m.duty === load.duty)
      ?? mps.find((m) => m.config === load.config)
      ?? presets.find((x) => x.config === load.config) ?? null;
    if (pr) applyPreset(pr);
    setLoad((l) => (l && l.seq === load.seq ? { ...l, phase: 'applied' } : l));
  }, [load, currentContext, modePresets]); // eslint-disable-line react-hooks/exhaustive-deps
  // The loaded selection (an ordinary account's restored machine) IS the target: its configuration and duty.
  const reconcileKey = loadedSel ? `${refId}|${loadedSel.die}|${loadedSel.config}|${loadedSel.duty ?? ''}` : '';
  const reconcileDue = !!loadedSel && !draftOpen && ctxDone && !!currentContext && modePresets.length > 0
    && reconciledKey !== reconcileKey && !!reconcilePlan(modePresets, loadedSel, knobs, refKnobs);
  useEffect(() => {
    if (!reconcileDue || !loadedSel) return;
    const plan = reconcilePlan(modePresets, loadedSel, knobs, refKnobs);
    if (!plan) return;                       // the selection names no configuration of this machine
    setReconciledKey(reconcileKey);
    startLoad(plan.preset.config, plan.preset.duty || null);
  }, [reconcileDue, reconcileKey]); // eslint-disable-line react-hooks/exhaustive-deps
  // Any other machine load (the live machine of an admin, a reload, a switch): the configuration whose BUILD it is, at
  // the loaded duty when it is one of that configuration's modes, else rated.  A build no configuration has (a user's own
  // machine) keeps its adopted knobs.
  const autoLoad = (() => {
    // only once the machine is decided (the references answered and the loaded machine matched): a load fired for the
    // restored machine a moment before the real one arrives is a wasted request (owner 2026-10-19: 40 loaded during 50)
    if (!refsAnswered || !matchChecked) return null;
    if (!presets.length || !currentContext || draftOpen || loadedSel || isOrdinaryAccount || pendingDefault != null
        || (load && load.phase !== 'done') || loadedForRef.current === machineLoadKey) return null;
    const k0 = refKnobs ?? (liveGeo ? null : baseKnobs(p));
    if (!k0) return null;
    return seedBase(presets, k0, activeDuty());
  })();
  useEffect(() => {
    if (!autoLoad) return;
    startLoad(autoLoad.config, autoLoad.mode);
  }, [autoLoad?.config, autoLoad?.mode, machineLoadKey]); // eslint-disable-line react-hooks/exhaustive-deps
  /** this machine's context is still to answer (a context of the PREVIOUS machine does not count) */
  const ctxPendingNow = !!catId && (!ctxDone || (!!ctx && ctx.motor_id !== catId));
  /** The loaded point has SETTLED: everything it depends on has answered and the knobs hold their final values. */
  const pointSettled = !ctxPendingNow
    && (!driveOn || devLimitsDone)
    && (!hasPropellerControls || propList != null)
    && (!propLoad || (
      (!propellerCoolingActive || !propId || !!series)
      && (!s1Key || s1Answered)
      && propRpmReady
      && (!propLoadRes || !('I_A' in propLoadRes) || Math.abs(propLoadRes.I_A - knobs.I_A) < 1e-3)
      && (clampWants == null || Math.abs(clampWants - knobs.rpm) < 1e-6)));
  useEffect(() => {
    if (load?.phase === 'applied' && pointSettled) setLoad((l) => (l && l.seq === load.seq ? { ...l, phase: 'done' } : l));
  }, [load, pointSettled]);
  /** Hold the numbers (one neutral loading line) while a load is in flight or due - never intermediate values. */
  const settlingNow = pendingDefault != null || reconcileDue || !!autoLoad
    || (!!load && load.phase !== 'done') || ctxPendingNow;
  // ... but never for ever: a part that does not answer (a server restart) lets the page show what it has
  const [settleTimedOut, setSettleTimedOut] = useState(false);
  useEffect(() => {
    if (!settlingNow) { setSettleTimedOut(false); return; }
    const t = setTimeout(() => setSettleTimedOut(true), 12000);
    return () => clearTimeout(t);
  }, [settlingNow, load?.seq]);
  const settling = settlingNow && !settleTimedOut;
  const holdSx = settling ? { visibility: 'hidden' as const } : {};
  // ... and if the state it restored still does not fit its pack (line voltage above the nominal,
  // speed above the full-pack maximum) it is not painted red and left: the reference is shown, with
  // one line saying so.  Checked once, when the load has settled; the user's later tuning is free.
  const fitCheckedRef = React.useRef('');
  const loadSettled = reconciledHere && !!basePreset && contextMatchesMotor && propRpmReady
    && (!load || load.phase === 'done')
    && sameBattery(battery, batteryForDisplay(batteryEdit, machinePack))
    && (!propLoad || (!!propLoadRes && 'I_A' in propLoadRes && Math.abs(propLoadRes.I_A - knobs.I_A) < 1e-3));
  useEffect(() => {
    if (!loadSettled || fitCheckedRef.current === reconciledKey) return;
    fitCheckedRef.current = reconciledKey;
    const what = restoreMisfit({ lineVpeak: result.Vline_peak_V, packNomV, rpm: knobs.rpm, speedMaxRpm: speedLim.rpm });
    const target = baseModePreset ?? basePreset;
    if (!what.length || !target || !modified) return;
    const shown = { what, line: result.Vline_peak_V, nominal: packNomV, rpm: knobs.rpm, max: speedLim.rpm,
      mode: baseLabel ?? target.config, speedBasis: speedLim.basis };
    startLoad(target.config, target.duty ?? null);
    setRestoreMisfitNote(shown);
  }, [loadSettled, reconciledKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const addConfig = () => {
    if (!pointGate.accepted) return;
    const n = configs.filter((c) => c.refId === refId).length + 1;
    const name = tx('configure.cfgName', { conn: connLabel(knobs.nP, ref.geo.numSlots), n: knobs.N,
      L: fmt(knobs.L_mm, 0), wire: fmt(knobs.wireH_mm, 2), idx: n });
    const id = `cfg_${Math.random().toString(36).slice(2, 9)}`;
    // The drive rides with the configuration (device + carrier, or Sine), so a
    // saved PWM point says which inverter produced its numbers.
    const drive: DriveRecord = driveOn && variant ? {
      mode: 'pwm', variant_id: variant.id, device: variant.device,
      technology: variant.technology ?? null, carrier_hz: Number(variant.carrier_hz),
      dead_time_s: variant.dead_time_s ?? null, n_parallel: variant.n_parallel ?? null,
      inverter_loss_W: drv ? controllerLossW(drv) : null, tj_C: drv?.tj_C ?? null,
      eta_drive_pct: sysEff.value,
    } : { mode: 'sine' };
    // Saved under a NAME the user can change here (the auto name is the suggestion).
    setAskName({
      title: tx('configure.saveTitle'), label: tx('configure.renameLabel'), initial: name,
      cancelLabel: tx('configure.cancel'), okLabel: tx('configure.ok'),
      onSubmit: (given) => {
        const nm = given.trim() || name;
        setConfigs((cs) => [...cs, { id, name: nm, refId, knobs: { ...knobs }, result, iMax,
          battery: { ...battery }, drive, presetConfig: baseConfig,
          propeller: cooled && propSummary ? { id: propSummary.id, label: `${vendorLabel(propSummary.vendor)} ${modelLabel(propSummary.model)}` } : null }]);
      },
    });
  };
  const delConfig = (id: string) => setConfigs((cs) => cs.filter((c) => c.id !== id));
  // load a saved config back as the current design — knobs + battery (+ reference)
  // Rename a saved configuration (user 2026-08-25) — the auto name is only a
  // starting point.
  const [askName, setAskName] = useState<TextPromptState | null>(null);
  const renameConfig = (c: SavedConfig) => setAskName({
    title: tx('configure.renameTitle'),
    label: tx('configure.renameLabel'), initial: c.name,
    cancelLabel: tx('configure.cancel'), okLabel: tx('configure.ok'),
    onSubmit: (name) => {
      const n = name.trim();
      if (n) setConfigs((cs) => cs.map((x) => (x.id === c.id ? { ...x, name: n } : x)));
    },
  });

  const loadConfig = (c: SavedConfig) => {
    const targetConfig = c.presetConfig ?? presetOfBuild(presets, c.knobs)?.config ?? null;
    if (c.refId !== refId) { skipReset.current = true; setRefId(c.refId); }
    setKnobs({ ...c.knobs });
    if (c.battery) {
      setBattery({ ...c.battery });
      try { localStorage.setItem(BATTERY_BY_MACHINE_LS,
        writeBatteryEditForConfig(readLs(BATTERY_BY_MACHINE_LS), c.refId, targetConfig, c.battery)); } catch { /* ignore */ }
      batterySeeded.current = '';
    }
    setBaseConfig(targetConfig);
    if (cooled && c.propeller?.id) updateCool({ propId: c.propeller.id });
    try { localStorage.setItem(DRIVE_LS, writeDriveChoice(localStorage.getItem(DRIVE_LS), c.refId, pickDrive(c.knobs))); } catch { /* ignore */ }
  };

  const RES_COLS: { key: string; label: string; unit: string; d: number; get: (c: SavedConfig) => number }[] = [
    { key: 'T',    label: tx('configure.colTorque'),  unit: 'N·m', d: 1, get: (c) => c.result.T_Nm },
    { key: 'P',    label: tx('configure.colPower'),   unit: 'kW',  d: 2, get: (c) => c.result.P_mech_W / 1000 },
    { key: 'V',    label: tx('configure.colDcBus'),  unit: 'V',   d: 0,                get: (c) => c.result.Vphase_peak_V * Math.sqrt(3) },
    { key: 'eff',  label: tx('configure.colEta'),       unit: '%',   d: 1, get: (c) => (c.drive?.mode === 'pwm' ? (c.drive.eta_drive_pct ?? NaN) : c.result.efficiency * 100) },
    { key: 'loss', label: tx('configure.colLosses'),  unit: 'W',   d: 0, get: (c) => c.result.P_loss_W },
    { key: 'J',    label: tx('configure.colJ'),       unit: 'A/mm²', d: 1, get: (c) => (c.knobs.I_A / Math.max(1, c.knobs.nP)) / Math.max(1e-6, ref.fit.wireWidth_mm * c.knobs.wireH_mm) },
    { key: 'mass', label: tx('configure.colMass'),    unit: 'kg',  d: 3, get: (c) => c.result.mass_kg },
    { key: 'tm',   label: tx('configure.colTPerMass'),  unit: '',    d: 2, get: (c) => c.result.torque_per_mass },
  ];
  const KNB_COLS: { label: string; get: (c: SavedConfig) => string }[] = [
    { label: tx('configureDrive.columnDrive'),
      get: (c) => driveText(c.drive ?? (c.knobs.drive === 'pwm' ? { mode: 'pwm' } : null), tx('configureDrive.sine')) },
    { label: tx('configurePropeller.title'), get: (c) => c.propeller?.label ?? '—' },
    { label: tx('configure.colConn'),   get: (c) => connLabel(c.knobs.nP, (allRefs.find((r) => r.id === c.refId)?.geo.numSlots ?? ref.geo.numSlots)) },
    { label: tx('configure.colTurns'),  get: (c) => `${c.knobs.N}` },
    { label: tx('configure.colLength'), get: (c) => fmt(c.knobs.L_mm, 0) },
    { label: tx('configure.colWireH'), get: (c) => fmt(c.knobs.wireH_mm, 2) },
    { label: tx('configure.colCurrent'),      get: (c) => fmt(c.knobs.I_A, 0) },
    { label: 'rpm',    get: (c) => fmt(c.knobs.rpm, 0) },   // a unit symbol: never translated
  ];
  // What is on this screen, for the help assistant (support widget): the knobs, the drive, the
  // battery, the key tiles and the red lines — so an answer or a ticket carries the real numbers.
  useConfigureSnapshot(blocked || loadingModel || settling ? null : {
    machine: { name: ref.name, die: catId, configuration: baseConfig },
    preset: baseConfig, presetModified: modified,
    knobs: { stackLength_mm: knobs.L_mm, turnsPerSlot: knobs.N, wire_mm: knobs.wireH_mm,
      connection: connLabel(knobs.nP, ref.geo.numSlots), current_A_rms: knobs.I_A, speed_rpm: knobs.rpm },
    drive: { mode: driveMode, transistor: variant?.device ?? null,
      pwm_kHz: variant ? Number(variant.carrier_hz) / 1000 : null },
    propeller: cooled && propSummary
      ? { name: `${vendorLabel(propSummary.vendor)} ${modelLabel(propSummary.model)}`, ambient_C: ambient,
          load: propLoad ? 'propeller' : 'manual' }
      : null,
    battery: batteryNumbers ? { cells: batteryNumbers.cells, cellV: [batteryNumbers.min, batteryNumbers.nom, batteryNumbers.max],
      pack_V: [batteryNumbers.cells * batteryNumbers.min, batteryNumbers.cells * batteryNumbers.max],
      edited: !!machinePack && !sameBattery(battery, machinePack) } : null,
    tiles: {
      torque_Nm: pointGate.accepted ? result.T_Nm : null,
      power_kW: pointGate.accepted ? result.P_mech_W / 1000 : null,
      mass_kg: result.mass_kg,
      efficiency_pct: pointGate.showMotorLosses ? sysEff.value : null,
      totalLoss_W: pointGate.showMotorLosses ? totalLossShown(motorLoss_W, driveMode, drv) : null,
      copperLoss_W: pointGate.showMotorLosses && lossAvailability.copper ? result.P_cu_W : null,
      ironLoss_W: pointGate.showMotorLosses && lossAvailability.iron ? result.P_fe_W : null,
      magnetLoss_W: pointGate.showMotorLosses && lossAvailability.magnet ? result.P_mag_W : null,
      controllerLoss_W: pointGate.showController && drv ? controllerLossW(drv) : null,
      junctionTemp_C: pointGate.showController ? drv?.tj_C ?? null : null,
      dcBusMin_V: pointGate.accepted ? result.Vphase_peak_V * Math.sqrt(3) : null,
      currentDensity_A_mm2: pointGate.accepted ? J_A_mm2 : null,
      slotFill_pct: result.slot_fill_pct,
      T_winding_C: pointGate.accepted ? thermal?.T_winding_C : null,
      T_magnet_C: pointGate.accepted ? thermal?.T_magnet_C : null,
      T_housing_C: pointGate.accepted ? thermal?.T_housing_C : null,
    },
    warnings: [
      ...driveRefusals.map((r) => r.text),
      propLine?.text ?? '',
      overFit ? tx('configureLimits.overFit', { stack: fmt(stackHeight_mm, 1), avail: fmt(availStack_mm, 1) }) : '',
      badTurns ? tx('configureLimits.badTurns', { n: knobs.N, k: kPar }) : '',
      connWarn ? tx('configureLimits.connWarn', { line: fmt(connWarn.line, 1), nominal: fmt(connWarn.nominal, 1) }) : '',
    ].filter(Boolean),
  });

  // battery | cross-section | side view: one row (they wrap on a narrow screen).  On a PHONE (< 768 px, owner
  // 2026-11-11: «в мобильном Configure не видно параметров мотора») the row moves BELOW the results: stacked in one
  // column, the two drawings stood ~1500 px tall between the knobs and the motor's numbers, so the numbers were never
  // in sight.  Desktop and tablet keep the row under the knobs exactly as before.
  const picturesRow = (blocked || loadingModel) ? null : (
    <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap', alignItems: 'stretch' }}>
      <Box sx={{ flex: '1 1 300px', minWidth: 0 }}>
        <BatteryPanel vDc={result.Vphase_peak_V * Math.sqrt(3)} bat={battery} onChange={updateBattery}
          machinePack={machinePack} onReset={resetBattery}
          stockNote={!batteryKnown} vDcTip={tx('configure.motorVTip', { I: fmt(knobs.I_A, 1), rpm: fmt(knobs.rpm, 0) })} />
      </Box>
      <GeometryProjections ref0={ref} knobs={knobs} />
    </Box>
  );

  return (
    <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', bgcolor: 'var(--panel-2)', overflow: 'auto' }}>
      {(draft || draftMsg) && (
        <Alert severity={draft ? (draftOpen ? 'success' : 'info') : 'warning'} sx={{ m: 1, fontSize: 12 }}
          onClose={() => { setDraft(null); setDraftMsg(null); setDraftOpen(false); }}
          action={draft ? (
            <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>
              {!draftOpen
                ? <Button size="medium" variant="contained" onClick={openDraft}
                    sx={{ textTransform: 'none', fontWeight: 700, whiteSpace: 'nowrap',
                          bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' } }}>
                    {tx('configure.openInTuner')}
                  </Button>
                : <Button size="small" onClick={() => { void saveDraft(); }} sx={{ textTransform: 'none' }}>{tx('configure.saveToDraft')}</Button>}
            </Box>) : undefined}>
          {draft && (
            <>
              🤖 {tx('configure.bannerDraft', {
                name: draft.name, client: draft.created_by.client_name,
                die: draft.starting_point.die, config: draft.starting_point.config,
                L: fmt(draft.params.stack_mm, 1), I: fmt(draft.params.current_a_rms, 1),
                rpm: fmt(draft.params.speed_rpm, 0),
                conn: draft.params.connection ? tx('configure.bannerConn', { conn: draft.params.connection }) : '' })}
              {!draftOpen && tx('configure.bannerOpenHint', { button: tx('configure.openInTuner') })}
              {draftOpen && draftTarget && tx('configure.bannerOpened')}
              {draftHeadline && (
                // a marked headline names its basis; an earlier one keeps its earlier (tooltip-less) line
                <Tooltip title={draftHeadline.shaft_conv === 1 ? tx('configure.femShaftBasis') : ''}>
                <Box sx={{ mt: 0.5 }}>
                  {tx('configure.femOnFile', {
                    what: ({ coupled: tx('configure.whatCoupled'), thermal: tx('configure.whatThermal'),
                             em: tx('configure.whatEm') } as Record<string, string>)[draftHeadline.what] ?? draftHeadline.what,
                    T: fmt(draftHeadline.torque_nm ?? NaN, 1), P: fmt(draftHeadline.power_kw ?? NaN, 2),
                    eta: fmt(draftHeadline.efficiency_shaft_pct ?? NaN, 1) })}
                </Box>
                </Tooltip>
              )}
            </>
          )}
          {draftMsg && <Box sx={{ mt: draft ? 0.5 : 0 }}>{draftMsg}</Box>}
        </Alert>
      )}
      {/* This account's OWN drafts (MCP Stage 3), moved here from the Motors
          catalog page 2026-09-30.  Renders nothing while empty. */}
      <MyAgentDraftsBlock />
      {/* Header — NO reference picker (user 2026-08-25 "drop this menu"):
          the Configurator always mirrors ONE machine — the opened draft when
          one is showing, otherwise the loaded/open machine — and never a
          passport borrowed from some OTHER machine (owner 2026-09-29). */}
      <HeaderRight tab="compare">
        {/* a load in flight: the numbers below are held (hidden, layout kept) until the point has settled */}
        {settling && !blocked && !loadingModel && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }} role="status">
            <CircularProgress size={12} sx={{ color: '#60a5fa' }} />
            <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'var(--text-2)' }}>{tx('configure.loading')}</Typography>
          </Box>
        )}
        <Typography sx={{ fontSize: 12, fontWeight: 700, color: blocked ? '#f59e0b' : 'var(--text-1)' }}>
          {draftOpen && draft
            ? (draftTarget
                ? tx('configure.headerDraft', { name: draft.name, die: draft.starting_point.die, config: draft.starting_point.config })
                : tx('configure.headerDraftNoModel', { name: draft.name }))
            : (loadingModel ? '' : restoreUnavailable ? '' : liveMatched ? ref.name : tx('configure.headerNoModel', { label: blockedLabel }))}
        </Typography>
        {/* One clear way back to the reference design (user 2026-08-26) —
            replaces the per-tile "% vs ref" captions.  Meaningless with no
            model loaded, so it disappears rather than resetting to nothing. */}
        {!blocked && !loadingModel && (
          <Button size="small" variant={tuned ? 'contained' : 'outlined'} onClick={reset}
            startIcon={<RestartAltIcon sx={{ fontSize: 15 }} />}
            disabled={!tuned}
            title={tx('configureLimits.resetToReferenceTip')}
            sx={{ ml: 1.5, textTransform: 'none', fontSize: 11, py: 0.1, height: 24, boxSizing: 'border-box',
                  ...(tuned ? { bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' } } : {}) }}>
            {tuned ? tx('configureLimits.resetShort') : tx('configureLimits.referenceDesign')}
          </Button>
        )}
      </HeaderRight>
      {loadingModel && (
        <Box sx={{ px: 2, py: 1.5, display: 'flex', alignItems: 'center', gap: 1 }}>
          <CircularProgress size={14} sx={{ color: '#60a5fa' }} />
          <Typography sx={{ fontSize: 14, fontWeight: 800, color: 'var(--text-0)' }}>{tx('configure.loading')}</Typography>
        </Box>
      )}
      {blocked && (
        <Box sx={{ px: 2, pb: 2 }}>
          {/* no motor at all is not "no model for this motor": it is said by itself, with the way to a motor */}
          <Alert severity={restoreUnavailable ? 'info' : 'warning'} sx={{ fontSize: 12 }} data-testid="configure-blocked"
            action={restoreUnavailable ? <Button size="small" onClick={() => useUIStore.getState().setActiveTab('motors')} sx={{ textTransform: 'none' }}>{tx('configure.openMotors')}</Button> : undefined}
            title={restoreUnavailable ? undefined : tx('configure.noModelBody') + (draftOpen ? tx('configure.noModelDraft') : tx('configure.noModelLoaded'))}>
            <Typography sx={{ fontSize: 13, fontWeight: 700 }}>
              {restoreUnavailable ? blockedLabel : tx('configure.noModelTitle', { label: blockedLabel })}
            </Typography>
          </Alert>
        </Box>
      )}

      {/* Nothing below computes or renders while `blocked` — see the empty
          state above.  Every tile, slider and chart in this block reads
          `ref`/`p`, which the guards above only let through once it is the
          SAME machine as the header names. */}
      {!blocked && !loadingModel && (
      <>
      <Box aria-busy={settling} sx={{ display: 'grid', gap: 2, p: 2, alignItems: 'start', ...holdSx,
                 gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 560px), 1fr))' }}>
        {/* ── KNOBS, then ONE ROW: battery | cross-section | side view (owner 2026-10-05: sliders, battery and the motor's
            voltage marker visible together) ── */}
        <Box sx={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
        <Box sx={{ ...PANEL, p: 2 }}>
          {/* the name and its one-line summary on ONE line (owner 2026-10-20: compact page) */}
          <Box sx={{ display: 'flex', alignItems: 'baseline', columnGap: 1.5, flexWrap: 'wrap', mb: 1 }}>
            <Tooltip title={ref.referenceOnly ? '' : tx('configure.subtitle', { slots: ref.slots, poles: ref.poles,
              torque: (p.T0_Nm ?? 0).toFixed((p.T0_Nm ?? 0) < 10 ? 1 : 0), rpm: p.rpm0 ?? '?' })}>
              <Typography sx={{ fontSize: 12, fontWeight: 800, color: 'var(--text-1)' }}>{ref.name}</Typography>
            </Tooltip>
            {ref.card?.superseded?.reason === 'before_best_angle' && <Tooltip title={tx('configure.beforeBestAngleTip')}><Box component="span" sx={{ color: '#b45309', fontSize: 12, fontWeight: 700 }}>{tx('configure.beforeBestAngleMark')}</Box></Tooltip>}
          </Box>
          {ref.referenceOnly && (
            <Alert severity="warning" sx={{ mb: 1.5, py: 0, fontSize: 12 }}>
              {tx('configure.referenceOnlyNotice')}
            </Alert>
          )}

          {/* i18n-guard:begin — every user-visible string below goes through tx() */}
          {/* two columns when there is room (build | operating point + drive), one on a phone */}
          <Box sx={{ display: 'grid', columnGap: 3, gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 280px), 1fr))', alignItems: 'start' }}>
          <Box sx={{ minWidth: 0 }}>
          {presets.length > 0 && (
            <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, rowGap: 0.5, mb: 1.25, flexWrap: 'wrap' }}>
              <Typography sx={{ ...LABEL, flex: '1 1 120px', minWidth: 0 }} title={tx('configure.presetTip')}>
                {tx('configure.preset')}
              </Typography>
              {defaultMotor && defaultRef && (
                <Button size="small" onClick={goDefault}
                  title={tx('configure.resetToDefaultTip', { die: defaultMotor.die, config: defaultMotor.config })}
                  sx={{ textTransform: 'none', fontSize: 12, minWidth: 0, py: 0.25 }}>
                  {tx('configure.resetToDefault')}
                </Button>
              )}
              <ToggleButtonGroup exclusive size="small" value={matchedKey} sx={{ ml: 'auto', flexWrap: 'wrap' }}>
                {/* only the LOADED configuration's modes, named by the mode alone (owner 2026-10-19) */}
                {presetButtons(modePresets, baseConfig).map(({ preset: pr, text }) => (
                  <ToggleButton key={pr.key} value={pr.key} onClick={() => startLoad(pr.config, pr.duty || null)}
                    title={pr.short_time ? `${tx('configure.presetTip')} ${tx('configure.presetShortTimeTip')}` : tx('configure.presetTip')}
                    sx={{ px: 1.5, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)',
                      '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>
                    {text}
                  </ToggleButton>
                ))}
              </ToggleButtonGroup>
            </Box>
          )}
          {restoreMisfitNote && (
            <Typography sx={{ fontSize: 11, color: '#fbbf24', mt: -0.75, mb: 1 }}
              title={tx('configure.restoreFallbackTip', { why: [
                restoreMisfitNote.what.includes('voltage')
                  ? tx('configure.restoreWhyVoltage', { line: fmt(restoreMisfitNote.line, 1), nominal: fmt(restoreMisfitNote.nominal ?? NaN, 1) }) : '',
                restoreMisfitNote.what.includes('speed')
                  ? tx(restoreMisfitNote.speedBasis === 'bearing' ? 'configure.restoreWhySpeedBearing'
                    : restoreMisfitNote.speedBasis === 'hand' ? 'configure.restoreWhySpeedHand' : 'configure.restoreWhySpeed',
                    { rpm: fmt(restoreMisfitNote.rpm, 0), max: fmt(restoreMisfitNote.max ?? NaN, 0) }) : '',
              ].filter(Boolean).join('; ') })}>
              {tx('configure.restoreFallback', { mode: restoreMisfitNote.mode })}
            </Typography>
          )}
          <Typography sx={{ ...LABEL, color: 'var(--text-4)', mb: 0.75 }}>{tx('configureLimits.build')}</Typography>
          <KnobSlider label={tx('configureLimits.stackLength')} tip={tx('configureLimits.stackLengthTip')} unit="mm" value={knobs.L_mm} base={p.L0_mm} min={ranges.L_mm.min} max={ranges.L_mm.max} step={1} d={0}
            onChange={set('L_mm')} onRangeChange={isAdmin ? setLRange : undefined} warn={above(knobs.L_mm, ranges.L_mm)}
            limitNote={limitNote('L_mm')} onClearHand={isAdmin ? clearLMax : undefined} />
          {limitMsg && <Typography sx={{ fontSize: 11, color: '#f87171', mt: -0.5, mb: 0.75 }}>{limitMsg}</Typography>}
          <KnobSlider label={rowsLabel} tip={atLimit ? `${tx('configureLimits.turnsPerSlotTip')} ${tx('configureLimits.atLimit')}. ${tx('configureLimits.atLimitTip', { n: knobs.N, wire: fmt(knobs.wireH_mm, 2), gap: fmt(ref.fit.wireSpacingY_mm, 2), stack: fmt(stackHeight_mm, 1), avail: fmt(availStack_mm, 1) })}` : tx('configureLimits.turnsPerSlotTip')} value={knobs.N} base={p.N0} min={ranges.N.min} max={turnsSliderMax} step={1} d={0} onChange={set('N')} onRangeChange={isAdmin ? setRange('N') : undefined} warn={overFit || badTurns}
            limitNote={limitNote('N')} />
          <KnobSlider label={tx('configureLimits.wireThickness')} tip={tx('configureLimits.wireThicknessTip')} unit="mm" value={knobs.wireH_mm} base={p.wireH0_mm} min={ranges.wireH_mm.min} max={wireSliderMax} step={WIRE_STEP_MM} d={1} onChange={set('wireH_mm')} onRangeChange={isAdmin ? setRange('wireH_mm') : undefined} warn={overFit}
            limitNote={limitNote('wireH_mm')} />
          {slotFit && (
            <Typography sx={{ fontSize: 11, color: '#f87171', mt: -0.5, mb: 1 }} title={tx('configure.slotMouthTip')}>
              ⚠ {slotFit.field === 'wire_width'
                ? tx('configure.slotWireTooWide', { max: slotFit.maxWireWidthMm.toFixed(2), turns: slotFit.turns })
                : tx('configure.slotSplitTooWide', { n: slotFit.maxStrips, turns: slotFit.turns })}
            </Typography>
          )}
          {overFit ? (
            <Typography sx={{ fontSize: 11, color: '#f87171', mt: -0.5, mb: 1 }}
              title={tx('configureLimits.overFitTip', { n: knobs.N, wire: fmt(knobs.wireH_mm, 2), gap: fmt(ref.fit.wireSpacingY_mm, 2), stack: fmt(stackHeight_mm, 1), slot: fmt(ref.fit.slotHeight_mm, 1), ins: fmt(ref.fit.insulation_mm, 2), avail: fmt(availStack_mm, 1) })}>
              ⚠ {tx('configureLimits.overFit', { stack: fmt(stackHeight_mm, 1), avail: fmt(availStack_mm, 1) })}
            </Typography>
          ) : badTurns ? (
            <Typography sx={{ fontSize: 11, color: '#f87171', mt: -0.5, mb: 1 }}
              title={tx('configureLimits.badTurnsTip', { k: kPar, n: knobs.N, turns: (knobs.N / kPar).toFixed(2), lo: kPar * Math.floor(knobs.N / kPar), hi: kPar * (Math.floor(knobs.N / kPar) + 1) })}>
              ⚠ {tx('configureLimits.badTurns', { n: knobs.N, k: kPar })}
            </Typography>
          ) : wireStockNote ? (
            <Typography sx={{ fontSize: 11, color: '#f59e0b', mt: -0.5, mb: 1 }}
              title={tx('configureLimits.stockTip')}>
              {wireStockNote}
            </Typography>
          ) : null}

          <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, rowGap: 0.5, mt: 0.5, mb: 1, flexWrap: 'wrap' }}>
            <Typography sx={{ ...LABEL, flex: '1 1 140px', minWidth: 0 }}
              title={connWarn ? tx('configureLimits.connWarnTip', { line: fmt(connWarn.line, 1), nominal: fmt(connWarn.nominal, 1) }) : tx('configureLimits.connectionTip')}>
              {tx('configureLimits.connection')}
              {connWarn && (
                <Box component="span" sx={{ color: '#fbbf24', ...unitCase() }}>
                  {' · ⚠ '}{tx('configureLimits.connWarn', { line: fmt(connWarn.line, 1), nominal: fmt(connWarn.nominal, 1) })}
                </Box>
              )}
            </Typography>
            <ToggleButtonGroup exclusive size="small" value={knobs.nP} sx={{ ml: 'auto' }} onChange={(_, v) => v != null && set('nP')(v)}>
              {conns.map((c) => (
                <ToggleButton key={c.nP} value={c.nP}
                  title={c.nP === 1 ? tx('configureLimits.connSeries') : c.nS === 1 ? tx('configureLimits.connParallel') : tx('configureLimits.connMixed', { s: c.nS, p: c.nP })}
                  sx={{ px: 1.5, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)',
                    '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>
                  {c.label}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
          </Box>

          </Box>
          <Box sx={{ minWidth: 0 }}>
          <Typography sx={{ ...LABEL, color: 'var(--text-4)', mt: 0, mb: 0.75 }}>{tx('configureLimits.operatingPoint')}</Typography>
          {/* rms is the knob; the PEAK rides beside it (user 2026-08-26) —
              inverters and datasheets are quoted in peak, the coil sees rms. */}
          {/* The cooling system of a machine the registry gives no cooling for (typed air speed or
              a liquid jacket).  It moved here from the removed "Estimated temperatures" block
              (owner 2026-10-12) and feeds the ONE temperature row in the results. */}
          {hasApplicationSwitch(appList) && (
            <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, mb: 0.75 }}>
              <Typography sx={{ ...LABEL, flex: '1 1 auto', minWidth: 0 }} title={tx('configureApplication.tip')}>{tx('configureApplication.label')}</Typography>
              <ToggleButtonGroup exclusive size="small" value={application}
                onChange={(_, v) => { if (v) pickApplication(v); }}>
                {APPLICATIONS.filter((a) => appList.includes(a)).map((a) => (
                  <ToggleButton key={a} value={a} title={tx('configureApplication.tip')}
                    sx={{ px: 1, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx(`configureApplication.${a}`)}</ToggleButton>
                ))}
              </ToggleButtonGroup>
            </Box>
          )}
          {/* a configuration that states its own cooling (thermal_defaults) is not typed over: the row shows its film */}
          {ctxDone && !hasPropellerControls && !roboticsOnly && !cfgCooling && (
            <CoolingControls diameterMm={thermalGeom.statorOD_mm} />
          )}
          {/* A robot: the robotics mode only - still air, one ambient field, no air speed or liquid system. */}
          {ctxDone && roboticsOnly && (
            <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, mb: 1.25, minHeight: 30 }}>
              <Typography sx={{ ...LABEL, flex: '1 1 auto', minWidth: 0 }} title={tx('configurePropeller.roboticsTip')}>{tx('configurePropeller.roboticsLabel')}</Typography>
              <input type="number" step={1} value={ambTxt ?? String(ambient)} aria-label={tx('configurePropeller.ambient')}
                title={tx('configurePropeller.coolingAmbientTip')}
                onChange={(e) => setAmbTxt(e.target.value)}
                onBlur={() => setAmbTxt(null)}
                style={{ width: 52, flex: '0 0 auto', background: 'transparent', border: '1px solid var(--line)', borderRadius: 4, color: 'var(--text-0)', fontSize: 13, fontWeight: 700, fontFamily: 'monospace', textAlign: 'right', padding: '1px 5px' }} />
              <Box component="span" sx={{ fontSize: 11, color: 'var(--text-3)', flex: '0 0 auto' }}>°C</Box>
            </Box>
          )}
          {/* Optional propeller cooling changes the thermal estimate only on mixed-cooling motors. */}
          {hasPropellerControls && (
            <Box sx={{ mb: 1.25 }}>
              {optionalPropellerCooling && (
                <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, flexWrap: 'nowrap', minHeight: 30 }}>
                  <Typography sx={{ ...LABEL, flex: '1 1 auto', minWidth: 0 }}>{tx('configurePropeller.coolingMode')}</Typography>
                  <ToggleButtonGroup exclusive size="small" value={propellerCoolingMode}
                    onChange={(_, v) => { if (v === 'robotics' || v === 'propeller') updateCool({ cooling: v }); }}>
                    <ToggleButton value="robotics" title={tx('configurePropeller.stillAirTip')}
                      sx={{ px: 1, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configurePropeller.stillAir')}</ToggleButton>
                    <ToggleButton value="propeller" title={tx('configurePropeller.propellerAirTip')}
                      sx={{ px: 1, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configurePropeller.propellerAir')}</ToggleButton>
                  </ToggleButtonGroup>
                </Box>
              )}
              {cooled && (
                <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, mt: optionalPropellerCooling ? 0.5 : 0, flexWrap: 'nowrap', minHeight: 28 }}>
                  {propellerCoolingActive && <Typography sx={{ ...LABEL, flex: '1 1 auto', minWidth: 0 }} title={tx('configurePropeller.loadTip')}>{tx('configurePropeller.load')}</Typography>}
                  {propellerCoolingActive && <ToggleButtonGroup exclusive size="small" value={propLoad ? 'prop' : 'manual'}
                    onChange={(_, v) => { if (v === 'prop' || v === 'manual') updateCool({ load: v }); }}>
                    <ToggleButton value="prop" title={tx('configurePropeller.loadPropTip')}
                      sx={{ px: 1, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configurePropeller.loadProp')}</ToggleButton>
                    <ToggleButton value="manual" title={tx('configurePropeller.loadManualTip')}
                      sx={{ px: 1, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configurePropeller.loadManual')}</ToggleButton>
                  </ToggleButtonGroup>}
                </Box>
              )}
              {(cooled || optionalPropellerCooling) && (
                <Box sx={{ display: 'flex', alignItems: 'center', columnGap: 1, mt: 0.5, flexWrap: 'nowrap', minHeight: 28 }}>
                {cooled && <Typography sx={{ ...LABEL, flex: '0 0 auto', opacity: propLoad ? 1 : 0.85 }} title={propTip}>{tx('configurePropeller.title')}</Typography>}
                {cooled && (
                <select value={propId ?? ''} aria-label={tx('configurePropeller.title')}
                  disabled={!propLoad}
                  onChange={(e) => {
                    const at = modePresets.find((m) => m.key === matchedKey);
                    clampToS1Ref.current = s1Moved ? null : (!at || isRatedPreset(at) ? 'set' : 'cap');
                    ratedExactRef.current = false;     // another propeller: its own S1 line, not the loaded duty's speed
                    updateCool({ propId: e.target.value });
                  }}
                  title={propSelTip}
                  style={{ background: 'transparent', border: '1px solid var(--line)', borderRadius: 4, color: 'var(--text-0)', fontSize: 12, fontFamily: 'monospace', padding: '2px 4px', flex: '1 1 auto', minWidth: 0, maxWidth: 260, opacity: !propLoad ? 0.5 : 1, cursor: !propLoad ? 'not-allowed' : 'pointer' }}>
                  {!allowedProps.length && <option value="" style={{ color: '#000' }}>…</option>}
                  {allowedProps.map((x) => (
                    <option key={x.id} value={x.id} disabled={!x.selectable} style={{ color: '#000' }}>
                      {tx(x.blades ? 'configurePropeller.label' : 'configurePropeller.labelNoBlades', { vendor: vendorLabel(x.vendor), model: modelLabel(x.model), blades: x.blades ?? '' })}
                      {x.selectable ? '' : ` · ${tx('configurePropeller.noTestData')}`}
                    </option>
                  ))}
                </select>
                )}
                <input type="number" step={1} value={ambTxt ?? String(ambient)} aria-label={tx('configurePropeller.ambient')}
                  title={tx(propLoad ? 'configurePropeller.ambientTip' : 'configurePropeller.coolingAmbientTip')}
                  onChange={(e) => setAmbTxt(e.target.value)}
                  onBlur={() => setAmbTxt(null)}
                  style={{ width: 52, flex: '0 0 auto', background: 'transparent', border: '1px solid var(--line)', borderRadius: 4, color: 'var(--text-0)', fontSize: 13, fontWeight: 700, fontFamily: 'monospace', textAlign: 'right', padding: '1px 5px' }} />
                <Box component="span" sx={{ fontSize: 11, color: 'var(--text-3)', flex: '0 0 auto' }}>°C</Box>
              </Box>
              )}
              {/* S1 controller / board build / board cooling: no user choice (owner 2026-10-15) - our drive block, as built, in the same propeller wash as the motor */}
            </Box>
          )}
          <KnobSlider label={tx('configureLimits.phaseCurrent')} tip={tx('configureLimits.phaseCurrentTip')} unit="A" value={knobs.I_A} base={p.I0_A}
            min={ranges.I_A.min} max={ranges.I_A.max} step={1} d={0}
            sub={tx('configureLimits.peakOf', { value: fmt(knobs.I_A * Math.SQRT2, 0) })}
            onChange={set('I_A')} onRangeChange={isAdmin ? setRange('I_A') : undefined} warn={overCurr || above(knobs.I_A, ranges.I_A) || (propLoad && loadRefused)}
            disabled={propLoad} zone={propLoad ? null : zones.I}
            // the board marker and its note are hidden for now (owner 2026-10-20: they confuse users)
            marker={SHOW_BOARD_MARK && boardMark ? {
              at: boardMark.A, over: boardMark.over,
              text: boardMark.over
                ? tx('configureLimits.iBoardOver', { max: fmt(boardMark.A, 0), device: boardMark.device, n: boardMark.n })
                : tx('configureLimits.iBoardMark', { max: fmt(boardMark.A, 0), device: boardMark.device, n: boardMark.n }),
              tip: tx('configureLimits.iBoardMarkTip', { max: fmt(boardMark.A, 0), device: boardMark.device, n: boardMark.n }) } : undefined}
            limitNote={propLoad
              ? propellerCurrentNote(tx, { max: fmt(ranges.I_A.max, 0), basisTip: limitNote('I_A').tip })
              : (cooled ? { ...limitNote('I_A'), tip: `${limitNote('I_A').tip} ${tx('configurePropeller.zoneTip')}` } : limitNote('I_A'))} />
          <KnobSlider label={tx('configureLimits.speed')} tip={tx('configureLimits.speedTip')} unit="rpm" value={knobs.rpm} base={p.rpm0} min={ranges.rpm.min} max={ranges.rpm.max} step={50} d={0} onChange={setRpm} onRangeChange={isAdmin ? setRpmRange : undefined} onClearHand={isAdmin ? clearRpmMax : undefined}
            warn={above(knobs.rpm, ranges.rpm) || (speedLim.rpm != null && knobs.rpm > speedLim.rpm)} zone={cooled ? zones.rpm : null}
            hideRange={!pointGate.showBatteryDerived}
            limitNote={(() => {
              const n = limitNote('rpm');
              if (!cooled) return n;
              const ext = propPoint?.extrapolated && series?.rpm_range_tested
                ? { tip: tx('configurePropeller.beyondTestedTip', { lo: fmt(series.rpm_range_tested[0], 0), hi: fmt(series.rpm_range_tested[1], 0) }) }
                : null;
              return { ...n, tip: [n.tip, tx('configurePropeller.zoneTip')].join(' ') + (ext ? ' ' + ext.tip : '') };
            })()} />

          {/* ── DRIVE: Sine | PWM (owner 2026-10-05) ─────────────────────
              PWM lists only the drive variants COMPUTED for this motor — a
              device at a carrier, each already in the passport.  Device,
              dead time and parallel count are read-only facts of the
              variant; nothing is calculated here. */}
          {/* the label, Sine | PWM and the PWM choices on ONE line (owner 2026-10-20) */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1, mb: 0.25, flexWrap: 'nowrap', minHeight: 30 }}
            title={variants.length ? undefined : tx('configureDrive.notComputedTip')}>
            <Typography sx={{ ...LABEL, color: 'var(--text-4)', flex: '0 1 auto', minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
              title={variants.length ? driveFactsTip : tx('configureDrive.notComputedTip')}>
              {tx('configureDrive.title')}
              {!variants.length && (
                <Box component="span" sx={{ color: '#fbbf24' }}>{' · '}{tx('configureDrive.notComputed')}</Box>
              )}
            </Typography>
            <ToggleButtonGroup exclusive size="small" value={driveOn ? 'pwm' : 'sine'}
              onChange={(_, v) => {
                if (v === 'pwm' && variants.length) setDrive(choiceOf(variant ?? resolveVariant(variants, knobs) ?? variants[0]));
                else if (v === 'sine') setDrive({ drive: 'sine' });
              }}>
              <ToggleButton value="sine" title={tx('configureDrive.sineTip')}
                sx={{ px: 1.5, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configureDrive.sine')}</ToggleButton>
              <ToggleButton value="pwm" disabled={!variants.length} title={tx('configureDrive.pwmTip')}
                sx={{ px: 1.5, py: 0.25, fontSize: 12, color: 'var(--text-2)', borderColor: 'var(--line)', '&.Mui-selected': { bgcolor: '#1d4ed8', color: '#fff', '&:hover': { bgcolor: '#2563eb' } } }}>{tx('configureDrive.pwm')}</ToggleButton>
            </ToggleButtonGroup>
            {driveOn && variant && (() => {
              const devs = variantDevices(variants);
              const carriers = variantCarriers(variants, variant.device);
              const selStyle = { background: 'transparent', border: '1px solid var(--line)', borderRadius: 4, color: 'var(--text-0)', fontSize: 12, fontFamily: 'monospace', padding: '2px 4px', minWidth: 0 } as const;
              return (
                <>
                  {/* transistor: the device only; its technology (Si / GaN) and the other facts ride in the tooltip */}
                  <select value={variant.device} aria-label={tx('configureDrive.transistor')}
                    onChange={(e) => { const v = switchDevice(variants, variant, e.target.value); if (v) setDrive(choiceOf(v)); }}
                    title={[tx('configureDrive.transistorTip'), driveFactsTip].join('\n')}
                    style={{ ...selStyle, flex: '1 1 auto', maxWidth: 200 }}>
                    {devs.map((d) => (<option key={d.device} value={d.device} style={{ color: '#000' }}>{d.device}</option>))}
                  </select>
                  {/* PWM frequency: only the carriers computed for THIS transistor in this motor */}
                  <select value={Number(variant.carrier_hz)} aria-label={tx('configureDrive.frequency')}
                    onChange={(e) => { const v = switchCarrier(variants, variant, Number(e.target.value)); if (v) setDrive(choiceOf(v)); }}
                    title={tx('configureDrive.frequencyTip')}
                    style={{ ...selStyle, flex: '0 0 auto' }}>
                    {carriers.map((c) => (<option key={c} value={c} style={{ color: '#000' }}>{carrierLabel(c)}</option>))}
                  </select>
                </>
              );
            })()}
          </Box>
          {/* ONE reserved two-line slot: a refusal fills it, it never pushes the blocks below
              (the tiles on the right turn to "—" at the same time) */}
          <Box sx={{ height: 16, overflow: 'hidden' }}
            title={driveRefusals.length ? driveRefusals.map((r) => `${r.text}. ${r.tip}`).join('\n')
              : driveBuildMoved ? tx('configureDrive.buildScaledTip', { k: fmt(pwmScale, 2) })
                : pwmWithoutVariant ? tx('configureDrive.noVariantTip') : undefined}>
            {driveRefusals.length > 0 ? (
              <Typography sx={{ fontSize: 11, fontWeight: 700, color: '#f87171', lineHeight: '16px',
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                ⚠ {driveRefusals[0].text}{driveRefusals.length > 1 ? ` (+${driveRefusals.length - 1})` : ''}
              </Typography>
            ) : (driveBuildMoved || pwmWithoutVariant) ? (
              // a moved build keeps its PWM numbers, carried from the loaded build (owner 2026-10-19: never blank)
              <Typography sx={{ fontSize: 11, color: 'var(--text-3)', lineHeight: '16px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {tx(driveBuildMoved ? 'configureDrive.buildScaled' : 'configureDrive.noVariant')}
              </Typography>
            ) : null}
          </Box>


          </Box>
          </Box>
          {/* i18n-guard:end */}
        </Box>
        {/* battery | cross-section | side view (`picturesRow`; below the results on a phone) */}
        {!phone && picturesRow}
        </Box>

        {/* ── RESULT ── (min 360 px wide on a desktop/tablet; a phone column is narrower than that) */}
        <Box sx={{ flex: '2 1 460px', minWidth: phone ? 0 : 360, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
          {/* SEVEN ROWS — the same order as the Simulation summary card
              (user 2026-09-04: "the same for both simulation and configure"):
              1 torque · power · mass · efficiency · ripple · densities
              2 total loss · iron · copper · magnet · stator/rotor heat · loss density
              3 voltages + current density (unchanged)
              4 phase section · wire coating · lead cable · R phase · R line-line
              5 Ld · Lq · ψ_PM · Lq/Ld
              6 KV · Kt · Km · Km/mass
              7 demag koef · saturation koef · total koef */}
          {/* ONE red line (fixed height: it never moves the grid) — a propeller refusal, or the
              one-line overheat warning in EVERY cooling mode (owner 2026-10-12) */}
          {ctxDone && (
            <Typography sx={{ ...LABEL, fontSize: 11, lineHeight: '16px', height: 16, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              color: '#f87171', mb: -0.5 }} title={propLine ? `${propLine.text}. ${propLine.tip}` : undefined}>
              {propLine ? `⚠ ${propLine.text}` : ''}
            </Typography>
          )}
          {/* ONE flag, admins only (clients get no 3-D provenance line, owner 2026-08-24): the passport's k(L)
              table predates the 2026-11-24 fix, so only its reference value is used (motorScaling.end3dKTable) */}
          {isAdmin && result.k_end3d_stale && (
            <Tooltip title={tx('configure.kLStaleTip')}>
              <Typography sx={{ ...LABEL, fontSize: 11, lineHeight: '16px', color: '#fbbf24', alignSelf: 'flex-start' }}>
                {`⚑ ${tx('configure.kLStale')}`}
              </Typography>
            </Tooltip>
          )}
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            <MetricTile label={tx('configure.torque')} value={pointGate.accepted ? result.T_Nm : null} unit="N·m" d={1} base={baseRes.T_Nm} goodHi
              tip={`${tx('configure.torqueTip')} ${KT_BASIS_TIP(result.kt_km_basis)}`} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.power')} value={pointGate.accepted ? result.P_mech_W / 1000 : null} unit="kW" d={2} base={baseRes.P_mech_W / 1000} goodHi
              absLevel={propBad ? 'bad' : undefined} tip={[tx('configure.powerTip'), propBad && propLine ? propLine.text : ''].filter(Boolean).join(' ')} blankTip={pointBlankTip} />
            <MetricTile label={tx(result.mass_partial ? 'configure.massPartial' : 'configure.mass')} value={result.mass_kg} unit="kg" d={3}
              base={baseRes.mass_kg} goodHi={false}
              tip={`${tx(result.mass_partial ? 'configure.massPartialTip' : 'configure.massFullTip')}${result.mass_partial && massAnchor?.partial_reason ? ` (${massAnchor.partial_reason})` : ''}${result.mass_winding_known ? '' : ` ${tx('configure.massCopperUnscaledTip')}`}`} />
            {!result.mass_partial && (
              <MetricTile label={tx('configure.massActive')} value={result.mass_active_kg} unit="kg" d={3}
                base={baseRes.mass_active_kg} goodHi={false} tip={tx('configure.massActiveTip')} />
            )}
            <MetricTile label={tx('configure.efficiency')} value={sysEff.value} unit="%" d={1} base={baseSysEff ?? 0} goodHi
              absLevel={propBad ? 'bad' : undefined}
              tip={tx('configure.efficiencyTip')}
              blankTip={pointBlankTip} />
            {ref.passport.ripple0_pct != null && (
              <MetricTile label={tx('configure.tRipple')} value={ref.passport.ripple0_pct} unit="%" d={1}
                base={ref.passport.ripple0_pct} goodHi={false} tip={tx('configure.tRippleTip')} />
            )}
            {coggingShown && (
              <MetricTile label={tx('configure.cogging')} value={coggingValue(coggingShown)} unit="N·m" d={coggingDigits(coggingValue(coggingShown) ?? 0)}
                base={coggingValue(coggingShown) ?? 0} goodHi={false} tip={coggingTipText(coggingShown, tx)} />
            )}
            <MetricTile label={tx(result.mass_partial ? 'configure.tPerMassActive' : 'configure.tPerMass')} value={pointGate.accepted ? result.torque_per_mass : null} unit="N·m/kg" d={2} base={baseRes.torque_per_mass} goodHi tip={tx('configure.tPerMassTip')} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.pPerMass')} value={pointGate.accepted ? result.power_per_mass_W_kg / 1000 : null} unit="kW/kg" d={2} base={baseRes.power_per_mass_W_kg / 1000} goodHi tip={tx('configure.pPerMassTip')} blankTip={pointBlankTip} />
          </Box>
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            <MetricTile label={tx('configure.totalLoss')} value={pointGate.showMotorLosses ? totalLossShown(motorLoss_W, driveMode, drv) : null} unit="W" d={0}
              base={baseRes.P_loss_W} goodHi={false} tip={tx('configure.totalLossTip')}
              blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.ironLoss')} value={pointGate.showMotorLosses && lossAvailability.iron ? partTile.iron.value : null} unit="W" d={lossDigits(partTile.iron.value)} base={baseRes.P_fe_W} goodHi={false}
              tip={tx('configure.ironLossTip') + partTip(partTile.iron)} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.copperLoss')} value={pointGate.showMotorLosses && lossAvailability.copper ? partTile.copper.value : null} unit="W" d={lossDigits(partTile.copper.value)} base={baseRes.P_cu_W} goodHi={false} tip={copperBreakdownTip + partTip(partTile.copper)} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.magnetLoss')} value={pointGate.showMotorLosses && lossAvailability.magnet ? partTile.magnet.value : null} unit="W" d={lossDigits(partTile.magnet.value)} base={baseRes.P_mag_W} goodHi={false}
              tip={tx('configure.magnetLossTip') + partTip(partTile.magnet)} blankTip={pointBlankTip} />
            {/* ── HEAT TO REMOVE, per side — what the cooling is sized on ── */}
            <MetricTile label={tx('configure.statorHeat')} value={motorHeat?.stator_W ?? null} unit="W" d={0}
              base={baseRes.P_loss_stator_W} goodHi={false}
              tip={tx(result.loss_split_measured ? 'configure.statorHeatTipMeasured' : 'configure.statorHeatTipUnknown')}
              blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.rotorHeat')} value={motorHeat?.rotor_W ?? null} unit="W" d={0}
              base={baseRes.P_loss_rotor_W} goodHi={false}
              absLevel={result.loss_split_measured ? undefined : 'warn'}
              tip={tx(result.loss_split_measured ? 'configure.rotorHeatTipMeasured' : 'configure.rotorHeatTipUnknown')}
              blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.lossDensity')} value={pointGate.showMotorLosses ? lossDensityShown(result.loss_density_W_kg, motorLoss_W, driveMode, drv) : null} unit="W/kg" d={0}
              base={baseRes.loss_density_W_kg} goodHi={false} tip={tx('configure.lossDensityTip')} blankTip={pointBlankTip} />
            {/* ONE contiguous controller group at the end of the loss row (owner 2026-10-05): the PWM loss,
                the controller loss, then T_j, the efficiencies and P cont — same cells in Sine and PWM */}
            {lossTailTiles(driveMode, drv, pwmSplit).map(renderSpec)}
            {driveRowTiles(driveMode, drv, variant ? (devLimits[variant.device]?.t_j_max_c ?? null) : null, motorEfficiency(driveMode, drv, result.P_mech_W, motorLoss_W)).map(renderSpec)}
          </Box>
          {/* ── TEMPERATURES — ONE row in EVERY cooling mode (owner 2026-10-12: the separate
              "Estimated temperatures" block is gone), the same tiles from the first render ── */}
          {ctxDone && (
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
              {tempTiles.map(renderTemp)}
            </Box>
          )}
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            <MetricTile label={tx('configure.dcBusMin')} value={pointGate.accepted ? result.Vphase_peak_V * Math.sqrt(3) : null} unit="V" d={0} base={baseRes.Vphase_peak_V * Math.sqrt(3)} tip={tx('configure.dcBusMinTip')} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.vLinePeak')} value={pointGate.accepted ? result.Vline_peak_V : null} unit="V" d={1} base={baseRes.Vline_peak_V} tip={tx('configure.vLinePeakTip')} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.vPhasePeak')} value={pointGate.accepted ? result.Vphase_peak_V : null} unit="V" d={1} base={baseRes.Vphase_peak_V} tip={tx('configure.vPhasePeakTip')} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.vLineRms')} value={pointGate.accepted ? result.Vline_rms_V : null} unit="V" d={1} base={baseRes.Vline_rms_V} tip={tx('configure.vLineRmsTip')} blankTip={pointBlankTip} />
            <MetricTile label={tx('configure.vPhaseRms')} value={pointGate.accepted ? result.Vphase_rms_V : null} unit="V" d={1} base={baseRes.Vphase_rms_V} tip={tx('configure.vPhaseRmsTip')} blankTip={pointBlankTip} />
            {/* Absolute thresholds, not "vs reference": ≤12 A/mm² is a
                continuous-duty winding, ≤25 a short-peak one, above that the
                copper cooks whatever the reference did. */}
            <MetricTile label={tx('configure.currDensity')} value={J_A_mm2} unit="A/mm²" d={1} base={baseJ} tip={tx('configure.currDensityTip')}
              absLevel={J_A_mm2 <= 12 ? 'ok' : J_A_mm2 <= 25 ? 'warn' : 'bad'} />
          </Box>
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            {/* Phase copper section (user 2026-08-26) — the same quantity the
                Simulation card shows: strand area × parallel paths, so
                I_phase / A_phase is exactly the density above it. */}
            <MetricTile label={tx('configure.phaseSection')} value={A_phase_mm2} unit="mm²" d={2}
              base={baseA_phase} goodHi tip={tx('configure.phaseSectionTip')} />
            {/* Wire coating (user 2026-08-30) — measured copper over the measured
                winding window; turns and wire height move it, so the tuner can
                say when a variant stops being windable.  Absolute thresholds:
                hand-wound rectangular wire lives at ~45-60 %. */}
            {result.slot_fill_pct != null && (
              <MetricTile label={tx('configure.fillFactor')} value={result.slot_fill_pct} unit="%" d={1}
                base={p.slot_fill0_pct ?? result.slot_fill_pct} tip={tx('configure.fillFactorTip')}
                absLevel={result.slot_fill_pct <= 60 ? 'ok'
                          : result.slot_fill_pct <= 75 ? 'warn' : 'bad'} />
            )}
            {/* Nearest lead cable for that section (user 2026-08-26): gauge
                number + bare conductor diameter. */}
            <LeadCableTile section_mm2={A_phase_mm2} />
            <MetricTile label={coldBasisLabel} value={result.R_ohm * 1000} unit="mΩ" d={1} base={baseRes.R_ohm * 1000}
              tip={tx('configure.rPhaseTip')} />
            <MetricTile label={coldLineBasisLabel} value={result.R_ohm * 2000} unit="mΩ" d={1} base={baseRes.R_ohm * 2000}
              tip={tx('configure.rLineLineTip')} />
          </Box>
          {coldConstantsUnavailable ? (
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
              <MetricTile label={tx('configure.ld20c')} value={null} unit="mH" d={3} base={0}
                blankTip={tx('configure.coldConstantsUnavailable')} />
              <MetricTile label={tx('configure.lq20c')} value={null} unit="mH" d={3} base={0}
                blankTip={tx('configure.coldConstantsUnavailable')} />
              <MetricTile label={tx('configure.psiPm20c')} value={null} unit="mWb" d={2} base={0}
                blankTip={tx('configure.coldConstantsUnavailable')} />
              <MetricTile label={tx('configure.lqLd20c')} value={null} unit="" d={2} base={0}
                blankTip={tx('configure.coldConstantsUnavailable')} />
            </Box>
          ) : (result.Ld_mH != null || result.Lq_mH != null || result.psi_pm_mWb != null) && (
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
              {result.Ld_mH != null && (
                <MetricTile label="Ld" value={result.Ld_mH} unit="mH" d={3} base={baseRes.Ld_mH ?? result.Ld_mH} tip={tx('configure.ldTip')} />
              )}
              {result.Lq_mH != null && (
                <MetricTile label="Lq" value={result.Lq_mH} unit="mH" d={3} base={baseRes.Lq_mH ?? result.Lq_mH} tip={tx('configure.lqTip')} />
              )}
              {result.psi_pm_mWb != null && (
                <MetricTile label="ψ_PM" value={result.psi_pm_mWb} unit="mWb" d={2} base={baseRes.psi_pm_mWb ?? result.psi_pm_mWb} tip={tx('configure.psiPmTip')} />
              )}
              {result.Ld_mH != null && result.Lq_mH != null && result.Ld_mH > 0 && (
                <MetricTile label={tx('configure.lqLd')} value={result.Lq_mH / result.Ld_mH} unit="" d={2}
                  base={(baseRes.Ld_mH ?? result.Ld_mH) > 0
                    ? (baseRes.Lq_mH ?? result.Lq_mH) / (baseRes.Ld_mH ?? result.Ld_mH)
                    : result.Lq_mH / result.Ld_mH}
                  tip={tx('configure.lqLdTip')} />
              )}
            </Box>
          )}
          <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
            <MetricTile
              label={coldConstantsUnavailable ? tx('configure.kvNoLoad20c') : tx('configure.kvNoLoad')}
              value={coldConstantsUnavailable ? null : result.KV_rpm_per_Vline}
              unit="rpm/V" d={1} base={baseRes.KV_rpm_per_Vline}
              blankTip={coldConstantsUnavailable ? tx('configure.coldConstantsUnavailable') : undefined}
              blankColor={coldConstantsUnavailable ? '#60a5fa' : undefined}
              labelColor="#60a5fa" valueColor="#60a5fa" tip={tx('configure.kvTip')}
            />
            {(result.Kt_Nm_per_A != null || coldConstantsUnavailable) && (
              <MetricTile label={coldConstantsUnavailable ? tx('configure.kt20c') : tx('configure.kt')}
                value={coldConstantsUnavailable ? null : result.Kt_Nm_per_A} unit="N·m/A" d={3} base={baseRes.Kt_Nm_per_A ?? result.Kt_Nm_per_A ?? 0} goodHi
                blankTip={coldConstantsUnavailable ? tx('configure.coldConstantsUnavailable') : undefined}
                blankColor={coldConstantsUnavailable ? '#60a5fa' : undefined}
                labelColor="#60a5fa" valueColor="#60a5fa"
                tip={tx('configure.ktTip')} />
            )}
            {!coldConstantsUnavailable && result.Kt_load_Nm_per_A != null && (
              <MetricTile label={tx('configure.ktLoad')}
                value={result.Kt_load_Nm_per_A} unit="N·m/A" d={3} base={baseRes.Kt_load_Nm_per_A ?? result.Kt_load_Nm_per_A} goodHi
                labelColor="#60a5fa" valueColor="#60a5fa"
                tip={tx('configure.ktLoadTip')} />
            )}
            <MetricTile label={coldConstantsUnavailable ? tx('configure.km20c') : tx('configure.km')}
              value={coldConstantsUnavailable ? null : result.Km_Nm_sqrtW} unit="N·m/√W" d={3} base={baseRes.Km_Nm_sqrtW} goodHi
              blankTip={coldConstantsUnavailable ? tx('configure.coldConstantsUnavailable') : undefined}
              blankColor={coldConstantsUnavailable ? '#60a5fa' : undefined}
              labelColor="#60a5fa" valueColor="#60a5fa"
              tip={coldConstantsUnavailable ? undefined : tx('configure.kmTip')} />
            <MetricTile label={coldConstantsUnavailable ? tx('configure.kmPerMass20c') : tx('configure.kmPerMass')}
              value={coldConstantsUnavailable ? null : result.Km_per_mass} unit="N·m/(√W·kg)" d={3} base={baseRes.Km_per_mass} goodHi
              blankTip={coldConstantsUnavailable ? tx('configure.coldConstantsUnavailable') : undefined}
              blankColor={coldConstantsUnavailable ? '#60a5fa' : undefined}
              labelColor="#60a5fa" valueColor="#60a5fa" tip={coldConstantsUnavailable ? undefined : tx('configure.kmPerMassTip')} />
          </Box>
          {referenceTemperatureBasis && (
            <Typography title={referenceTemperatureBasis.sourceRecord}
              sx={{ color: 'var(--text-3)', fontSize: 12, mt: 0.5 }}>
              {tx('configure.referenceTemperatureBasis', {
                length: referenceTemperatureBasis.stackLengthMm,
                rpm: referenceTemperatureBasis.rpm,
                current: referenceTemperatureBasis.currentA,
                winding: referenceTemperatureBasis.windingC,
                magnet: referenceTemperatureBasis.magnetC,
                steel: referenceTemperatureBasis.steelC == null ? tx('configure.temperatureUnknown') : `${referenceTemperatureBasis.steelC}°C`,
              })}
            </Typography>
          )}
          {stackCoefficientsUnavailable ? (
            <Typography title={tx('configure.stackCoefficientsTip')}
              sx={{ color: 'var(--text-3)', fontSize: 12, mt: 0.5 }}>
              {referenceTemperatureBasis?.stackLengthMm != null
                ? tx('configure.stackCoefficientsOnlyAt', { mm: referenceTemperatureBasis.stackLengthMm })
                : tx('configure.stackCoefficientsOnlyAudited')}
            </Typography>
          ) : (result.demag_keep_pct != null || result.saturation_pct != null) && (
            <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
              {result.demag_keep_pct != null && (
                <MetricTile label={tx('configure.demagKoef')} value={result.demag_keep_pct} unit="%" d={2} base={baseRes.demag_keep_pct ?? 100} goodHi
                  tip={tx('configure.demagKoefTip')} />
              )}
              {result.saturation_pct != null && (
                <MetricTile label={tx('configure.saturationKoef')} value={result.saturation_pct} unit="%" d={1} base={baseRes.saturation_pct ?? 100} goodHi
                  tip={tx('configure.saturationKoefTip')} />
              )}
              {result.demag_keep_pct != null && result.saturation_pct != null && (
                <MetricTile label={tx('configure.totalKoef')} value={result.demag_keep_pct * result.saturation_pct / 100} unit="%" d={1}
                  base={(baseRes.demag_keep_pct ?? 100) * (baseRes.saturation_pct ?? 100) / 100} goodHi
                  tip={tx('configure.totalKoefTip')} />
              )}
            </Box>
          )}
          {/* NO 3D provenance line for clients (user's call 2026-08-24): every
              published reference ships WITH its measured Stage A correction
              baked into the numbers — the kitchen stays in the kitchen.  The
              k_end3d field remains in ScaledResult for admin tooling, and
              future test-bench correction factors will ride the same way. */}

          {/* The "wire coating (winding stack)" gauge was removed (user
              2026-09-02): the cross-section below shows the stack, the two
              winding sliders stop at the slot, and an over-limit design says
              "wire outside the stator" under them. */}

          {/* The wire-current banner is gone (user 2026-08-26: "we can already see
              Curr. density") — the current-density tile already says it, and
              the banner fired even when the current merely EQUALLED the cap.
              The cap still colours the current slider red. */}

          <Button onClick={addConfig} variant="contained" startIcon={<AddIcon />} disabled={!pointGate.accepted}
            title={!pointGate.accepted ? pointBlankTip : undefined}
            sx={{ textTransform: 'none', fontWeight: 700, bgcolor: '#1d4ed8', '&:hover': { bgcolor: '#2563eb' }, alignSelf: 'flex-start' }}>
            {tx('configure.addToComparison')}
          </Button>
        </Box>
        {phone && <Box sx={{ minWidth: 0 }}>{picturesRow}</Box>}
      </Box>

      {/* owner 2026-10-18: the two propeller-curve charts repeated the load chart below - only the load chart stays */}

      {/* Load chart (owner 2026-10-18): thrust per rotor on x, one switchable parameter, any of this motor's
          propellers - the S1 rows of the catalogue build, so it is withheld once the build knobs move. */}
      {pointGate.showBatteryDerived && propellerCoolingActive && propLoad && s1Die && s1Config && allowedProps.length > 0 && (
        <Box sx={{ px: 2, pb: 1.5 }}>
          {s1Moved
            ? <Typography sx={{ fontSize: 11.5, color: 'var(--text-3)' }}>{tx('propLoad.moved')}</Typography>
            : <PropellerLoadChart die={s1Die} config={s1Config} ambient={ambient} drive={s1Drive}
                pack={s1PackMin != null && s1PackMax != null ? { min: s1PackMin, max: s1PackMax } : null}
                escBusA={s1Req.escBusA} allowed={allowedProps} selectedId={propId}
                s1Reason={s1MotorReason} s1Rpm={s1MotorRpm} s1Label={s1MotorLabel}
                supplyRpm={s1Supply?.rpm ?? null} supplyReason={s1SupplyReason} supplyLabel={s1SupplyLabel} speedRpm={knobs.rpm} onRpmChange={setRpm} />}
          {!s1Moved && s1DriveFellBack && (
            <Typography sx={{ fontSize: 10.5, color: 'var(--text-3)', mt: 0.5 }}>
              {tx('configurePropeller.s1DriveFallback', { drive: s1Req.drive })}
            </Typography>
          )}
        </Box>
      )}

      {/* ── COMPARISON — ABOVE the geometry (user 2026-08-25): the client's
          one and only comparison view; the Compare tab is the engineer's. ── */}
      <Box sx={{ px: 2, pb: 1.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
          <Typography sx={{ fontSize: 13, fontWeight: 700, color: 'var(--text-0)' }}>{tx('configure.saved')}</Typography>
          <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{configs.length}</Typography>
          <Box sx={{ flex: 1 }} />
          {configs.length > 0 && (
            <Button onClick={() => setConfigs([])} size="small" sx={{ fontSize: 11, textTransform: 'none', color: '#7f1d1d' }}>{tx('configure.clearAll')}</Button>
          )}
        </Box>
        {configs.length === 0 ? (
          <Alert severity="info" sx={{ fontSize: 12 }}>{tx('configure.savedEmpty', { button: tx('configure.addToComparison') })}</Alert>
        ) : (
          <Box sx={{ overflow: 'auto' }}>
            <Box component="table" sx={{ borderCollapse: 'collapse', width: '100%' }}>
              <Box component="thead"><Box component="tr">
                <Box component="th" sx={{ ...TH, textAlign: 'left' }}>{tx('configure.colConfiguration')}</Box>
                {KNB_COLS.map((k) => <Box component="th" key={k.label} sx={TH}><GreekLabel text={k.label} /></Box>)}
                {RES_COLS.map((r) => <Box component="th" key={r.key} sx={TH}><GreekLabel text={r.label} />{r.unit ? <Box component="span" sx={{ color: 'var(--line)', fontWeight: 400, textTransform: 'none' }}> {r.unit}</Box> : null}</Box>)}
                <Box component="th" sx={{ ...TH, textAlign: 'center' }} />
                <Box component="th" sx={{ ...TH, textAlign: 'center' }}>✕</Box>
              </Box></Box>
              <Box component="tbody">
                {configs.map((c) => (
                  <Box component="tr" key={c.id} sx={{ '&:hover': { bgcolor: 'var(--panel-2)' } }}>
                    <Box component="td" sx={{ ...TD, textAlign: 'left', fontFamily: 'inherit', whiteSpace: 'nowrap' }}>
                      <Box component="span" onClick={() => loadConfig(c)} title={tx('configure.applyTip')}
                        sx={{ color: 'var(--text-1)', fontWeight: 600, cursor: 'pointer', '&:hover': { textDecoration: 'underline' } }}>{c.name}</Box>
                      <IconButton size="small" onClick={() => renameConfig(c)} title={tx('configure.rename')}
                        sx={{ color: 'var(--text-1)', p: 0.2, ml: 0.5, fontSize: 12 }}>✎</IconButton>
                    </Box>
                    {KNB_COLS.map((k) => <Box component="td" key={k.label} sx={TD}>{k.get(c)}</Box>)}
                    {RES_COLS.map((r) => <Box component="td" key={r.key} sx={TD}>{fmt(r.get(c), r.d)}</Box>)}
                    {/* Explicit apply (user's ask) — same action as clicking
                        the name, but discoverable. */}
                    <Box component="td" sx={{ ...TD, textAlign: 'center' }}>
                      <Button size="small" onClick={() => loadConfig(c)}
                        sx={{ fontSize: 10.5, py: 0, px: 0.9, minWidth: 0, textTransform: 'none',
                              color: 'var(--text-1)', border: '1px solid var(--line)' }}>
                        {tx('configure.apply')}
                      </Button>
                    </Box>
                    <Box component="td" sx={{ ...TD, textAlign: 'center' }}>
                      <IconButton size="small" onClick={() => delConfig(c.id)} sx={{ color: 'var(--text-1)', p: 0.25, '&:hover': { color: '#f87171' } }}><DeleteOutlineIcon sx={{ fontSize: 15 }} /></IconButton>
                    </Box>
                  </Box>
                ))}
              </Box>
            </Box>
          </Box>
        )}
      </Box>

      {/* ── BOOST CHARGING — generators only, and only when the machine has a
          pack.  A motor's Configure tab is unchanged.  UNDER the geometry
          (user 2026-09-02): the cross-section must stay in view while the
          winding knobs are turned, the charge map reads below it. ── */}
      {canCharge(p) ? (
        <Box sx={{ px: 2, pb: 1.5 }}>
          <ChargePanel p={p} knobs={scaleKnobs} poles={ref.poles} result={result}
            onPickCurrent={(I) => setKnobs((s) => ({ ...s, I_A: I }))} />
        </Box>
      ) : String(p.role ?? p.mode0 ?? '').toLowerCase() === 'generator' && !p.battery ? (
        <Box sx={{ px: 2, pb: 1.5 }}>
          <Typography sx={{ fontSize: 11, color: '#fbbf24' }}
            title={tx('configure.generatorNeedsPackTip')}>
            {tx('configure.generatorNeedsPack')}
          </Typography>
        </Box>
      ) : null}

      {/* ── PERFORMANCE VS SPEED ── */}
      {SHOW_CONFIGURE_CHARTS && (
        <Box sx={{ px: 2, pb: 1.5, ...holdSx }}>
          {pointGate.showBatteryDerived && batteryNumbers && <PerformanceCharts p={p} knobs={scaleKnobs} packMin={batteryNumbers.cells * batteryNumbers.min} packMax={batteryNumbers.cells * batteryNumbers.max} />}
        </Box>
      )}
      {narrow && (
        <Box role="status" aria-live="off" title={tx('configure.compactBarTip')}
          sx={{ position: 'sticky', bottom: 0, zIndex: 5, flex: '0 0 auto', display: 'flex', flexWrap: 'wrap', alignItems: 'center',
                // pr 8: the floating help button sits over the bar's right end on a phone.
                columnGap: 1.75, rowGap: 0.25, pl: 1.5, pr: 8, py: 0.6, bgcolor: 'var(--panel)', borderTop: '1px solid var(--line)',
                boxShadow: '0 -2px 8px rgba(0,0,0,0.18)', ...holdSx }}>
          {compactTiles.map((c) => (
            <Box key={c.id} sx={{ display: 'flex', alignItems: 'baseline', gap: 0.5, minWidth: 0 }}>
              <Typography sx={{ ...LABEL, fontSize: 10.5, lineHeight: 1 }}>{tx(c.labelKey)}</Typography>
              <Typography sx={{ fontSize: 14, fontWeight: 800, fontFamily: 'monospace', lineHeight: 1.2, whiteSpace: 'nowrap',
                color: c.value == null && c.display == null ? 'var(--text-3)'
                  : c.level === 'bad' ? '#f87171' : c.level === 'warn' ? '#fbbf24' : 'var(--text-0)' }}>
                {c.value == null && c.display == null ? '—' : (c.display ?? fmt(c.value as number, c.d))}
                {(c.value != null || c.display != null) && <Box component="span" sx={{ fontSize: 10, color: 'var(--text-3)', ml: 0.4 }}>{c.unit}</Box>}
              </Typography>
            </Box>
          ))}
          {propLine && (
            <Typography title={`${propLine.text}. ${propLine.tip}`}
              sx={{ fontSize: 11, fontWeight: 700, color: propBad ? '#f87171' : '#fbbf24', flex: '1 1 100%', minWidth: 0,
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {`⚠ ${propLine.text}`}
            </Typography>
          )}
        </Box>
      )}
      </>
      )}

      <TextPromptDialog state={askName} onClose={() => setAskName(null)} />
    </Box>
  );
};

export default ConfiguratorPanel;
