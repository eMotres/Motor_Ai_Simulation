// Load the motor a page link names (lib/tabRoute.tabMotor), then open the page: the Motors tab's own entry, with its question about unsaved work and its
// progress line.  A motor that is not in this account's catalogue (unknown, archived, renamed, closed to it: the same words for all) opens nothing.
import { applyCatalogDuty } from './catalogDutyApply';
import { defaultDutyOf, type RowCfg } from './catalogRows';
import { fetchFamilyTree } from './familyTree';
import { getLastMotorState } from './lastMotor';
import { setLinkedMotor, setLinkedRun } from './linkedMotor';
import { canWriteServer } from './localAuth';
import { useMotorStore } from '../stores/motorStore';
import type { LinkedMotor } from './tabRoute';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

/** Is this very motor the one in work?  Then the link only opens the page: loading it again would ask about, and drop, what is being done with it. */
async function inWork(m: LinkedMotor, canWrite: boolean): Promise<boolean> {
  if (!canWrite) { const s = getLastMotorState() as { status: string; selection?: { die?: string; config?: string } | null }; return s.status === 'loaded' && s.selection?.die === m.die && s.selection?.config === m.config; }
  if (!useMotorStore.getState().geometry) return false;
  const r = await fetch(`${API}/api/family/context`, { cache: 'no-store' }).catch(() => null); if (!r?.ok) return false;
  const c = await r.json() as { active?: boolean; die?: string; config?: string; duty?: string | null };
  return !!c.active && c.die === m.die && c.config === m.config && (m.duty === null || c.duty === m.duty);
}

/** `open` shows the page the link names; `leave` a page that belongs to no motor, when nothing could be opened. */
export async function openLinkedMotor(m: LinkedMotor | 'bad', open: () => void, leave: () => void): Promise<void> {
  if (m === 'bad') { leave(); setLinkedMotor('bad'); return; }
  setLinkedMotor('opening', m);
  try {
    const dies = ((await fetchFamilyTree())?.dies ?? []) as Array<{ name: string; configs?: RowCfg[] }>;
    const found = dies.find((d) => d.name === m.die)?.configs?.find((c) => c.name === m.config);
    if (!found || (m.duty !== null && !(found.duties ?? []).some((d) => d.name === m.duty))) { leave(); setLinkedMotor('unknown', m); return; }
    setLinkedRun(m.die, m.config, m.run);
    const canWrite = canWriteServer();
    if (!(await inWork(m, canWrite))) {
      const done = await applyCatalogDuty(m.die, m.config, m.duty ?? defaultDutyOf(found)?.name ?? null, canWrite);
      if (done.declined) { setLinkedRun(m.die, m.config, null); setLinkedMotor('idle'); return; }       // the person kept the motor in work: the screen stays as it was
    }
    open(); setLinkedMotor('idle');
  } catch (e) {
    setLinkedRun(m.die, m.config, null); leave(); setLinkedMotor('failed', m, e instanceof Error ? e.message : String(e));
  }
}
