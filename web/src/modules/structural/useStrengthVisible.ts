/** Does the project page show the tab "Strength"?  Staff always (they start runs there), everybody else once there is a run they may see.
 *  ``null`` = not known yet. */
import { useEffect, useState } from 'react';
import { strengthApi } from './api';

export function useStrengthVisible(projectId: string | null | undefined, staff: boolean): boolean | null {
  const [seen, setSeen] = useState<{ id: string; ok: boolean } | null>(null);
  useEffect(() => {
    if (!projectId || staff) return undefined;
    let live = true;
    strengthApi.runs(projectId).then((r) => { if (live) setSeen({ id: projectId, ok: r.runs.length > 0 }); }).catch(() => { if (live) setSeen({ id: projectId, ok: false }); });
    return () => { live = false; };
  }, [projectId, staff]);
  if (!projectId) return false;
  return staff || (seen?.id === projectId ? seen.ok : null);
}
