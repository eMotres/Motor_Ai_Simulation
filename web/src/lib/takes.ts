/** Take a catalogue motor (owner 2026-11-30: one motor = one holder; whoever takes it computes it and saves the SAME motor).
 *
 *  One interface for people and agents: POST /api/take, GET /api/takes, DELETE /api/take/{id}.  The editor keeps the id of the take it made in
 *  per-viewer storage and sends it as `X-Take-Id` on every write (lib/apiAuth.ts); the server matches it against the holder.  Pure functions
 *  (no React) so they run under `node --test`; the dialog host is components/common/TakeDialogHost.tsx. */

export const TAKE_KEY = 'take.current';
export const TAKE_HEADER = 'X-Take-Id';
export const TAKE_ASK_EVENT = 'take-ask';
export const TAKE_CHANGED_EVENT = 'take-changed';
export const TAKE_REPORT_EVENT = 'take-report';

export interface StoredTake { id: string; die: string; config: string; purpose?: string }

export interface TakeStorage { getItem(key: string): string | null; setItem(key: string, value: string): void; removeItem(key: string): void }

function defaultStorage(): TakeStorage | null {
  try { return typeof localStorage === 'undefined' ? null : localStorage; } catch { return null; }
}

/** The take this browser holds, or null.  Storage that is blocked, empty or holds anything else reads as "no take". */
export function readTake(storage: TakeStorage | null = defaultStorage()): StoredTake | null {
  try {
    const raw = storage?.getItem(TAKE_KEY);
    if (!raw) return null;
    const v = JSON.parse(raw) as Partial<StoredTake>;
    return v && typeof v.id === 'string' && v.id && typeof v.die === 'string' && typeof v.config === 'string'
      ? { id: v.id, die: v.die, config: v.config, purpose: typeof v.purpose === 'string' ? v.purpose : undefined } : null;
  } catch { return null; }
}

export function writeTake(t: StoredTake | null, storage: TakeStorage | null = defaultStorage()): void {
  try {
    if (!storage) return;
    if (t) storage.setItem(TAKE_KEY, JSON.stringify(t)); else storage.removeItem(TAKE_KEY);
  } catch { /* storage blocked: the take simply is not remembered */ }
  try { if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(TAKE_CHANGED_EVENT)); } catch { /* no window */ }
}

/** The header EVERY API request carries while this browser holds a take - reads too: the server selects a take ONLY by this id (the owner's editor and the sandbox
 *  sessions are one account, so a request without the id must read the catalogue and never work inside somebody's layer). */
export function takeHeaderFor(_method: string, storage: TakeStorage | null = defaultStorage()): Record<string, string> {
  const t = readTake(storage);
  return t ? { [TAKE_HEADER]: t.id } : {};
}

/** A take as GET /api/takes lists it (what the held-motor wording needs). */
export interface HeldTake { id: string; die: string; config: string; scope?: string; holder: string; label?: string | null; purpose?: string | null; taken_at?: string | null; status?: string; parked_at?: string | null }

/** Parked work: kept with its take id, on no account, until a session resumes it (owner 2026-12-25). */
export const isParked = (t: Pick<HeldTake, 'status'>): boolean => t.status === 'parked';

/** Every take GET /api/takes lists, the open ones first: a motor that is held now says so before the work somebody parked on it. */
export function listedTakes(view: unknown): HeldTake[] | null {
  const v = view as { takes?: unknown; parked?: unknown } | null;
  if (!v || !Array.isArray(v.takes)) return null;
  return [...v.takes, ...(Array.isArray(v.parked) ? v.parked : [])] as HeldTake[];
}

/** Who holds it, in words: "label (holder)" or the holder alone. */
export function heldWho(t: Pick<HeldTake, 'holder' | 'label'>): string {
  const label = String(t.label ?? '').trim();
  return label ? `${label} (${t.holder})` : String(t.holder ?? '');
}

/** The take that holds motor die / config: its own configuration, or a die-level take over the die; null when none. */
export function takeCovering(takes: readonly HeldTake[] | null | undefined, die: string, config: string): HeldTake | null {
  return (takes ?? []).find((t) => t.die === die && (t.scope === 'die' || t.config === config)) ?? null;
}

/** The take inside a refused answer (`{detail: {code: 'held_by', take}}`), or null. */
export function heldTakeOf(body: unknown): HeldTake | null {
  const d = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
  if (!d || typeof d !== 'object' || (d as { code?: unknown }).code !== 'held_by') return null;
  const t = (d as { take?: unknown }).take;
  return t && typeof t === 'object' && typeof (t as { holder?: unknown }).holder === 'string' ? (t as HeldTake) : null;
}

/** After the editor's Save into a take: open the take report (what changed, approve, *Save into the motor*).  Nothing happens without a take. */
export function openTakeReportIfHeld(storage: TakeStorage | null = defaultStorage(), target: { dispatchEvent(e: Event): boolean } | null = typeof window !== 'undefined' ? window : null): boolean {
  if (!readTake(storage) || !target) return false;
  try { target.dispatchEvent(new CustomEvent(TAKE_REPORT_EVENT)); return true; } catch { return false; }
}

