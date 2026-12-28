/** Direct link to a calculation page: `/?tab=flow` opens Simulations, Flow and heat (CFD).  Pure (node --test imports it).
 *  Pages with an address of their own (admin, schemas, gears, flight, a strength run, projects, production, the agent's draft for Configure) are read elsewhere.
 *  A link GRANTS NOTHING: the page it names is still gated by the account's role. */
export const LINKED_TABS = ['motors', 'geometry', 'materials', 'mesh', 'simulation', 'thermal', 'flow', 'mechanical', 'propellers', 'static3d', 'controller', 'sweep', 'comparePoints', 'cost', 'orders'] as const;
export type LinkedTab = typeof LINKED_TABS[number];

export function tabRoute(pathname: string, search: string): LinkedTab | 'admin' | null {
  if (pathname !== '/' || typeof search !== 'string' || search.length > 200) return null;
  const q = new URLSearchParams(search);
  if (q.has('strength') || q.has('design')) return null;                // one strength run, an agent's draft: their own readers
  const want = (q.get('tab') ?? '').toLowerCase();
  if (want === 'cad_editor') return 'admin';
  return LINKED_TABS.find((id) => id.toLowerCase() === want) ?? null;
}

/** The address without the used-up `tab`: a later reload restores the last page as usual. */
export function withoutTab(search: string): string {
  const q = new URLSearchParams(search); q.delete('tab');
  const rest = q.toString();
  return rest ? `/?${rest}` : '/';
}
