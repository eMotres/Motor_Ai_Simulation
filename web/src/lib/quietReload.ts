/**
 * May the page reload itself to take a new version?  (The bar with the Reload button is there in every other case.)
 *
 *   start   - the page that was just opened is older than the server: the browser restored it from its cache;
 *   back    - somebody comes back to the page: a phone after a minute (an app on the home screen is resumed from memory for days),
 *             a computer after a few minutes (owner 2026-12-26: a tab ran five releases behind);
 *   section - somebody opens another main section, a moment when the page changes anyway.
 *
 * Never when something was typed or chosen since the page was loaded, and on a computer never while something is unsaved or running
 * (`atRest`, lib/pageAtRest.ts): a deploy does not take away the page somebody works in (owner 2026-10-18).
 */
export const AWAY_MS = 60_000;
export const AWAY_COMPUTER_MS = 180_000;

export type ReloadMoment = 'start' | 'back' | 'section' | 'poll';

/** The part that is known at once; `true` still needs `atRest` where `needsRest` says so. */
export function quietReload(s: { applies: boolean; phone: boolean; moment: ReloadMoment; awayMs: number; typed: boolean }): boolean {
  if (!s.applies || s.typed) return false;
  if (s.moment === 'start') return true;
  if (s.moment === 'back') return s.awayMs >= (s.phone ? AWAY_MS : AWAY_COMPUTER_MS);
  return s.moment === 'section' && !s.phone;
}

export const needsRest = (s: { phone: boolean; moment: ReloadMoment }): boolean => !s.phone && s.moment !== 'start';
