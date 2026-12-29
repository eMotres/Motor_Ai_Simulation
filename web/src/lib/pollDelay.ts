export function pollDelay(normalDelayMs: number, failures: number, retryAfter: string | null): number {
  if (failures <= 0) return normalDelayMs;

  const backoff = Math.min(30_000, 2_000 * 2 ** Math.max(0, failures - 1));
  const retrySeconds = retryAfter !== null && /^\d+$/.test(retryAfter.trim())
    ? Number(retryAfter.trim())
    : 0;
  return Math.max(normalDelayMs, backoff, Math.min(60_000, retrySeconds * 1_000));
}
