export interface EditorLease {
  owner: string;
  generation: number;
  release(): Promise<boolean>;
}

/** A page handle cannot act for another owner, even if an old async operation finishes later. */
export async function guardLeaseCall<T>(isCurrent: () => boolean, job: () => Promise<T>): Promise<T> {
  if (!isCurrent()) throw new Error('Editor owner changed');
  const value = await job();
  if (!isCurrent()) throw new Error('Editor owner changed');
  return value;
}

/** One editor owner at a time; the former owner finishes releasing its turn before the next becomes visible. */
export function createEditorController(onChange: (owner: string | null, generation: number) => void = () => {}) {
  let owner: string | null = null;
  let generation = 0;
  let resetEpoch = 0;
  let beforeRelease: ((confirmed: boolean) => boolean | Promise<boolean>) | null = null;
  let serial: Promise<unknown> = Promise.resolve();
  const queue = <T>(work: () => Promise<T>): Promise<T> => {
    const result = serial.then(work, work);
    serial = result.then(() => undefined, () => undefined);
    return result;
  };
  const clear = async (confirmed: boolean): Promise<boolean> => {
    if (owner === null) return true;
    const mine = generation;
    if (beforeRelease && !(await beforeRelease(confirmed))) return false;
    if (generation !== mine) return true;
    owner = null; beforeRelease = null; generation += 1;
    onChange(owner, generation);
    return true;
  };
  const releaseCurrent = (confirmed = false) => {
    const requestedEpoch = resetEpoch;
    return queue(() => requestedEpoch === resetEpoch ? clear(confirmed) : Promise.resolve(true));
  };
  const acquire = (next: string, release: (confirmed: boolean) => boolean | Promise<boolean>): Promise<EditorLease | null> => {
    const requestedEpoch = resetEpoch;
    return queue(async () => {
    if (requestedEpoch !== resetEpoch) return null;
    if (owner !== next && !(await clear(false))) return null;
    if (requestedEpoch !== resetEpoch) return null;
    if (owner !== next) { owner = next; generation += 1; onChange(owner, generation); }
    beforeRelease = release;
    const mine = generation;
    return { owner: next, generation: mine, release: () => queue(async () => owner === next && generation === mine ? clear(true) : true) };
    });
  };
  const forceReset = () => {
    const release = beforeRelease;
    resetEpoch += 1;
    owner = null; beforeRelease = null; generation += 1;
    serial = Promise.resolve();
    onChange(owner, generation);
    if (release) void Promise.resolve().then(() => release(true)).catch(() => undefined);
  };
  return { acquire, releaseCurrent, forceReset, current: () => ({ owner, generation }) };
}
