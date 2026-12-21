// Stock (Orders design PR 4): what the server computed from received shop orders + corrections (GET /api/stock); here only search and sort.
/** A source names its production and order only to who may read that production's orders (server); otherwise shop + quantity. */
export interface StockSource { order_id?: string; number?: string; shop: string; shop_order_number?: string; die?: string; config?: string; status: string;
  received_on?: string | null; qty: number; currency: string; unit_cents?: number; landed_cents?: number }
export interface StockItem { key: string; code: string; mpn: string; description: string; part_id: string; qty: number; sources: StockSource[];
  corrections: number; location: string;
  /** a source order is only partly received: its whole to_stock is counted (step 1), so the count is not to be trusted blindly */
  partly_received?: boolean;
  /** average landed unit cost per currency; only for who sees order prices */
  unit_cost?: Record<string, number> }

/** One source as a short text: "<number> (<shop>): <qty>", or "<shop>: <qty>" when the number is not shared; a partly received order is marked. */
export function sourceText(s: StockSource, partly: string): string {
  const head = s.number ? `${s.number}${s.shop ? ` (${s.shop})` : ''}` : (s.shop || '?');
  return `${head}: ${s.qty}${s.status === 'partly_received' ? ` · ${partly}` : ''}`;
}

export function filterStock(items: readonly StockItem[], q: string, onlyInStock: boolean): StockItem[] {
  const s = q.trim().toLowerCase();
  return items.filter((it) => (!onlyInStock || it.qty > 0)
    && (!s || [it.code, it.mpn, it.description, it.location, ...it.sources.map((x) => x.number ?? '')].some((v) => String(v ?? '').toLowerCase().includes(s))));
}
