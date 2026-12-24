/**
 * The saved rows of the Compare page out of `GET /api/sims/saved`.
 *
 * An error answer is JSON too: read without its status it was an empty library, the page said "No comparison points yet" and every
 * tick was dropped (the selection is stored, so it stayed dropped after the server was back).
 */
export interface AnswerLike { ok: boolean; status: number; json: () => Promise<unknown> }

/** The rows, or an error that says why there is no list. */
export async function savedRowsOf<T>(r: AnswerLike): Promise<T[]> {
  const body = await r.json().catch(() => null) as { sims?: unknown; detail?: unknown } | null;
  if (r.ok && Array.isArray(body?.sims)) return body.sims as T[];
  const why = typeof body?.detail === 'string' ? `: ${body.detail}` : '';
  throw new Error(`The saved points could not be read (HTTP ${r.status}${why})`);
}
