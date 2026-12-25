/** The specification of every project that is not a motor (other, propeller, controller) read as ONE table, like the motor's
 *  (owner 2026-12-25: "take the same interface", "the table view, no wizard here").  Pure functions, tested in node: they turn the
 *  schema and the stored answers into the lines the page draws; nothing here is written back. */
import { answerText, blank, localized, rowsOf, shown, type TsColumn, type TsField, type TsRow, type TsSchema, type TsValues } from './typedSpec.ts';
import { answerOf, buildsOf, cellOf, hasColumns, type CtlAnswer, type CtlCell, type CtlField, type CtlSchema, type CtlStored, type CtlThreshold } from './controllerSpec.ts';

export interface SheetTexts { yes: string; no: string; source: (v: string) => string; nominal: (v: string) => string }

/** One line of the sheet: what it is, its value and unit, small text under each, and a mark when it is still open or missing. */
export interface SheetLine {
  id: string; field: string; row?: number;
  no: string; label: string; value: string; unit: string;
  /** under the label: how binding it is, how it is checked, of which kind */
  detail: string;
  /** under the value: the note and where it comes from */
  note: string;
  /** a long statement with no value of its own: it takes the whole width */
  wide: boolean;
  state: 'answered' | 'open' | 'missing';
  /** the words of an open state ("Open"), as the schema names it */
  stateText: string;
}
export interface SheetGroup { title: string; lines: SheetLine[] }
/** A table with numbers in several columns (the design points of a propeller): shown as its own small table. */
export interface SheetGrid { heads: string[]; rows: { row: number; cells: string[] }[] }
export type SheetBlock =
  | { kind: 'line'; line: SheetLine }
  | { kind: 'rows'; field: string; heads: [string, string] | null; groups: SheetGroup[] }
  | { kind: 'grid'; field: string; title: string; grid: SheetGrid };
export interface SheetSection { id: string; title: string; blocks: SheetBlock[]; /** its tables, for "Add row" */ tables: { field: string; label: string; full: boolean }[]; /** it has answers outside a table, for "Edit" */ plain: boolean }

const LABEL = ['parameter', 'constraint', 'interface', 'item', 'test', 'question', 'name'];
const VALUE = ['value', 'detail', 'pass', 'answer', 'ref'];
const STATE = ['status', 'state'];
const CLOSED = ['decided', 'answered'];
const pick = (cols: readonly TsColumn[], ids: readonly string[]) => ids.map((id) => cols.find((c) => c.id === id)).find(Boolean);

/** Which column of a table is the name, the value, the state and so on; the page and the row editor read the same answer. */
export function rolesOf(cols: readonly TsColumn[]) {
  const label = pick(cols, LABEL) ?? cols.find((c) => c.id !== 'no' && c.id !== 'group');
  const value = pick(cols.filter((c) => c !== label), VALUE);
  const byId = (id: string) => cols.find((c) => c.id === id);
  const used = new Set([byId('no'), byId('group'), label, value, byId('unit'), byId('tolerance'), pick(cols, STATE), byId('source'), byId('note')]);
  return { no: byId('no'), group: byId('group'), label, value, unit: byId('unit'), tolerance: byId('tolerance'), state: pick(cols, STATE), source: byId('source'), note: byId('note'), rest: cols.filter((c) => !used.has(c)) };
}

const isGrid = (cols: readonly TsColumn[]) => cols.some((c) => c.kind === 'number');
const joined = (parts: (string | false | undefined)[]) => parts.filter(Boolean).join(' · ');
/** A note that ends as a sentence is followed by the source as the next sentence, any other one by a dot between them. */
const noted = (note: string, source: string) => (note && source ? `${note}${/[.!?。]$/.test(note) ? ' ' : ' · '}${source}` : note || source);

function rowLine(field: string, cols: readonly TsColumn[], row: TsRow, i: number, lang: string, t: SheetTexts): SheetLine {
  const r = rolesOf(cols);
  const text = (c: TsColumn | undefined) => (c ? answerText(c, row[c.id], lang, [t.yes, t.no]).trim() : '');
  const tolerance = text(r.tolerance), value = text(r.value), state = r.state ? row[r.state.id] : null;
  const open = typeof state === 'string' && !!state && !CLOSED.includes(state);
  return {
    id: `${field}.${i}`, field, row: i, no: text(r.no), label: text(r.label), unit: text(r.unit),
    value: !tolerance ? value : !value ? tolerance : /^[±+\-−]/.test(tolerance) ? `${value} ${tolerance}` : `${value} (${tolerance})`,
    detail: joined(r.rest.map((c) => { const v = text(c); return v && (c.kind === 'choice' ? v : `${localized(c.label, lang)}: ${v}`); })),
    note: noted(text(r.note), text(r.source) && t.source(text(r.source))),
    wide: !r.value, state: open ? 'open' : 'answered', stateText: open ? text(r.state) : '',
  };
}

