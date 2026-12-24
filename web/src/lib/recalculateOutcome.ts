/**
 * What the parameter table says after "Recalculate", and whether the typed values stay in the fields.
 *
 * The table threw the typed values away and said "applied & saved to config" whatever the server answered: a value refused by the
 * validator or by a locked sheet jumped back to the old number under a line of success.
 */
import type { GeometryApplyOutcome } from './geometryApplyOutcome.ts';
import { refusedText } from './sweepApplyLocked.ts';

export function recalculateOutcome(s: {
  /** null = the page works without the server, the values are on the page only. */
  outcome: GeometryApplyOutcome | null;
  /** The write waits in the offline queue. */
  queued: boolean;
  /** The account writes the server's machine; otherwise the edit is in its own copy. */
  writesServer: boolean;
}): { keepTyped: boolean; error: boolean; message: string } {
  if (s.outcome && !s.outcome.ok) {
    return { keepTyped: true, error: true, message: `Not applied - ${refusedText(s.outcome.refused) || 'the server refused it'}. Your values are still in the fields.` };
  }
  const done = (message: string) => ({ keepTyped: false, error: false, message });
  if (!s.outcome || s.queued) return done('The server does not answer: the changes are on this page and are sent when it is back');
  return done(s.writesServer ? 'Geometry changes applied & saved to config' : 'Geometry changes applied to your copy');
}
