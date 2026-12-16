// Saved gearboxes: the pure logic of the save / open panel (web tests import this file).
import type { BoxFlag, BoxIndex, BoxIndexItem, BoxList, BoxRecord, BoxStageSummary, BoxSummary, PlainBin, PlainGear, PlainStage, RequestRecord, StageKind } from './types';
import type { EditorState } from './plain';

export const BOX_FLAGS: readonly BoxFlag[] = ['request_hash_mismatch', 'request_invalid', 'checksum_mismatch', 'core_stale', 'catalogue_changed'];

/** A save that lost against a newer stored version (409 stale_version). */
export const isStaleVersion = (e: unknown): boolean => !!e && typeof e === 'object' && (e as { status?: unknown }).status === 409 && (e as { code?: unknown }).code === 'stale_version';

/** The list as shown: active ones, archived ones only behind the toggle; unreadable files are counted, never listed as records. */
export function visibleBoxes(list: BoxList | null, showArchived: boolean): { items: BoxSummary[]; archived: number; unreadable: number } {
  const all = list?.items ?? [];
  return { items: all.filter((b) => showArchived || b.state === 'active'), archived: all.filter((b) => b.state === 'archived').length, unreadable: list?.unreadable?.length ?? 0 };
}

/** Flags to show as chips: the record's own flags (known ones first, unknown kept), plus the stale-response chip. */
export function boxChips(b: Pick<BoxSummary, 'flags' | 'response_stale'>): string[] {
  const flags = [...(b.flags ?? [])];
  const known = BOX_FLAGS.filter((f) => flags.includes(f));
  const other = flags.filter((f) => !(BOX_FLAGS as readonly string[]).includes(f));
  return [...(b.response_stale ? ['response_stale'] : []), ...known, ...other];
}

/** Open a record: its saved response is shown only when the server does not call it stale and it belongs to a point / spectrum. */
export function responseToShow(rec: Pick<BoxRecord, 'response' | 'response_stale'>): BoxRecord['response'] {
  const r = rec.response;
  if (!r || rec.response_stale) return null;
  return r.operation === 'point' || r.operation === 'spectrum' ? r : null;
}

export class EditorFromRequestError extends Error {
  path: string;
  constructor(path: string, message: string) { super(message); this.path = path; }
}

const num = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const KINDS: Record<string, StageKind> = { planetary: 'planetary', compound_planetary: 'compound_planetary', spur_pair: 'pair' };

const META = new Set(['schema_version', 'schema_type', 'metric_availability']);
/** A canonical record value as a plain request value: the schema bookkeeping (version, type, availability) is dropped at every depth, nothing else. */
export function plainOf(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(plainOf);
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v as Record<string, unknown>).filter(([k]) => !META.has(k)).map(([k, x]) => [k, plainOf(x)]));
  return v;
}
const GEAR_EDITED = new Set(['z', 'm_n_mm', 'b_mm', 'x', 'beta_deg', 'tooth_thickness_allowance_mm', 'material_name']);
const STAGE_EDITED = new Set(['kind', 'name', 'stage_id', 'sun', 'planet', 'planet2', 'ring', 'gear1', 'gear2', 'n_planets', 'fixed_member',
  'f_ma_um', 'sun_planet_f_ma_um', 'planet_ring_f_ma_um', 'f_sh_um', 'sun_planet_f_sh_um', 'planet_ring_f_sh_um', 'planet_bearing', 'input_bearing', 'output_bearing',
  'bearing_1a', 'bearing_1b', 'bearing_2a', 'bearing_2b', ...META]);
const TOP_KEPT = ['housing_area_m2', 'h_conv_W_m2K', 'input_shaft_mm', 'output_shaft_mm', 'through_bore_mm'] as const;

