/** A refused motor save (POST /api/family/duty), read for the "Not saved" dialog.
 *
 *  The refusal is a 409 whose detail is `{code, message, from_die, diffs}` (new_die_requires_explicit_save: the machine on screen is another
 *  lamination than the die; the diffs read "<key> <stored> → <on screen>") or a plain string ("the live machine's build differs from
 *  configuration 'X' (a; b) — ...").  The dialog says what happened in our own words (the backend's text offers "Save as new die", which
 *  is not a way this screen offers); every other refusal is shown by its own message.  Pure. */
import { clashDiffs } from './buildClash.ts';
import { lastDieSyncNote } from './dieSyncNote.ts';

export type SaveRefusalKind = 'newDie' | 'build' | 'other';

export interface SaveRefusal {
  kind: SaveRefusalKind;
  /** The die the machine on screen differs from (newDie only). */
  die: string;
  /** One line per difference: "key: stored -> on screen" (a difference that does not parse is kept as it came). */
  diffs: string[];
  /** The backend's own text, shown for `other`. */
  message: string;
  /** Why the die sheet did not follow the last geometry edit (empty when it did). */
  syncNote: string;
  /** A refusal that needs no dialog: the user cancelled the take question himself. */
  quiet: boolean;
}

export const NEW_DIE_CODE = 'new_die_requires_explicit_save';

/** "slot_depth 12 → 13" -> "slot_depth: 12 -> 13". */
export function diffLine(raw: string): string {
  const m = /^(\S+)\s+(.*?)\s+(?:→|->)\s+(.*)$/.exec(String(raw).trim());
  return m ? `${m[1]}: ${m[2]} -> ${m[3]}` : String(raw).trim();
}

/** A number for a person: at most three decimals, more only when the two values would read the same. */
function pair(a: string, b: string): [string, string] {
  if ([a, b].some((v) => v.trim() === '' || !Number.isFinite(Number(v)))) return [a, b];
  for (let d = 3; d < 12; d += 1) {
    const s = [a, b].map((v) => String(Number(Number(v).toFixed(d)))) as [string, string];
    if (s[0] !== s[1]) return s;
  }
  return [a, b];
}

/** A `diffLine` as the dialog shows it: the parameter's own name with its unit, and numbers without the sixteen decimals of the machine.
 *  `nameOf` gives {label, unit} of a key (the parameter schema of the Geometry page); an unknown key is shown with spaces. */
export function shownDiff(line: string, nameOf: (key: string) => { label?: string; unit?: string } | undefined = () => undefined): string {
  const m = /^(\S+?):\s*(.*?)\s*->\s*(.*)$/.exec(line);
  if (!m) return line;
  const named = nameOf(m[1]), [a, b] = pair(m[2], m[3]);
  const unit = named?.unit && Number.isFinite(Number(b)) ? ` ${named.unit}` : '';
  return `${named?.label || m[1].replace(/_/g, ' ')}: ${a} \u2192 ${b}${unit}`;
}

export function saveRefusalOf(status: number, detail: unknown, syncNote: string = lastDieSyncNote()): SaveRefusal {
  const d = detail && typeof detail === 'object' ? (detail as Record<string, unknown>) : null;
  const message = typeof detail === 'string' ? detail : String(d?.message ?? `HTTP ${status}`);
  if (d?.code === NEW_DIE_CODE) {
    const diffs = Array.isArray(d.diffs) ? d.diffs.map((x) => diffLine(String(x))) : [];
    return { kind: 'newDie', die: String(d.from_die ?? ''), diffs, message, syncNote, quiet: false };
  }
  if (message.includes('build differs from configuration') || message.includes('cannot carry its own geometry')) {
    return { kind: 'build', die: '', diffs: clashDiffs(message).map(diffLine), message, syncNote, quiet: false };
  }
  return { kind: 'other', die: '', diffs: [], message, syncNote, quiet: d?.code === 'take_required' };
}

/** The line the strip keeps after the dialog is closed. */
export function refusalShort(r: SaveRefusal): string {
  if (r.kind === 'newDie') return `not saved: another lamination than die ${r.die}`;
  if (r.kind === 'build') return 'not saved: the build on screen differs from the configuration';
  return r.message;
}

/** Thrown by the strip's save so its catch can open the dialog. */
export class SaveRefusedError extends Error {
  readonly refusal: SaveRefusal;
  constructor(status: number, detail: unknown) {
    const refusal = saveRefusalOf(status, detail);
    super(refusal.kind === 'other' ? refusal.message : refusalShort(refusal));
    this.refusal = refusal;
  }
}
