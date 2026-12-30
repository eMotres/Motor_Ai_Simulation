// Configure: the continuous (S1) limit with the chosen propeller (owner 2026-10-11).
//
// The number is the BACKEND's (`GET /api/propellers/{id}/s1`, motor_ai_sim.propeller_s1): the
// highest speed at which the steady winding and magnet temperatures stay inside their limits with
// that propeller as both the load and the only cooling.  This file only reads the answer and says
// what to print.  Pure functions: no fetch, no React.

export type S1Binding = 'winding' | 'magnet' | 'current' | 'voltage' | 'speed_range' | 'speed' | 'runaway'
  | 'controller' | 'battery_current' | 'demag' | 'loss_data' | 'nonconverged';

/** Why a scan that still passes stopped (the limit is then a LOWER bound). */
export type S1RangeEnd = 'propeller_data' | 'motor_speed_grid' | 'requested';

export interface S1SideLimit {
  rpm: number | null;
  binding: S1Binding | 'speed_range' | null;
  lower_bound: boolean;
  current_A?: number | null;
  battery_current_A?: number | null;
  controller_limit_A?: number | null;
  controller_bus_limit_A?: number | null;
}

export interface S1Limit {
  rpm: number;
  thrust_N: number;
  shaft_power_W: number;
  electrical_power_W: number | null;
  battery_power_W: number | null;
  current_A: number | null;
  T_winding_C: number | null;
  T_magnet_C: number | null;
  T_housing_C: number | null;
  air_speed_ms: number;
  binding: S1Binding;
  extrapolated: boolean;
  power_estimated: boolean;
  below_loss_grid: boolean;
  /** Voltage check of the passing limit point. */
  voltage?: { status?: 'ok' | 'infeasible' | 'unverified' } | null;
  angle_unverified?: boolean;
  loss_extrapolated?: boolean;
  /** false: the limit's slipstream lies outside the calibration anchors' range; null/absent: no range stated */
  calibration_in_range?: boolean | null;
  /** the scan ended still passing: `rpm` is a lower bound, `range_end` says why it stopped */
  lower_bound?: boolean;
  range_end?: S1RangeEnd;
  /** the backend's qualification codes (what the number rests on, omits, cannot check) */
  flags?: string[];
  drive_feasibility?: 'checked' | 'unknown' | 'failed';
  controller_limit_A?: number | null;
  /** an external ESC's continuous BUS current (checked against the battery current at the pack minimum) */
  controller_bus_limit_A?: number | null;
  battery_current_A?: number | null;
  cooling?: { slipstream_factor: number | null; slipstream_position: string | null;
              /** caller | model (bench-calibrated / transferred) | default (assumed 0.4) */
              slipstream_source?: string | null };
}

/** The board's cooling class, DECIDED BY THE SERVER from the machine (never a user choice):
 *  `slipstream` = the board in the propeller wash, evaluated at the operating point's wash speed;
 *  `favourable` = the passport's rated airflow. */
export type S1BoardCooling = 'favourable' | 'weak' | 'hot_motor' | 'slipstream';

/** The board build.  The two-device builds are the model's ESTIMATE drives (`_x2` the same board,
 *  `_x2_board2` the board scaled ×2) and are offered only where the S1 model carries them. */
export type S1BoardBuild = 'as_built' | 'x2' | 'x2_board2';

export const S1_BOARD_BUILDS: S1BoardBuild[] = ['as_built', 'x2', 'x2_board2'];

export function isBoardBuild(v: string): v is S1BoardBuild {
  return (S1_BOARD_BUILDS as string[]).includes(v);
}

/** The model drive id of one board build (the estimate builds are the variant id + a suffix). */
export function s1BuildDriveId(baseId: string, build: S1BoardBuild): string {
  return build === 'x2' ? `${baseId}_x2` : build === 'x2_board2' ? `${baseId}_x2_board2` : baseId;
}

/** The builds this S1 model offers for the Drive block's variant: `as_built` always (the variant
 *  itself), the two-device ones only when the model carries their drive ids.  Nothing learned yet
 *  (`available` null): as built only — the first request is always the unchanged one. */
