/** Requests of the 3-D Simulation page (routes/field3d.py).  The 2-D values are taken from the very body the 2-D run button would send, so the two can never disagree. */
import { buildEmRunPayload, emRunInputsFromSettings } from '../../lib/emRunPayload';
import { activeDuty } from '../../lib/dutySettings';
import type { Plan, Problem, Progress, RunDoc, Settings } from './run3dModel';

const BASE = `${((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '')}/api/static3d/runs`;

export class RequestError extends Error {
  readonly problems: Problem[];
  constructor(message: string, problems: Problem[] = []) { super(message); this.problems = problems; }
}
async function answer(r: Response): Promise<Response> {
  if (r.ok) return r;
  const b = await r.json().catch(() => null) as { detail?: string | { error?: string; problems?: Problem[] } } | null, d = b?.detail;
  throw new RequestError(typeof d === 'string' ? d : d?.error ?? `HTTP ${r.status}`, typeof d === 'object' ? d?.problems ?? [] : []);
}
const json = async <T>(url: string, init?: RequestInit): Promise<T> => (await answer(await fetch(url, init))).json() as Promise<T>;
const post = <T>(url: string, body?: unknown): Promise<T> => json<T>(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) });

/** Everything that comes from 2-D. */
export function from2d(): Record<string, unknown> {
  const p = buildEmRunPayload(emRunInputsFromSettings()), d = activeDuty();
  return {
    die: d?.die ?? '', config: d?.config ?? '', duty: d?.duty ?? '', geo: p.geo ?? null, mat: p.mat ?? null,
    point: { current_A_rms: p.I_phase_rms, gamma_deg: p.gamma_deg, rpm: p.rpm ?? null, coil_temp_c: p.coil_temp_c, magnet_temp_c: p.magnet_temp_c ?? null, daxis_deg: p.daxis_deg ?? null,
      connection: p.connection ?? '', star_delta: p.star_delta, mode: p.mode, drive: p.drive },
  };
}
/** The 2-D side as one text: another one means the page shows an old point or motor and has to ask again. */
export const mark2d = (): string => { try { return JSON.stringify(from2d()); } catch { return ''; } };
export const fetchPlan = (preset: string, settings: Settings | null): Promise<Plan> => post(`${BASE}/plan`, { ...from2d(), preset, settings });
export const startRun = (preset: string, settings: Settings | null): Promise<{ run_id: string }> => post(BASE, { ...from2d(), preset, settings });
export const fetchProgress = (runId = ''): Promise<Progress> => json(`${BASE}/progress${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`);
export const cancelRun = (runId: string): Promise<unknown> => post(`${BASE}/${encodeURIComponent(runId)}/cancel`);
export const deleteRun = (runId: string): Promise<unknown> => json(`${BASE}/${encodeURIComponent(runId)}`, { method: 'DELETE' });
export const fetchRun = (runId: string): Promise<RunDoc> => json(`${BASE}/${encodeURIComponent(runId)}`);
const binary = async (path: string, signal?: AbortSignal): Promise<ArrayBuffer> => (await answer(await fetch(`${BASE}/${path}`, { signal }))).arrayBuffer();
export const fetchVolume = (runId: string, signal?: AbortSignal): Promise<ArrayBuffer> => binary(`${encodeURIComponent(runId)}/mesh.bin`, signal);
export const fetchCoil = (runId: string, signal?: AbortSignal): Promise<ArrayBuffer> => binary(`${encodeURIComponent(runId)}/coil.bin`, signal);
export const fetchFieldBlock = (runId: string, state: number, field: string, signal?: AbortSignal): Promise<ArrayBuffer> =>
  binary(`${encodeURIComponent(runId)}/field.bin?state=${state}&field=${encodeURIComponent(field)}`, signal);
