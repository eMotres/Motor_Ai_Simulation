// The Orders menu (owner 2026-12-17): every order the caller may see, one list.  The server (GET /api/orders) already returns only the
// permitted rows and fields; this file only filters, sorts and sums what arrived.  Money: totals per currency, never summed across currencies.

export interface AllOrderRow {
  id: string; number: string; die: string; config: string; list?: string;
  project: { id: string; title: string } | null; supplier: string; status: string;
  created_at?: string | null; placed_on?: string | null; paid_on?: string | null; paid?: boolean;
  lines: number; pieces: number;
  /** a purchase on an outside shop (shop_orders): the shop's own number and whether it arrived */
  kind?: 'shop'; shop_order_number?: string; received?: boolean; received_on?: string | null;
  /** only for who sees order prices (server) */
  totals?: Record<string, number>; priced?: number;
}
export interface OrdersFilter { status: string; supplier: string; production: string; year: string; q: string; newestFirst: boolean }
export const EMPTY_FILTER: OrdersFilter = { status: '', supplier: '', production: '', year: '', q: '', newestFirst: true };

export const productionOf = (r: AllOrderRow): string => `${r.die} / ${r.config}`;
export const yearOf = (r: AllOrderRow): string => String(r.created_at ?? '').slice(0, 4);

export function filterOrders(rows: readonly AllOrderRow[], f: OrdersFilter): AllOrderRow[] {
  const q = f.q.trim().toLowerCase();
  const out = rows.filter((r) => (!f.status || r.status === f.status) && (!f.supplier || r.supplier === f.supplier)
    && (!f.production || productionOf(r) === f.production) && (!f.year || yearOf(r) === f.year)
    && (!q || r.number.toLowerCase().includes(q) || String(r.shop_order_number ?? '').toLowerCase().includes(q)));
  const key = (r: AllOrderRow) => String(r.created_at ?? '');
  return out.sort((a, b) => (f.newestFirst ? key(b).localeCompare(key(a)) : key(a).localeCompare(key(b))));
}

/** The choices of each filter, from the rows themselves (sorted, unique). */
export function choices(rows: readonly AllOrderRow[]) {
  const uniq = (xs: string[]) => [...new Set(xs.filter(Boolean))].sort();
  return { status: uniq(rows.map((r) => r.status)), supplier: uniq(rows.map((r) => r.supplier)), production: uniq(rows.map(productionOf)),
    year: uniq(rows.map(yearOf)).reverse() };
}

/** Totals of the shown rows per currency (only rows that carry totals); never one number across currencies. */
export function totalsByCurrency(rows: readonly AllOrderRow[]): Array<{ currency: string; amount: number }> {
  const sum = new Map<string, number>();
  for (const r of rows) for (const [cur, v] of Object.entries(r.totals ?? {})) sum.set(cur, Math.round(((sum.get(cur) ?? 0) + v) * 100) / 100);
  return [...sum].sort(([a], [b]) => a.localeCompare(b)).map(([currency, amount]) => ({ currency, amount }));
}

export const showsMoney = (rows: readonly AllOrderRow[]): boolean => rows.some((r) => r.totals !== undefined);
