/** A message the assistant prepared (owner 2026-12-25), on its way into the field of the page that sends it.  Nothing is sent: the person reads it there and presses send.
 *  It lives in this browser tab only, for half an hour, one at a time. */
const KEY = 'assistant.preparedMessage';
const KEEP_MS = 30 * 60 * 1000;

export interface MessagePlace { die?: string; config?: string; project_id?: string }
const placeKey = (p: MessagePlace) => (p.project_id ? `project:${p.project_id}` : `production:${p.die}/${p.config}`);

export function keepPrepared(place: MessagePlace, text: string, now = Date.now()): void {
  try { sessionStorage.setItem(KEY, JSON.stringify({ at: placeKey(place), text, until: now + KEEP_MS })); } catch { /* the copy button is still there */ }
}

/** The text that waits for this place, or ''. */
export function preparedFor(place: MessagePlace, now = Date.now()): string {
  try {
    const kept = JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as { at?: unknown; text?: unknown; until?: unknown } | null;
    return kept && kept.at === placeKey(place) && typeof kept.text === 'string' && Number(kept.until) > now ? kept.text : '';
  } catch { return ''; }
}

export function dropPrepared(): void {
  try { sessionStorage.removeItem(KEY); } catch { /* nothing was kept */ }
}