/** The machine-readable code of a refused answer (`{detail: {code}}`), or ''. */
export function refusalCode(body: unknown): string {
  const d = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
  return d && typeof d === 'object' && typeof (d as { code?: unknown }).code === 'string' ? (d as { code: string }).code : '';
}

export function refusalMessage(body: unknown, fallback: string): string {
  const d = body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined;
  if (typeof d === 'string') return d;
  return d && typeof d === 'object' && typeof (d as { message?: unknown }).message === 'string' ? (d as { message: string }).message : fallback;
}

const API = ((import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL ?? 'http://localhost:8001') as string;

/** POST /api/take - the server loads the motor into this workspace (unless it already holds THIS motor with edits, which it keeps).  Remembers the take. */
export async function takeMotor(die: string, config: string, purpose: string, replace = false, overParked = false): Promise<StoredTake> {
  const r = await fetch(`${API}/api/take`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ die, config, purpose, label: 'editor', scope: 'config', replace, over_parked: overParked }),
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(refusalMessage(body, `HTTP ${r.status}`)) as Error & { code?: string };
    e.code = refusalCode(body);
    throw e;
  }
  const t: StoredTake = { id: String(body.take.id), die, config, purpose };
  writeTake(t);
  return t;
}

/** DELETE /api/take/{id}: the discard (the catalogue is untouched).  Forgotten here whatever the server answers about a take that is already gone. */
export async function releaseTake(): Promise<void> {
  const t = readTake();
  if (!t) return;
  try { await fetch(`${API}/api/take/${encodeURIComponent(t.id)}`, { method: 'DELETE' }); } catch { /* offline: the server's list shows it */ }
  writeTake(null);
}

/** Ask the person what the take is for, take the motor, resolve true; false when they cancel.  The dialog is components/common/TakeDialogHost. */
export function askTake(die: string, config: string): Promise<boolean> {
  return new Promise((resolve) => {
    try { window.dispatchEvent(new CustomEvent(TAKE_ASK_EVENT, { detail: { die, config, resolve } })); } catch { resolve(false); }
  });
}

export interface TakeReport {
  class: 'design' | 'recompute'; hash: string; approved: boolean; needs_approval: boolean; older_sheet_after_save: boolean;
  lines: string[]; violations: { file: string; code: string }[];
  results?: TakeResultRow[]; approval?: { by: string; at: string; hash: string } | null;
}

/** One stored duty result that this take changed: the headline numbers before and after (dotted names say which block). */
export interface TakeResultRow { config: string; duty: string; kind: string; status: string; before: Record<string, number>; after: Record<string, number> }

/** The numbers an approver reads, in order: efficiency, shaft torque, loss, V line peak, ripple, J. */
export const APPROVER_NUMBERS: { id: string; words: (string | RegExp)[] }[] = [
  // the shaft torque alone: `shaft_conv` and the watts of a `shaft_context` are no torque, and without it the cell stays empty
  { id: 'efficiency', words: ['efficiency'] }, { id: 'shaft', words: [/(^|\.)(t_shaft(_[a-z]+)?_nm|shaft_torque(_nm)?)$/i] }, { id: 'loss', words: ['total_loss', 'loss'] },
  { id: 'vline', words: ['v_line_peak'] }, { id: 'ripple', words: ['ripple'] }, { id: 'j', words: ['current_dens', 'j_rms', 'j_max', 'j_phase'] },
];

/** The first key of a headline block that carries one of the words (case-insensitive), or ''. */
export function headlineKey(block: Record<string, number> | undefined, words: (string | RegExp)[]): string {
  return Object.keys(block ?? {}).find((k) => words.some((w) => (typeof w === 'string' ? k.toLowerCase().includes(w) : w.test(k)))) ?? '';
}

/** Whether an account may approve: the list endpoint says so (`can_manage`), never a guess from the name. */
export const canApproveTake = (view: { can_manage?: boolean } | null | undefined, rep: Pick<TakeReport, 'needs_approval' | 'approved'> | null | undefined): boolean =>
  !!view?.can_manage && !!rep && rep.needs_approval && !rep.approved;

async function takeCall<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, init);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(refusalMessage(body, `HTTP ${r.status}`)) as Error & { code?: string };
    e.code = refusalCode(body);
    throw e;
  }
  return body as T;
}

const JSON_POST = (b: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });

/** GET /api/take/{id}/report: what the take changed, as the owner reads it (and what an approver approves: its `hash`). */
export function fetchTakeReport(id: string): Promise<TakeReport> { return takeCall(`/api/take/${encodeURIComponent(id)}/report`); }

/** POST /api/take/{id}/approve: an approver's yes for the change list with this hash. */
export function approveTake(id: string, hash: string): Promise<unknown> { return takeCall(`/api/take/${encodeURIComponent(id)}/approve`, JSON_POST({ hash })); }

/** POST /api/take/{id}/promote: save the take into the catalogue; the take is forgotten here when it was written. */
export async function promoteTake(id: string, dryRun = false): Promise<{ ok: boolean }> {
  const out = await takeCall<{ ok: boolean }>(`/api/take/${encodeURIComponent(id)}/promote`, JSON_POST({ dry_run: dryRun }));
  if (out.ok && !dryRun) writeTake(null);
  return out;
}
