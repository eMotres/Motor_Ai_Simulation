/** Requests of the 3-D Simulation page (routes/field3d.py).  The 2-D values are taken from the very body the 2-D run button would send, so the two can never disagree. */
import { buildEmRunPayload, emRunInputsFromSettings } from '../../lib/emRunPayload';
import { activeDuty } from '../../lib/dutySettings';
import { thermalSettings } from '../simulation/coupledApi';
import { refusalOf } from './requestError';
import { heatingMode, pointOf2d, requestSettings, type HeatingMode } from './run3dModel';
import type { BearingRing, MeshDoc, Plan, Progress, RunDoc, Settings } from './run3dModel';
import type { AssumedRow, OtherCard } from './points3dModel';

const BASE = `${((import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '')}/api/static3d/runs`;
const POINTS = BASE.replace(/\/runs$/, '/points');

async function answer(r: Response): Promise<Response> {
  if (r.ok) return r;
  throw refusalOf(r.status, await r.text());
}
const json = async <T>(url: string, init?: RequestInit): Promise<T> => (await answer(await fetch(url, init))).json() as Promise<T>;
const post = <T>(url: string, body?: unknown): Promise<T> => json<T>(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) });
export type Point3dView = { bearing_rings?: BearingRing[]; rings_apart?: Array<'A' | 'B'>; duty: string; kind: string; missing: string[]; assumed?: AssumedRow[]; equivalent?: string | null; rows: Array<{ key: string; unit: string; three_d: number | null; two_d: number | null; two_d_ends?: 'with' | 'without' | null; diff: number | null; diff_unit: string }>; marks: Array<{ key: string; value: number; limit: number }>; outdated: Array<{ key: string; part?: string | null; from: unknown; to: unknown; unit?: string }>; other_bearings?: { run: Array<string | null>; stored: Array<string | null> } | null; other_cards?: OtherCard[]; temperatures?: 'stored' | 'settled'; cooling_words?: string | null; solver?: Record<string, unknown>; note?: string; adopted_utc?: string };
export const fetchPoint3d = (die: string, config: string): Promise<{ rows: Point3dView[]; can_write: boolean }> => json(`${POINTS}?die=${encodeURIComponent(die)}&config=${encodeURIComponent(config)}`);
export const removePoint3d = (die: string, config: string, duty: string): Promise<unknown> => json(`${POINTS}?die=${encodeURIComponent(die)}&config=${encodeURIComponent(config)}&duty=${encodeURIComponent(duty)}`, { method: 'DELETE' });

/** Everything that comes from 2-D. */
export function from2d(): Record<string, unknown> {
  const p = buildEmRunPayload(emRunInputsFromSettings()), d = activeDuty();
  return {
    die: d?.die ?? '', config: d?.config ?? '', duty: d?.duty ?? '', geo: p.geo ?? null, mat: p.mat ?? null, point: pointOf2d(p),
  };
}
/** The 2-D side as one text: another one means the page shows an old point or motor and has to ask again. */
export const mark2d = (): string => { try { return JSON.stringify({ ...from2d(), thermal: thermalSettings() }); } catch { return ''; } };
export async function fetchPlan(preset: string, settings: Settings | null, heating: HeatingMode = 'off'): Promise<Plan> {
  const mode = heatingMode(heating), point = from2d(), thermal = thermalSettings();
  if (mode === 'off') return post(`${BASE}/plan`, { ...point, preset, settings: settings && requestSettings({ ...settings, heating: 'off' }, settings, null) });
  const base = settings ?? (await post<Plan>(`${BASE}/plan`, { ...point, preset, settings: null })).settings;
  return post(`${BASE}/plan`, { ...point, preset, settings: requestSettings({ ...base, heating: mode }, base, thermal) });
}
/** The mesh a run with these settings would have, built without solving; its id reads like that of a run. */
export const buildMesh = (preset: string, settings: Settings | null): Promise<MeshDoc> => post(`${BASE}/mesh`, { ...from2d(), preset, settings });
export async function startRun(preset: string, settings: Settings | null, heating: HeatingMode = 'off'): Promise<{ run_id: string }> {
  const mode = heatingMode(heating), point = from2d(), thermal = thermalSettings();
  if (mode === 'off') return post(BASE, { ...point, preset, settings: settings && requestSettings({ ...settings, heating: 'off' }, settings, null) });
  const base = settings ?? (await post<Plan>(`${BASE}/plan`, { ...point, preset, settings: null })).settings;
  return post(BASE, { ...point, preset, settings: requestSettings({ ...base, heating: mode }, base, thermal) });
}
export const fetchProgress = (runId = ''): Promise<Progress> => json(`${BASE}/progress${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`);
export const cancelRun = (runId: string): Promise<unknown> => post(`${BASE}/${encodeURIComponent(runId)}/cancel`);
export const deleteRun = (runId: string): Promise<unknown> => json(`${BASE}/${encodeURIComponent(runId)}`, { method: 'DELETE' });
export const fetchRun = (runId: string): Promise<RunDoc> => json(`${BASE}/${encodeURIComponent(runId)}`);
const binary = async (path: string, signal?: AbortSignal): Promise<ArrayBuffer> => (await answer(await fetch(`${BASE}/${path}`, { signal }))).arrayBuffer();
export const fetchVolume = (runId: string, signal?: AbortSignal): Promise<ArrayBuffer> => binary(`${encodeURIComponent(runId)}/mesh.bin`, signal);
export const fetchCoil = (runId: string, signal?: AbortSignal): Promise<ArrayBuffer> => binary(`${encodeURIComponent(runId)}/coil.bin`, signal);
export const fetchFieldBlock = (runId: string, state: number, field: string, signal?: AbortSignal): Promise<ArrayBuffer> =>
  binary(`${encodeURIComponent(runId)}/field.bin?state=${state}&field=${encodeURIComponent(field)}`, signal);
