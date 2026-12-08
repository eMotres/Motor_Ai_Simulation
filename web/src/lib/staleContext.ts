// A browser remembers the motor it last had open (the last-motor record, the applied context, the operating context).  A rename, a move or an archive on
// the server can leave those names pointing at a configuration the catalog no longer lists; this is the PURE decision for one remembered name.

export interface ListedDie { name: string; configs?: Array<{ name: string }> }
export interface Remembered { die: string; config: string }
export type ContextPlan =
  | { action: 'keep' }
  | { action: 'move'; to: Remembered }
  | { action: 'drop'; die: string | null };      // `die`: the die is still listed, only the configuration is gone; null: the die is gone too

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export const configListed = (dies: readonly ListedDie[], die: string, config: string): boolean =>
  dies.some((d) => same(d.name, die) && (d.configs ?? []).some((c) => same(c.name, config)));

export const dieListed = (dies: readonly ListedDie[], die: string): boolean => dies.some((d) => same(d.name, die));

/** What to do with a remembered die/config.  `successor` is where the server's move manifests say it went (null when nothing names it); it counts only
 *  when the tree lists it.  An empty tree decides nothing (a failed or restricted listing must never wipe a memory). */
export function planContext(dies: readonly ListedDie[], ref: Remembered, successor: Remembered | null): ContextPlan {
  if (!dies.length || configListed(dies, ref.die, ref.config)) return { action: 'keep' };
  if (successor && configListed(dies, successor.die, successor.config)) return { action: 'move', to: successor };
  return { action: 'drop', die: dieListed(dies, ref.die) ? ref.die : null };
}
