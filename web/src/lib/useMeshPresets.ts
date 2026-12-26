/** The two presets resolved for the open machine and which of them the stored fields equal now.  One reader for the Mesh tab and the
 *  Electromagnetic page, so both always name the same preset. */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { fetchMeshPresets, matchPreset, readCurrentSettings, type PresetChoice, type PresetSet } from './meshPresets';

const EVENTS = ['sim-settings-restored', 'mesh-preset-applied', 'sim-design-applied', 'family-changed', 'descent-eval-params', 'storage'];
const MACHINE = new Set(['family-changed', 'sim-design-applied']);

/** `deps`: values of the caller's own fields; a change re-reads the stored ones (a manual step count reads "custom" at once). */
export function useMeshPresets(deps: readonly unknown[] = []) {
  const [set, setSet] = useState<PresetSet | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const load = useCallback(() => {
    fetchMeshPresets().then(s => { setSet(s); setFailed(null); }).catch((e: unknown) => setFailed(e instanceof Error ? e.message : String(e)));
  }, []);
  useEffect(() => {
    load();
    const bump = () => setTick(t => t + 1);
    const machine = () => { load(); bump(); };
    for (const e of EVENTS) window.addEventListener(e, MACHINE.has(e) ? machine : bump);
    return () => { for (const e of EVENTS) window.removeEventListener(e, MACHINE.has(e) ? machine : bump); };
  }, [load]);
  // the fields are persisted by the caller's own effects: read them after those ran
  useEffect(() => { const id = window.setTimeout(() => setTick(t => t + 1), 0); return () => window.clearTimeout(id); }, deps);   // eslint-disable-line react-hooks/exhaustive-deps
  const current = useMemo(() => readCurrentSettings(), [tick, set]);                    // eslint-disable-line react-hooks/exhaustive-deps
  const choice: PresetChoice = useMemo(() => matchPreset(current, set), [current, set]);
  return { set, failed, current, choice };
}
