/**
 * THE GEOMETRY OF AN OPTIMISER DESIGN, FIRST AND ALONE.
 *
 * Apply writes three things: the geometry, the operating point the design was
 * found at, and a new motor in the archive (lib/appliedAutoSave).  The answer of
 * the first write used to be thrown away: on a locked sheet (423) or a refused
 * value (422) the page still said "Applied", the current and the angle of the
 * design were written, and the archive filed the OLD sheet as a new motor that
 * carried the torque, the ripple and the efficiency of the optimiser's point.
 *
 * So the geometry goes first and nothing follows a refusal.  A locked die takes
 * the road a sweep point takes (lib/sweepApplyLocked.ts): it is released and the
 * design lands on the machine on screen as a draft; the die is not written.
 *
 * No fetch and no store in here, `node --test` drives it with plain functions.
 */
import type { GeometryApplyOutcome } from './geometryApplyOutcome.ts';
import { planLockedApply, refusedText } from './sweepApplyLocked.ts';
import type { FamilyCtxLike } from './sweepApplyLocked.ts';

/** What an Apply of the optimiser did.  `ok: false` = nothing of the design was written; `error` is the reason to show. */
export interface OptimizerApplyResult {
  ok: boolean;
  error?: string;
  /** The locked "die / configuration" that was released: the design is a draft on the machine on screen. */
  draftFrom?: string;
}

export interface OptimizerApplyDeps {
  /** PUT /api/geometry through the store: resolves for a refusal too. */
  write: (overrides: Record<string, number>) => Promise<GeometryApplyOutcome>;
  /** GET /api/family/context, null when it cannot be read. */
  context: () => Promise<FamilyCtxLike | null>;
  /** A sweep of this workspace is running: releasing the machine would stop it. */
  sweepRunning: () => Promise<boolean>;
  /** POST /api/family/deactivate; throws when the die could not be released. */
  release: (reason: string) => Promise<void>;
}

export async function writeOptimizerGeometry(
  overrides: Record<string, number>, deps: OptimizerApplyDeps,
): Promise<OptimizerApplyResult> {
  const first = await deps.write(overrides);
  if (first.ok) return { ok: true };
  const plan = planLockedApply(await deps.context(), first.refused, { sweepRunning: await deps.sweepRunning() });
  if (plan.kind === 'blocked') return { ok: false, error: plan.text };
  try {
    await deps.release('optimizer point applied as a draft');
  } catch (e: unknown) {
    return { ok: false, error: String((e as Error)?.message ?? e) };
  }
  const second = await deps.write(overrides);
  return second.ok
    ? { ok: true, draftFrom: plan.from }
    : { ok: false, error: `the design was refused even with no die loaded - ${refusedText(second.refused)}` };
}

/** Keys of the design that wait in the offline queue: the server still holds the old geometry, so the archive (a snapshot the
 *  server takes of its own geometry) would file the old sheet under the new numbers. */
export function designNotOnServer(
  overrides: Record<string, unknown>, pending: Record<string, unknown> | null | undefined,
): boolean {
  return !!pending && Object.keys(overrides).some((k) => k in pending);
}
