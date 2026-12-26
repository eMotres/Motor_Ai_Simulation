/**
 * Steps per electrical period — the eddy-run default and the picker's list.
 *
 * Owner decision 2026-09-26: runs with the coupled eddy solve (the Simulation
 * tab — eddy is always on there — the coupled loop, and the duty runs a report
 * quotes) default to 72 steps per period instead of 36/40.  BDF2 reads the L155
 * magnet loss −4.3 % at 36 steps and −1 % at 72
 * (docs/EDDY_TIME_INTEGRATION_2026-09-25.md §1).  The backend uses the same
 * number when a request names none (simulation/eddy_steps.py).
 *
 * It is a DEFAULT: the picker stays visible and any count the user picks is the
 * one solved («there should always be a choice»).  Optimizer screening keeps its own
 * count while the tab holds only this default (routes/optimization.py).
 *
 * Pure functions only — `lib/__tests__/eddySteps.test.mjs` restates them.
 */

export const EDDY_DEFAULT_STEPS = 72;

/** Owner 2026-09-27: reported torque ripple / cogging needs >= 9 samples per
 *  cogging cycle (docs/EDDY_PERIODIC_ACCEL_2026-09-26.md, ripple study: L155
 *  at 108 steps is within 1.3 % of 216).  Same rule as the backend's
 *  simulation/eddy_steps.ripple_grade_steps. */
export const RIPPLE_SAMPLES_PER_COGGING_CYCLE = 9;

const gcd = (a: number, b: number): number => (b ? gcd(b, a % b) : a);

/** Cogging cycles per ELECTRICAL period: lcm(Q, 2p) / p. */
export function coggingCyclesPerPeriod(numSlots: number, numPoles: number): number {
  const Q = Math.round(numSlots), P2 = Math.round(numPoles);
  if (!(Q > 0) || !(P2 >= 2)) return 0;
  const lcm = (Q * P2) / gcd(Q, P2);
  return Math.round(lcm / (P2 / 2));
}

/** The report-grade default: max(eddy default, 9 x cogging cycles/period). */
export function rippleGradeSteps(numSlots: number, numPoles: number): number {
  return Math.max(EDDY_DEFAULT_STEPS,
    RIPPLE_SAMPLES_PER_COGGING_CYCLE * coggingCyclesPerPeriod(numSlots, numPoles));
}

/** WHY the count is what it is.  The Simulation tab's OWN rule when it set the count (`stepsSource` 'eddy_default' and the count equals the
 *  machine's default): the ripple grade (9 samples per cogging cycle) when it raised the count above the eddy default, else the eddy
 *  default itself.  A count the user picked says so.  A machine loaded from the catalogue has no recorded source: the reason is
 *  derived from what is known (the count equals the machine's ripple grade) and says that the source is not recorded; any other count
 *  without a source reads `unrecorded`.  Never `null` for a positive count: the line never shows steps without a reason.  Uses the
 *  same helpers as the tab, so the rule is not stated twice. */
export type StepsReason =
  | { kind: 'ripple_grade'; steps: number; cycles: number; samples: number }
  | { kind: 'ripple_grade_unrecorded'; steps: number; cycles: number; samples: number }
  | { kind: 'eddy_default'; steps: number }
  | { kind: 'user'; steps: number }
  | { kind: 'unrecorded'; steps: number };

export function stepsReason(steps: number, source: unknown, numSlots: number, numPoles: number): StepsReason | null {
  if (!(steps > 0)) return null;
  const cycles = coggingCyclesPerPeriod(numSlots, numPoles);
  const grade = rippleGradeSteps(numSlots, numPoles);
  const raised = RIPPLE_SAMPLES_PER_COGGING_CYCLE * cycles > EDDY_DEFAULT_STEPS;
  if (source === 'user') return { kind: 'user', steps };
  if (source === 'eddy_default' && steps === grade) {
    return raised ? { kind: 'ripple_grade', steps, cycles, samples: RIPPLE_SAMPLES_PER_COGGING_CYCLE } : { kind: 'eddy_default', steps };
  }
  if (source !== 'eddy_default' && cycles > 0 && steps === grade && raised) {
    return { kind: 'ripple_grade_unrecorded', steps, cycles, samples: RIPPLE_SAMPLES_PER_COGGING_CYCLE };
  }
  return { kind: 'unrecorded', steps };
}

