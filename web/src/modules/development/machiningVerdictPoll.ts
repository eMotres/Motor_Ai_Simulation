export interface MachiningVerdict { version?: number; state?: string; parts?: Array<{ verdict?: string; issue_count?: number }> }

/** One outstanding request and one timer for the opened model version. */
export function startMachiningVerdictPoll(
  version: number,
  request: () => Promise<MachiningVerdict>,
  receive: (value: MachiningVerdict) => void,
  visible: () => boolean,
  subscribe: (listener: () => void) => () => void,
  schedule: (callback: () => void, delay: number) => ReturnType<typeof setTimeout> = setTimeout,
  cancel: (timer: ReturnType<typeof setTimeout>) => void = clearTimeout,
  now: () => number = Date.now,
): () => void {
  let active = true;
  let terminal = false;
  let inFlight = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let nextDue = 0;
  const clear = () => { if (timer !== undefined) cancel(timer); timer = undefined; };
  const poll = async () => {
    if (!active || terminal || !visible() || inFlight) return;
    clear();
    inFlight = true;
    try {
      const value = await request();
      if (!active) return;
      if (value.version !== version) { terminal = true; return; }
      receive(value);
      terminal = !(['waiting', 'running'].includes(value.state ?? '') && (value.parts === undefined || value.parts.length > 0));
    } catch { terminal = true; }
    finally { inFlight = false; }
    if (active && !terminal) {
      nextDue = now() + 60000;
      if (visible()) timer = schedule(() => { timer = undefined; void poll(); }, 60000);
    }
  };
  const unsubscribe = subscribe(() => {
    if (!visible()) clear();
    else if (!terminal && !inFlight && timer === undefined) {
      if (nextDue === 0 || now() >= nextDue) void poll();
      else timer = schedule(() => { timer = undefined; void poll(); }, nextDue - now());
    }
  });
  void poll();
  return () => { active = false; terminal = true; clear(); unsubscribe(); };
}
