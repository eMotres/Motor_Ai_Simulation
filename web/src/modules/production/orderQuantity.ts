// The production's order quantity, changed on the page (owner 2026-12-17: «поменять количество заказов корпусов ... с 4 на 3. Есть такой
// интерфейс вообще в производстве?»).  PATCH .../order-quantity (editors, audited): the motor list's per-motor order totals follow,
// per-order rows keep their fixed quantity, the tooling list does not follow it.

export const MAX_ORDER_QUANTITY = 1_000_000;

/** A whole number from 0 (the server's own rule), or null. */
export function parseOrderQuantity(text: string): number | null {
  const s = text.trim();
  if (!/^\d+$/.test(s)) return null;
  const n = Number(s);
  return Number.isSafeInteger(n) && n <= MAX_ORDER_QUANTITY ? n : null;
}