function plainGear(path: string, g: unknown): PlainGear {
  const r = g as Record<string, unknown> | null;
  if (!r || typeof r.z !== 'number' || typeof r.m_n_mm !== 'number' || typeof r.b_mm !== 'number') throw new EditorFromRequestError(path, 'gear is incomplete');
  const out: PlainGear = { z: r.z, m_n_mm: r.m_n_mm, b_mm: r.b_mm };
  if (typeof r.x === 'number' && r.x !== 0) out.x = r.x;
  if (typeof r.beta_deg === 'number' && r.beta_deg !== 0) out.beta_deg = r.beta_deg;
  if (typeof r.tooth_thickness_allowance_mm === 'number') out.tooth_thickness_allowance_mm = r.tooth_thickness_allowance_mm;
  if (typeof r.material_name === 'string') out.material_name = r.material_name;
  const extra = plainOf(Object.fromEntries(Object.entries(r).filter(([k]) => !GEAR_EDITED.has(k)))) as Record<string, unknown>;
  if (Object.keys(extra).length) out.extra = extra;                                    // hand, alpha_n_deg, ha_star, relief, accuracy ... : not edited here, kept
  return out;
}

const SLOTS = ['planet_bearing', 'input_bearing', 'output_bearing', 'bearing_1a', 'bearing_1b', 'bearing_2a', 'bearing_2b'];

/** The editor state of a saved canonical request (what the plain editor can show; anything it cannot show is refused loudly). */
export function editorFromRequest(req: RequestRecord): EditorState {
  const r = req as Record<string, unknown>;
  const stagesIn = r.stages;
  if (!Array.isArray(stagesIn) || stagesIn.length === 0) throw new EditorFromRequestError('/stages', 'no stages');
  const stages: PlainStage[] = stagesIn.map((raw, i) => {
    const s = raw as Record<string, unknown>;
    const kind = KINDS[String(s.kind)];
    const path = `/stages/${i}`;
    if (!kind) throw new EditorFromRequestError(`${path}/kind`, `stage kind ${String(s.kind)} is not editable here`);
    const roles = kind === 'pair' ? ['gear1', 'gear2'] : kind === 'compound_planetary' ? ['sun', 'planet', 'planet2', 'ring'] : ['sun', 'planet', 'ring'];
    const gears: PlainStage['gears'] = {};
    for (const role of roles) gears[role as keyof PlainStage['gears']] = plainGear(`${path}/${role}`, s[role]);
    const bearings: Record<string, string> = {};
    const rawBearings: NonNullable<PlainStage['rawBearings']> = {};
    for (const slot of SLOTS) {
      const b = s[slot] as Record<string, unknown> | null | undefined;
      if (b && typeof b === 'object') {
        bearings[slot] = String(b.card_name ?? b.name ?? '');
        if (typeof b.card_name !== 'string' || !b.card_name) rawBearings[slot] = { as: bearings[slot], spec: plainOf(b) as Record<string, unknown> };   // not a catalogue card: kept as saved
      }
    }
    const extra = plainOf(Object.fromEntries(Object.entries(s).filter(([k]) => !STAGE_EDITED.has(k)))) as Record<string, unknown>;
    const stage: PlainStage = { uid: String(s.stage_id), kind, name: String(s.name), gears, bearings, ...(Object.keys(extra).length ? { extra } : {}), ...(Object.keys(rawBearings).length ? { rawBearings } : {}) };
    if (kind !== 'pair') { stage.n_planets = num(s.n_planets, 3); stage.fixed_member = String(s.fixed_member ?? 'ring'); }
    for (const k of ['f_ma_um', 'sun_planet_f_ma_um', 'planet_ring_f_ma_um', 'f_sh_um', 'sun_planet_f_sh_um', 'planet_ring_f_sh_um'] as const) {   // the optional misalignment / deflection inputs ride along (absent stays absent)
      const v = s[k];
      if (typeof v === 'number' && Number.isFinite(v) && v >= 0) stage[k] = v;
    }
    return stage;
  });
  const sp = r.spectrum as Record<string, unknown> | null;
  const bins: PlainBin[] = Array.isArray(sp?.bins)
    ? (sp!.bins as Array<Record<string, unknown>>).map((b) => ({ torque_out_Nm: num(b.torque_out_Nm, 0), speed_out_rpm: num(b.speed_out_rpm, 0), duration_h: num(b.duration_h, 1), ambient_temp_C: num(b.ambient_temp_C, 25), label: String(b.label ?? '') }))
    : [{ torque_out_Nm: 9.8, speed_out_rpm: 247, duration_h: 6000, ambient_temp_C: 25, label: '' }, { torque_out_Nm: 4.9, speed_out_rpm: 300, duration_h: 4000, ambient_temp_C: 25, label: '' }];
  const topExtra = Object.fromEntries(TOP_KEPT.filter((k) => k in r).map((k) => [k, r[k]]));
  return {
    ...(typeof r.request_id === 'string' && r.request_id ? { request_id: r.request_id } : {}), ...(Object.keys(topExtra).length ? { extra: topExtra } : {}),
    name: String(r.name ?? 'gearbox'), preset_name: String(r.preset_name ?? 'standard'),
    lubricant: typeof r.lubricant === 'string' ? r.lubricant : 'ROBOT_GREASE_NLGI1_PAO',
    input_speed_rpm: num(r.input_speed_rpm, 1000), torque_Nm: num(r.torque_Nm, 1), torque_at: r.torque_at === 'output' ? 'output' : 'input',
    power_direction: r.power_direction === 'reverse' ? 'reverse' : 'forward', temp_C: num(r.temp_C, 70), stages,
    spectrum: { bins, peak_torque_out_Nm: num(sp?.peak_torque_out_Nm, 0), peak_events: num(sp?.peak_events, 1), peak_speed_out_rpm: num(sp?.peak_speed_out_rpm, 0) },
  };
}

