/** The first page and the menu of a FACTORY account (role "oem"): it starts on Production, and a page that has nothing for this account is not in
 *  the menu.  Interface only: every route stays gated on the server, and a page comes back by itself as soon as it has content (a motor was granted,
 *  a project was opened to the account).  Pure, `node --test` imports it. */

export const isFactoryAccount = (enforced: boolean, isAdmin: boolean, role: string): boolean => enforced && !isAdmin && role === 'oem';

/** What the account has: null = not known (not answered yet, or the question failed). */
export interface FactoryContent { motors: number | null; projects: number | null; settled: boolean }
export const NOTHING_KNOWN: FactoryContent = { motors: null, projects: null, settled: false };

const NEEDS: Readonly<Record<string, 'motors' | 'projects'>> = { motors: 'motors', compare: 'motors', model3d: 'motors', development: 'projects' };

/** Is this menu page shown to a factory account?  Production and Orders always.  Until the answers are in, the other pages wait; a failed question
 *  shows its page (never hide what could not be checked). */
export function factoryTabShown(id: string, c: FactoryContent): boolean {
  const need = NEEDS[id];
  if (!need) return true;
  const n = c[need];
  return n === null ? c.settled : n > 0;
}

/** The page a factory account starts on: Production instead of the Motors catalog (what an account without a remembered page gets); any other
 *  remembered page stays, a reload keeps the place. */
export const factoryLandingTab = (restored: string): 'production' | null => (restored === 'motors' ? 'production' : null);
