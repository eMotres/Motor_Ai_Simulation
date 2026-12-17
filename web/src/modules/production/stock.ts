// Stock (Orders design PR 4): what the server computed from received shop orders + corrections (GET /api/stock); here only search and sort.
export interface StockSource { order_id: string; number: string; shop: string; shop_order_number?: string; die?: string; config?: string; status: string;
  received_on?: string | null; qty: number; currency: string; unit_cents?: number; landed_cents?: number }
export interface StockItem { key: string; code: string; mpn: string; description: string; part_id: string; qty: number; sources: StockSource[];
  corrections: number; location: string;
  /** average landed unit cost per currency; only for who sees order prices */
  unit_cost?: Record<string, number> }

export function filterStock(items: readonly StockItem[], q: string, onlyInStock: boolean): StockItem[] {
  const s = q.trim().toLowerCase();
  return items.filter((it) => (!onlyInStock || it.qty > 0)
    && (!s || [it.code, it.mpn, it.description, it.location, ...it.sources.map((x) => x.number)].some((v) => String(v ?? '').toLowerCase().includes(s))));
}