export interface SavedRef { id: string; version: number; project: string; name: string }

// ── the gearbox picker (owner 2026-11-30: «выбирать коробки из списка или из проекта») ────────────────────────────────────────────────
/** The selector's values: every project at once (the default), the workspace, or one project id. */
export const ALL = '*';
export const WORKSPACE_SCOPE = '_workspace';
export const OTHER = '__other__';

export interface ScopeOption { value: string; kind: 'all' | 'workspace' | 'project'; title: string | null; count: number }

/** The selector's options: All projects, Workspace, then every scope that has gearboxes (active ones counted; one that holds only archived boxes still listed), by title then id.
 *  `extra` = a project picked through "Other project..." that has no gearbox yet (it must be selectable to save into it). */
export function scopeOptions(index: BoxIndex | null, extra: ReadonlyArray<{ id: string; title: string | null }> = []): ScopeOption[] {
  const rows = new Map((index?.scopes ?? []).map((s) => [s.scope, s]));
  const total = (index?.scopes ?? []).reduce((n, s) => n + s.active, 0);
  const out: ScopeOption[] = [{ value: ALL, kind: 'all', title: null, count: total }, { value: WORKSPACE_SCOPE, kind: 'workspace', title: null, count: rows.get(WORKSPACE_SCOPE)?.active ?? 0 }];
  const projects = [...rows.values()].filter((s) => s.scope !== WORKSPACE_SCOPE && s.active + s.archived > 0)
    .map((s) => ({ value: s.scope, kind: 'project' as const, title: s.project_title, count: s.active }));
  for (const e of extra) if (e.id && e.id !== WORKSPACE_SCOPE && !projects.some((p) => p.value === e.id)) projects.push({ value: e.id, kind: 'project', title: e.title, count: rows.get(e.id)?.active ?? 0 });
  projects.sort((a, b) => (a.title ?? a.value).localeCompare(b.title ?? b.value));
  return [...out, ...projects];
}

