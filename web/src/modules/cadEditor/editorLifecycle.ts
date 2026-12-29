/** Pure decisions shared by the page and the embedded editor. */
export const shouldAutoOpen = (selected: string, stored: string | undefined, attempted: string, phase: string): boolean =>
  !!selected && stored === selected && attempted !== selected && phase === 'idle';

export const openingNeedsGuard = (dirty: boolean, draft: boolean, pending: boolean, busy: boolean, stage: string): boolean =>
  dirty || draft || pending || (busy && !['downloading', 'starting', 'opening'].includes(stage));

/** Fixed unsaved section analysis offered to the whole-assembly viewer; the far half stays, so the opening view looks at the cut. */
export function wholeSectionCommand(active: boolean): { clear: true } | { plane: 'XZ'; offset: 0; flip: true; hatch: true } {
  return active ? { clear: true } : { plane: 'XZ', offset: 0, flip: true, hatch: true };
}

/** Deadline moves only when real progress advances; a large download can take longer than the stall interval. */
export function startupDeadline(previous: number | null, current: number | null, deadline: number, now: number, stallMs = 120_000): number {
  return current !== null && (previous === null || current > previous) ? now + stallMs : deadline;
}

export const startupTimeoutMs = (input: { attempt: number; downloadFinished: boolean; serviceWorkerControlled: boolean }): number =>
  input.attempt > 1 || (!input.downloadFinished && !input.serviceWorkerControlled) ? 120_000 : 45_000;

export const shouldRetryStartup = (attempt: number, timedOut: boolean): boolean => attempt === 1 && timedOut;

export function advanceStartup(input: { attempt: number; now: number; progressAt: number; previous: number | null;
  current: number | null; downloadFinished: boolean; serviceWorkerControlled: boolean }) {
  const advanced = input.current !== null && (input.previous === null || input.current > input.previous);
  const progressAt = advanced ? input.now : input.progressAt;
  const downloadFinished = input.downloadFinished || input.current === 100;
  return {
    progressAt, downloadFinished,
    deadline: progressAt + startupTimeoutMs({ attempt: input.attempt, downloadFinished,
      serviceWorkerControlled: input.serviceWorkerControlled }),
  };
}

/** One job at a time within one opening.  A job of an opening that was left does not count, and its late end frees nothing of the new one. */
export function createBusyMark() {
  let held: { generation: number } | null = null;
  return {
    heldBy: (generation: number) => held?.generation === generation,
    take: (generation: number) => { held = { generation }; return held; },
    free: (mark: { generation: number }) => { if (held !== mark) return false; held = null; return true; },
  };
}

/** The name in a stored design; undefined where the text is not a design, which the editor says itself. */
export function nameIn(text: string): string | undefined {
  try { const name = JSON.parse(text)?.name; return typeof name === 'string' ? name : undefined; } catch { return undefined; }
}

/** The editor names a design after its file or its title.  `text` with the name `own` again, unless the person gave it another one:
 *  only when it still has the name `given` at the opening.  The editor writes the name at the head of the design. */
export function withOwnName(text: string, given: string, own: string | undefined): string {
  if (own === undefined || own === given) return text;
  const head = /^\s*\{\s*(?:"format"\s*:\s*"[^"]*"\s*,\s*)?"name"\s*:\s*("(?:[^"\\]|\\.)*")/.exec(text);
  if (!head) {
    const design = JSON.parse(text);
    return design.name === given ? JSON.stringify({ ...design, name: own }, null, 2) : text;
  }
  if (JSON.parse(head[1]) !== given) return text;
  return text.slice(0, head[0].length - head[1].length) + JSON.stringify(own) + text.slice(head[0].length);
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
