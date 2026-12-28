// The STEP and 3-D view made from the stored SolidCraft model of the open motor (administrators only; the server checks it again).
import { useEffect, useState } from 'react';
import { useApiReady, useAuth } from '../../contexts/AuthContext';
import { solidCraftModelOf, viewShown, waitsForFiles, type SolidCraftFiles, type SolidCraftModel } from '../../lib/solidCraftFiles';

const API = ((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const POLL_MS = 20_000;

export interface SolidCraftView extends SolidCraftFiles { version: string; viewUrl: string | null; stepUrl: string }

/** null = no SolidCraft model for this motor, or not an administrator. */
export function useSolidCraftFiles(die: string | null, config: string | null): SolidCraftView | null {
  const ready = useApiReady();
  const { isAdmin } = useAuth();
  const [view, setView] = useState<SolidCraftView | null>(null);
  useEffect(() => {
    setView(null);
    if (!ready || !isAdmin || !die) return undefined;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const get = async (path: string) => {
      const r = await fetch(`${API}/api/cad-editor${path}`, { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      return r.json();
    };
    const load = async () => {
      let again = true;
      try {
        const model = solidCraftModelOf((await get('/models')).models as SolidCraftModel[], die, config);
        if (!model) { if (live) setView(null); return; }
        const base = `/models/${encodeURIComponent(model.id)}/versions/${encodeURIComponent(model.version)}`;
        const only = model.configs && config ? `?config=${encodeURIComponent(config)}` : '';
        const files = await get(`${base}/files${only}`) as SolidCraftFiles;
        if (!live) return;
        setView({ ...files, version: model.version, viewUrl: viewShown(files) ? `${API}/api/cad-editor${base}/view.glb${only}` : null, stepUrl: `${API}/api/cad-editor${base}/model.step${only}` });
        again = waitsForFiles(files);
      } catch { /* the present model stays on screen */ }
      if (live && again) timer = setTimeout(() => void load(), POLL_MS);
    };
    void load();
    return () => { live = false; if (timer) clearTimeout(timer); };
  }, [ready, isAdmin, die, config]);
  return view;
}