export function s1BoardBuilds(available: readonly string[] | null | undefined, baseId: string): S1BoardBuild[] {
  const out: S1BoardBuild[] = ['as_built'];
  if (!available) return out;
  for (const b of S1_BOARD_BUILDS) {
    if (b !== 'as_built' && available.includes(s1BuildDriveId(baseId, b))) out.push(b);
  }
  return out;
}

/** The build a response's drive id stands for. */
export function s1BoardBuildOfId(did: string | null | undefined): S1BoardBuild {
  const s = String(did ?? '');
  return s.endsWith('_x2_board2') ? 'x2_board2' : s.endsWith('_x2') ? 'x2' : 'as_built';
}

/** The locale key of the board cooling class the server decided. */
export function s1BoardCoolingKey(bc: string | null | undefined): string {
  return bc === 'slipstream' ? 'configurePropeller.s1CoolSlipstream' : 'configurePropeller.s1CoolFavourable';
}

/** The locale key of a board build. */
export function s1BoardBuildKey(b: S1BoardBuild): string {
  switch (b) {
    case 'x2': return 'configurePropeller.s1BuildX2';
    case 'x2_board2': return 'configurePropeller.s1BuildX2Board2';
    default: return 'configurePropeller.s1BuildX1';
  }
}

/** The ESC the configuration ran on the bench (the model's default for the external-ESC drive). */
export interface S1ExternalEsc {
  name?: string | null;
  i_bus_cont_A?: number | null;
  i_phase_cont_A?: number | null;
  basis?: string | null;
}

export interface S1Result {
  propeller_id: string;
  die: string;
  config: string;
  ambient_c: number;
  limit: S1Limit | null;
  /** the motor's own limit and the supply's (controller / ESC / pack current) apart - the load chart's two lines */
  limit_motor?: S1SideLimit | null;
  limit_supply?: S1SideLimit | null;
  no_continuous_point: boolean;
  first_failure: S1Binding | null;
  monotone: boolean;
  limits: { winding_C: number; magnet_C: number; winding_basis: string; magnet_basis: string; rpm_max?: number | null };
  /** the propeller's tested speed range: the scan stops at 1.5 x its top */
  rpm_range_tested?: number[] | null;
  /** the drive the limit was computed for (Configure's selected one) */
  drive?: { id: string; kind: 'sine' | 'pwm' | 'external';
            /** the ONE board cooling class the machine decides (null: an external ESC) and why */
            board_cooling: string | null; board_cooling_basis?: string;
            I_cont_A: number | null; I_bus_cont_A?: number | null; name?: string | null };
  /** every drive id this S1 model offers (`sine`, the computed PWM variants, `external_esc`) */
  drives_available?: string[];
  /** the model's bench ESC (null: the model carries none, the user must give the current) */
  external_esc_default?: S1ExternalEsc | null;
  /** the motor model: a thermal calibration is present when the lumped network was fitted to FEM */
  model?: { thermal_calibration?: Record<string, unknown> | null; angle_unverified?: boolean };
}

const G0 = 9.80665;

/** Which controller the S1 line is computed for: the Drive block's (sine / computed PWM variant) or
 *  an EXTERNAL ESC (no board model; its continuous bus current is typed, else the model's bench ESC). */
export type S1Controller = 'drive' | 'external';

export const EXTERNAL_ESC = 'external_esc';

/** The `drive` and the ESC bus current of the S1 request.  A blank / non-positive typed current
 *  sends none, so the backend takes the model's bench ESC (or reports the limit as unknown).  Our
 *  drive carries the board build in the drive id (the model's `_x2` / `_x2_board2` estimate
 *  variants).  The board cooling is never sent: the server decides it from the machine. */
export function s1DriveRequest(ctrl: S1Controller, driveBlockId: string, escBusTxt: string | null | undefined,
                               build: S1BoardBuild = 'as_built'
): { drive: string; escBusA: number | null } {
  if (ctrl !== 'external') return { drive: s1BuildDriveId(driveBlockId, build), escBusA: null };
  const v = parseFloat(String(escBusTxt ?? '').replace(',', '.'));
  return { drive: EXTERNAL_ESC, escBusA: Number.isFinite(v) && v > 0 ? v : null };
}

