/** The state machine of the BOM's Order mode (owner 2026-11-30: «Я выбрал CNC детали, нажал на ордер, и все пропало»).
 *
 *  The top-right "Order" button never discards a selection: with order mode on and parts ticked it goes ON with the order (scroll to the panel, focus the
 *  first thing that is missing); the only way out is a separate quiet "Close", which asks first when anything is ticked.  A successful "Make order"
 *  leaves the mode and opens the new order.  The ticked rows are remembered for the session (storage, scoped to the motor and the list) so that a sort, a part card or
 *  another production tab does not lose them; a page reload clears them.  Pure functions (no React) so they run under `node --test`. */

export interface OrderModeState { on: boolean; picked: ReadonlySet<string> }

export const OFF: OrderModeState = { on: false, picked: new Set() };

/** A category chip was clicked: the mode is on and the selection is the new one. */
export const afterChip = (_s: OrderModeState, picked: ReadonlySet<string>): OrderModeState => ({ on: true, picked });

/** The top-right "Order" button.  Off -> on.  On with ticks -> go on with the order (the selection is kept).  On with nothing ticked -> stay, the panel says what to do. */
export type OrderPress = { state: OrderModeState; go: 'open' | 'continue' | 'stay' };
export function pressOrder(s: OrderModeState): OrderPress {
  if (!s.on) return { state: { on: true, picked: s.picked }, go: 'open' };
  return { state: s, go: s.picked.size > 0 ? 'continue' : 'stay' };
}

/** The quiet "Close": nothing ticked -> closes; something ticked -> the person is asked first (``confirm`` = how many parts would be discarded). */
export type ClosePress = { state: OrderModeState; confirm: number | null };
export function pressClose(s: OrderModeState): ClosePress {
  if (s.picked.size > 0) return { state: s, confirm: s.picked.size };
  return { state: OFF, confirm: null };
}

/** The answer to the confirmation: yes discards the selection and closes, no changes nothing. */
export const answerClose = (s: OrderModeState, discard: boolean): OrderModeState => (discard ? OFF : s);

/** The order was created: the mode is left, the selection is spent, and the app goes to the new order. */
export const afterCreate = (_s: OrderModeState): { state: OrderModeState; openOrder: true } => ({ state: OFF, openOrder: true });

// ── the selection of the session ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

export interface OrderStorage { getItem(key: string): string | null; setItem(key: string, value: string): void; removeItem(key: string): void }
const defaultStorage = (): OrderStorage | null => { try { return typeof sessionStorage === 'undefined' ? null : sessionStorage; } catch { return null; } };
export const selectionKey = (die: string, config: string, list: string): string => `production.order.${die}.${config}.${list}`;

export function readSelection(key: string, storage: OrderStorage | null = defaultStorage()): OrderModeState {
  try {
    const raw = storage?.getItem(key);
    if (!raw) return OFF;
    const v = JSON.parse(raw) as { on?: unknown; picked?: unknown };
    const ids = Array.isArray(v.picked) ? v.picked.filter((x): x is string => typeof x === 'string') : [];
    return { on: v.on === true, picked: new Set(ids) };
  } catch { return OFF; }
}

export function writeSelection(key: string, s: OrderModeState, storage: OrderStorage | null = defaultStorage()): void {
  try {
    if (!storage) return;
    if (!s.on && s.picked.size === 0) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify({ on: s.on, picked: [...s.picked] }));
  } catch { /* storage blocked or full: the selection is simply not remembered */ }
}

/** Scroll to the order panel and focus the first thing that is missing: the manufacturer when it is empty, else the "Make order" button. */
export function focusOrderPanel(root: ParentNode | null): void {
  const panel = root?.querySelector<HTMLElement>('[data-testid="order-panel"]');
  if (!panel) return;
  try { panel.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch { /* old browser */ }
  const supplier = panel.querySelector<HTMLInputElement>('[data-testid="order-supplier"] input');
  const empty = !!supplier && supplier.value === '';
  const target = empty
    ? panel.querySelector<HTMLElement>('[data-testid="order-supplier"] [role="combobox"]')
    : panel.querySelector<HTMLElement>('[data-testid="order-make"]');
  try { target?.focus({ preventScroll: true }); } catch { /* not focusable */ }
}
