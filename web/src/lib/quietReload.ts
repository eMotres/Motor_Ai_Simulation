/**
 * May the page reload itself to take a new version?  Only on a phone that comes back to it (an app on the home screen is resumed from
 * memory for days and never asks for the page again; the owner saw a day-old page on 2026-12-24), after at least a minute away, and
 * only when nothing was typed or chosen since it was loaded.  Everybody else gets the bar with the Reload button.
 */
export const AWAY_MS = 60_000;

export function quietReload(s: { core: boolean; phone: boolean; awayMs: number; typed: boolean }): boolean {
  return s.core && s.phone && s.awayMs >= AWAY_MS && !s.typed;
}
