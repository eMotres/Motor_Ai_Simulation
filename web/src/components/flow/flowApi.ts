/** Requests of the page "Flow and heat (CFD)" (routes/flow.py). */
import type { Plan, Problem, Result, Run, Settings } from './flowModel';

const BASE = `${((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '')}/api/thermal/flow`;

export class FlowError extends Error {
  readonly status: number; readonly problems: Problem[];
  constructor(message: string, status: number, problems: Problem[] = []) { super(message); this.status = status; this.problems = problems; }
}
async function answer(r: Response): Promise<Response> {
  if (r.ok) return r;
  const d = (await r.json().catch(() => null) as { detail?: string | { error?: string; problems?: Problem[] } } | null)?.detail;
  throw new FlowError(typeof d === 'string' ? d : d?.error ?? `HTTP ${r.status}`, r.status, typeof d === 'object' ? d?.problems ?? [] : []);
}
const json = async <T>(path: string, init?: RequestInit): Promise<T> => (await answer(await fetch(`${BASE}${path}`, init))).json() as Promise<T>;
const post = <T>(path: string, body: unknown = {}): Promise<T> => json<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export interface Motor { die: string; config: string; duty: string }
export const fetchPlan = (m: Motor, settings: Partial<Settings>): Promise<Plan> => post('/plan', { ...m, settings });
export const startRun = (m: Motor, settings: Partial<Settings>): Promise<{ id: string }> => post('/runs', { ...m, settings });
export const fetchRun = (id: string): Promise<Run> => json(`/runs/${encodeURIComponent(id)}`);
export const stopRun = (id: string): Promise<Run> => post(`/runs/${encodeURIComponent(id)}/cancel`);
export const fetchResult = (id: string, signal?: AbortSignal): Promise<Result> => json(`/results/${encodeURIComponent(id)}`, { signal });
export const deleteResult = (id: string): Promise<unknown> => json(`/results/${encodeURIComponent(id)}`, { method: 'DELETE' });
export const fetchPicture = async (id: string, name: string, signal?: AbortSignal): Promise<ArrayBuffer> => (await answer(await fetch(`${BASE}/results/${encodeURIComponent(id)}/files/${encodeURIComponent(name)}`, { signal }))).arrayBuffer();
