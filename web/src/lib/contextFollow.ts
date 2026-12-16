// Follows a rename / move / archive for the names this browser remembers (see lib/staleContext.ts): after the catalog tree is loaded, every remembered
// die/config the tree no longer lists is looked up in the server's move manifests and switched to its successor, or dropped.  One notice per change.
import { getStoredUser } from './localAuth';
import { clearLocalLastMotor, readLocalLastMotor, writeLocalLastMotor } from './lastMotor';
import { clearAppliedContext, readAppliedContext, rememberAppliedContext } from './familyFollow';
import { activeDuty, clearActiveDuty, setActiveDuty } from './dutySettings';
import { planContext, type ListedDie, type Remembered } from './staleContext';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001').replace(/\/$/, '');

export interface ContextNotice { kind: 'moved' | 'gone'; from: string; to?: string }

async function successorOf(ref: Remembered): Promise<Remembered | null> {
  try {
    const r = await fetch(`${API}/api/family/config_successor?die=${encodeURIComponent(ref.die)}&config=${encodeURIComponent(ref.config)}`, { cache: 'no-store' });
    if (!r.ok) return null;
    const to = (await r.json())?.to;
    return to && typeof to.die === 'string' && typeof to.config === 'string' ? { die: to.die, config: to.config } : null;
  } catch { return null; }
}

/** Call with the freshly loaded tree.  Network only for a remembered name the tree does not list. */
export async function followRenamedContexts(dies: readonly ListedDie[]): Promise<ContextNotice[]> {
  const notices: ContextNotice[] = [];
  const email = getStoredUser()?.email;
  const memory: Array<{ ref: Remembered | null; apply: (to: Remembered) => void; drop: () => void }> = [
    { ref: readLocalLastMotor(email), drop: () => clearLocalLastMotor(email),
      apply: (to) => { const l = readLocalLastMotor(email); if (l) writeLocalLastMotor(email, { ...l, die: to.die, config: to.config }); } },
    { ref: readAppliedContext(), drop: clearAppliedContext,
      apply: (to) => { const a = readAppliedContext(); if (a) rememberAppliedContext(to.die, to.config, a.duty, a.at); } },
    { ref: activeDuty(), drop: clearActiveDuty,
      apply: (to) => { const a = activeDuty(); if (a) setActiveDuty(to.die, to.config, a.duty); } },
  ];
  const asked = new Map<string, Promise<Remembered | null>>();
  for (const m of memory) {
    if (!m.ref) continue;
    const key = `${m.ref.die}\u0001${m.ref.config}`;
    const listed = planContext(dies, m.ref, null).action === 'keep';
    if (listed) continue;
    if (!asked.has(key)) asked.set(key, successorOf(m.ref));
    const plan = planContext(dies, m.ref, await asked.get(key)!);
    const label = `${m.ref.die} / ${m.ref.config}`;
    if (plan.action === 'move') {
      m.apply(plan.to);
      if (!notices.some((n) => n.from === label)) notices.push({ kind: 'moved', from: label, to: `${plan.to.die} / ${plan.to.config}` });
    } else if (plan.action === 'drop') {
      m.drop();
      if (!notices.some((n) => n.from === label)) notices.push({ kind: 'gone', from: label });
    }
  }
  return notices;
}

/** The notice the page shows (components/common/ContextFollowNotice). */
export const CONTEXT_FOLLOW_EVENT = 'context-followed';
export function announceContextNotices(notices: readonly ContextNotice[]): void {
  for (const detail of notices) window.dispatchEvent(new CustomEvent(CONTEXT_FOLLOW_EVENT, { detail }));
}
