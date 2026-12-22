// Order money also in euro, beside the order's own currency (owner 2026-12-22: «для тех, кто заходит не из Китая ... в юанях, чтобы было, и в евро,
// 2 колонки»).  The rate is the ECB reference rate the server caches daily (GET /api/orders/eur-rates): today's rate, a reading aid, never stored.
// Pure, so it is tested without a browser; the fetch is in useEurRates.ts.

/** Units of each currency per 1 EUR, with the ECB date. */
export interface EurRates { date: string; rates: Record<string, number> }

const CHINA_ZONES = new Set(['Asia/Shanghai', 'Asia/Urumqi', 'Asia/Chongqing', 'Asia/Chungking', 'Asia/Harbin', 'Asia/Kashgar', 'PRC']);
/** Whether the visitor sits in mainland China, by the time zone of his computer (the site keeps no IP geography). */
export const inChina = (zone: string | undefined): boolean => CHINA_ZONES.has(zone ?? '');

/** An amount in EUR; null when its currency has no known rate. */
export function toEur(amount: number, currency: string, fx: EurRates | null): number | null {
  if (!Number.isFinite(amount)) return null;
  if (currency === 'EUR') return amount;
  const rate = fx?.rates[currency];
  return rate && rate > 0 ? amount / rate : null;
}

/** Totals per currency as one EUR amount; null when nothing is priced or ONE currency has no rate (a partial sum would mislead). */
export function totalsToEur(totals: Record<string, number> | null | undefined, fx: EurRates | null): number | null {
  const rows = Object.entries(totals ?? {}).filter(([, v]) => Number.isFinite(v) && v > 0);
  if (!rows.length) return null;
  let sum = 0;
  for (const [cur, v] of rows) { const e = toEur(v, cur, fx); if (e === null) return null; sum += e; }
  return sum;
}

/** The EUR amount shown beside an amount of the BOM's cost block; null (nothing is shown) also when the amount is in EUR alone already. */
export function eurBeside(totals: Record<string, number>, fx: EurRates | null): number | null {
  return Object.entries(totals).some(([c, v]) => c !== 'EUR' && v > 0) ? totalsToEur(totals, fx) : null;
}

export const eurText = (v: number | null): string => (v === null ? '—' : `${v.toFixed(2)} EUR`);

/** "ECB 2026-12-21: 1 EUR = 8.2 CNY · 1.17 USD". */
export const rateText = (fx: EurRates): string => `ECB ${fx.date}: 1 EUR = ${Object.entries(fx.rates).map(([c, v]) => `${v} ${c}`).join(' · ')}`;
