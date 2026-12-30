/** Status questions of a page that is only looked at now and then.  A window in front asks every `base` ms, a window beside it (another window or
 *  the chat has the focus) every `slow` ms, a hidden one not at all; coming back to it asks at once.
 *  ``place`` is the page that asks: while the application shows another page over it (display: none) it is a hidden one too. */
export const STATUS_MS = 3_000;
export const STATUS_BESIDE_MS = 15_000;

export function statusDue(o: { hidden: boolean; focused: boolean; since: number; base: number; slow: number }): boolean {
  if (o.hidden) return false;
  // A timer is never exact: half a step early still counts as the step.
  return o.since >= (o.focused ? o.base : o.slow) - o.base / 2;
}

/** Is this page of the application on the screen?  No element yet = nothing says that it is not. */
export const onScreen = (place?: Element | null): boolean => !place || place.getClientRects().length > 0;

export function startStatusLoop(look: () => void, place?: { readonly current: Element | null }, base = STATUS_MS, slow = STATUS_BESIDE_MS): () => void {
  let last = Date.now();
  const tick = () => {
    if (!statusDue({ hidden: document.hidden || !onScreen(place?.current), focused: document.hasFocus(), since: Date.now() - last, base, slow })) return;
    last = Date.now();
    look();
  };
  const timer = window.setInterval(tick, base);
  window.addEventListener('focus', tick);
  document.addEventListener('visibilitychange', tick);
  // Its box comes back from no size at all when the page is shown again.
  const back = place?.current && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(tick) : null;
  if (back && place?.current) back.observe(place.current);
  return () => { back?.disconnect(); window.clearInterval(timer); window.removeEventListener('focus', tick); document.removeEventListener('visibilitychange', tick); };
}

import { pollDelay } from './pollDelay.ts';

export interface StatusAnswer {
  base: number;
  busy: boolean;
  failures: number;
  retryAfter: string | null;
}

export interface AdaptiveStatusLoop {
  wake: () => void;
  update: () => void;
  stop: () => void;
}

/** One serial request stream. A wake can advance an idle deadline, but never
 * an error backoff. Backend activity and local activity both keep base cadence.
 * A hidden document asks nothing, a solve or not (lib/pageVisible): it reads once when it is shown again. */
export function startAdaptiveStatusLoop(
  look: () => Promise<StatusAnswer>,
  state: () => { active: boolean; busy: boolean },
  base: number,
  slow = STATUS_BESIDE_MS,
): AdaptiveStatusLoop {
  let alive = true;
  let inflight = false;
  let pendingWake = false;
  let timer = 0;
  let last = Date.now();
  let answer: StatusAnswer = { base, busy: false, failures: 0, retryAfter: null };
  let deadline = last;
  let wasAttended = state().active && !document.hidden && document.hasFocus();
  let wasBusy = state().busy;
  let wasFocused = !document.hidden && document.hasFocus();
  let wasHidden = document.hidden;
  const attended = () => state().active && !document.hidden && document.hasFocus();
  const busy = () => state().busy || answer.busy;
  const delay = () => pollDelay(busy() || attended() ? answer.base : slow,
    answer.failures, answer.retryAfter);
  const arm = (at: number) => {
    window.clearTimeout(timer);
    deadline = at;
    if (alive && !inflight && !document.hidden) timer = window.setTimeout(tick, Math.max(0, at - Date.now()));
  };
  const tick = async () => {
    if (!alive || inflight || document.hidden) return;
    if (Date.now() < deadline) { arm(deadline); return; }
    inflight = true;
    window.clearTimeout(timer);
    try { answer = await look(); }
    catch { answer = { ...answer, failures: Math.min(answer.failures + 1, 99), retryAfter: null }; }
    inflight = false;
    if (!alive) return;
    last = Date.now();
    const earliest = last + delay();
    arm(pendingWake && answer.failures === 0 ? Date.now() : Math.max(Date.now(), earliest));
    pendingWake = false;
  };
  const wake = () => {
    if (!alive) return;
    if (inflight) { pendingWake = true; return; }
    arm(answer.failures ? Math.max(Date.now(), last + delay()) : Date.now());
  };
  const update = () => {
    const nowAttended = attended();
    const nowBusy = state().busy;
    if (nowAttended === wasAttended && nowBusy === wasBusy) return;
    if ((!wasAttended && nowAttended) || (!wasBusy && nowBusy)) {
      if (!inflight) wake();
    }
    else if (!inflight) arm(Math.max(Date.now(), last + delay()));
    wasAttended = nowAttended;
    wasBusy = nowBusy;
  };
  const onAttention = () => {
    const nowFocused = !document.hidden && document.hasFocus();
    const shown = wasHidden && !document.hidden;
    if (document.hidden) window.clearTimeout(timer);
    else if ((shown || (!wasFocused && nowFocused)) && !inflight) wake();
    else if (wasFocused && !nowFocused && !inflight) arm(Math.max(Date.now(), last + delay()));
    else update();
    wasFocused = nowFocused;
    wasHidden = document.hidden;
    wasAttended = attended();
  };
  window.addEventListener('focus', onAttention);
  window.addEventListener('blur', onAttention);
  document.addEventListener('visibilitychange', onAttention);
  tick();
  return {
    wake, update,
    stop: () => {
      alive = false;
      window.clearTimeout(timer);
      window.removeEventListener('focus', onAttention);
      window.removeEventListener('blur', onAttention);
      document.removeEventListener('visibilitychange', onAttention);
    },
  };
}
