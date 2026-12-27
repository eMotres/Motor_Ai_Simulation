import { useEffect, useState } from 'react';
import { fetchFamilyTree } from './familyTree';
import { NOTHING_KNOWN, type FactoryContent } from './factoryHome';

const API_BASE = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;

/** How many motors and projects a factory account may open: two reads per sign-in, none for anybody else. */
export function useFactoryContent(check: boolean): FactoryContent {
  const [c, setC] = useState<FactoryContent>(NOTHING_KNOWN);
  useEffect(() => {
    if (!check) { setC(NOTHING_KNOWN); return undefined; }
    let alive = true;
    const motors = fetchFamilyTree().then((t) => (Array.isArray(t?.dies) ? t.dies.length : null)).catch(() => null);
    const projects = fetch(`${API_BASE}/api/projects`, { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null))
      .then((j) => (Array.isArray(j?.projects) ? (j.projects.length as number) : null)).catch(() => null);
    void Promise.all([motors, projects]).then(([m, p]) => { if (alive) setC({ motors: m, projects: p, settled: true }); });
    return () => { alive = false; };
  }, [check]);
  return c;
}
