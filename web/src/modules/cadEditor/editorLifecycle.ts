/** Pure decisions shared by the page and the embedded editor. */
export const shouldAutoOpen = (selected: string, stored: string | undefined, attempted: string, phase: string): boolean =>
  !!selected && stored === selected && attempted !== selected && phase === 'idle';

export const openingNeedsGuard = (dirty: boolean, draft: boolean, pending: boolean, busy: boolean, stage: string): boolean =>
  dirty || draft || pending || (busy && !['downloading', 'starting', 'opening'].includes(stage));

/** Deadline moves only when real progress advances; a large download can take longer than the stall interval. */
export function startupDeadline(previous: number | null, current: number | null, deadline: number, now: number, stallMs = 120_000): number {
  return current !== null && (previous === null || current > previous) ? now + stallMs : deadline;
}

/** An address of the server lives two minutes; the first one is used as long as it is good, then `ask` gets another. */
export function addressOf(first: string, ask: () => Promise<string>): () => Promise<string> {
  let path = first;
  let until = Date.now() + 90_000;
  return async () => {
    if (Date.now() > until) { path = await ask(); until = Date.now() + 90_000; }
    return new URL(path, globalThis.location.origin).href;
  };
}
