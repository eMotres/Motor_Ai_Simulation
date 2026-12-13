// The data-file specification of a PROPELLER or an OTHER project (owner 2026-12-13): the schema lives on the server
// (`<kind>_schema.json`, server module typed_spec.py); this module is the pure part of the form - which fields a step shows, reading
// and writing one answer, the table rows, inches beside mm and the printable sheet.
import { localized, parseNumber, type Lang } from './controllerSpec.ts';

export { localized, parseNumber };
export type { Lang };
const API = (import.meta.env?.VITE_API_URL ?? 'http://localhost:8001') as string;

export type TsKind = 'text' | 'longtext' | 'number' | 'range' | 'choice' | 'multi' | 'bool' | 'list' | 'rows';
export interface TsOption { value: string; label: Lang }
export interface TsColumn { id: string; label: Lang; kind: 'text' | 'longtext' | 'number' | 'choice'; unit?: string; min?: number; max?: number; options?: TsOption[] }
export interface TsShowIf { field: string; equals?: unknown; in?: unknown[]; not_in?: unknown[] }
export interface TsField {
  id: string; label: Lang; kind: TsKind; unit?: string; tip?: Lang; required?: boolean; min?: number; max?: number; integer?: boolean;
  /** shown as the box's placeholder, never stored */
  default?: unknown;
  /** a length in mm: the form shows inches beside it */
  inch?: boolean;
  options?: TsOption[]; columns?: TsColumn[]; max_rows?: number; show_if?: TsShowIf;
}
export interface TsSection { id: string; title: Lang; fields: TsField[] }
export interface TsSchema { schema_version: number; kind: string; title: Lang; sections: TsSection[] }
export type TsValues = Record<string, unknown>;
export type TsRow = Record<string, unknown>;
export interface TsCheck { field: string; level: 'error' | 'warning' | 'info'; message: string; row?: number; [k: string]: unknown }
export interface TsChange { field: string; before: unknown; after: unknown; rows?: { added: number; removed: number; edited: number } }
export interface TsSpec {
  kind: string; schema_version: number; revision: number; updated_at: string | null; updated_by: string | null;
  fields: TsValues; schema: TsSchema; can_edit: boolean; checks: TsCheck[];
  completeness: { answered: number; total: number; missing: string[] };
  history: { revision: number; at: string; by: string; changes: TsChange[] }[]; changed?: string[];
}

/** Is a field shown with these answers?  A field with no condition always is; a hidden field keeps its stored answer. */
export function shown(field: TsField, values: TsValues): boolean {
  const c = field.show_if;
  if (!c) return true;
  const v = values[c.field];
  if ('equals' in c) return v === c.equals;
  if (c.in) return c.in.includes(v);
  if (c.not_in) return !c.not_in.includes(v);
  return true;
}

/** An answer that is not there: nothing typed, an empty list or table, a range with neither end. */
export function blank(v: unknown): boolean {
  if (v === null || v === undefined || v === '') return true;
  if (Array.isArray(v)) return v.length === 0;
  if (typeof v === 'object') return Object.values(v as object).every(blank);
  return false;
}

/** A copy of the answers with one replaced; an empty answer is removed (the server stores it the same way). */
export function withValue(values: TsValues, id: string, v: unknown): TsValues {
  const out = { ...values };
  if (blank(v)) delete out[id]; else out[id] = v;
  return out;
}

/** The rows of a table answer. */
export const rowsOf = (v: unknown): TsRow[] => (Array.isArray(v) ? v.filter((r): r is TsRow => !!r && typeof r === 'object') : []);

