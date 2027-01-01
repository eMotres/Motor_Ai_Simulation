import { xhrPost, type XhrUploadOptions } from '../../lib/uploadXhr';
import { serverErrorText } from '../../lib/uploadQueue';
import { personDay } from '../../lib/personDay';
import type { Nearest } from './nearestMotors';
import type { AssistantMade, OperationInput } from '../../lib/supportFlow';
import type { CatalogController } from './controllerCatalog';
import { parseActivity } from './stageBarModel';
import { finalComparison } from '../../lib/resultsPanel';
import type { LinkableProduction, ProjectProductionEntry } from './projectProductions';
import type { CostEstimate, CostEstimateAnswer, CostSnapshot, CostSuggestions } from './costEstimate';
import type { OrderRequest } from './orderRequests';
import type { ExistingSize } from './odSizes';
import type { SchemaAnswer, SchemaList, SchemaSave, SchemaVersion } from './schemas';
import type { ProjectQuote, SharedQuoteMark } from './quote';
import type { SimStoredPoints, SimStoredRun } from '../../lib/simReadOnly';
import type { ProjectDocument, ProjectDocumentList, DevelopmentSchema, FieldKind, MotorPointsAnswer, MotorView, StoredField, ProjectSummary, ProjectThreadMessage, ProjectMotor, ProjectMotorsAnswer, ProjectMotorPickerItem, ProjectSnapshot, SpecState, SpecSnapshot } from './types';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;
const enc = encodeURIComponent;

export class DevelopmentApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body: unknown) { super(message); this.status = status; this.body = body; }
}
async function call<T>(method: string, path: string, body?: unknown, more?: Record<string, string>): Promise<T> {
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
  const r = await fetch(`${API}${path}`, { method, headers: body === undefined || isForm ? undefined : { 'Content-Type': 'application/json', ...more }, body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body) });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string' ? detail : typeof detail?.message === 'string' ? detail.message : `HTTP ${r.status}`;
    throw new DevelopmentApiError(r.status, message, data);
  }
  return data as T;
}
const p = (id: string) => `/api/projects/${enc(id)}`;
const ce = (id: string) => `/api/admin/projects/${enc(id)}/cost-estimate`;
/** `?display_currency=` - the UI language's currency, for the cost estimate's converted totals. */
const dq = (display?: string) => (display ? `?display_currency=${enc(display)}` : '');

/** The steps feed carries a light panel per computed point; its FINAL numbers are merged into the point's comparison row, so the
 *  steps table and chart read what the information panel shows (the panel itself is not kept). */
const withFinalNumbers = (answer: MotorPointsAnswer): MotorPointsAnswer => ({
  ...answer,
  variants: (answer.variants ?? []).map((v) => ({
    ...v,
    points: (v.points ?? []).map((pt) => {
      if (!pt.panel) return pt;
      const { panel, ...rest } = pt;
      return { ...rest, comparison: finalComparison(panel, pt.comparison) };
    }),
  })),
});

/** One prepared action of an MCP agent (development/agent_pending.py). */
export interface AgentPendingAction {
  id: string; kind: string; what: string; status: 'pending' | 'confirmed' | 'rejected' | 'expired' | 'failed';
  created_at: string; expires_at: string; agent?: { agent?: string; credential_kind?: string };
  payload?: { revision?: number };
}

