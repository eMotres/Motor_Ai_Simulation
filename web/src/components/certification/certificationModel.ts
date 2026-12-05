// The project's "Certification" section (owner 2026-12-05): what safety testing and certification the customer needs.
// Types, server calls and the pure helpers of the section.  The server decides who reads it (/api/projects/{id}/certification:
// everybody who views the project, never a factory account) and who edits (the owner, the members, admins); a 404 means "not for
// you" and the tab is not shown.
import { useEffect, useState } from 'react';

const API = ((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const enc = encodeURIComponent;

export const MARKETS = ['EU', 'UK', 'USA', 'Canada', 'China', 'other'] as const;
export type Market = (typeof MARKETS)[number];
export type CertScope = '' | 'machine_only' | 'complete_product';
export type CertCertifier = '' | 'customer' | 'help_needed';

export interface CertStandard { id: string; code: string; title: string; description: string; zh?: { title?: string; description?: string } }
export interface CertForm {
  markets: Market[]; markets_other: string; standards: string[]; standards_other: string;
  scope: CertScope; certifier: CertCertifier; wanted_date: string; notes: string;
}
export interface CertFile { id: string; name: string; note: string; size: number; sha256: string; uploaded_at: string; uploader_email: string; archived: boolean; archived_at?: string | null; archived_by?: string }
export interface CertChange { field: keyof CertForm; from: unknown; to: unknown }
export interface CertHistoryRow { at: string; by: string; version: number; changes: CertChange[] }
export interface CertView {
  project_id: string; version: number; form: CertForm; can_edit: boolean; history: CertHistoryRow[]; files: CertFile[];
  standards: CertStandard[]; markets: Market[]; max_file_mb: number;
}

export const FORM_FIELDS = ['markets', 'markets_other', 'standards', 'standards_other', 'scope', 'certifier', 'wanted_date', 'notes'] as const;

export const blankForm = (): CertForm => ({ markets: [], markets_other: '', standards: [], standards_other: '', scope: '', certifier: '', wanted_date: '', notes: '' });

/** The fields in which ``draft`` differs from ``saved`` (what the Save button would send). */
export function changedFields(saved: CertForm, draft: CertForm): Array<keyof CertForm> {
  return FORM_FIELDS.filter((k) => JSON.stringify(saved[k]) !== JSON.stringify(draft[k]));
}

/** A standard in the reader's language (the stored list carries an optional ZH title and description). */
export function localized(s: CertStandard, lang: string): { code: string; title: string; description: string } {
  const zh = lang.toLowerCase().startsWith('zh') ? s.zh : undefined;
  return { code: s.code, title: zh?.title || s.title, description: zh?.description || s.description };
}

/** The standards a form names, in the list's order; one the admin removed from the list stays, named by its id. */
export function pickedStandards(form: CertForm, list: CertStandard[]): Array<{ id: string; standard: CertStandard | null }> {
  const known = new Map(list.map((s) => [s.id, s]));
  const picked = new Set(form.standards);
  const inList = list.filter((s) => picked.has(s.id)).map((s) => ({ id: s.id, standard: s as CertStandard | null }));
  const gone = form.standards.filter((id) => !known.has(id)).map((id) => ({ id, standard: null as CertStandard | null }));
  return [...inList, ...gone];
}

/** One value of the history, as text: a list joined, a standard id shown by its code, empty as a dash. */
export function valueText(field: keyof CertForm, v: unknown, list: CertStandard[]): string {
  if (Array.isArray(v)) {
    const names = (v as string[]).map((x) => (field === 'standards' ? list.find((s) => s.id === x)?.code ?? x : x));
    return names.length ? names.join(', ') : '—';
  }
  return v === '' || v === null || v === undefined ? '—' : String(v);
}

/** An id for a new list entry, from its code: lowercase letters, digits and dashes, at most 40, not one in use. */
export function newStandardId(code: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  const base = code.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 36) || 'standard';
  let id = base; let n = 2;
  while (used.has(id)) { id = `${base}-${n}`; n += 1; }
  return id;
}

export function certBase(projectId: string): string { return `${API}/api/projects/${enc(projectId)}/certification`; }

async function failure(r: Response): Promise<string> {
  try { const b = await r.json(); const d = b?.detail; return typeof d === 'string' ? d : typeof d?.message === 'string' ? d.message : `HTTP ${r.status}`; }
  catch { return `HTTP ${r.status}`; }
}
async function json<T>(r: Response): Promise<T> {
  if (!r.ok) throw new Error(await failure(r));
  return (await r.json()) as T;
}

export const certificationApi = {
  get: (projectId: string) => fetch(certBase(projectId)).then((r) => json<CertView>(r)),
  /** ``version`` = the one the page read: the server refuses (409) when somebody saved meanwhile */
  save: (projectId: string, version: number, form: Partial<CertForm>) =>
    fetch(certBase(projectId), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, form }) }).then((r) => json<CertView>(r)),
  upload: (projectId: string, file: File, note: string) => {
    const body = new FormData();
    body.append('file', file, file.name);
    if (note) body.append('note', note);
    return fetch(`${certBase(projectId)}/files`, { method: 'POST', body }).then((r) => json<CertView>(r));
  },
  remove: (projectId: string, fileId: string) => fetch(`${certBase(projectId)}/files/${enc(fileId)}`, { method: 'DELETE' }).then((r) => json<CertView>(r)),
  download: async (projectId: string, file: CertFile) => {
    const r = await fetch(`${certBase(projectId)}/files/${enc(file.id)}/download`);
    if (!r.ok) throw new Error(await failure(r));
    const href = URL.createObjectURL(await r.blob());
    const a = document.createElement('a');
    a.href = href; a.download = file.name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(href), 10_000);
  },
  /** admins: replace the list the form chooses from (422 names what is wrong) */
  putStandards: (standards: CertStandard[]) =>
    fetch(`${API}/api/certification/standards`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ standards }) })
      .then((r) => json<{ standards: CertStandard[]; stored: boolean }>(r)),
};

/** Does this caller see the section?  One quiet request per project; any answer but 200 hides the tab.  ``null`` = not known yet. */
export function useCertificationVisible(projectId: string | null | undefined): boolean | null {
  const [visible, setVisible] = useState<{ id: string; ok: boolean } | null>(null);
  useEffect(() => {
    if (!projectId) return undefined;
    let live = true;
    fetch(certBase(projectId)).then((r) => { if (live) setVisible({ id: projectId, ok: r.ok }); }).catch(() => { if (live) setVisible({ id: projectId, ok: false }); });
    return () => { live = false; };
  }, [projectId]);
  if (!projectId) return false;
  return visible?.id === projectId ? visible.ok : null;
}
