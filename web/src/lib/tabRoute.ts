/** Direct link to a calculation page: `/?tab=flow` opens Simulations, Flow and heat (CFD).  Pure (node --test imports it).
 *  Pages with an address of their own (admin, schemas, gears, flight, a strength run, projects, production, the agent's draft for Configure) are read elsewhere.
 *  `/?tab=static3d&die=<die>&config=<configuration>[&duty=<duty>][&run=<3-D run>]` also names the motor (owner 2026-12-28: a link to a stored 3-D run opened the page
 *  on whatever motor was loaded last): App loads it as a click in Motors does, so unsaved work is asked about first, and opens the page when the motor is there.
 *  A motor that cannot be opened is said in words (components/common/LinkedMotorDialog); the page of another motor is never shown in its place.
 *  A link GRANTS NOTHING: the page it names is still gated by the account's role, the motor by the server. */
export const LINKED_TABS = ['motors', 'geometry', 'cadEditor', 'materials', 'mesh', 'simulation', 'thermal', 'flow', 'mechanical', 'mechanical3d', 'propellers', 'static3d', 'controller', 'sweep', 'comparePoints', 'cost', 'orders'] as const;
export type LinkedTab = typeof LINKED_TABS[number] | 'compare';

export function tabRoute(pathname: string, search: string): LinkedTab | null {
  if (pathname !== '/' || typeof search !== 'string' || search.length > 600) return null;
  const q = new URLSearchParams(search);
  if (q.has('strength') || q.has('design')) return null;                // one strength run, an agent's draft: their own readers
  const want = (q.get('tab') ?? '').toLowerCase();
  if (want === 'cad_editor') return 'cadEditor';                        // its address from the time it stood in Admin
  if ((want === 'configure' || want === 'compare') && (q.has('die') || q.has('config'))) return 'compare';      // Configure of the motor the link names
  return LINKED_TABS.find((id) => id.toLowerCase() === want) ?? null;
}

export interface LinkedMotor { die: string; config: string; duty: string | null; run: string | null }
// a stored name may hold anything a person typed ("100 mm · 24s-28p"); it is only ever compared with the catalogue, never made into a path here
const name = (s: string | null): boolean => !!s && s.length <= 120 && s.trim() === s && !/[\u0000-\u001f\u007f/\\]/.test(s) && !s.includes('..');

/** The motor a page link names; null without one; 'bad' when it names half a motor or something that is no name (said in words, nothing is opened). */
export function tabMotor(pathname: string, search: string): LinkedMotor | 'bad' | null {
  const to = tabRoute(pathname, search);
  if (!to) return null;
  const q = new URLSearchParams(search), die = q.get('die'), config = q.get('config'), duty = q.get('duty'), run = q.get('run');
  if (die === null && config === null) return null;
  if (!name(die) || !name(config) || (duty !== null && !name(duty)) || (run !== null && !/^[A-Za-z0-9][A-Za-z0-9_.@-]{0,189}$/.test(run))) return 'bad';
  return { die: die as string, config: config as string, duty, run };
}

/** The address without the used-up `tab` and motor: a later reload restores the last page and motor as usual. */
export function withoutTab(search: string): string {
  const q = new URLSearchParams(search); for (const k of ['tab', 'die', 'config', 'duty', 'run']) q.delete(k);
  const rest = q.toString();
  return rest ? `/?${rest}` : '/';
}
