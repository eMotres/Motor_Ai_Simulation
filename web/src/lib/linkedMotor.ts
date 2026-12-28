/** What a link that names a motor is doing: `/?tab=<page>&die=&config=[&duty=][&run=]` (lib/tabRoute reads it, lib/openLinkedMotor loads the motor,
 *  components/common/LinkedMotorDialog says how it went, the 3-D page picks the run).  Pure, no imports: node --test imports this file. */
export interface LinkedMotorState {
  /** opening: the motor is being loaded; unknown: not in this account's catalogue; bad: the link holds no whole name; failed: the load was refused */
  status: 'idle' | 'opening' | 'unknown' | 'bad' | 'failed';
  die: string; config: string; reason: string;
}
const IDLE: LinkedMotorState = { status: 'idle', die: '', config: '', reason: '' };
let now: LinkedMotorState = IDLE;
const subs = new Set<() => void>();
export const linkedMotorState = (): LinkedMotorState => now;
export function subscribeLinkedMotor(fn: () => void): () => void { subs.add(fn); return () => { subs.delete(fn); }; }
export function setLinkedMotor(status: LinkedMotorState['status'], motor: { die: string; config: string } = { die: '', config: '' }, reason = ''): void {
  now = status === 'idle' ? IDLE : { status, die: motor.die, config: motor.config, reason: reason.split('\n')[0] };
  subs.forEach((fn) => fn());
}

interface Named { die?: string | null; config?: string | null; duty?: string | null }
/** Is the motor of the link the one in work, on the server AND in this browser?  A browser that was not there when it was loaded (another device, a cleared one) does
 *  not know its name nor its point: for it the motor has to be loaded, or every page shows a machine without a name. */
export function alreadyInWork(link: { die: string; config: string; duty: string | null }, server: (Named & { active?: boolean }) | null, browser: Named | null): boolean {
  const same = (x: Named | null): boolean => !!x && x.die === link.die && x.config === link.config && (link.duty === null || x.duty === link.duty);
  return !!server?.active && same(server) && same(browser);
}

/** The 3-D run the link names, until the page has looked it up in the list of that motor. */
let run: { die: string; config: string; id: string } | null = null;
export function setLinkedRun(die: string, config: string, id: string | null): void { run = id ? { die, config, id } : null; }
export const hasLinkedRun = (): boolean => run !== null;
/** null while the list on the screen is of another motor */
export const linkedRunOf = (die: string, config: string): string | null => (run && run.die === die && run.config === config ? run.id : null);
export function dropLinkedRun(): void { run = null; }
