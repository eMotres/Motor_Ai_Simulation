/** The date where this person sits, for "today" and "yesterday" in a question to the assistant: the server counts in UTC (assistant_day.py). */
export function personDay(now = new Date()): Record<string, string> {
  const two = (n: number) => String(n).padStart(2, '0');
  return { 'x-person-day': `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}` };
}
