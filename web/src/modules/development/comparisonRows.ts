import { coggingDigits } from '../../lib/coggingTile.ts';
import type { ProjectMotor, MotorResult } from './types';
import { dutyInfoOf, filterToSpecPoints, type SpecPointRef } from './specPoints.ts';
import type { SharedComparisonColumn } from '../../components/compare/SharedComparisonTable';
import { comparisonNumber } from '../../components/compare/comparisonModel.ts';

export interface DevelopmentComparisonRow {
  id: string; variant: string; motor: ProjectMotor; result: MotorResult; hasResult: boolean;
  inputs: Record<string, unknown>; values: Record<string, unknown>; history: boolean; estimate: boolean;
}
const finite = (v: unknown): number | undefined => comparisonNumber(v);
const first = (...values: unknown[]) => values.find((v) => v !== null && v !== undefined && v !== '');
const temperaturePart = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')
  .replace(/_(?:maximum|max|temperature|temp)(?:_c)?$/, '');
const fixedTemperatureParts = new Set(['winding', 'windings', 'coil', 'coils', 'magnet', 'magnets', 'stator', 'rotor', 'bearing', 'bearings']);
const translatedTemperatureParts: Record<string, string> = {
  sleeve: 'sleeve', liner: 'liner', insulation: 'insulation', enamel: 'enamel', slot_fill: 'slotFill',
  gap_air: 'gapAir', pocket_air: 'pocketAir', shaft: 'shaft', housing: 'housing', coolant: 'coolant',
};
const mappedTemperature = (temperatures: Record<string, unknown>, aliases: string[]) => {
  for (const [key, value] of Object.entries(temperatures)) if (aliases.includes(temperaturePart(key))) {
    const number = finite(value); if (number !== undefined) return number;
  }
  return undefined;
};
/** Decimals of a result by its unit: a voltage of 48.213 V says no more than 48.2 V (below 10: two).  A unit that is not listed keeps three. */
const DIGITS: Record<string, number> = { V: 1, W: 1, '°C': 1, 'A/mm²': 1, '%': 2, 'N·m/kg': 2 };
const formatValue = (value: unknown, partial = false, t: (key: string) => string = (x) => x, unit?: string) => {
  if (value === null || value === undefined || value === '') return '-';
  if (typeof value === 'boolean') return value ? t('comparison.yes') : t('comparison.no');
  if (typeof value === 'number') return `${Number(value.toFixed(Math.max(DIGITS[unit ?? ''] ?? 3, Math.abs(value) < 10 ? 2 : 0)))}${partial ? '*' : ''}`;
  return `${String(value)}${partial ? '*' : ''}`;
};
/** `specPoints` (owner 2026-11-09): when given, a variant's duty rows are cut to the specification's points + one cold no-load duty
 *  (modules/development/specPoints.ts); nothing is cut when none of its duties matches. */
