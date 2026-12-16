// The total of an order in the Orders list (owner 2026-12-16: «надо в строке рисовать цену всего ордера»).  Pure, so it is tested without a browser.

/** One amount per currency, largest first ("1234.50 CNY · 80.00 USD"); '' when nothing is priced. */
export function totalText(totals: Record<string, number> | null | undefined): string {
  return Object.entries(totals ?? {}).filter(([, v]) => Number.isFinite(v) && v > 0)
    .sort((a, b) => b[1] - a[1]).map(([c, v]) => `${v.toFixed(2)} ${c}`).join(' · ');
}

/** Whether the total is incomplete: some lines of the order have no price yet (then the list says "3 of 5 priced" next to it). */
export const incomplete = (priced: number | null | undefined, lines: number): boolean => (priced ?? 0) < lines;
