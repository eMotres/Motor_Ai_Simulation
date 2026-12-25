// Shop orders (Orders design PR 2): purchases on an outside shop, recorded to match the ERP.  The server (production/shop_orders.py) is the
// rule; this file only helps the form: an empty line, the total to the cent (integer cents, like the server's Decimal), the draft check.

import type { TFunction } from 'i18next';

export interface ShopAllocation { die: string; config: string; part_id?: string; qty: number | string }
export interface ShopLine { line_id?: string; code: string; mpn: string; description: string; part_id: string; qty: number | string; unit_price?: number | string;
  /** the shop's own extended price when it differs from qty x unit (discount tiers); empty = qty x unit */
  line_total?: number | string | null;
  /** where the bought quantity goes (PR 3): productions + stock; bought = Σ allocations + to_stock (server-enforced).  Absent = all to this production. */
  allocations?: ShopAllocation[]; to_stock?: number | string }
/** One bucket of a shop order's money (server `landed`): goods + its share of the fees, in cents of the order's currency. */
export interface LandedRow { kind: 'production' | 'stock'; die?: string; config?: string; part_id?: string; code?: string; qty: number; goods_cents: number; fee_cents: number; landed_cents: number; currency: string }
export interface ShopFee { label: string; amount?: number | string }
export interface ShopOrder {
  id: string; number: string; kind: 'shop'; shop: string; shop_order_number: string; ordered_on: string | null; received_on: string | null;
  currency: string; status: string; notes: string; lines: ShopLine[]; fees: ShopFee[]; created_at: string; created_by: string;
  history?: Array<{ status: string; at: string; by: string }>;
  /** only for who sees order prices (server) */
  total?: number; landed?: LandedRow[];
}
export const SHOP_STATES = ['ordered', 'shipped', 'partly_received', 'received', 'cancelled'] as const;
export const SHOP_CURRENCIES = ['EUR', 'USD', 'CNY', 'GBP', 'JPY', 'CHF', 'RUB'] as const;
export const isShopOrderId = (id: string | null | undefined): boolean => /^shp_/.test(String(id ?? ''));

/** One shop order of a part, in words: number, shop, state, pieces, the day it was received or ordered. */
export const shopOrderText = (t: TFunction<'production', undefined>, o: { number?: string; shop?: string; status: string; ordered_on: string | null; received_on: string | null; qty: number }): string =>
  [o.number, o.shop, t(`shopOrders.status.${o.status}`, o.status), `${t('shopOrders.qty')} ${o.qty}`, (o.status === 'received' && o.received_on) || o.ordered_on].filter(Boolean).join(' · ');

/** The line with its BOM part changed: the pieces allocated to this production follow, so its Procurement counts them for the new part. */
export const withPart = (l: ShopLine, part_id: string, here: { die: string; config: string }): Partial<ShopLine> => ({
  part_id, ...(l.allocations ? { allocations: l.allocations.map((a) => (a.die === here.die && a.config === here.config ? { ...a, part_id } : a)) } : {}) });

export const emptyLine = (): ShopLine => ({ code: '', mpn: '', description: '', part_id: '', qty: 1, unit_price: '' });

const num = (v: unknown): number => { const n = Number(String(v ?? '').trim().replace(',', '.')); return Number.isFinite(n) ? n : NaN; };

/** Cents, half up, from a decimal text/number - in integer 1/10000 units so 1.005 is not 1.00499... */
const cents4 = (v4: number): number => Math.floor((v4 + 50) / 100);
const units4 = (v: unknown): number => Math.round(num(v) * 10000);

/** ONE rule with the server (shop_orders.line_cents): a line costs its entered line total, else qty x unit price rounded half up per line. */
export function lineCents(ln: ShopLine): number {
  if (ln.line_total !== undefined && ln.line_total !== null && String(ln.line_total).trim() !== '') return cents4(units4(ln.line_total));
  return cents4(num(ln.qty) * units4(ln.unit_price));
}

/** Σ line cents + Σ fee cents (each half up) - the purchase to the cent, as the server's total(). */
export function draftTotal(lines: readonly ShopLine[], fees: readonly ShopFee[]): number {
  const c = lines.reduce((s, ln) => s + lineCents(ln), 0) + fees.reduce((s, f) => s + cents4(units4(f.amount)), 0);
  return c / 100;
}

/** What blocks saving, as locale keys (empty = may save). */
/** Σ allocations + to stock = bought, for a line whose allocation was edited (an untouched line goes wholly to its production). */
export function allocationOk(ln: ShopLine): boolean {
  if (ln.allocations === undefined && (ln.to_stock === undefined || ln.to_stock === '')) return true;
  const a = (ln.allocations ?? []).reduce((s, x) => s + num(x.qty), 0);
  return a + num(ln.to_stock ?? 0) === num(ln.qty) && (ln.allocations ?? []).every((x) => Number.isInteger(num(x.qty)) && num(x.qty) >= 1);
}

/** Landed cost by production and stock, per currency, from the server's buckets (cents summed, then shown in units). */
export function landedByTarget(rows: readonly LandedRow[]): Array<{ target: string; qty: number; amount: number; currency: string }> {
  const m = new Map<string, { qty: number; cents: number; currency: string }>();
  for (const r of rows) {
    const key = r.kind === 'stock' ? 'stock' : `${r.die} / ${r.config}`;
    const cur = m.get(key) ?? { qty: 0, cents: 0, currency: r.currency };
    cur.qty += r.qty; cur.cents += r.landed_cents; m.set(key, cur);
  }
  return [...m].map(([target, v]) => ({ target, qty: v.qty, amount: v.cents / 100, currency: v.currency }));
}

export function draftProblems(d: { shop: string; currency: string; lines: readonly ShopLine[]; fees: readonly ShopFee[] }): string[] {
  const out: string[] = [];
  if (!d.shop.trim()) out.push('shopOrders.err.shop');
  if (!d.currency) out.push('shopOrders.err.currency');
  if (!d.lines.length) out.push('shopOrders.err.lines');
  if (d.lines.some((ln) => !ln.code.trim() && !ln.description.trim())) out.push('shopOrders.err.lineName');
  if (d.lines.some((ln) => !Number.isInteger(num(ln.qty)) || num(ln.qty) < 1)) out.push('shopOrders.err.qty');
  if (d.lines.some((ln) => !(num(ln.unit_price) >= 0)) || d.fees.some((f) => !(num(f.amount) >= 0))) out.push('shopOrders.err.money');
  if (d.lines.some((ln) => !allocationOk(ln))) out.push('shopOrders.err.allocation');
  return out;
}
