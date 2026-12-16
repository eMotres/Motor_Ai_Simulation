/** Why the die sheet did not follow the LAST geometry save (the geometry PUT answers `die_sync_skipped`: {reason, message}).  Kept here so a
 *  refused motor save, which comes later and from another screen, can name it in its "Not saved" dialog.  Cleared by the next save the sheet followed. */
let note = '';

export function noteDieSync(skipped: unknown): void {
  const s = skipped && typeof skipped === 'object' ? (skipped as Record<string, unknown>) : null;
  note = s && typeof s.message === 'string' ? s.message : '';
}

export function lastDieSyncNote(): string {
  return note;
}
