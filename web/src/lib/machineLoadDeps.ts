/** The browser side of a load of a whole machine that is not a catalogue duty (lib/compareApply.ts loadCompareRow): a Compare row, a
 *  private copy.  `reason` is what the server's log names when it releases the active die. */
import type { CompareLoadDeps } from './compareApply';
import { releaseFamilyContext } from './familyContext';
import { canWriteServer } from './localAuth';
import { useMotorStore } from '../stores/motorStore';

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8001';

export function machineLoadDeps(reason: string): CompareLoadDeps {
  const { updateGeometryViaApi } = useMotorStore.getState();
  return {
    canWrite: canWriteServer(),
    release: () => releaseFamilyContext(reason),
    writeGeometry: (geo, winding) => updateGeometryViaApi(
      geo as Parameters<typeof updateGeometryViaApi>[0], { whole: true, ...(winding ? { winding } : {}) }),
    patch: async (path, body) => {
      try {
        const r = await fetch(`${API}${path}`, {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        if (r.ok) return null;
        const d = (await r.json().catch(() => null))?.detail;
        return `HTTP ${r.status}${typeof d === 'string' ? `: ${d}` : ''}`;
      } catch (e) { return String((e as Error)?.message ?? e); }
    },
    localMaterials: (mats) => {
      try {
        const cur = JSON.parse(localStorage.getItem('mat.assign.local') || '{}');
        localStorage.setItem('mat.assign.local', JSON.stringify({ ...cur, ...mats }));
      } catch { /* quota */ }
    },
    setSim: (k, v) => { try { localStorage.setItem(`sim.${k}`, JSON.stringify(v)); } catch { /* quota */ } },
    announce: (event, detail) => { window.dispatchEvent(new CustomEvent(event, { detail })); },
  };
}