/** Lines under their group, a group named again further down joins its first place; a table without groups is one group. */
function grouped(cols: readonly TsColumn[], rows: readonly TsRow[], lines: SheetLine[]): SheetGroup[] {
  const has = cols.some((c) => c.id === 'group');
  const out: SheetGroup[] = [];
  lines.forEach((line, i) => {
    const title = has ? String(rows[i].group ?? '').trim() : '';
    const at = out.find((g) => g.title === title);
    if (at) at.lines.push(line); else out.push({ title, lines: [line] });
  });
  return out;
}

function gridOf(cols: readonly TsColumn[], rows: readonly TsRow[], lang: string, t: SheetTexts): SheetGrid {
  const used = cols.filter((c) => rows.some((r) => !blank(r[c.id])));
  return { heads: used.map((c) => localized(c.label, lang) + (c.unit ? `, ${c.unit}` : '')),
    rows: rows.map((r, row) => ({ row, cells: used.map((c) => answerText({ ...c, unit: undefined }, r[c.id], lang, [t.yes, t.no])) })) };
}

function rowsBlock(field: string, label: string, cols: readonly TsColumn[], rows: readonly TsRow[], lang: string, t: SheetTexts, own = true): SheetBlock {
  if (isGrid(cols)) return { kind: 'grid', field, title: label, grid: gridOf(cols, rows, lang, t) };
  const r = rolesOf(cols);
  const lines = rows.map((row, i) => ({ ...rowLine(field, cols, row, i, lang, t), ...(own ? {} : { row: undefined }) }));
  const heads: [string, string] | null = r.label?.id === 'parameter' ? null : [localized(r.label?.label, lang), localized(r.value?.label, lang)];
  return { kind: 'rows', field, heads, groups: grouped(cols, rows, lines) };
}

const plainLine = (field: string, label: string, value: string, unit = '', note = '', id = field): SheetLine =>
  ({ id, field, no: '', label, value, unit, detail: '', note, wide: false, state: 'answered', stateText: '' });

/** The sheet of an "other" or propeller project: every step of its schema as a section, answered fields only, plus the required
 *  ones that are still empty (an empty optional field has no line, as on the motor's page; Edit opens them all). */
export function typedSheet(schema: TsSchema, values: TsValues, lang: string, t: SheetTexts): SheetSection[] {
  return schema.sections.map((s) => {
    const fields = s.fields.filter((f) => shown(f, values));
    const blocks: SheetBlock[] = [];
    for (const f of fields) {
      const v = values[f.id], label = localized(f.label, lang);
      if (blank(v)) { if (f.required) blocks.push({ kind: 'line', line: { ...plainLine(f.id, label, ''), state: 'missing' } }); continue; }
      if (f.kind === 'rows') blocks.push(rowsBlock(f.id, label, f.columns ?? [], rowsOf(v), lang, t));
      else blocks.push({ kind: 'line', line: fieldLine(f, v, label, lang, t) });
    }
    return { id: s.id, title: localized(s.title, lang), blocks, plain: fields.some((f) => f.kind !== 'rows'),
      tables: fields.filter((f) => f.kind === 'rows').map((f) => ({ field: f.id, label: localized(f.label, lang), full: f.max_rows !== undefined && rowsOf(values[f.id]).length >= f.max_rows })) };
  });
}

function fieldLine(f: TsField, v: unknown, label: string, lang: string, t: SheetTexts): SheetLine {
  const text = answerText({ ...f, unit: undefined }, v, lang, [t.yes, t.no]);
  return plainLine(f.id, label, text, f.unit ?? '');
}

/** "3", or "18 … 25.2 (nominal 22.2)". */
function cellText(cell: CtlCell, t: SheetTexts): string {
  const v = cell.value;
  if (blank(v)) return '';
  if (typeof v !== 'object') return String(v);
  const r = v as { min?: number | null; nom?: number | null; max?: number | null };
  const nom = typeof r.nom === 'number' ? String(r.nom) : '';
  if (blank(r.min) && blank(r.max)) return nom;
  return `${r.min ?? ''} … ${r.max ?? ''}${nom ? ` (${t.nominal(nom)})` : ''}`.trim();
}

