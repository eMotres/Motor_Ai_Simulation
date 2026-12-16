// The state of the Order panel of the BOM, as pure functions (owner 2026-11-30: «ордера пока не работают» - the "Make order" button was grey with no word
// about why).  The panel shows the FIRST reason in words next to the button.

export type OrderReason = 'nothing_picked' | 'no_supplier' | 'bad_motors' | 'bad_qty' | 'bad_spares';

export interface OrderInputs { picked: number; supplier: string; motorsOk: boolean; qtysOk: boolean; sparesOk: boolean }

/** Why "Make order" cannot be pressed yet, or null when it can. */
export function orderReason(i: OrderInputs): OrderReason | null {
  if (i.picked === 0) return 'nothing_picked';
  if (!i.supplier) return 'no_supplier';
  if (!i.motorsOk) return 'bad_motors';
  if (!i.qtysOk) return 'bad_qty';
  if (!i.sparesOk) return 'bad_spares';
  return null;
}

/** With exactly one manufacturer to choose from it is chosen; otherwise the choice stays as it is (empty = the panel asks). */
export function preselectSupplier(suppliers: ReadonlyArray<{ id: string }>, current: string): string {
  if (current) return current;
  return suppliers.length === 1 ? suppliers[0].id : '';
}
