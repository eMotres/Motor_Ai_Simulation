/** What a lift-off tile of the Mechanical tab says.
 *
 * The solver answers `null` for a joint that never opened, for one it could not
 * bracket, for one whose contact solve did not settle and for one that does not
 * exist.  The tile showed all four as a red dash.  `lift_off_status` says which
 * one it was; an answer stored before it existed has none and stays neutral.
 */
export type LiftOffState =
  | 'found' | 'from_standstill' | 'not_observed' | 'not_computed' | 'failed'
  | 'tension' | 'no_tension' | 'absent' | 'not_applicable';

export interface LiftOffInfo {
  status: LiftOffState;
  /** [last settled shut, first settled open], rpm */
  bracket_rpm?: number[] | null;
  /** the fastest speed whose solve settled, rpm */
  solved_to_rpm?: number | null;
}

export interface LiftOffView {
  kind: 'speed' | 'standstill' | 'above' | 'unknown' | 'none';
  rpm: number | null;
  tone: 'good' | 'bad' | 'warn' | 'neutral';
}

/** `needRpm` is the speed the joint has to reach shut. */
export function liftOffView(
  rpm: number | null | undefined, info: LiftOffInfo | undefined, needRpm: number,
): LiftOffView {
  if (typeof rpm === 'number' && Number.isFinite(rpm)) {
    return rpm <= 0
      ? { kind: 'standstill', rpm: 0, tone: 'bad' }
      : { kind: 'speed', rpm, tone: rpm > needRpm ? 'good' : 'bad' };
  }
  if (info?.status === 'failed' || info?.status === 'not_computed') {
    return { kind: 'unknown', rpm: null, tone: 'warn' };
  }
  if (info?.status === 'not_observed' && typeof info.solved_to_rpm === 'number') {
    return { kind: 'above', rpm: info.solved_to_rpm, tone: 'good' };
  }
  return { kind: 'none', rpm: null, tone: 'neutral' };
}
