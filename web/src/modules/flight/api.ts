// /api/flight calls (staff only; auth headers come from the global fetch wrapper).
import type { BatchState, FlightOptions, FlightRun } from './types';

const API = (import.meta.env?.VITE_API_URL ?? 'http://localhost:8001') as string;
const BASE = `${String(API).replace(/\/$/, '')}/api/flight`;

export class FlightApiError extends Error { status: number; constructor(status: number, message: string) { super(message); this.status = status; } }

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const r = await fetch(`${BASE}${path}`, {
    method, signal, cache: 'no-store',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let j: unknown = null;
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) {
    const d = (j as { detail?: unknown } | null)?.detail;
    throw new FlightApiError(r.status, typeof d === 'string' ? d : `HTTP ${r.status}`);
  }
  return j as T;
}

export const flightApi = {
  options: (signal?: AbortSignal) => call<FlightOptions>('GET', '/options', undefined, signal),
  startBatch: (vehicle: unknown, mission: unknown) => call<{ run_id: string; status: string; total: number; position: number }>('POST', '/runs', { vehicle, mission }),
  batch: (id: string, signal?: AbortSignal) => call<BatchState>('GET', `/runs/${encodeURIComponent(id)}`, undefined, signal),
  stopBatch: (id: string) => call<{ status: string }>('POST', `/runs/${encodeURIComponent(id)}/stop`, {}),
  run: (vehicle: unknown, mission: unknown, signal?: AbortSignal) => call<FlightRun>('POST', '/run', { vehicle, mission }, signal),
};
