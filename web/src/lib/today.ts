/** Today's date as the user's LOCAL calendar day, `YYYY-MM-DD` (the value of an `<input type="date">`).
 *  Not `toISOString().slice(0, 10)`: that is the UTC day, a day off for a user east of Greenwich in the morning or west of it in the evening. */
export function todayLocal(now: Date = new Date()): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}
