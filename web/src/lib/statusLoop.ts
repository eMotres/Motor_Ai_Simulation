/** Status questions of a page that is only looked at now and then.  A window in front asks every `base` ms, a window beside it (another window or
 *  the chat has the focus) every `slow` ms, a hidden one not at all; coming back to it asks at once. */
export const STATUS_MS = 3_000;
export const STATUS_BESIDE_MS = 15_000;

export function statusDue(o: { hidden: boolean; focused: boolean; since: number; base: number; slow: number }): boolean {
  if (o.hidden) return false;
  // A timer is never exact: half a step early still counts as the step.
  return o.since >= (o.focused ? o.base : o.slow) - o.base / 2;
}

export function startStatusLoop(look: () => void, base = STATUS_MS, slow = STATUS_BESIDE_MS): () => void {
  let last = Date.now();
  const tick = () => {
    if (!statusDue({ hidden: document.hidden, focused: document.hasFocus(), since: Date.now() - last, base, slow })) return;
    last = Date.now();
    look();
  };
  const timer = window.setInterval(tick, base);
  window.addEventListener('focus', tick);
  document.addEventListener('visibilitychange', tick);
  return () => { window.clearInterval(timer); window.removeEventListener('focus', tick); document.removeEventListener('visibilitychange', tick); };
}