/** Table edits: add an empty row at the end, remove one, move one up or down (the order is kept as the user set it). */
export function addRow(rows: TsRow[], cols: TsColumn[]): TsRow[] { return [...rows, Object.fromEntries(cols.map((c) => [c.id, null]))]; }
export function removeRow(rows: TsRow[], i: number): TsRow[] { return rows.filter((_r, j) => j !== i); }
export function moveRow(rows: TsRow[], i: number, by: -1 | 1): TsRow[] {
  const j = i + by;
  if (i < 0 || i >= rows.length || j < 0 || j >= rows.length) return rows;
  const out = [...rows];
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** Inches beside a length in mm, to 0.1 in ("381 mm" -> "15.0 in"); '' for no number. */
export const inches = (mm: unknown): string => (typeof mm === 'number' && Number.isFinite(mm) ? `${(mm / 25.4).toFixed(1)} in` : '');

/** A number outside the field's hard limits (the server refuses it): the message key and the limit, else null. */
export function outOfRange(spec: { min?: number; max?: number; integer?: boolean }, n: number): { key: 'atLeast' | 'atMost' | 'whole'; limit?: number } | null {
  if (spec.integer && !Number.isInteger(n)) return { key: 'whole' };
  if (spec.min !== undefined && n < spec.min) return { key: 'atLeast', limit: spec.min };
  if (spec.max !== undefined && n > spec.max) return { key: 'atMost', limit: spec.max };
  return null;
}

/** The checks of one field (and of one row of a table), as the server sent them with the last load or save. */
export const checksFor = (checks: TsCheck[], field: string, row?: number): TsCheck[] =>
  checks.filter((c) => c.field === field && (row === undefined ? c.row === undefined : c.row === row));

/** One answer as text for the history and the printed sheet (a choice by its label, yes / no in the language). */
export function answerText(field: TsField | TsColumn, v: unknown, lang: string, yesNo: [string, string]): string {
  if (blank(v)) return '';
  const opt = (x: unknown) => localized(field.options?.find((o) => o.value === x)?.label, lang) || String(x);
  const unit = field.unit ? ` ${field.unit}` : '';
  switch (field.kind) {
    case 'choice': return opt(v);
    case 'multi': return Array.isArray(v) ? v.map(opt).join(', ') : '';
    case 'bool': return v === true ? yesNo[0] : v === false ? yesNo[1] : '';
    case 'list': return Array.isArray(v) ? v.join(', ') : '';
    case 'range': { const r = v as { min?: number | null; max?: number | null }; return `${r.min ?? ''} … ${r.max ?? ''}${unit}`; }
    case 'number': return `${v}${unit}${(field as TsField).inch ? ` (${inches(v)})` : ''}`;
    default: return String(v);
  }
}

/** What one recorded change says, line by line: "before → after" for a value; for a table the rows added, removed and, per edited
 *  row, the cells that changed ("3 · Value: 100 → 110"). */
export function changeLines(change: TsChange, field: TsField | undefined, lang: string, yesNo: [string, string]): string[] {
  if (!field) return [];
  const show = (f: TsField | TsColumn, v: unknown) => answerText(f, v, lang, yesNo) || '—';
  if (field.kind !== 'rows') return [`${show(field, change.before)} → ${show(field, change.after)}`];
  const before = rowsOf(change.before), after = rowsOf(change.after), cols = field.columns ?? [];
  const out: string[] = [];
  for (let i = 0; i < Math.max(before.length, after.length); i++) {
    const b = before[i], a = after[i];
    const tag = String((a ?? b)?.no ?? '') || String(i + 1);
    if (!b) { out.push(`+ ${tag}: ${cols.map((c) => answerText(c, a[c.id], lang, yesNo)).filter(Boolean).join(' · ')}`); continue; }
    if (!a) { out.push(`− ${tag}: ${cols.map((c) => answerText(c, b[c.id], lang, yesNo)).filter(Boolean).join(' · ')}`); continue; }
    for (const c of cols) if (JSON.stringify(b[c.id] ?? null) !== JSON.stringify(a[c.id] ?? null)) out.push(`${tag} · ${localized(c.label, lang)}: ${show(c, b[c.id])} → ${show(c, a[c.id])}`);
  }
  return out;
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] as string));

/** The printable sheet: every answered field, step by step, tables as tables; plain HTML, every value escaped. */
export function printHtml(spec: Pick<TsSpec, 'schema' | 'fields' | 'revision' | 'updated_at'>, title: string, lang: string, yesNo: [string, string], revisionLabel: string): string {
  const parts: string[] = [];
  for (const s of spec.schema.sections) {
    const rows: string[] = [];
    for (const f of s.fields) {
      const v = spec.fields[f.id];
      if (blank(v)) continue;
      if (f.kind === 'rows') {
        const cols = f.columns ?? [];
        const body = rowsOf(v).map((r) => `<tr>${cols.map((c) => `<td>${esc(answerText(c, r[c.id], lang, yesNo))}</td>`).join('')}</tr>`).join('');
        rows.push(`<tr><th colspan="2">${esc(localized(f.label, lang))}</th></tr><tr><td colspan="2"><table class="t"><tr>${cols.map((c) => `<th>${esc(localized(c.label, lang))}${c.unit ? `, ${esc(c.unit)}` : ''}</th>`).join('')}</tr>${body}</table></td></tr>`);
      } else {
        rows.push(`<tr><th>${esc(localized(f.label, lang))}</th><td>${esc(answerText(f, v, lang, yesNo))}</td></tr>`);
      }
    }
    if (rows.length) parts.push(`<h2>${esc(localized(s.title, lang))}</h2><table>${rows.join('')}</table>`);
  }
  const when = spec.updated_at ? new Date(spec.updated_at).toLocaleString(lang) : '';
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>body{font:12px system-ui,sans-serif;margin:24px}h1{font-size:18px}h2{font-size:14px;margin:16px 0 4px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:top}th{width:35%;background:#f4f4f4}.t th{width:auto}</style></head><body><h1>${esc(title)}</h1><p>${esc(revisionLabel)}${when ? ` · ${esc(when)}` : ''}</p>${parts.join('')}</body></html>`;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(`${API}${path}`, { method, headers: body === undefined ? undefined : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    const message = typeof detail === 'string' ? detail : typeof (detail as { message?: unknown } | null)?.message === 'string' ? (detail as { message: string }).message : `HTTP ${r.status}`;
    throw Object.assign(new Error(message), { status: r.status });
  }
  return data as T;
}
const at = (id: string) => `/api/projects/${encodeURIComponent(id)}/type-spec`;
export const typedSpecApi = {
  get: (projectId: string) => call<TsSpec>('GET', at(projectId)),
  save: (projectId: string, fields: TsValues, revision: number) => call<TsSpec>('PUT', at(projectId), { fields, revision }),
};