/** The sheet of a controller project: the requirement of every field with its source; a field that differs per build has a line
 *  for each build, and one line when all builds hold the same. */
export function controllerSheet(schema: CtlSchema, fields: Record<string, CtlStored>, lang: string, t: SheetTexts): SheetSection[] {
  const builds = buildsOf(fields);
  return schema.sections.map((s) => ({ id: s.id, title: localized(s.title, lang), plain: true, tables: [], blocks: s.fields.flatMap((f): SheetBlock[] => {
    const label = localized(f.label, lang);
    if (f.kind === 'rows') {
      const rows = rowsOf((answerOf(fields, f) as CtlAnswer).value);
      return rows.length ? [rowsBlock(f.id, label, (f.columns ?? []).map((c) => ({ ...c, kind: 'text' as const })), rows, lang, t, false)] : [];
    }
    if (!f.per_build || !builds.length) return controllerLines(f, answerOf(fields, f), label, f.id, lang, t);
    const per = builds.map((b) => controllerLines(f, answerOf(fields, f, b), `${label} · ${b}`, `${f.id}.${b}`, lang, t));
    const same = per.every((lines) => lines.length === per[0].length && lines.every((x, i) => ctlBlockText(x) === ctlBlockText(per[0][i])));
    return builds.length > 1 && same ? controllerLines(f, answerOf(fields, f, builds[0]), label, f.id, lang, t) : per.flat();
  }) }));
}
const ctlBlockText = (b: SheetBlock) => (b.kind === 'line' ? `${b.line.value}\u0001${b.line.unit}\u0001${b.line.note}` : '');

function controllerLines(f: CtlField, answer: CtlAnswer, label: string, id: string, lang: string, t: SheetTexts): SheetBlock[] {
  const line = (l: string, value: string, unit = '', ref = '', key = id): SheetBlock[] => (value || ref ? [{ kind: 'line', line: plainLine(f.id, l, value, unit, ref && t.source(ref), key) }] : []);
  if (hasColumns(f.kind)) { const c = cellOf(answer, 'requirement'); return line(label, cellText(c, t), f.unit ?? '', c.ref ?? ''); }
  if (f.kind === 'thresholds') {
    const map = (answer.value && typeof answer.value === 'object' ? answer.value : {}) as Record<string, CtlThreshold>;
    return (f.options ?? []).filter((o) => map[o.value]).map((o): SheetBlock => { const item = map[o.value], c = cellOf(item, 'requirement');
      return { kind: 'line', line: plainLine(f.id, localized(o.label, lang), cellText(c, t), item.unit ?? '', c.ref ? t.source(c.ref) : '', `${id}.${o.value}`) }; });
  }
  return line(label, answerText({ id: f.id, label: f.label, kind: f.kind as TsField['kind'], options: f.options }, answer.value, lang, [t.yes, t.no]), f.unit ?? '');
}

/** The number a new row gets: the last one plus one ("R19" -> "R20"), or nothing when the table is not numbered. */
export function nextNo(rows: readonly TsRow[]): string {
  const last = [...rows].reverse().map((r) => String(r.no ?? '').trim()).find(Boolean);
  const m = last?.match(/^(.*?)(\d+)$/);
  return m ? `${m[1]}${Number(m[2]) + 1}` : '';
}

/** How the row editor lays out its boxes: the columns in reading order, each with its share of a six-column line. */
export function editorLayout(cols: readonly TsColumn[]): { col: TsColumn; span: number }[] {
  const r = rolesOf(cols);
  if (isGrid(cols)) return cols.map((col) => ({ col, span: col.kind === 'choice' || col.kind === 'number' ? 2 : 4 }));
  const choices = [...r.rest.filter((c) => c.kind === 'choice'), ...(r.state ? [r.state] : [])];
  const out: { col: TsColumn; span: number }[] = [];
  const add = (col: TsColumn | undefined, span: number) => { if (col) out.push({ col, span }); };
  add(r.no, 1); add(r.group, r.no ? 5 : 6); add(r.label, r.no && !r.group ? 5 : 6);
  add(r.value, !r.unit ? 6 : r.tolerance ? 3 : 4); add(r.unit, r.tolerance ? 1 : 2); add(r.tolerance, 2);
  choices.forEach((c) => add(c, 2));
  r.rest.filter((c) => c.kind !== 'choice').forEach((c) => add(c, choices.length === 1 ? 4 : 6));
  add(r.source, 6); add(r.note, 6);
  return out;
}
