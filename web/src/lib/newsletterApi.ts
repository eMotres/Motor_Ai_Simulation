// In-app product notices and the links of mails sent by the RETIRED newsletter (backend: routes/newsletter.py).
// The newsletter opt-in itself is gone: the only place to choose e-mail is the Communication preferences page (lib/commPrefsApi.ts).
// The Authorization header is added by the global fetch wrapper (apiAuth.ts).
const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001').replace(/\/$/, '');

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((j as { detail?: string }).detail || `HTTP ${r.status}`);
  return j as T;
}

/** The one-click unsubscribe of an OLD newsletter mail; the server also switches every new topic off. */
export const unsubscribeNewsletter = (token: string) =>
  call<{ ok: boolean }>('/api/newsletter/unsubscribe', { method: 'POST', body: JSON.stringify({ token }) });

export interface Notice {
  id: string; title: string; body: string; level: 'info' | 'warning' | 'important';
  created: number; read: boolean;
}
export const getNotices = () => call<{ notices: Notice[] }>('/api/notices');
export const markNoticeRead = (id: string) =>
  call<{ ok: boolean }>(`/api/notices/${encodeURIComponent(id)}/read`, { method: 'POST' });

/** Links of old newsletter mails: `?unsubscribe=…` (works) and `?nl_confirm=…` (the opt-in is retired). */
export function pendingNewsletterLink(): { kind: 'confirm' | 'unsubscribe'; token: string } | null {
  try {
    const q = new URLSearchParams(window.location.search);
    const c = q.get('nl_confirm');
    if (c) return { kind: 'confirm', token: c };
    const u = q.get('unsubscribe');
    if (u) return { kind: 'unsubscribe', token: u };
  } catch { /* no window */ }
  return null;
}

export function clearNewsletterLink(): void {
  try {
    const u = new URL(window.location.href);
    u.searchParams.delete('nl_confirm');
    u.searchParams.delete('unsubscribe');
    window.history.replaceState(null, '', u.pathname + u.search + u.hash);
  } catch { /* ignore */ }
}
