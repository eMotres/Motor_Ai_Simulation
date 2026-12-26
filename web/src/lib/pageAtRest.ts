/**
 * Is there nothing on this page that a reload would take away?  Asked before the page reloads itself on a computer (lib/quietReload.ts).
 * A question that cannot be answered counts as "no".
 */
import { useMotorStore } from '../stores/motorStore';
import { assess } from './loadGuard';
import { getStoredToken } from './localAuth';
import { hasUnsavedRun, stakeIsEmpty } from './unsavedWork';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

/** Whoever holds unsaved changes or a running upload listens to `beforeunload`: ask them all without leaving the page. */
export function somebodyHoldsThePage(w: Pick<Window, 'dispatchEvent'> = window): boolean {
  const e = new Event('beforeunload', { cancelable: true });
  w.dispatchEvent(e);
  return e.defaultPrevented;
}

export async function pageAtRest(): Promise<boolean> {
  try {
    if (somebodyHoldsThePage() || document.querySelector('[role="dialog"]')) return false;
    if (!getStoredToken()) return true;                       // signed out: nothing of theirs is here
    if (hasUnsavedRun()) return false;
    const s = useMotorStore.getState();
    if (s.isGeometryUpdating || s.pendingGeometryEdits) return false;
    const jobs = await fetch(`${API}/api/jobs?limit=1`, { cache: 'no-store' });
    if (!jobs.ok) return false;                               // `assess` reads an unanswered list as "nothing runs"
    return stakeIsEmpty((await assess(s.geometry as unknown as Record<string, unknown>)).stake);
  } catch { return false; }
}
