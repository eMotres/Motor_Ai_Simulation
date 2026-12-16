// The supplier's own placed orders (owner 2026-12-16): which ones still wait for his prices.  Pure, so it is tested without a browser.
import type { SupplierOrder } from './types';

/** The lines still without a valid quote of his, over all his orders (an expired quote counts as no price). */
export const unpricedTotal = (orders: ReadonlyArray<Pick<SupplierOrder, 'unpriced'>> | null | undefined): number =>
  (orders ?? []).reduce((n, o) => n + Math.max(0, o.unpriced || 0), 0);

/** His orders, those waiting for prices first (newest placed first inside each group); the list given is not changed. */
export function waitingFirst<T extends Pick<SupplierOrder, 'unpriced'> & { placed_on?: string | null }>(orders: readonly T[]): T[] {
  return [...orders].sort((a, b) => Number(b.unpriced > 0) - Number(a.unpriced > 0) || String(b.placed_on ?? '').localeCompare(String(a.placed_on ?? '')));
}

/** The remembered sub-tab of one production page (ProductionPage reads it with the same key). */
export const productionTabKey = (die: string, config: string): string => `production.tab.v1:${die}|${config}`;

/** "Orders waiting for your price" opens that production on its Quotes tab: the remembered tab is set first (guarded; storage off = no harm). */
export function rememberQuotesTab(die: string, config: string): void {
  try { window.localStorage.setItem(productionTabKey(die, config), JSON.stringify('quotes')); } catch { /* storage off: the page opens on its default tab */ }
}