/** The cache key of one S1 request: every parameter that changes the answer (the board build is
 *  already inside `drive` as the `_x2` / `_x2_board2` suffix). */
export function s1CacheKey(id: string, die: string, config: string, ambientC: number, drive: string,
                           pack: { min: number; max: number } | null, escBusA: number | null): string {
  return `${id}|${die}|${config}|${ambientC.toFixed(1)}|${drive}|${pack ? `${pack.min.toFixed(2)}-${pack.max.toFixed(2)}` : ''}|${escBusA ?? ''}`;
}

/** The locale key of what stops the speed. */
export function s1BindingKey(b: S1Binding | null | undefined): string {
  switch (b) {
    case 'winding': return 'configurePropeller.s1BindWinding';
    case 'magnet': return 'configurePropeller.s1BindMagnet';
    case 'current': return 'configurePropeller.s1BindCurrent';
    case 'voltage': case 'speed': return 'configurePropeller.s1BindVoltage';
    case 'speed_range': return 'configurePropeller.s1BindGrid';
    case 'runaway': return 'configurePropeller.s1BindRunaway';
    case 'controller': return 'configurePropeller.s1BindController';
    case 'battery_current': return 'configurePropeller.s1BindBattery';
    case 'demag': return 'configurePropeller.s1BindDemag';
    case 'loss_data': return 'configurePropeller.s1BindLossData';
    case 'nonconverged': return 'configurePropeller.s1BindNonconverged';
    default: return 'configurePropeller.s1BindUnknown';
  }
}

/**
 * A side limit that is a BOUND (`lower_bound`: the scan ended still passing - the motor holds continuously all the way
 * to the top of the speeds it was scanned over): why the scan ended there, from the answer itself.  The top is the lower
 * of the passport's speed range (`limits.rpm_max`) and 1.5 x the propeller's highest tested speed (beyond that the
 * propeller data is not extrapolated) - motor_ai_sim.propeller_s1.s1_rating.  The load chart then still draws the line,
 * labelled as a bound (owner 2026-10-19: «для этого пропеллера нет ограничения S1 на графике»).
 */
export function s1BoundEnd(rpm: number, r: Pick<S1Result, 'limit'> & { rpm_range_tested?: number[] | null;
                           limits?: { rpm_max?: number | null } | null }): S1RangeEnd {
  const near = (a: number | null | undefined) => a != null && Number.isFinite(a) && Math.abs(a - rpm) <= Math.max(1, 1e-3 * rpm);
  const tested = r.rpm_range_tested?.[1];
  if (tested != null && near(1.5 * tested)) return 'propeller_data';
  if (near(r.limits?.rpm_max ?? null)) return 'motor_speed_grid';
  return r.limit?.range_end ?? 'motor_speed_grid';
}

/** The locale key of why a still-passing scan stopped. */
export function s1RangeEndKey(e: S1RangeEnd | null | undefined): string {
  switch (e) {
    case 'propeller_data': return 'configurePropeller.s1EndProp';
    case 'requested': return 'configurePropeller.s1EndRequested';
    default: return 'configurePropeller.s1EndGrid';
  }
}

/** The backend's qualification code -> its tooltip sentence (unknown codes are skipped, not guessed). */
const FLAG_KEYS: Record<string, string> = {
  thermal_uncalibrated: 'configurePropeller.s1FlagThermalUncalibrated',
  thermal_extrapolated: 'configurePropeller.s1FlagCalibratedOutside',
  slipstream_uncalibrated: 'configurePropeller.s1FlagSlipstream',
  slipstream_bench: 'configurePropeller.s1FlagSlipstreamBench',
  slipstream_transferred: 'configurePropeller.s1FlagSlipstreamTransferred',
  esc_external: 'configurePropeller.s1FlagEscExternal',
  esc_loss_omitted: 'configurePropeller.s1FlagEscLoss',
  prop_extrapolated: 'configurePropeller.s1FlagExtrapolated',
  prop_power_estimated: 'configurePropeller.s1FlagEstimated',
  below_loss_grid_speed: 'configurePropeller.s1FlagBelowGrid',
  below_loss_grid_current: 'configurePropeller.s1FlagBelowGridCurrent',
  loss_extrapolated: 'configurePropeller.s1FlagLossExtrapolated',
  voltage: 'configurePropeller.s1FlagVoltage',
  angle_unverified: 'configurePropeller.s1FlagAngleUnverified',
  pwm_omitted: 'configurePropeller.s1FlagPwmOmitted',
  pwm_unavailable: 'configurePropeller.s1FlagPwmUnavailable',
  mech_omitted: 'configurePropeller.s1FlagMechOmitted',
  voltage_unverified: 'configurePropeller.s1FlagVoltageUnverified',
  demag_reference_only: 'configurePropeller.s1FlagDemagRef',
  demag_unknown: 'configurePropeller.s1FlagDemagUnknown',
  drive_failed: 'configurePropeller.s1FlagDriveFailed',
  drive_unknown: 'configurePropeller.s1FlagDriveUnknown',
  battery_current_unknown: 'configurePropeller.s1FlagBatteryUnknown',
};

