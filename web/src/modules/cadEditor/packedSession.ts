export const PACKED_CACHE_RESET_EVENT = 'packed-cache-reset';
export const PACKED_SESSION_KEY = 'mas.auth.user';
export function sessionIdentity(value: unknown): string {
  if (!value || typeof value !== 'object') return '';
  const email = (value as { email?: unknown }).email;
  return typeof email === 'string' ? email.trim().toLowerCase() : '';
}
export function readSessionIdentity(storage: Storage | undefined = typeof localStorage !== 'undefined' ? localStorage : undefined): string {
  try { return sessionIdentity(JSON.parse(storage?.getItem(PACKED_SESSION_KEY) ?? 'null')); } catch { return ''; }
}

/** Storage events carry both sides of a change, including logout/login ABA. */
export function shouldResetPackedSession(change: Pick<StorageEvent, 'key' | 'oldValue' | 'newValue'>): boolean {
  if (change.key === null || change.key === 'mas.auth.cacheReset') return true;
  if (change.key === 'mas.auth.token') return change.newValue === null;
  if (change.key !== PACKED_SESSION_KEY) return false;
  const identity = (raw: string | null) => {
    try { return sessionIdentity(JSON.parse(raw ?? 'null')); } catch { return ''; }
  };
  return identity(change.oldValue) !== identity(change.newValue);
}
