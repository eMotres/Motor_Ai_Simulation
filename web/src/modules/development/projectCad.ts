// The parametric models of a project (/api/projects/{id}/cad/models): the calls of the page, and what one window knows about its write right.
// The server decides everything: who may open the source, whose turn it is, whether a save still counts.  This file only asks and remembers.

import { invalidateCadReads, sharedCadRead } from './sharedCadReads.ts';
import type { CadProfile } from '../cadEditor/profileLock.ts';

const API = ((import.meta.env?.VITE_API_URL ?? 'http://localhost:8001') as string).replace(/\/$/, '');
const enc = encodeURIComponent;

export interface CadRight { editor: string | null; since: number | null; waiting: number; mine: boolean }
export interface CadModel { id: string; title: string; version: number; published: number | null; projects: number; right: CadRight; for_work?: boolean;
  die?: string; config?: string; configs?: Record<string, unknown> | null; profile_differs?: boolean;
  profile?: { locked?: boolean; differs?: boolean; locked_keys?: string[]; differences?: Array<{ name: string; model: unknown; catalogue: unknown }>; unlock_expires_at?: number | string | null } }
export interface CadModelList { models: CadModel[]; can_edit: boolean; can_publish: boolean }
export interface CadVersion { number: number; at: string; author: string; note: string; size: number; based_on: number | null; state: 'published' | 'draft'; packed_sha256?: string; packed_size?: number; profile_differs?: boolean }
export type CadViewState = 'waiting' | 'building' | 'lost' | 'failed' | 'done';
export interface CadViewFiles { state: CadViewState; message: string; empty?: boolean; view_sha256?: string; built_at?: string; }
export interface CadSource extends CadVersion { title: string; format: 'json'; text: string }
export interface CadTurn { state: 'editing' | 'waiting'; place: number; renew_s: number; version: number; ticket?: string }

/** ``code``: "write_right" (the right is gone or somebody else's), "version" (somebody saved meanwhile; ``version`` is the newest). */
export class CadError extends Error {
  status: number; code: string; version: number | null; changes: Array<{ name: string; old: unknown; new: unknown }> | null;
  constructor(message: string, status: number, code = '', version: number | null = null, changes: Array<{ name: string; old: unknown; new: unknown }> | null = null) { super(message); this.status = status; this.code = code; this.version = version; this.changes = changes; }
}

async function call<T>(projectId: string, path: string, method = 'GET', body?: unknown, ticket?: string): Promise<T> {
  const headers = { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(ticket ? { 'X-CAD-Ticket': ticket } : {}) };
  const r = await fetch(`${API}/api/projects/${enc(projectId)}/cad/models${path}`, body === undefined
    ? { method, headers, ...(path.endsWith('/right/release') ? { keepalive: true } : {}) }
    : { method, headers, body: JSON.stringify(body), ...(path.endsWith('/right/release') ? { keepalive: true } : {}) });   // also from a page that is closing
  const answer = await r.json().catch(() => null);
  if (r.ok) { if (method !== 'GET' && !path.endsWith('/packed') && !path.endsWith('/whole') && !path.includes('/right')) invalidateCadReads(); return answer as T; }
  const d = answer?.detail;
  throw new CadError(typeof d === 'string' ? d : d?.message ?? `HTTP ${r.status}`, r.status, d?.code ?? '', d?.version ?? null, Array.isArray(d?.changes) ? d.changes : null);
}