export function developmentComparisonRows(motors: ProjectMotor[], specPoints: SpecPointRef[] = []): DevelopmentComparisonRow[] {
  return motors.flatMap((motor) => {
    const projected: MotorResult[] = motor.results?.length ? motor.results : (motor.duties ?? []).map((duty) => ({ duty: typeof duty === 'string' ? duty : duty.name ?? '' }));
    const dutyRows: MotorResult[] = projected.length ? filterToSpecPoints(projected, dutyInfoOf, specPoints) : [{ duty: '' }];
    return dutyRows.map((result, index) => {
    const op = result.operating_point ?? {};
    const c = (result as MotorResult & { comparison?: Record<string, unknown> }).comparison ?? {};
    const die = motor.canonical_die ?? motor.die;
    const hasResult = result.has_result ?? (Object.keys(c).some((key) => key !== 'mass_partial') || Object.keys(result.electromagnetic ?? {}).length > 0 || Object.keys(result.stored_results ?? {}).length > 0);
    // Keep result columns empty for placeholders even if a legacy or malformed
    // payload carries comparison numbers without marking a computed result.
    const solved = hasResult ? c : {};
    const linePeakUnavailableReason = (
      (solved.line_peak_provenance !== undefined
        && solved.line_peak_provenance !== 'physical_terminal_peak')
      || solved.line_peak_physical === false || solved.v_line_peak_physical === false
    ) ? 'delta_equivalent_star' : undefined;
    const temperatures = solved.temperatures_c && typeof solved.temperatures_c === 'object' && !Array.isArray(solved.temperatures_c)
      ? solved.temperatures_c as Record<string, unknown> : {};
    // Key point columns (owner 2026-10-25): power, torque, speed, current and phase voltage peak on EVERY row.  Until a
    // solve exists, torque and power show the duty's requested targets, marked as targets.
    const rpmIn = finite(first(op.rpm, op.speed_rpm));
    const targetTorque = finite(op.torque_nm);
    const targetPowerW = finite(op.power_kw) !== undefined ? finite(op.power_kw)! * 1000
      : targetTorque !== undefined && rpmIn !== undefined ? targetTorque * rpmIn * Math.PI / 30 : undefined;
    const solvedTorque = finite(solved.torque_nm), solvedPower = finite(solved.power_w);
    const keyTorque = solvedTorque ?? targetTorque, keyPowerW = solvedPower ?? targetPowerW;
    const values: Record<string, unknown> = {
      torque: solvedTorque, power: solvedPower, efficiency: finite(solved.efficiency_pct),
      keyTorque, keyPowerKw: keyPowerW === undefined ? undefined : keyPowerW / 1000,
      keyTorqueTarget: solvedTorque === undefined && targetTorque !== undefined,
      keyPowerTarget: solvedPower === undefined && targetPowerW !== undefined,
      vPhase: finite(solved.v_phase_peak_v), k3d: finite(solved.k_3d),
      losses: finite(solved.p_loss_total_w), lossPartial: solved.loss_total_partial === true,
      pCu: finite(solved.p_cu_w), pFe: finite(solved.p_fe_w), pSolid: finite(solved.p_solid_w), pMag: finite(solved.p_mag_w), pMech: finite(solved.p_mech_total_w),
      mass: finite(solved.mass_kg), torqueMass: finite(solved.torque_to_mass_nm_kg), powerMass: solvedPower !== undefined && (finite(solved.mass_kg) ?? 0) > 0 ? solvedPower / finite(solved.mass_kg)! / 1000 : undefined, massPartial: solved.mass_partial === true, ripple: finite(solved.ripple_pct), cogging: finite(solved.cogging_pkpk_nm), coggingStale: solved.cogging_stale === true,
      vLine: linePeakUnavailableReason ? null : finite(solved.v_line_peak_v), linePeakUnavailableReason,
      vDc: finite(solved.v_dc_required_v), currentDensity: finite(solved.current_density_a_mm2),
      coilTemp: finite(solved.coil_temp_c) ?? mappedTemperature(temperatures, ['winding', 'windings', 'coil', 'coils']),
      magnetTemp: finite(solved.magnet_temp_c) ?? mappedTemperature(temperatures, ['magnet', 'magnets']),
      statorTemp: finite(solved.stator_temp_c) ?? mappedTemperature(temperatures, ['stator']),
      rotorTemp: finite(solved.rotor_temp_c) ?? mappedTemperature(temperatures, ['rotor']),
      bearingTemp: finite(solved.bearing_temp_c) ?? mappedTemperature(temperatures, ['bearing', 'bearings']),
      demagLoss: finite(solved.demag_loss_pct),
      // the shaft-power convention of these numbers (1 = core loss on the shaft, src/motor_ai_sim/shaft_convention.py)
      shaftConv: Number(solved.shaft_conv) === 1 || solved.shaft_convention === 'fe_on_shaft_k3d_v1' ? 1 : 0,
    };
    for (const [name, value] of Object.entries(temperatures)) {
      const part = temperaturePart(name);
      const number = finite(value);
      if (part && number !== undefined && !fixedTemperatureParts.has(part)) values[`temperature:${part}`] = number;
    }
    const duty = result.duty ?? '';
    const history = motor.kind === 'history';
    const variant = `${die} / ${motor.config}`;
    const provenance = (result as MotorResult & { provenance?: { kind?: string }; result_provenance?: string }).provenance;
    const estimate = provenance?.kind === 'estimate'
      || (result as MotorResult & { result_provenance?: string }).result_provenance === 'configure_interpolation'
      || solved.result_provenance === 'configure_interpolation';
    return { id: `${history ? motor.snapshot_id : 'motor'}/${die}/${motor.config}/${duty}/${index}`, variant, motor, result, hasResult, history, estimate,
      inputs: { die, config: motor.config, duty, current: first(op.current_arms, op.I_phase_rms_A, op.current_a, op.current_A, op.current_rms_a), rpm: first(op.rpm, op.speed_rpm), gamma: first(op.gamma_deg, op.gamma) }, values };
    });
  });
}
/** The largest irreversible loss of Br an operating point may have, % by volume (``demag_limit.BR_LOSS_LIMIT_PCT``). */
export const BR_LOSS_LIMIT_PCT = 2;
/** What may be ranked against what: the same duty of the project's motors.  A no-load point beside a peak says nothing about either. */
export const comparisonRankGroup = (row: DevelopmentComparisonRow): string => {
  const torque = finite(row.values.keyTorque);
  return torque !== undefined && Math.abs(torque) < 1e-9 ? 'no load' : String(row.inputs.duty ?? '').trim().toLowerCase();
};
export function developmentComparisonColumns(t: (key: string, args?: Record<string, unknown>) => string, rows: DevelopmentComparisonRow[] = []): SharedComparisonColumn<DevelopmentComparisonRow>[] {
  const input = (key: string, label: string, unit?: string): SharedComparisonColumn<DevelopmentComparisonRow> => ({ key, label: t(`comparison.column.${label}`), unit, kind: 'input', value: (r) => r.inputs[key], format: (v) => formatValue(v, false, t) });
  const result = (key: string, label: string, unit: string | undefined, better?: 'hi' | 'lo'): SharedComparisonColumn<DevelopmentComparisonRow> => ({ key, label: t(`comparison.column.${label}`), unit, kind: 'result', better, value: (r) => r.values[key], format: (v) => formatValue(v, false, t, unit) });
    const mass = result('mass', 'mass', 'kg', 'lo');
  mass.rankValues = (comparisonRows) => {
    const measured = comparisonRows.filter((r) => finite(r.values.mass) !== undefined);
    const full = measured.filter((r) => r.values.massPartial !== true);
    return (full.length ? full : measured).map((r) => r.values.mass);
  };
  mass.noColor = (r, comparisonRows) => r.values.massPartial === true
    && comparisonRows.some((row) => row.values.massPartial !== true && finite(row.values.mass) !== undefined);
  mass.format = (v, r) => formatValue(v, r.values.massPartial === true, t);
  mass.title = (_v, r) => r.values.massPartial === true ? t('comparison.partialMass') : undefined;
  const torqueMass = result('torqueMass', 'torqueMass', 'N·m/kg', 'hi');
  torqueMass.rankValues = (comparisonRows) => {
    const measured = comparisonRows.filter((r) => finite(r.values.torqueMass) !== undefined);
    const full = measured.filter((r) => r.values.massPartial !== true);
    return (full.length ? full : measured).map((r) => r.values.torqueMass);
  };
  torqueMass.noColor = (r, comparisonRows) => r.values.massPartial === true
    && comparisonRows.some((row) => row.values.massPartial !== true && finite(row.values.torqueMass) !== undefined);
  torqueMass.format = (v, r) => formatValue(v, r.values.massPartial === true, t, 'N·m/kg');
  torqueMass.title = mass.title;
  // power per mass on the same mass as the torque per mass, with the same star (owner 2026-12-26: every table shows it)
  const powerMass = result('powerMass', 'powerMass', 'kW/kg', 'hi');
  powerMass.rankValues = (comparisonRows) => {
    const measured = comparisonRows.filter((r) => finite(r.values.powerMass) !== undefined);
    const full = measured.filter((r) => r.values.massPartial !== true);
    return (full.length ? full : measured).map((r) => r.values.powerMass);
  };
  powerMass.noColor = (r, comparisonRows) => r.values.massPartial === true
    && comparisonRows.some((row) => row.values.massPartial !== true && finite(row.values.powerMass) !== undefined);
  powerMass.format = (v, r) => { const n = finite(v); return n === undefined ? '-' : `${n.toFixed(2)}${r.values.massPartial === true ? '*' : ''}`; };
  powerMass.title = mass.title;
  const losses = result('losses', 'totalLosses', 'W', 'lo');
  losses.rankValues = (comparisonRows) => {
    const measured = comparisonRows.filter((r) => finite(r.values.losses) !== undefined);
    const complete = measured.filter((r) => r.values.lossPartial !== true);
    return (complete.length ? complete : measured).map((r) => r.values.losses);
  };
  losses.noColor = (r, comparisonRows) => r.values.lossPartial === true
    && comparisonRows.some((row) => row.values.lossPartial !== true && finite(row.values.losses) !== undefined);
  losses.format = (v, r) => formatValue(v, r.values.lossPartial === true, t, 'W');
  losses.title = (_v, r) => r.values.lossPartial === true ? t('comparison.partialLosses') : undefined;
  const dynamicTemperatures = Array.from(new Set(rows.flatMap((row) => Object.keys(row.values).filter((key) => key.startsWith('temperature:'))))).sort()
    .map((key): SharedComparisonColumn<DevelopmentComparisonRow> => ({
      key, label: t('comparison.componentTemp', { part: translatedTemperatureParts[key.slice('temperature:'.length)]
        ? t(`comparison.temperaturePart.${translatedTemperatureParts[key.slice('temperature:'.length)]}`)
        : key.slice('temperature:'.length).replace(/_/g, ' ') }),
      unit: '°C', kind: 'result', better: 'lo', value: (r) => r.values[key], format: (v) => formatValue(v, false, t, '°C'),
    }));
  // Die and configuration are already in the row label (Variant) - no second copy of them (owner 2026-10-25).
  const keyPoint = (key: string, label: string, unit: string, targetFlag?: string, digits = 1): SharedComparisonColumn<DevelopmentComparisonRow> => ({
    key, label: t(`comparison.column.${label}`), unit, kind: 'input', value: (r) => r.values[key],
    format: (v, r) => { const n = finite(v); return n === undefined ? '-' : `${Number(n.toFixed(digits))}${targetFlag && r.values[targetFlag] === true ? '*' : ''}`; },
    title: (_v, r) => targetFlag && r.values[targetFlag] === true ? t('comparison.targetValue')
      : finite(r.values.k3d) !== undefined && key !== 'current' ? `${t('comparison.corrected3d')} (k_3d = ${Number(finite(r.values.k3d)!.toFixed(4))})` : undefined,
    cellColor: () => 'var(--text-1)',
  });
  const neutral = (column: SharedComparisonColumn<DevelopmentComparisonRow>) => ({ ...column, cellColor: () => 'var(--text-1)' });
  // a variant without any stored result is ONE sub-row that says so (owner 2026-10-26)
  const dutyColumn = neutral(input('duty', 'duty'));
  dutyColumn.format = (v, r) => (v !== undefined && v !== null && v !== '' ? String(v) : r.hasResult ? '-' : t('notComputed'));
  // TWO SHAFT-POWER CONVENTIONS IN ONE TABLE (owner 2026-11-25): an earlier run keeps its numbers, so its power, torque,
  // efficiency and torque density are marked "†" with the reason in the tooltip and nothing is ranked across the mix.
  const shaftMixed = new Set(rows.filter((r) => r.hasResult).map((r) => r.values.shaftConv)).size > 1;
  const conventionAware = (column: SharedComparisonColumn<DevelopmentComparisonRow>): SharedComparisonColumn<DevelopmentComparisonRow> => {
    if (!shaftMixed) return column;
    const fmt = column.format, title = column.title;
    return { ...column,
      format: (v, r) => `${fmt ? fmt(v, r) : formatValue(v, false, t)}${r.hasResult && r.values.shaftConv !== 1 ? '†' : ''}`,
      title: (v, r) => [r.hasResult && r.values.shaftConv !== 1 ? t('common:shaftConvOld') : '', title ? title(v, r) : '']
        .filter(Boolean).join(' ') || undefined,
      rankValues: () => [], noColor: () => true };
  };
  return [
    dutyColumn,
    conventionAware(keyPoint('keyPowerKw', 'power', 'kW', 'keyPowerTarget', 1)), conventionAware(keyPoint('keyTorque', 'torque', 'N·m', 'keyTorqueTarget', 1)),
    neutral(input('rpm', 'speed', 'rpm')), neutral(input('current', 'current', 'A')),
    keyPoint('vPhase', 'phasePeak', 'V', undefined, 1), neutral(input('gamma', 'gamma', '°')),
    conventionAware(result('efficiency', 'efficiency', '%', 'hi')),
    losses, result('pCu', 'copperLoss', 'W', 'lo'), result('pFe', 'ironLoss', 'W', 'lo'), result('pMag', 'magnetLoss', 'W', 'lo'), result('pSolid', 'solidLoss', 'W', 'lo'), result('pMech', 'mechanicalLoss', 'W', 'lo'),
    mass, conventionAware(torqueMass), conventionAware(powerMass), result('ripple', 'ripple', '%', 'lo'),
    (() => {
      // no-load cogging torque of the configuration, pk-pk (owner 2026-10-26); the digits follow its size
      const cogging = result('cogging', 'cogging', 'N·m', 'lo');
      cogging.format = (v) => { const n = finite(v); return n === undefined ? '-' : n.toFixed(coggingDigits(n)); };
      cogging.title = (_v, r) => r.values.coggingStale === true ? t('comparison.coggingStale') : undefined;
      return cogging;
    })(),
    (() => {
      const linePeak = result('vLine', 'linePeak', 'V', 'lo');
      linePeak.value = (row) => row.values.linePeakUnavailableReason ? null : row.values.vLine;
      linePeak.title = (_value, row) => row.values.linePeakUnavailableReason
        ? t('comparison.linePeakUnavailable') : undefined;
      return linePeak;
    })(), result('vDc', 'dcBus', 'V', 'lo'), result('currentDensity', 'currentDensity', 'A/mm²', 'lo'),
    result('coilTemp', 'coilTemp', '°C', 'lo'), result('magnetTemp', 'magnetTemp', '°C', 'lo'), result('statorTemp', 'statorTemp', '°C', 'lo'), result('rotorTemp', 'rotorTemp', '°C', 'lo'), result('bearingTemp', 'bearingTemp', '°C', 'lo'), ...dynamicTemperatures,
    (() => {
      // the computed loss and not "calculated with demagnetisation", which everybody read as "the magnet is demagnetised" (2026-12-27)
      const lost = result('demagLoss', 'demagLoss', '%');
      const over = (r: DevelopmentComparisonRow) => (finite(r.values.demagLoss) ?? 0) > BR_LOSS_LIMIT_PCT;
      lost.headerTitle = t('comparison.demagLossTip', { limit: BR_LOSS_LIMIT_PCT });
      lost.format = (v) => { const n = finite(v); return n === undefined ? '-' : n > 0 && n < 0.001 ? '<0.001' : String(Number(n.toFixed(n < 0.1 ? 3 : 2))); };
      lost.cellColor = (r) => (over(r) ? '#f87171' : undefined);
      lost.title = (_v, r) => (over(r) ? t('comparison.demagLossOver', { limit: BR_LOSS_LIMIT_PCT }) : undefined);
      return lost;
    })(),
  ];
}