export type S1Line =
  | { kind: 'limit'; rpm: number; thrust_kgf: number; shaft_W: number; electrical_W: number | null;
      bindingKey: string; flagKeys: string[]; limit: S1Limit;
      /** the scan ended still passing: print ≥ rpm and the reason, never "up to" */
      lowerBound: boolean; rangeEndKey: string | null }
  | { kind: 'none'; bindingKey: string; reasonKey?: string; angleUnverifiedKey?: string };

/** What the one Configure line says, or null when there is nothing to say (no answer yet, or an
 *  answer for another propeller / configuration than the one on screen — never a stale number). */
export function s1Line(r: S1Result | null | undefined, propId: string | null, config: string | null): S1Line | null {
  if (!r || !propId || r.propeller_id !== propId || (config != null && r.config !== config)) return null;
  if (!r.limit) return { kind: 'none', bindingKey: s1BindingKey(r.first_failure),
    ...(r.first_failure === 'voltage' ? { reasonKey: 'configurePropeller.s1FlagVoltage' } : {}),
    ...(r.model?.angle_unverified ? { angleUnverifiedKey: 'configurePropeller.s1FlagAngleUnverified' } : {}) };
  const L = r.limit;
  const flagKeys: string[] = [];
  if (Array.isArray(L.flags)) {
    // the backend names every qualification itself (schema-2 models)
    if (r.model?.thermal_calibration && !L.flags.some((f) => f.startsWith('thermal_'))) {
      flagKeys.push('configurePropeller.s1FlagCalibrated');
    }
    for (const f of L.flags) if (FLAG_KEYS[f]) flagKeys.push(FLAG_KEYS[f]);
  } else {
    if (L.extrapolated) flagKeys.push('configurePropeller.s1FlagExtrapolated');
    if (L.power_estimated) flagKeys.push('configurePropeller.s1FlagEstimated');
    if (L.below_loss_grid) flagKeys.push('configurePropeller.s1FlagBelowGrid');
    if (L.angle_unverified) flagKeys.push('configurePropeller.s1FlagAngleUnverified');
    if (L.loss_extrapolated) flagKeys.push('configurePropeller.s1FlagLossExtrapolated');
    if (r.model?.thermal_calibration) {
      flagKeys.push(L.calibration_in_range === false
        ? 'configurePropeller.s1FlagCalibratedOutside' : 'configurePropeller.s1FlagCalibrated');
    }
  }
  if ((L.binding === 'voltage' || L.voltage?.status === 'infeasible')
      && !flagKeys.includes('configurePropeller.s1FlagVoltage')) flagKeys.push('configurePropeller.s1FlagVoltage');
  if (!r.monotone) flagKeys.push('configurePropeller.s1FlagBands');
  const lowerBound = L.lower_bound === true || L.binding === 'speed_range';
  return { kind: 'limit', rpm: L.rpm, thrust_kgf: L.thrust_N / G0, shaft_W: L.shaft_power_W,
           electrical_W: L.electrical_power_W, bindingKey: s1BindingKey(L.binding), flagKeys, limit: L,
           lowerBound, rangeEndKey: lowerBound ? s1RangeEndKey(L.range_end) : null };
}