export const developmentApi = {
  machiningTools: (id: string) => call<unknown>('GET', `${p(id)}/machining/tools`),
  saveMachiningTools: (id: string, catalogue: unknown, revision: string) => call<unknown>('PUT', `${p(id)}/machining/tools`, { catalogue, revision }),
  machining: (id: string) => call<unknown>('GET', `${p(id)}/machining`),
  machiningVerdict: (id: string, model: string, version: number) => call<unknown>('GET', `${p(id)}/machining/${enc(model)}/v${String(version).padStart(4,'0')}/verdict`),
  machiningPart: (id: string, model: string, version: number, part: string, result_sha256?: string) => call<unknown>('GET', `${p(id)}/machining/${enc(model)}/v${String(version).padStart(4,'0')}/${enc(part)}${result_sha256 ? `?result_sha256=${enc(result_sha256)}` : ''}`),
  machiningProcess: (id: string, model: string, version: number, part: string, result_sha256?: string) => call<unknown>('GET', `${p(id)}/machining/${enc(model)}/v${String(version).padStart(4,'0')}/${enc(part)}/process.json${result_sha256 ? `?result_sha256=${enc(result_sha256)}` : ''}`),
  machiningSceneUrl: (id: string, model: string, version: number, part: string) => `${API}${p(id)}/machining/${enc(model)}/v${String(version).padStart(4,'0')}/${enc(part)}/scene.glb`,
  requestMachining: (id: string, model: string, version: number) => call<unknown>('POST', `${p(id)}/machining/${enc(model)}/check`, { version }),
  saveMachiningParts: (id: string, model: string, parts: Record<string, unknown>) => call<unknown>('PUT', `${p(id)}/machining/${enc(model)}/parts`, { parts }),
  // a 200 that is not the project list (no server answer reached the page, e.g. the app fell back to Local Mode)
  // is an error to show and retry, not a null that crashes the page (2026-10-25: "Cannot read properties of null")
  list: async () => {
    const data = await call<{ projects?: ProjectSummary[] } | null>('GET', '/api/projects');
    if (!data || !Array.isArray(data.projects)) throw new DevelopmentApiError(0, 'No answer from the AeroStator server - reconnecting', data);
    return data.projects;
  },
  /** The catalogue of complete commercial controllers (read-only reference data). */
  controllerCatalog: async () => {
    const data = await call<{ controllers?: CatalogController[] } | null>('GET', '/api/controllers/catalog');
    return Array.isArray(data?.controllers) ? data!.controllers! : [];
  },
  schema: (version?: number) => call<DevelopmentSchema>('GET', `/api/projects/schema${version ? `?version=${version}` : ''}`),
  create: (v: { id?: string; title?: string; customer_org: string; owner_engineer?: string }) => call<ProjectSummary>('POST', '/api/projects', v),
  get: (id: string) => call<ProjectSummary>('GET', p(id)),
  /** the cards of the assistant (owner 2026-12-25): choose, write what it showed, close it */
  assistantPrepare: (id: string, body: { name: string; input: OperationInput; sid: string }) => call<{ operation: unknown }>('POST', `${p(id)}/assistant/prepare`, body, personDay()).then((r) => r.operation),
  assistantConfirm: (id: string, card: string) => call<AssistantMade>('POST', `${p(id)}/assistant/cards/${enc(card)}/confirm`),
  assistantDismiss: (id: string, card: string) => call<{ ok: boolean }>('POST', `${p(id)}/assistant/cards/${enc(card)}/dismiss`),
  /** ... of the cards that belong to no project and no production: the person's settings, the lists, the directory, a new project */
  assistantPrepareOwn: (body: { name: string; input: OperationInput; sid: string }) => call<{ operation: unknown }>('POST', '/api/assistant/prepare', body, personDay()).then((r) => r.operation),
  assistantConfirmOwn: (card: string) => call<AssistantMade>('POST', `/api/assistant/cards/${enc(card)}/confirm`),
  assistantDismissOwn: (card: string) => call<{ ok: boolean }>('POST', `/api/assistant/cards/${enc(card)}/dismiss`),
  update: (id: string, v: Partial<Pick<ProjectSummary, 'title' | 'customer_org' | 'owner_engineer' | 'status' | 'notes' | 'parent_project'>>) => call<ProjectSummary>('PATCH', p(id), v),
  spec: (id: string) => call<SpecState>('GET', `${p(id)}/spec`),
  migrationPreview: (id: string) => call<{ preview: { draft: Record<string, unknown>; source_sha256: string; source_revision: number; requires_acknowledgement: boolean; issues: Array<{ code: string; message?: string }> }; revision: number }>('POST', `${p(id)}/spec/migration/preview`, {}),
  migrationApply: (id: string, body: { revision: number; source_sha256: string; acknowledge_point: boolean }) => call<{ draft: Record<string, unknown>; revision: number; schema_version: number; completeness: SpecState['completeness'] }>('POST', `${p(id)}/spec/migration/apply`, body),
  saveDraft: (id: string, draft: Record<string, unknown>, revision: number) => call<SpecState>('PUT', `${p(id)}/spec`, { draft, revision, schema_version: Number(draft.schema_version ?? 2) }),
  submitSpec: (id: string, revision: number) => call<{ version: number; revision: number; spec: Record<string, unknown>; completeness: SpecState['completeness']; unchanged?: boolean; submitted_at?: string | null }>('POST', `${p(id)}/spec/submit`, { revision }),
  versions: (id: string) => call<{ versions: SpecState['versions'] }>('GET', `${p(id)}/spec/versions`),
  version: (id: string, n: number) => call<SpecSnapshot>('GET', `${p(id)}/spec/versions/${n}`),
  thread: async (id: string) => (await call<{ messages: ProjectThreadMessage[] }>('GET', `${p(id)}/thread`)).messages,
  /** The caller has seen the thread up to message `upTo` (the server never moves the mark back). */
  markThreadRead: (id: string, upTo: string) => call<{ last_read_id: string; unread: number }>('POST', `${p(id)}/thread/read`, { up_to: upTo }),
  postMessage: (id: string, text: string, field_ref?: string, scope: { version?: number; revision?: number; row_id?: string; reply_to?: string } = {}, price_restricted = false, staff_only = false) => call<ProjectThreadMessage>('POST', `${p(id)}/thread`, { text, ...(field_ref ? { field_ref } : {}), ...scope, ...(price_restricted ? { price_restricted: true } : {}), ...(staff_only ? { staff_only: true } : {}) }),
  /** What an MCP agent prepared for the caller and waits for his confirmation (development/agent_pending). */
  agentPending: async (id: string) => (await call<{ actions: AgentPendingAction[] }>('GET', `${p(id)}/agent-pending`)).actions,
  confirmAgentPending: (id: string, actionId: string) => call<{ action: AgentPendingAction }>('POST', `${p(id)}/agent-pending/${enc(actionId)}/confirm`, {}),
  rejectAgentPending: (id: string, actionId: string) => call<{ action: AgentPendingAction }>('POST', `${p(id)}/agent-pending/${enc(actionId)}/reject`, {}),
  resolveMessage: (id: string, messageId: string, resolved: boolean) => call<ProjectThreadMessage>('POST', `${p(id)}/thread/${enc(messageId)}/resolve`, { resolved }),
  /** Documents of a project (production package files): KiCad, fabrication, BOM, 3-D models, drawings. */
  documents: (id: string, archived = false) => call<ProjectDocumentList>('GET', `${p(id)}/documents${archived ? '?archived=true' : ''}`),
  /** With `progress` the file goes through XMLHttpRequest (bytes sent are reported, the request can be aborted); same errors as `call`. */
  uploadDocument: async (id: string, file: File, o: { folder?: string; revision?: string; internal?: boolean; priceRestricted?: boolean; replaces?: string } = {}, progress?: XhrUploadOptions) => {
    const form = new FormData();
    form.append('file', file, file.name);
    if (o.folder) form.append('folder', o.folder);
    if (o.revision) form.append('revision', o.revision);
    if (o.replaces) form.append('replaces', o.replaces);
    if (o.internal) form.append('internal', 'true');
    if (o.priceRestricted) form.append('price_restricted', 'true');
    if (!progress) return call<ProjectDocument>('POST', `${p(id)}/documents`, form);
    const r = await xhrPost(`${API}${p(id)}/documents`, form, progress);
    if (r.status < 200 || r.status >= 300) throw new DevelopmentApiError(r.status, serverErrorText(r.status, r.body), r.body);
    return r.body as ProjectDocument;
  },
  patchDocument: (id: string, docId: string, v: Partial<Pick<ProjectDocument, 'internal' | 'price_restricted' | 'folder' | 'revision'>> | { archived: false }) =>
    call<ProjectDocument>('PATCH', `${p(id)}/documents/${enc(docId)}`, v),
  archiveDocument: (id: string, docId: string) => call<ProjectDocument>('DELETE', `${p(id)}/documents/${enc(docId)}`),
  /** Choose the current release (a revision label), or null for the default (the newest group). */
  setDocumentRelease: (id: string, revision: string | null) => call<{ current: string | null }>('PUT', `${p(id)}/documents/release`, { revision }),
  /** Make an image of the project's documents the cover (the server makes the thumbnail) / remove the cover. */
  setCover: (id: string, documentId: string) => call<{ document_id: string; cover_version: string }>('PUT', `${p(id)}/cover`, { document_id: documentId }),
  clearCover: (id: string) => call<{ cover_version: null }>('DELETE', `${p(id)}/cover`),
  invite: (id: string, email: string, role: string, seesPrices?: boolean) => call<unknown>('POST', `${p(id)}/members`, { email, role, ...(seesPrices === undefined ? {} : { sees_prices: seesPrices }) }),
  /** a project owner (or an admin) switches who sees the prices: the shared quote and the price-restricted documents / messages */
  setSeesPrices: (id: string, email: string, value: boolean) => call<{ email: string; sees_prices: boolean }>('PATCH', `${p(id)}/members/sees_prices`, { email, sees_prices: value }),
  motors: async (id: string, showAll = false) => (await call<{ motors: ProjectMotor[] }>('GET', `${p(id)}/motors${showAll ? '?show_all=true' : ''}`)).motors,
  /** the same answer with the specification's requirements (staff only) */
  motorsAnswer: (id: string, showAll = false) => call<ProjectMotorsAnswer>('GET', `${p(id)}/motors${showAll ? '?show_all=true' : ''}`),
  /** Live runs on the project's motors (one request per project; polled every 30 s while the page is visible). */
  activity: async (id: string, since?: string | null) => parseActivity(await call<unknown>('GET', `${p(id)}/activity${since ? `?since=${encodeURIComponent(since)}` : ''}`)),
  motorPoints: (id: string, o: { die?: string; config?: string; showAll?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (o.die) q.set('die', o.die);
    if (o.config) q.set('config', o.config);
    if (o.showAll) q.set('show_all', 'true');
    const qs = q.toString();
    return call<MotorPointsAnswer>('GET', `${p(id)}/motors/points${qs ? `?${qs}` : ''}`).then(withFinalNumbers);
  },
  /** Everything stored for one project motor (same gates as the motor list); the Motors-tab twin is lib/motorViewApi. */
  motorView: (id: string, die: string, config: string, showAll = false) =>
    call<MotorView>('GET', `${p(id)}/motors/view?die=${enc(die)}&config=${enc(config)}${showAll ? '&show_all=true' : ''}`),
  motorField: (id: string, die: string, config: string, duty: string, kind: FieldKind, showAll = false) =>
    call<StoredField>('GET', `${p(id)}/motors/field?die=${enc(die)}&config=${enc(config)}&duty=${enc(duty)}&kind=${kind}${showAll ? '&show_all=true' : ''}`),
  /** The computed POINTS of one project motor for the read-only Simulation view (GET only; nothing is solved or activated). */
  motorSimPoints: (id: string, die: string, config: string, showAll = false) =>
    call<SimStoredPoints>('GET', `${p(id)}/motors/sim?die=${enc(die)}&config=${enc(config)}${showAll ? '&show_all=true' : ''}`),
  /** One stored run (summary + waveforms) of one point, read-only. */
  motorSimRun: (id: string, die: string, config: string, duty: string, drive: string, showAll = false) =>
    call<SimStoredRun>('GET', `${p(id)}/motors/sim/run?die=${enc(die)}&config=${enc(config)}&duty=${enc(duty)}&drive=${enc(drive)}${showAll ? '&show_all=true' : ''}`),
  /** Staff only: mark / unmark the variant's report as checked (members may download it only then). */
  setReportReviewed: (id: string, die: string, config: string, value: boolean) => call<unknown>('PATCH', `${p(id)}/motors/report_reviewed`, { die, config, value }),
  /** Staff only: THE recommended variant of the project (setting it clears the previous one). */
  setRecommended: (id: string, die: string, config: string, value: boolean) => call<unknown>('PATCH', `${p(id)}/motors/recommended`, { die, config, value }),
  /** Order requests of the project (a request to our team; the app shows no price). */
  orderRequests: async (id: string) => (await call<{ order_requests: OrderRequest[] }>('GET', `${p(id)}/order-requests`)).order_requests ?? [],
  createOrderRequest: (id: string, body: { die: string; config: string; quantity: number; note?: string }) => call<{ order_request: OrderRequest; created: boolean }>('POST', `${p(id)}/order-requests`, body),
  setMotorNote:(id: string, die: string, config: string, note: string) => call<{ die: string; config: string; note: string }>('PATCH', `${p(id)}/motors/note`, { die, config, note }),
  setMotorStatus: (id: string, die: string, config: string, status: 'current' | 'trial') => call<unknown>('PATCH', `${p(id)}/motors/status`, { die, config, status }),
  /** the catalog motors nearest to the specification (staff); `query` = the asked values when they were changed, null = the specification's */
  nearestMotors: (id: string, query: string | null) => call<Nearest>('GET', `${p(id)}/motors/nearest${query ? `?${query}` : ''}`),
  motorPicker: (id: string) => call<{ this_project: ProjectMotorPickerItem[]; catalog: ProjectMotorPickerItem[] }>('GET', `${p(id)}/motors/picker`),
  linkMotor: (id: string, die: string, config: string) => call<unknown>('POST', `${p(id)}/motors`, { die, config }),
  unlinkMotor: (id: string, die: string, config: string) => call<unknown>('DELETE', `${p(id)}/motors?die=${enc(die)}&config=${enc(config)}`),
  snapshots: async (id: string) => (await call<{ snapshots: ProjectSnapshot[] }>('GET', `${p(id)}/snapshots`)).snapshots,
  /** The productions of the project's linked motors, as the caller may see them (owner 2026-11-02; projectProductions.ts). */
  productions: async (id: string) => (await call<{ productions: ProjectProductionEntry[] }>('GET', `${p(id)}/productions`)).productions ?? [],
  /** Productions that are not catalog motors (boards, assemblies) and that the caller may link here (owner 2026-12-14). */
  linkableProductions: async (id: string) => (await call<{ productions: LinkableProduction[] }>('GET', `${p(id)}/productions/linkable`)).productions ?? [],
  linkProduction: (id: string, die: string, config: string) => call<unknown>('POST', `${p(id)}/productions/link`, { die, config }),
  unlinkProduction: (id: string, die: string, config: string) => call<unknown>('DELETE', `${p(id)}/productions/link?die=${enc(die)}&config=${enc(config)}`),
  /** The public existing sizes the specification form offers (owner 2026-11-25), closest to the preferred diameter first. */
  existingSizes: (id: string, q: { preferredMin?: number; preferredMax?: number; max?: number } = {}) => {
    const qs = [['preferred_min_mm', q.preferredMin], ['preferred_max_mm', q.preferredMax], ['max_mm', q.max]].filter(([, v]) => typeof v === 'number' && Number.isFinite(v) && (v as number) > 0).map(([k, v]) => `${k}=${v}`).join('&');
    return call<{ sizes: ExistingSize[]; available: boolean }>('GET', `${p(id)}/spec/existing-sizes${qs ? `?${qs}` : ''}`);
  },
  /** ADMIN ONLY (owner 2026-11-02): the project cost estimate (costEstimate.ts).  403 for anybody else. */
  costEstimate: (id: string, display?: string) => call<CostEstimateAnswer>('GET', ce(id) + dq(display)),
  saveCostEstimate: (id: string, estimate: CostEstimate, display?: string) => call<CostEstimateAnswer>('PUT', ce(id) + dq(display), estimate),
  suggestCostEstimate: (id: string, revision: number, refresh = false, display?: string) => call<CostEstimateAnswer>('POST', `${ce(id)}/suggest${dq(display)}`, { revision, refresh }),
  /** What Suggest WOULD put in the empty cells of the estimate on screen (the table's grey placeholders); nothing is saved. */
  costEstimateSuggestions: (id: string, estimate: CostEstimate) => call<CostSuggestions>('POST', `${ce(id)}/suggestions`, estimate),
  snapshotCostEstimate: (id: string, revision: number, note: string, display?: string) => call<{ snapshot: CostSnapshot }>('POST', `${ce(id)}/snapshot`, { revision, note, display_currency: display }),
  costEstimateSnapshots: async (id: string) => (await call<{ snapshots: CostSnapshot[] }>('GET', `${ce(id)}/snapshots`)).snapshots ?? [],
  /** ADMIN ONLY (owner 2026-11-03): freeze the current revision and share it with the project's members as their quote. */
  shareCostEstimate: (id: string, revision: number, ackEstimatedShipping = false) => call<{ shared: SharedQuoteMark | null; snapshot: CostSnapshot }>('POST', `${ce(id)}/share`, ackEstimatedShipping ? { revision, ack_estimated_shipping: true } : { revision }),
  unshareCostEstimate: (id: string) => call<{ shared: null }>('DELETE', `${ce(id)}/share`),
  /** The shared quote of a project: its members and admins only (404 for anybody else, and while nothing is shared). */
  projectQuote: (id: string) => call<ProjectQuote>('GET', `${p(id)}/quote`),
};

/** Save a response body as a file (the session header is added by the global fetch, so a plain link would 401). */
async function saveResponse(r: Response, fallbackName: string): Promise<void> {
  if (!r.ok) {
    const data = await r.json().catch(() => null);
    const detail = data?.detail;
    throw new DevelopmentApiError(r.status, typeof detail === 'string' ? detail : `HTTP ${r.status}`, data);
  }
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = Array.from(fallbackName).map((c) => (c.charCodeAt(0) < 32 || '\\/:*?"<>|'.includes(c) ? '_' : c)).join('') || 'document';
  document.body.appendChild(a); a.click(); a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export const downloadProjectDocument = async (id: string, doc: Pick<ProjectDocument, 'id' | 'name'>): Promise<void> =>
  saveResponse(await fetch(`${API}${p(id)}/documents/${enc(doc.id)}/download`), doc.name);

/** The content of a JSON document (the system diagram); at most `maxBytes`, checked before the body is read. */
export const readProjectJsonDocument = async (id: string, doc: Pick<ProjectDocument, 'id' | 'size'>, maxBytes: number): Promise<unknown> => {
  if (doc.size > maxBytes) throw new Error(`${doc.size} bytes, at most ${maxBytes}`);
  const r = await fetch(`${API}${p(id)}/documents/${enc(doc.id)}/download`);
  if (!r.ok) throw new DevelopmentApiError(r.status, `HTTP ${r.status}`, await r.json().catch(() => null));
  return r.json();
};

/** One release (`revision`: its label, '' = the unlabelled documents) or, without it, every group (MOTRES staff only). */
export const downloadProjectDocumentsZip = async (id: string, revision?: string): Promise<void> =>
  saveResponse(await fetch(`${API}${p(id)}/documents.zip${revision === undefined ? '' : `?revision=${encodeURIComponent(revision)}`}`),
    revision ? `${id}_${revision}_documents.zip` : `${id}_documents.zip`);

const sc = (id: string, schema: string) => `${p(id)}/schemas/${enc(schema)}`;
/** The diagrams of a project, tab Schemas (docs/PROJECT_DIAGRAM.md). */
export const schemasApi = {
  list: (id: string) => call<SchemaList>('GET', `${p(id)}/schemas`),
  get: (id: string, schema: string) => call<SchemaAnswer>('GET', sc(id, schema)),
  version: (id: string, schema: string, revision: number) => call<SchemaVersion>('GET', `${sc(id, schema)}/versions/${revision}`),
  save: (id: string, schema: string, body: SchemaSave) => call<SchemaAnswer>('PUT', sc(id, schema), body),
  change: (id: string, schema: string, body: { name?: string; archived?: boolean; internal?: boolean; first?: true }) => call<SchemaList>('PATCH', sc(id, schema), body),
};

const coverCache = new Map<string, Promise<string>>();
/** The cover thumbnail as an object URL (the session header is added by the global fetch, so a plain <img src> would 401).
 *  One request per project and cover version for the whole page. */
export function loadProjectCover(id: string, version: string): Promise<string> {
  const key = `${id}:${version}`;
  let hit = coverCache.get(key);
  if (!hit) {
    hit = fetch(`${API}${p(id)}/cover`).then(async (r) => {
      if (!r.ok) throw new DevelopmentApiError(r.status, `HTTP ${r.status}`, null);
      return URL.createObjectURL(await r.blob());
    });
    hit.catch(() => coverCache.delete(key));
    coverCache.set(key, hit);
  }
  return hit;
}