async function profileCall<T>(modelId: string, path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(`${API}/api/cad-editor/models/${enc(modelId)}${path}`, body === undefined
    ? { method }
    : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const answer = await response.json().catch(() => null);
  if (response.ok) return answer as T;
  const detail = answer?.detail;
  throw new CadError(typeof detail === 'string' ? detail : detail?.message ?? `HTTP ${response.status}`,
    response.status, detail?.code ?? '', null, Array.isArray(detail?.changes) ? detail.changes : null);
}

export const cadApi = {
  list: (p: string) => sharedCadRead(`models:${p}`, () => call<CadModelList>(p, '')),
  profile: (m: string, version: number) => profileCall<CadProfile>(m, `/profile?version=v${String(version).padStart(4, '0')}.sc`),
  unlockProfile: (m: string, unlockName: string, reason: string) => profileCall<{ unlocked: boolean; version: string; expires_at?: number | string; expires_in?: number }>(m, '/profile-unlock', 'POST', { unlock_name: unlockName, reason }),
  create: (p: string, title: string, text: string, note: string) => call<CadModel>(p, '', 'POST', { title, text, note }),
  versions: (p: string, m: string) => call<{ versions: CadVersion[] }>(p, `/${enc(m)}/versions`).then((r) => r.versions),
  files: (p: string, m: string, version: number) => sharedCadRead(`files:${p}:${m}:${version}`, () => call<CadViewFiles>(p, `/${enc(m)}/versions/${version}/files`)),
  viewUrl: (p: string, m: string, version: number) => `${API}/api/projects/${enc(p)}/cad/models/${enc(m)}/versions/${version}/view.glb`,
  open: (p: string, m: string, version: number, ticket?: string) => call<CadSource>(p, `/${enc(m)}/versions/${version}`, 'GET', undefined, ticket),
  packed: (p: string, m: string, version: number, ticket?: string) => call<CadVersion & { title: string; path: string; name: string; packed_sha256: string }>(p, `/${enc(m)}/versions/${version}/packed`, 'POST', {}, ticket),
  whole: (p: string, m: string, version: number, ticket?: string) => call<CadVersion & { title: string; path: string; name: string; packed_sha256: string }>(p, `/${enc(m)}/versions/${version}/whole`, 'POST', {}, ticket),
  status: (p: string, m: string) => call<CadRight & { version: number; published: number | null }>(p, `/${enc(m)}/right`),
  take: (p: string, m: string) => call<CadTurn>(p, `/${enc(m)}/right`, 'POST', {}),
  renew: (p: string, m: string, ticket: string, changed: boolean) => call<CadTurn>(p, `/${enc(m)}/right`, 'POST', { ticket, changed }),
  release: (p: string, m: string, ticket: string) => call<{ ok: boolean }>(p, `/${enc(m)}/right/release`, 'POST', { ticket }),
  save: (p: string, m: string, ticket: string, basedOn: number, text: string, note: string) =>
    call<CadVersion & { right: Omit<CadRight, 'mine'> }>(p, `/${enc(m)}`, 'PUT', { ticket, based_on: basedOn, text, note }),
  publish: (p: string, m: string, version: number) => call<CadModel>(p, `/${enc(m)}/publish`, 'POST', { version }),
  visibility: (p: string, m: string, forWork: boolean) => call<CadModel>(p, `/${enc(m)}`, 'PATCH', { for_work: forWork }),
};

/** ``lost``: the window had the right or a place and the server does not know it any more.  The design stays in the editor. */
export type RightState = 'none' | 'waiting' | 'editing' | 'lost';
export interface MyRight { state: RightState; place: number; version: number }
export type RightLoss = 'another_window' | 'expired';
export const NO_RIGHT: MyRight = { state: 'none', place: 0, version: 0 };
type Calls = Pick<typeof cadApi, 'take' | 'renew' | 'release'>;

/** Keeps one window's place alive.  A failed network call changes nothing here: the server lets the place go after its own time, and the next
 *  answer says so.  ``changed()`` is asked at every sign of life: was the design changed since the last one? */
export class WriteRight {
  private ticket = '';
  private timer: ReturnType<typeof setTimeout> | null = null;
  private taking: Promise<MyRight> | null = null;
  private leaving: Promise<void> | null = null;
  private turn = 0;
  private project: string;
  private model: string;
  private onChange: (now: MyRight) => void;
  private changed: () => boolean;
  private calls: Calls;
  now: MyRight = NO_RIGHT;
  loss: RightLoss | null = null;
  constructor(project: string, model: string, onChange: (now: MyRight) => void, changed: () => boolean = () => false, calls: Calls = cadApi) {
    this.project = project; this.model = model; this.onChange = onChange; this.changed = changed; this.calls = calls;
  }

  private set(now: MyRight) { this.now = now; this.onChange(now); }
  private stop() { this.turn += 1; if (this.timer) clearTimeout(this.timer); this.timer = null; }
  private next(seconds: number) { if (this.timer) clearTimeout(this.timer); const turn = this.turn; this.timer = setTimeout(() => { if (turn === this.turn) void this.beat(); }, seconds * 1000); }

  async take(): Promise<MyRight> {
    if (this.taking) return this.taking;
    const request = this.askForTurn();
    this.taking = request;
    try { return await request; } finally { if (this.taking === request) this.taking = null; }
  }

  private async askForTurn(): Promise<MyRight> {
    this.stop();
    const turn = this.turn;
    let got: Awaited<ReturnType<Calls['take']>>;
    try { got = await this.calls.take(this.project, this.model); }
    catch (error) {
      if (turn === this.turn && this.ticket) this.next(10);
      throw error;
    }
    if (turn !== this.turn) { await this.calls.release(this.project, this.model, got.ticket ?? '').catch(() => undefined); return this.now; }   // left meanwhile
    this.ticket = got.ticket ?? '';
    this.loss = null;
    this.set({ state: got.state, place: got.place, version: got.version });
    this.next(got.renew_s);
    return this.now;
  }

  async beat(): Promise<void> {
    if (!this.ticket) return;
    const turn = this.turn;
    let wait = 10;
    try {
      const got = await this.calls.renew(this.project, this.model, this.ticket, this.changed());
      if (turn !== this.turn) return;
      wait = got.renew_s;
      if (got.state !== this.now.state || got.place !== this.now.place || got.version !== this.now.version) this.set({ state: got.state, place: got.place, version: got.version });
    } catch (e) {
      if (turn !== this.turn) return;
      if (e instanceof CadError && e.status >= 400 && e.status < 500 && e.status !== 429) { this.lose(e.code === 'another_window' ? 'another_window' : 'expired'); return; }
    }
    this.next(wait);
  }

  /** What a save needs.  Throws when this window has no right, so nothing is sent. */
  key(): string {
    if (this.now.state !== 'editing') throw new CadError('no right to write', 409, 'write_right');
    return this.ticket;
  }

  lose(reason: RightLoss = 'expired') { this.stop(); this.ticket = ''; this.loss = reason; this.set({ ...this.now, state: 'lost', place: 0 }); }
  /** A stored save gave the right back on the server already. */
  saved() { this.stop(); this.ticket = ''; this.loss = null; this.set(NO_RIGHT); }

  async leave(): Promise<void> {
    if (this.leaving) return this.leaving;
    const ticket = this.ticket;
    const taking = this.taking;
    this.stop(); this.ticket = ''; this.loss = null; this.set(NO_RIGHT);
    const request = (async () => {
      if (taking) await taking.catch(() => undefined);
      if (ticket) await this.calls.release(this.project, this.model, ticket).then(() => undefined, () => undefined);
    })();
    this.leaving = request;
    try { await request; } finally { if (this.leaving === request) this.leaving = null; }
  }
}

/** What the design in the editor may become.  ``save``: the next version.  ``rescue``: changed, but it cannot be the next version (the right is
 *  gone, or somebody stored a newer one): it can still be kept as a model of its own or as a file.  ``none``: nothing to keep. */
export function outcome(o: { right: RightState; basedOn: number; newest: number; dirty: boolean }): 'save' | 'rescue' | 'none' {
  if (!o.dirty || o.basedOn <= 0) return 'none';
  return o.right === 'editing' && o.basedOn === o.newest ? 'save' : 'rescue';
}