/** The tab's factory defaults before 2026-09-26.  A count equal to one of them
 *  with no record of who set it is the old default, not a choice. */
export const LEGACY_DEFAULT_STEPS: readonly number[] = [36, 40];

/** Who set the count: the eddy default, or the user. */
export type StepsSource = 'eddy_default' | 'user';

export const isStepsSource = (v: unknown): v is StepsSource =>
  v === 'eddy_default' || v === 'user';

/** Nearest count that fits the slip ring AS IT IS: a divisor of the ring's nodes per period (ties go up).  Only the PWM card uses it, to
 *  suggest a count that does not raise the ring.  It is NOT what a run does: since 2026-11-01 the solver raises the ring to any count that
 *  does not divide it and solves exactly the count asked for (fem_solver_2d, "FINE STEPS ARE LEGAL"). */
export function snapStepsToRing(v: number, ring: number): number {
  if (!(ring > 0) || !(v > 0)) return v;
  if (v > ring) return v;
  if (ring % v === 0) return v;
  let best = ring;
  for (let d = 1; d <= ring; d++)
    if (ring % d === 0 && (Math.abs(d - v) < Math.abs(best - v)
        || (Math.abs(d - v) === Math.abs(best - v) && d > best))) best = d;
  return best;
}

/** What the panel adopts from the shared config on mount.
 *
 *  `stored` is the config's count (else this browser's), `source` the config's
 *  record of who set it.  A recorded source is obeyed as is.  With no record:
 *  nothing stored, or one of the old factory defaults → the eddy default
 *  (`migratedFrom` names the old count so the panel can say so); any other
 *  count was chosen by someone and is kept as the user's. */
export function adoptSteps(stored: number | null, source: unknown): {
  steps: number; source: StepsSource; migratedFrom: number | null;
} {
  const n = typeof stored === 'number' && Number.isFinite(stored) && stored > 0
    ? Math.round(stored) : null;
  if (source === 'user' && n !== null)
    return { steps: n, source: 'user', migratedFrom: null };
  if (source === 'eddy_default')
    return { steps: n ?? EDDY_DEFAULT_STEPS, source: 'eddy_default', migratedFrom: null };
  if (n === null)
    return { steps: EDDY_DEFAULT_STEPS, source: 'eddy_default', migratedFrom: null };
  if (LEGACY_DEFAULT_STEPS.includes(n) && n !== EDDY_DEFAULT_STEPS)
    return { steps: EDDY_DEFAULT_STEPS, source: 'eddy_default', migratedFrom: n };
  return { steps: n, source: 'user', migratedFrom: null };
}

/** The counts of the two presets: optimisation, and the least a final point is solved at (simulation/mesh_presets on the server). */
export const PRESET_STEPS: readonly number[] = [48, 96];

/** The picker's list: the counts of the ring as it is, the presets' counts, the machine's default, the PWM suggestion (0 = none) and
 *  always the count that is set - the solver runs each of them as picked. */
export function stepsChoices(ringCounts: readonly number[], steps: number, defaultSteps: number, suggested: number): number[] {
  return Array.from(new Set([...ringCounts, ...PRESET_STEPS, steps, defaultSteps, suggested])).filter((n) => n > 0).sort((a, b) => a - b);
}

/** ONE line, or null, when this browser's old default was replaced.  A run is solved with the count that is set, whatever the ring. */
export function stepsNote(steps: number, migratedFrom: number | null): string | null {
  return migratedFrom === null ? null : `Steps ${migratedFrom} → ${steps}: eddy runs now default to ${EDDY_DEFAULT_STEPS}.`;
}
