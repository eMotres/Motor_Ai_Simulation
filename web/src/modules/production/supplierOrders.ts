// The supplier's own placed orders (owner 2026-12-16): which ones still wait for his prices.  Pure, so it is tested without a browser.
import type { SupplierOrder } from './types';

type Waiting = Pick<SupplierOrder, 'unpriced'> & { pending?: number };

/** The lines of one order that wait for him: no valid quote yet, or a price of his not submitted yet (owner 2026-12-16). */
export const waitingOf = (o: Waiting): number => Math.max(0, o.unpriced || 0) + Math.max(0, o.pending || 0);

/** The lines waiting for him over all his orders. */
export const unpricedTotal = (orders: ReadonlyArray<Waiting> | null | undefined): number => (orders ?? []).reduce((n, o) => n + waitingOf(o), 0);

/** His orders, those waiting for him first (newest placed first inside each group); the list given is not changed. */
export function waitingFirst<T extends Waiting & { placed_on?: string | null }>(orders: readonly T[]): T[] {
  return [...orders].sort((a, b) => Number(waitingOf(b) > 0) - Number(waitingOf(a) > 0) || String(b.placed_on ?? '').localeCompare(String(a.placed_on ?? '')));
}

/** "Submit prices" is possible when at least one line has a price of his now; "Submit again" when he submitted before. */
export const submitLabel = (o: { submitted_at?: string | null }): 'submit' | 'submitAgain' => (o.submitted_at ? 'submitAgain' : 'submit');

/** The remembered sub-tab of one production page (ProductionPage reads it with the same key). */
export const productionTabKey = (die: string, config: string): string => `production.tab.v1:${die}|${config}`;

/** A row of "What you need to do" opens its production on the tab that does it: the remembered tab is set first (guarded, like below). */
export function rememberProductionTab(die: string, config: string, tab: string): void {
  try { window.localStorage.setItem(productionTabKey(die, config), JSON.stringify(tab)); } catch { /* storage off: the page opens on its default tab */ }
}

/** "Orders waiting for your price" opens that production on its Quotes tab: the remembered tab is set first (guarded; storage off = no harm). */
export function rememberQuotesTab(die: string, config: string): void {
  try { window.localStorage.setItem(productionTabKey(die, config), JSON.stringify('quotes')); } catch { /* storage off: the page opens on its default tab */ }
}
