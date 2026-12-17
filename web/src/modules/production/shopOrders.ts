// Shop orders (Orders design PR 2): purchases on an outside shop, recorded to match the ERP.  The server (production/shop_orders.py) is the
// rule; this file only helps the form: an empty line, the total to the cent (integer cents, like the server's Decimal), the draft check.

export interface ShopLine { line_id?: string; code: string; mpn: string; description: string; part_id: string; qty: number | string; unit_price?: number | string }
export interface ShopFee { label: string; amount?: number | string }
export interface ShopOrder {
  id: string; number: string; kind: 'shop'; shop: string; shop_order_number: string; ordered_on: string | null; received_on: string | null;
  currency: string; status: string; notes: string; lines: ShopLine[]; fees: ShopFee[]; created_at: string; created_by: string;
  history?: Array<{ status: string; at: string; by: string }>;
  /** only for who sees order prices (server) */
  total?: number;
}
export const SHOP_STATES = ['ordered', 'shipped', 'partly_received', 'received', 'cancelled'] as const;
export const SHOP_CURRENCIES = ['EUR', 'USD', 'CNY', 'GBP', 'JPY', 'CHF', 'RUB'] as const;
export const isShopOrderId = (id: string | null | undefined): boolean => /^shp_/.test(String(id ?? ''));

export const emptyLine = (): ShopLine => ({ code: '', mpn: '', description: '', part_id: '', qty: 1, unit_price: '' });

const num = (v: unknown): number => { const n = Number(String(v ?? '').trim().replace(',', '.')); return Number.isFinite(n) ? n : NaN; };

/** Σ qty × unit price + Σ fees, to the cent (computed in 1/10000 units, rounded once, as the server does). */
export function draftTotal(lines: readonly ShopLine[], fees: readonly ShopFee[]): number {
  let t = 0;
  for (const ln of lines) t += Math.round(num(ln.qty) * Math.round(num(ln.unit_price) * 10000));
  for (const f of fees) t += Math.round(num(f.amount) * 10000);
  return Math.round(t / 100) / 100;
}

/** What blocks saving, as locale keys (empty = may save). */
export function draftProblems(d: { shop: string; currency: string; lines: readonly ShopLine[]; fees: readonly ShopFee[] }): string[] {
  const out: string[] = [];
  if (!d.shop.trim()) out.push('shopOrders.err.shop');
  if (!d.currency) out.push('shopOrders.err.currency');
  if (!d.lines.length) out.push('shopOrders.err.lines');
  if (d.lines.some((ln) => !ln.code.trim() && !ln.description.trim())) out.push('shopOrders.err.lineName');
  if (d.lines.some((ln) => !Number.isInteger(num(ln.qty)) || num(ln.qty) < 1)) out.push('shopOrders.err.qty');
  if (d.lines.some((ln) => !(num(ln.unit_price) >= 0)) || d.fees.some((f) => !(num(f.amount) >= 0))) out.push('shopOrders.err.money');
  return out;
}