/** The rows of the table: the chosen scope (or all), the search (name, project, id, stages), archived ones only behind the toggle, newest first. */
export function filterBoxes(items: readonly BoxIndexItem[], opts: { scope: string; search: string; showArchived: boolean }): BoxIndexItem[] {
  const needle = opts.search.trim().toLowerCase();
  const hay = (b: BoxIndexItem) => [b.name, b.project_title ?? '', b.scope === WORKSPACE_SCOPE ? 'workspace' : b.scope, b.id, ...b.stages.map(stageText)].join(' ').toLowerCase();
  return items.filter((b) => (opts.scope === ALL || b.scope === opts.scope) && (opts.showArchived || b.state === 'active') && (!needle || hay(b).includes(needle)))
    .sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
}

/** "spur_pair 20/60 m1" or "planetary sun 20 planet 15 ring 50 m1": what a row says about a stage. */
export function stageText(s: BoxStageSummary): string {
  const z = Object.entries(s.z ?? {}).map(([role, n]) => (s.kind && /pair/.test(s.kind) ? String(n) : `${role} ${n}`));
  const teeth = s.kind && /pair/.test(s.kind) ? z.join('/') : z.join(' ');
  return [s.kind ?? '', teeth, s.module_mm != null ? `m${s.module_mm}` : ''].filter(Boolean).join(' ');
}

export const ratioText = (r: number | null | undefined): string => (typeof r === 'number' && Number.isFinite(r) ? `${Math.round(r * 1000) / 1000}:1` : '');

/** The scope a Save goes to: the one chosen in the selector; with "All projects" the open record's own scope; else the workspace.  `''` = the workspace (the API's blank project). */
export function saveScope(sel: string, ref: Pick<SavedRef, 'project'> | null): string {
  if (sel === ALL) return ref?.project ?? '';
  return sel === WORKSPACE_SCOPE ? '' : sel;
}

/** A record's scope as the API wants it (`null` = the workspace). */
export const apiScope = (scope: string): string | null => (!scope || scope === WORKSPACE_SCOPE ? null : scope);

const BOX_ID = /^gb_[0-9a-f]{16}$/;
const SCOPE_ID = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$/;

/** The deep link a person or an agent can be sent: /gears?box=<id>&project=<scope> (the workspace has no project parameter). */
export function deepLink(id: string, scope: string): string {
  const p = new URLSearchParams({ box: id });
  if (scope && scope !== WORKSPACE_SCOPE) p.set('project', scope);
  return `/gears?${p.toString()}`;
}

/** The record a /gears URL names, or null (a malformed id or scope is ignored, never sent to the server). */
export function parseDeepLink(search: string): { id: string; project: string } | null {
  const p = new URLSearchParams(search);
  const id = p.get('box') ?? '';
  const project = p.get('project') ?? '';
  if (!BOX_ID.test(id) || (project && (!SCOPE_ID.test(project) || project.includes('..')))) return null;
  return { id, project: project === WORKSPACE_SCOPE ? '' : project };
}

export interface SavedMemory { ref: SavedRef | null; project: string; name: string; showArchived: boolean; sel: string }
export const validateSavedRef = (raw: unknown): SavedMemory | null => {
  const r = raw as Record<string, unknown> | null;
  if (!r || typeof r !== 'object') return null;
  const project = typeof r.project === 'string' ? r.project : '';
  const ref = r.ref && typeof r.ref === 'object' && typeof (r.ref as SavedRef).id === 'string' && typeof (r.ref as SavedRef).version === 'number' ? r.ref as SavedRef : null;
  // an older memory has no selector: a project typed then is the selection, the blank workspace of then becomes "All projects" (the new default)
  const sel = typeof r.sel === 'string' && (r.sel === ALL || r.sel === WORKSPACE_SCOPE || SCOPE_ID.test(r.sel)) ? r.sel : project && SCOPE_ID.test(project) ? project : ALL;
  return { ref, project, name: typeof r.name === 'string' ? r.name : '', showArchived: r.showArchived === true, sel };
};
