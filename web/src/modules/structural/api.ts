// /api/structural calls (auth headers come from the global fetch wrapper; an upload goes through lib/uploadXhr, which reports the bytes sent).
import type { Excitation, Matched, Reading, Run, RunRow, Setup, Source } from './types';

const API = String(import.meta.env?.VITE_API_URL ?? 'http://localhost:8001').replace(/\/$/, '');
const enc = encodeURIComponent;
const base = (project: string) => `${API}/api/structural/${enc(project)}`;

export class StrengthApiError extends Error { status: number; constructor(status: number, message: string) { super(message); this.status = status; } }

const detailOf = (body: unknown, status: number): string => {
  const d = (body as { detail?: unknown } | null)?.detail;
  return typeof d === 'string' ? d : `HTTP ${status}`;
};

async function call<T>(method: 'GET' | 'POST' | 'PATCH', url: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const r = await fetch(url, { method, signal, cache: 'no-store', headers: body === undefined ? undefined : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  const j: unknown = await r.json().catch(() => null);
  if (!r.ok) throw new StrengthApiError(r.status, detailOf(j, r.status));
  return j as T;
}

async function bytes(url: string, signal?: AbortSignal): Promise<ArrayBuffer> {
  const r = await fetch(url, { signal, cache: 'no-store' });
  if (!r.ok) throw new StrengthApiError(r.status, detailOf(await r.json().catch(() => null), r.status));
  return r.arrayBuffer();
}

export interface ProjectRow { id: string; title: string }

export const strengthApi = {
  projects: async (signal?: AbortSignal): Promise<ProjectRow[]> => {
    const d = await call<{ projects?: Array<{ id: string; title?: string; status?: string }> } | null>('GET', `${API}/api/projects`, undefined, signal);
    return (d?.projects ?? []).map((p) => ({ id: p.id, title: p.title || p.id }));
  },
  sources: (p: string, signal?: AbortSignal) => call<{ sources: Source[]; can_edit: boolean; max_bytes: number }>('GET', `${base(p)}/sources`, undefined, signal),
  upload: async (p: string, file: File, onProgress?: (fraction: number) => void): Promise<Source> => {
    const { xhrPost } = await import('../../lib/uploadXhr');
    const form = new FormData();
    form.append('file', file, file.name);
    const a = await xhrPost(`${base(p)}/upload`, form, { onProgress: (n, total) => onProgress?.(total ? n / total : 0) });
    if (a.status < 200 || a.status >= 300) throw new StrengthApiError(a.status, detailOf(a.body, a.status));
    return a.body as Source;
  },
  read: (p: string, s: Pick<Source, 'kind' | 'id'>, bodies?: number[]) => call<{ key: string; status: string }>('POST', `${base(p)}/geometry`, { kind: s.kind, id: s.id, ...(bodies ? { bodies } : {}) }),
  reading: (p: string, key: string, signal?: AbortSignal) => call<Reading>('GET', `${base(p)}/geometry/${enc(key)}`, undefined, signal),
  surface: (p: string, key: string, signal?: AbortSignal) => bytes(`${base(p)}/geometry/${enc(key)}/surface.bin`, signal),
  runs: (p: string, signal?: AbortSignal) => call<{ runs: RunRow[]; can_edit: boolean; staff: boolean }>('GET', `${base(p)}/runs`, undefined, signal),
  run: (p: string, id: string, signal?: AbortSignal) => call<Run>('GET', `${base(p)}/runs/${enc(id)}`, undefined, signal),
  fields: (p: string, id: string, signal?: AbortSignal) => bytes(`${base(p)}/runs/${enc(id)}/fields.bin`, signal),
  start: (p: string, geometry: string, setup: Setup, name: string) => call<{ id: string; status: string }>('POST', `${base(p)}/runs`, { geometry, setup, name }),
  stop: (p: string, id: string) => call<{ status: string }>('POST', `${base(p)}/runs/${enc(id)}/stop`, {}),
  match: (p: string, id: string, geometry: string) => call<Matched>('POST', `${base(p)}/runs/${enc(id)}/match`, { geometry }),
  change: (p: string, id: string, body: { name?: string; archived?: boolean; internal?: boolean; excitation?: Excitation }) => call<RunRow>('PATCH', `${base(p)}/runs/${enc(id)}`, body),
  /** The one-page report, saved under the name of the run (a plain link would carry no sign-in). */
  report: async (p: string, id: string, name: string): Promise<void> => {
    const url = URL.createObjectURL(new Blob([await bytes(`${base(p)}/runs/${enc(id)}/report.pdf`)], { type: 'application/pdf' }));
    const a = document.createElement('a');
    a.href = url; a.download = `Strength_${name.replace(/[^\p{L}\p{N}._-]+/gu, '_').slice(0, 80) || id}.pdf`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  },
};
