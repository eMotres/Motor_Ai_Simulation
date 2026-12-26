/** A stored time ("2026-12-26T09:14:03.123456+00:00") as people write it, in their own time zone; a text that is not a time stays. */
export function stampText(iso: string | null | undefined, locale?: string, timeZone?: string): string {
  const s = String(iso ?? '').trim(), d = new Date(s);
  if (!s || Number.isNaN(d.getTime())) return s;
  return d.toLocaleString(locale, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone });
}
