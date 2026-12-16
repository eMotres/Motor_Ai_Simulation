// His quotation file read into a proposal (owner 2026-12-16): which lines start ticked.  Pure, so it is tested without a browser.
import type { QuoteImport, QuoteValues } from './types';

/** A line starts ticked when it has readable values and no flag (matched by part number, once); a flagged line is his choice. */
export const startTicked = (imp: Pick<QuoteImport, 'lines'> | null | undefined): Set<string> =>
  new Set((imp?.lines ?? []).filter((l) => l.values && l.flags.length === 0).map((l) => l.part_id));

/** The values he saves: his edited copy of a line when there is one, else the read values; only ticked lines with values. */
export function picked(imp: Pick<QuoteImport, 'lines'>, ticked: ReadonlySet<string>, edits: Readonly<Record<string, QuoteValues>>): Record<string, QuoteValues> {
  const out: Record<string, QuoteValues> = {};
  for (const l of imp.lines) {
    const v = edits[l.part_id] ?? l.values;
    if (ticked.has(l.part_id) && v) out[l.part_id] = v;
  }
  return out;
}
