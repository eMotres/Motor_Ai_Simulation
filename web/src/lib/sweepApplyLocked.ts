/**
 * APPLYING A SWEEP POINT ONTO A LOCKED CONFIGURATION.
 *
 * Owner 2026-10-30: after a reload the page re-activated the family
 * configuration "CIANO56 400_80 vadim 6 / L90-...", whose die is locked.  The
 * sweep varies lamination keys (tooth_width, cut_width, magnet_fill_*); Apply
 * wrote them with `PUT /api/geometry`, the server answered 423 Locked (input
 * guard 4, `family.geometry_lock_check`) twice, and the owner saw a button that
 * "did nothing".
 *
 * A locked die is not edited: a different lamination is a different die.  Apply
 * therefore releases the locked context and writes the point onto the machine on
 * screen - a workspace DRAFT - and says so.  It never makes a die by itself
 * (owner 2026-11-12: "do not create a new die without explicitly saving it";
 * 2026-12-08: an archived "<die> vadim" copy came back after such an Apply): to
 * keep the point as a die the user presses "Save as new die" in the header strip
 * and names it.  The locked die is never written.
 *
 * Pure (no React, no fetch) so `node --test` pins the rules.
 */

export interface RefusedField { field: string; reason: string }

/** `/api/family/context` - the fields read here. */
export interface FamilyCtxLike {
  active?: boolean;
  die?: string | null;
  config?: string | null;
  duty?: string | null;
  die_locked?: boolean;
  config_locked?: boolean;
}

export type LockedApplyPlan =
  | { kind: 'draft'; from: string }
  | { kind: 'blocked'; text: string };

/** "tooth_width: locked by die 'X'; cut_width: ..." - the server's own words. */
export function refusedText(refused: ReadonlyArray<RefusedField> | null | undefined): string {
  const r = refused ?? [];
  return r.map((x) => (x.field && x.field !== '(geometry)' ? `${x.field}: ${x.reason}` : x.reason)).join('; ');
}

const names = (refused: ReadonlyArray<RefusedField>): string =>
  refused.map((x) => x.field).filter((f) => f && f !== '(geometry)').join(', ') || 'the swept geometry';

/**
 * What to do after `PUT /api/geometry` refused a picked point.
 *
 * - the active configuration is locked and no sweep is running -> the point is
 *   applied as a workspace draft on the machine on screen (no die is made);
 * - a sweep is running -> blocked: releasing the loaded machine would stop the
 *   running sweep (machine binding, #496);
 * - anything else (not a lock) -> blocked with the server's own reason.
 */
export function planLockedApply(
  ctx: FamilyCtxLike | null | undefined,
  refused: ReadonlyArray<RefusedField> | null | undefined,
  opts: { sweepRunning: boolean },
): LockedApplyPlan {
  const why = refusedText(refused);
  const locked = !!ctx?.active && !!ctx.die && (ctx.die_locked === true || ctx.config_locked === true);
  if (!locked) {
    return { kind: 'blocked', text: `the server refused the geometry${why ? ` - ${why}` : ''}` };
  }
  const where = `${ctx!.die}${ctx!.config ? ` / ${ctx!.config}` : ''}`;
  const lead = `${where} is locked, so ${names(refused ?? [])} cannot change on it`;
  if (opts.sweepRunning) {
    return { kind: 'blocked', text: `${lead}; a different lamination is another machine, and releasing the loaded one `
      + 'would stop the sweep that is still running. Stop the sweep, then Apply again.' };
  }
  return { kind: 'draft', from: where };
}

/** The line after a point landed on the machine on screen as a draft. */
export function draftNotice(from: string): string {
  return `${from} is locked - the point is applied to the machine on screen as a draft; ${from} is untouched. `
    + 'Use "Save as new die" in the header strip to keep it as a die.';
}
