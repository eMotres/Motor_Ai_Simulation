import { formatApiErrorDetail } from './apiErrorDetail.ts';

/** Admin: Stop one row of the job list.  The number of a run does not name a job by itself (every browser counts 1, 2, 3 ...), so
 *  the row's owner goes with it.  '' = the job was told to stop; anything else is the sentence to show. */
export async function stopListedJob(api: string, runId: string, owner: string): Promise<string> {
  try {
    const r = await fetch(`${api}/api/admin/cluster/jobs/${encodeURIComponent(runId)}/stop`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner }),
    });
    const d = await r.json().catch(() => null) as { detail?: unknown; found?: boolean } | null;
    if (!r.ok) return `Job ${runId} was not stopped: ${formatApiErrorDetail(d?.detail) || `HTTP ${r.status}`}`;
    return d?.found === false ? `Job ${runId} is not running any more.` : '';
  } catch (e) {
    return `Job ${runId} was not stopped: ${e instanceof Error ? e.message : String(e)}`;
  }
}
