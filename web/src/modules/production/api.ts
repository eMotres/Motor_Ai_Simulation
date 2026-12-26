// Production module — fetch wrappers for /api/production/* and /api/admin/production/*
// (docs/PRODUCTION_MODULE_DESIGN.md section 5). The session token is added by the global fetch interceptor.
import { personDay } from '../../lib/personDay';
import type { AssistantMade, OperationInput } from '../../lib/supportFlow';
import { xhrPost, type XhrUploadOptions } from '../../lib/uploadXhr';
import { errorInfo, productionDocumentsZipPath, supersededPrompt, productionProcessDocumentFilename, productionProcessDocumentPath, productionZipFilename, safeFileName, unwrapList } from './helpers';
import type { RescaledLine } from './costRescale';
import type {
  AssemblyProcessView, AssemblyStep, BoardAnswer, BoardInfo, AssemblyTree, Bilingual, BomImportPlan, BomRow, CostsData, CostRowSave, CertStatus, DocumentRec, ExtraCost, Member, MemberRole, Part, PartFiles, ProcessSection, Production, Proposal, Revision, RevisionPreview, SupersedePair,
  ProductionAccess, CategoriesData, NestingSettings, OrderDetail, OrderSummary, SupplierForm, SupplierRec, InvoiceEdit, InvoiceAssistReport, InvoiceUndoResult, InvoiceProposal, InvoiceProposalSummary, Thread, TranslationRef, Lang, ProcurementData, ProcurementLine, ScheduleData, ScheduleBaseline, TimelineData, OrderSendPreview, OrderSendRecord, OrderPlacePreview, OrderPlaceResult, ScopePreview, MyQuotes, MyQuote, SupplierOrder, QuoteImport, OrderFilesView, OrderQuotations, QuoteValues, OurQuotes, MyPartsProduction,
  OrderLineFiles, PublicApproval, PublicMark, PublicReview } from './types';

const API = (import.meta.env.VITE_API_URL ?? 'http://localhost:8001') as string;

export class ProductionApiError extends Error {
  status: number;
  code: string | null;
  /** the whole ``detail`` of the answer (the open questions of a refused order) */
  detail: unknown;
  constructor(status: number, code: string | null, message: string, detail: unknown = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
  /** 403 {code: "nda_required"}: the NDA gate of the 3-D model applies. */
  get ndaRequired(): boolean { return this.status === 403 && this.code === 'nda_required'; }
  get notFound(): boolean { return this.status === 404; }
}

const enc = encodeURIComponent;
const base = (die: string, config: string) => `/api/production/${enc(die)}/${enc(config)}`;
/** ?list=tooling selects the tooling / fixtures order list (bom_tooling.json / costs_tooling.json); absent = the motor BOM. */
const lq = (list?: 'tooling') => (list ? `?list=${list}` : '');
const adminBase = (die: string, config: string) => `/api/admin/production/${enc(die)}/${enc(config)}`;

async function call<T>(method: string, path: string, body?: unknown, more?: Record<string, string>): Promise<T> {
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
  const r = await fetch(`${API}${path}`, {
    method,
    headers: body === undefined || isForm ? undefined : { 'Content-Type': 'application/json', ...more },
    body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
  });
  const j = await r.json().catch(() => null);
  if (!r.ok) {
    const e = errorInfo(r.status, j);
    throw new ProductionApiError(r.status, e.code, e.message, (j as { detail?: unknown } | null)?.detail ?? null);
  }
  return j as T;
}

/** One production file.  A SUPERSEDED file answers 409 `file.superseded` first (owner 2026-11-15: warn before anybody builds to an old
 *  drawing); the person is asked and only a yes repeats the request with `?confirm=1`.  `preview` (a thumbnail on a card) skips the
 *  question: the lists already mark the file as superseded. */
async function fetchProductionFile(die: string, config: string, fileId: string, preview = false): Promise<Response> {
  const url = `${API}${base(die, config)}/files/${enc(fileId)}`;
  let r = await fetch(preview ? `${url}?confirm=1` : url);
  if (r.status === 409) {
    const j = await r.clone().json().catch(() => null) as { code?: string; detail?: string } | null;
    if (j?.code === 'file.superseded') {
      if (typeof window === 'undefined' || !window.confirm(supersededPrompt(String(j.detail ?? '')))) throw new ProductionApiError(409, 'file.superseded', 'cancelled');
      r = await fetch(`${url}?confirm=1`);
    }
  }
  return r;
}

/** Download a traced production file (needs the session header, so a plain link would 401). */
export async function downloadFile(die: string, config: string, fileId: string, name: string): Promise<void> {
  const r = await fetchProductionFile(die, config, fileId);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(name);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** One production file into memory, with the fraction received so far (a test's video on its card). */
export async function fetchFileBlob(die: string, config: string, fileId: string, onProgress?: (fraction: number) => void): Promise<Blob> {
  const r = await fetchProductionFile(die, config, fileId);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  const total = Number(r.headers.get('content-length')) || 0;
  if (!r.body || !total || !onProgress) return r.blob();
  const reader = r.body.getReader();
  const parts: BlobPart[] = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    got += value.length;
    onProgress(Math.min(1, got / total));
  }
  return new Blob(parts);
}

/** The BOM or tooling list as Excel: an editor's file carries the prices (with no rows yet it is the empty template); a factory member's has none. */
export async function downloadBomXlsx(die: string, config: string, list?: 'tooling'): Promise<void> {
  const r = await fetch(`${API}${base(die, config)}/bom.xlsx${lq(list)}`);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(`${die}_${config}_${list ?? 'BOM'}.xlsx`);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Download the caller-authorized production document bundle. The response is read as one Blob,
 *  avoiding a second application-level copy while the browser saves large ZIP files. */
export async function downloadDocumentsZip(die: string, config: string, lang: 'en' | 'zh'): Promise<void> {
  const r = await fetch(`${API}${productionDocumentsZipPath(die, config, lang)}`);
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    const e = errorInfo(r.status, body);
    throw new ProductionApiError(r.status, e.code, e.message);
  }
  const blob = await r.blob();
  const disposition = r.headers.get('content-disposition') || '';
  const name = productionZipFilename(disposition, `${die}_${config}_documents.zip`);
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** The process document generated from the assembly steps (owner 2026-10-18): open it in a new window or download it. */
export async function processDocument(die: string, config: string, lang: 'en' | 'zh', mode: 'view' | 'download'): Promise<void> {
  const w = mode === 'view' ? window.open('', '_blank') : null;
  try {
    const r = await fetch(`${API}${productionProcessDocumentPath(die, config, lang, mode)}`);
    if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
    const type = mode === 'download' ? 'application/pdf' : 'text/html;charset=utf-8';
    const url = URL.createObjectURL(new Blob([await r.blob()], { type }));
    if (mode === 'view') { if (w) w.location.href = url; else window.location.href = url; }
    else {
      const a = document.createElement('a');
      a.href = url; a.download = productionProcessDocumentFilename(die, config, lang);
      document.body.appendChild(a); a.click(); a.remove();
    }
    window.setTimeout(() => URL.revokeObjectURL(url), 10 * 60 * 1000);
  } catch (e) {
    w?.close();
    throw e;
  }
}

/** A production file as an object URL (drawing preview); the caller revokes it. */
export async function fileObjectUrl(die: string, config: string, fileId: string): Promise<string> {
  const r = await fetchProductionFile(die, config, fileId, true);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  return URL.createObjectURL(await r.blob());
}

/** Open a production file in a NEW browser window (owner 2026-10-17: a click on a drawing shows it full screen).  The window is
 *  opened synchronously (no popup block) and pointed at a typed blob URL, so a PDF opens in the browser's viewer. */
export async function openFileInNewWindow(die: string, config: string, fileId: string, kind: string): Promise<void> {
  const w = window.open('', '_blank');
  try {
    const r = await fetchProductionFile(die, config, fileId);
    if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
    const type = kind === 'pdf' ? 'application/pdf' : kind === 'png' ? 'image/png' : kind === 'jpg' ? 'image/jpeg' : (r.headers.get('content-type') || '');
    const url = URL.createObjectURL(new Blob([await r.blob()], { type }));
    if (w) w.location.href = url; else window.location.href = url;
    window.setTimeout(() => URL.revokeObjectURL(url), 10 * 60 * 1000);
  } catch (e) {
    w?.close();
    throw e;
  }
}

/** The address of the 3-D view (GLB) of a STEP file of this production: converted on the server once, same access as the STEP download. */
export function stepViewUrl(die: string, config: string, fileId: string): string {
  return `${API}${base(die, config)}/files/${enc(fileId)}/model.glb`;
}

/** The existing 3-D model download of the same motor (same NDA gate). */
export async function downloadModelStep(die: string, config: string): Promise<void> {
  const r = await fetch(`${API}/api/model3d/${enc(die)}/${enc(config)}/model.step`);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(`${die}_${config}.step`);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** The STEP of exactly the parts named (the node names of the model GLB): the same NDA gate as the whole model, logged with the subset. */
export async function downloadModelStepSubset(die: string, config: string, nodes: string[]): Promise<void> {
  const r = await fetch(`${API}/api/model3d/${enc(die)}/${enc(config)}/model.step/subset`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nodes }),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => null) as { detail?: unknown } | null;
    throw new ProductionApiError(r.status, null, typeof j?.detail === 'string' ? j.detail : `HTTP ${r.status}`);
  }
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(`${die}_${config}_parts.step`);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

async function saveBlob(path: string, name: string): Promise<void> {
  const r = await fetch(`${API}${path}`);
  if (!r.ok) {
    const j = await r.json().catch(() => null) as { detail?: { message?: string } | string } | null;
    const d = j?.detail;
    throw new ProductionApiError(r.status, null, typeof d === 'string' ? d : d?.message ?? `HTTP ${r.status}`);
  }
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(name);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export const productionApi = {
  // -- caller routes ---------------------------------------------------------------------------------------------------
  list: async (): Promise<Production[]> => unwrapList<Production>(await call('GET', '/api/production'), 'productions'),
  get: (die: string, config: string) => call<Production>('GET', base(die, config)),
  /** What the caller may do behind a shared link: `member` (with the role), or `none` - a nameless answer, same for a missing production. */
  access: (die: string, config: string) => call<ProductionAccess>('GET', `${base(die, config)}/access`),
  /** A stranger asks the team for access (one ticket in the admin inbox; nothing is granted). */
  requestAccess: (die: string, config: string) =>
    call<{ ok: boolean; already_member: boolean }>('POST', `${base(die, config)}/request_access`, {}),

  parts: async (die: string, config: string) => unwrapList<Part>(await call('GET', `${base(die, config)}/parts`), 'parts'),
  createPart: (die: string, config: string, part: Partial<Part>, list?: 'tooling') => call<Part>('POST', `${base(die, config)}/parts${lq(list)}`, part),
  updatePart: (die: string, config: string, id: string, patch: Partial<Part>) =>
    call<Part>('PATCH', `${base(die, config)}/parts/${enc(id)}`, patch),
  /** Delete a part.  Refused (409 ``part_in_bom``) while it has BOM lines unless ``withBom`` (then they go with it); refused (409
   *  ``part_in_use``) while an order holds it or parts sit under it - nothing is ever left pointing at a deleted part. */
  deletePart: (die: string, config: string, id: string, withBom = false) => call<{ bom_lines_removed?: unknown[] }>('DELETE', `${base(die, config)}/parts/${enc(id)}${withBom ? '?with_bom=1' : ''}`),

  /** Per part of the BOM list: its drawings and STEP file (the Tooling tab shows them). */
  partFiles: async (die: string, config: string, list?: 'tooling') => unwrapList<PartFiles>(await call('GET', `${base(die, config)}/part_files${lq(list)}`), 'parts'),

  bom: async (die: string, config: string, list?: 'tooling') => unwrapList<BomRow>(await call('GET', `${base(die, config)}/bom${lq(list)}`), 'rows'),
  /** Repair: remove the BOM lines (both lists) whose part no longer exists, with their cost rows (editors). */
  removeMissingBomLines: (die: string, config: string) => call<{ removed: Array<{ list: string; part_id: string }> }>('POST', `${base(die, config)}/bom/remove-missing`, {}),
  /** Editors: the production's order quantity; the motor list's per-motor order totals follow, per-order rows and the tooling list do not. */
  setOrderQuantity: (die: string, config: string, orderQuantity: number) => call<{ order_quantity: number; previous: number | null }>('PATCH', `${base(die, config)}/order-quantity`, { order_quantity: orderQuantity }),
  saveBom: (die: string, config: string, rows: BomRow[], list?: 'tooling') => call<{ rescaled?: RescaledLine[]; from_order?: Array<{ part_id: string }> }>('PUT', `${base(die, config)}/bom${lq(list)}`, { rows }),
  /** Without planId: the preview, nothing is written.  With the plan_id of that preview: apply it. */
  importBom: (die: string, config: string, file: File, list?: 'tooling', planId?: string) => {
    const f = new FormData();
    f.append('file', file, file.name);
    if (planId) f.append('plan_id', planId);
    return call<BomImportPlan>('POST', `${base(die, config)}/bom/import${lq(list)}`, f);
  },

  assembly: (die: string, config: string) =>
    call<{ tree: AssemblyTree; parts: Part[]; costs: Record<string, number> }>('GET', `${base(die, config)}/assembly`),
  applyDefaultAssembly: (die: string, config: string) =>
    call<{ tree: AssemblyTree; parts: Part[] }>('POST', `${base(die, config)}/assembly/default`, {}),

  costs: (die: string, config: string, list?: 'tooling') => call<CostsData>('GET', `${base(die, config)}/costs${lq(list)}`),
  saveCosts: (die: string, config: string, data: { rows: CostRowSave[]; extras: ExtraCost[]; margin_pct: number }, list?: 'tooling') =>
    call<CostsData>('PUT', `${base(die, config)}/costs${lq(list)}`, data),

  /** The ONE assembly cost per motor; `{ amount: null }` clears it.  403 order_right_required without the orders and prices right. */
  saveAssemblyCost: (die: string, config: string, data: { amount: number | null; currency?: string; note?: string | null }) =>
    call<{ assembly_cost: AssemblyCost | null; summary: CostSummary }>('PUT', `${base(die, config)}/assembly-cost`, data),

  procurement: (die: string, config: string, list?: 'tooling') => call<ProcurementData>('GET', `${base(die, config)}/procurement${lq(list)}`),
  saveProcurementLine: (die: string, config: string, partId: string, line: Partial<ProcurementLine>) =>
    call<{ row: ProcurementLine }>('PUT', `${base(die, config)}/procurement/${enc(partId)}`, line),

  schedule: (die: string, config: string) => call<ScheduleData>('GET', `${base(die, config)}/schedule`),
  saveSchedule: (die: string, config: string, data: Partial<ScheduleData>) =>
    call<ScheduleData>('PUT', `${base(die, config)}/schedule`, data),
  freezeBaseline: (die: string, config: string) =>
    call<{ baseline: ScheduleBaseline }>('POST', `${base(die, config)}/schedule/baseline`, {}),

  timeline: (die: string) => call<TimelineData>('GET', `/api/production/${enc(die)}/timeline`),

  assemblyProcess: async (die: string, config: string): Promise<AssemblyProcessView> =>
    call<AssemblyProcessView>('GET', `${base(die, config)}/assembly_process`),
  saveAssemblyProcess: async (die: string, config: string, steps: AssemblyStep[]): Promise<AssemblyProcessView> =>
    call<AssemblyProcessView>('PUT', `${base(die, config)}/assembly_process`, { steps }),
  applyAssemblyTemplate: async (die: string, config: string, template: string, replace: boolean): Promise<AssemblyProcessView> =>
    call<AssemblyProcessView>('POST', `${base(die, config)}/assembly_process/template`, { template, replace }),
  process: async (die: string, config: string) => unwrapList<ProcessSection>(await call('GET', `${base(die, config)}/process`), 'sections'),
  saveProcess: (die: string, config: string, sections: ProcessSection[]) =>
    call<unknown>('PUT', `${base(die, config)}/process`, { sections }),

  setDocumentInternal: (die: string, config: string, docId: string, internal: boolean) =>
    call<DocumentRec>('PATCH', `${base(die, config)}/documents/${enc(docId)}`, { internal }),
  documents: async (die: string, config: string) => unwrapList<DocumentRec>(await call('GET', `${base(die, config)}/documents`), 'documents'),
  /** staff: move a document between Documents and Certification, or set its group label / certification status */
  updateDocument: (die: string, config: string, docId: string,
    patch: { name?: string; internal?: boolean; section?: 'certification' | null; group?: string; cert_status?: CertStatus; topic?: DocumentRec['topic'] | null; kind?: 'invoice' | null }) =>
    call<DocumentRec>('PATCH', `${base(die, config)}/documents/${enc(docId)}`, patch),
  /** With `progress` the file goes through XMLHttpRequest (bytes sent are reported, the request can be aborted); same errors as `call`. */
  uploadDocument: async (die: string, config: string, file: File, partId: string | null, stepId: string | null = null,
    cert?: { group: string; internal: boolean }, progress?: XhrUploadOptions, kind?: 'invoice') => {
    const f = new FormData();
    f.append('file', file, file.name);
    if (kind) f.append('kind', kind);
    if (partId) f.append('part_id', partId);
    if (stepId) f.append('step_id', stepId);
    if (cert) { f.append('section', 'certification'); f.append('group', cert.group); f.append('internal', cert.internal ? 'true' : 'false'); }
    if (!progress) return call<DocumentRec>('POST', `${base(die, config)}/documents`, f);
    const r = await xhrPost(`${API}${base(die, config)}/documents`, f, progress);
    if (r.status < 200 || r.status >= 300) { const e = errorInfo(r.status, r.body); throw new ProductionApiError(r.status, e.code, e.message); }
    return r.body as DocumentRec;
  },

  /** The Archive (editors only): the documents that are replaced or archived. */
  documentsArchive: async (die: string, config: string) => unwrapList<DocumentRec>(await call('GET', `${base(die, config)}/documents?view=archive`), 'documents'),

  /** One-off clean-up: the internal files a current file of the same part replaces go to the Archive; without `apply` it only lists them. */
  archiveReplaced: (die: string, config: string, apply: boolean) =>
    call<{ applied: boolean; count: number; documents: Array<{ doc_id: string; part_id: string; name: string; replaced_by: string }> }>(
      'POST', `${base(die, config)}/documents/archive-replaced`, { apply }),

  /** Take a wrongly uploaded document out of the lists (reason required; the file and the row stay; `restore` brings it back). */
  archiveDocument: (die: string, config: string, docId: string, body: { reason: string } | { restore: true }) =>
    call<DocumentRec>('POST', `${base(die, config)}/documents/${enc(docId)}/archive`, body),

  /** The public site (global admins): look at a document, say yes to it, take it down. */
  publicReview: (die: string, config: string, docId: string) =>
    call<PublicReview>('GET', `${base(die, config)}/documents/${enc(docId)}/public`),
  publicApprove: (die: string, config: string, docId: string, body: PublicApproval) =>
    call<PublicMark>('PUT', `${base(die, config)}/documents/${enc(docId)}/public`, body),
  publicTakeDown: (die: string, config: string, docId: string) =>
    call<PublicMark>('DELETE', `${base(die, config)}/documents/${enc(docId)}/public`),

  /** Factory invoice -> reviewed proposal (owner 2026-11-30): price editors only (the same check as PUT costs). */
  invoices: async (die: string, config: string) =>
    (await call<{ proposals: InvoiceProposalSummary[] }>('GET', `${base(die, config)}/invoices`)).proposals,
  invoice: (die: string, config: string, id: string) => call<InvoiceProposal>('GET', `${base(die, config)}/invoices/${enc(id)}`),
  readInvoice: (die: string, config: string, docId: string, list?: 'tooling') =>
    call<InvoiceProposal>('POST', `${base(die, config)}/invoices/${enc(docId)}/read${lq(list)}`),
  /** the cards of the assistant (owner 2026-12-25): choose, create the draft it showed, close it */
  assistantPrepare: (die: string, config: string, body: { name: string; input: OperationInput; sid: string }) =>
    call<{ operation: unknown }>('POST', `${base(die, config)}/assistant/prepare`, body, personDay()).then((r) => r.operation),
  assistantConfirm: (die: string, config: string, card: string, boards?: Record<string, BoardAnswer>) =>
    call<AssistantMade>('POST', `${base(die, config)}/assistant/cards/${enc(card)}/confirm`, boards && { boards }),
  assistantDismiss: (die: string, config: string, card: string) => call<{ ok: boolean }>('POST', `${base(die, config)}/assistant/cards/${enc(card)}/dismiss`),
  confirmInvoice: (die: string, config: string, id: string, body: { all: true } | { lines: InvoiceEdit[] }) =>
    call<{ proposal: InvoiceProposal; skipped?: Array<{ part_id: string; order: string }> }>('POST', `${base(die, config)}/invoices/${enc(id)}/confirm`, body),
  /** The help assistant's step: read the invoice document, write the safe lines, answer read / set / left (same right as the other invoice routes). */
  assistInvoice: (die: string, config: string, docId: string) =>
    call<InvoiceAssistReport>('POST', `${base(die, config)}/invoices/${enc(docId)}/assist`),
  undoInvoice: (die: string, config: string, id: string) =>
    call<InvoiceUndoResult>('POST', `${base(die, config)}/invoices/${enc(id)}/undo`),
  discardInvoice: (die: string, config: string, id: string) =>
    call<InvoiceProposal>('POST', `${base(die, config)}/invoices/${enc(id)}/discard`),

  /** BOM part categories, coating and the Order mode (owner 2026-11-30): editors only. */
  categories: (die: string, config: string) => call<CategoriesData>('GET', `${base(die, config)}/categories`),
  suppliers: async (die: string, config: string) => (await call<{ suppliers: SupplierRec[] }>('GET', `${base(die, config)}/order/suppliers`)).suppliers,
  addSupplier: (die: string, config: string, form: SupplierForm) =>
    call<{ supplier: { id: string; name: string; roles: string[] }; created: boolean }>('POST', `${base(die, config)}/order/suppliers`, form),
  removeSupplier: async (die: string, config: string, id: string) => (await call<{ suppliers: SupplierRec[] }>('DELETE', `${base(die, config)}/order/suppliers/${enc(id)}`)).suppliers,
  makeOrder: (die: string, config: string, supplierId: string, items: Array<{ part_id: string; qty?: number; spares?: number }>, list?: 'tooling', motors?: number, boards?: Record<string, BoardAnswer>) =>
    call<{ order: { id: string } } & OrderSummary>('POST', `${base(die, config)}/order${lq(list)}`, { supplier_id: supplierId, items, ...(motors ? { motors } : {}), ...(boards ? { boards } : {}) }),
  board: (die: string, config: string, partId: string) => call<BoardInfo>('GET', `${base(die, config)}/boards/${enc(partId)}`),
  recordBoardSet: (die: string, config: string, partId: string, body: { revision: string; assembly: boolean; files: Array<{ file_id: string; role: string; variants: string[]; unchanged: boolean }> }) =>
    call<BoardInfo & { set_id: string }>('POST', `${base(die, config)}/boards/${enc(partId)}/sets`, body),
  setMemberRights: (die: string, config: string, email: string, rights: string[]) =>
    call<{ email: string; rights: string[] }>('PUT', `${base(die, config)}/members/${enc(email)}/rights`, { rights }),
  setOrderRightsMode: (die: string, config: string, mode: 'legacy' | 'explicit') =>
    call<{ order_rights: string }>('PUT', `${adminBase(die, config)}/order-rights`, { mode }),
  /** The Orders menu: every order the caller may see across productions (the server picks the rows and the money keys). */
  /** Shop orders (outside purchases, never sent): money keys only for who sees order prices. */
  shopOrders: (die: string, config: string) => call<{ orders: import('./shopOrders').ShopOrder[]; money: boolean }>('GET', `${base(die, config)}/shop-orders`),
  createShopOrder: (die: string, config: string, body: unknown) => call<{ order: import('./shopOrders').ShopOrder }>('POST', `${base(die, config)}/shop-orders`, body),
  updateShopOrder: (die: string, config: string, id: string, body: unknown) => call<{ order: import('./shopOrders').ShopOrder }>('PATCH', `${base(die, config)}/shop-orders/${enc(id)}`, body),
  parseShopLines: (die: string, config: string, text: string) =>
    call<{ lines: import('./shopOrders').ShopLine[]; skipped: Array<{ row: number; reason: string }>; no_price?: number }>('POST', `${base(die, config)}/shop-orders/parse`, { text }),
  /** Stock: to_stock of received shop orders + corrections (money only for the orders-and-prices writers). */
  stock: () => call<{ items: import('./stock').StockItem[]; money: boolean; can_correct: boolean }>('GET', '/api/stock'),
  correctStock: (body: { item: string; qty_delta: number; reason: string; location?: string }) => call<{ entry: unknown }>('POST', '/api/stock/corrections', body),
  /** Confirmations: the caller's items to answer, an answer (a person only), the status (owner / engineers / admins). */
  confirmMine: (die: string, config: string) => call<{ enabled: boolean; items: import('./confirmations').ConfirmItem[] }>('GET', `${base(die, config)}/confirmations/mine`),
  confirmAnswer: (die: string, config: string, item: string, state: 'seen' | 'agreed' | 'disagreed', reason?: string) =>
    call<{ item: import('./confirmations').ConfirmItem }>('POST', `${base(die, config)}/confirmations/answer`, { item, state, ...(reason ? { reason } : {}) }),
  confirmStatus: (die: string, config: string) => call<import('./confirmations').ConfirmStatus>('GET', `${base(die, config)}/confirmations/status`),
  /** Admin: switch the confirmation on ({mode, engineers, dry_run}) or change a switched-on one ({engineers} | {exclude} | {enabled: false}). */
  adminConfirmations: (die: string, config: string, body: Record<string, unknown>) =>
    call<{ dry_run?: boolean; baseline_files?: number; items_per_member?: Record<string, number>; settings?: unknown }>('PUT', `${adminBase(die, config)}/confirmations`, body),
  eurRates: () => call<{ date: string | null; rates: Record<string, number> | null }>('GET', '/api/orders/eur-rates'),
  allOrders: async () => (await call<{ orders: import('./ordersAll').AllOrderRow[] }>('GET', '/api/orders')).orders,
  orders: async (die: string, config: string) => (await call<{ orders: OrderSummary[] }>('GET', `${base(die, config)}/orders`)).orders,
  orderPlaced: (die: string, config: string, id: string, orderedOn?: string) =>
    call<{ order: OrderSummary }>('POST', `${base(die, config)}/orders/${enc(id)}/placed`, orderedOn ? { ordered_on: orderedOn } : {}),
  revertOrder: (die: string, config: string, id: string, reason: string) => call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/revert`, { reason }),
  order: (die: string, config: string, id: string) => call<OrderDetail>('GET', `${base(die, config)}/orders/${enc(id)}`),
  editOrder: (die: string, config: string, id: string, patch: { items?: Array<{ part_id: string; qty?: number; spares?: number }>; quantities?: Record<string, number>; motors?: number; supplier_id?: string; notes?: string; supplier_note?: string; version?: string; boards?: Record<string, BoardAnswer> }) =>
    call<OrderDetail>('PATCH', `${base(die, config)}/orders/${enc(id)}`, patch),
  deleteOrder: (die: string, config: string, id: string) => call<{ deleted: { id: string } }>('DELETE', `${base(die, config)}/orders/${enc(id)}`),
  cancelOrder: (die: string, config: string, id: string, reason: string) => call<{ order: OrderSummary }>('POST', `${base(die, config)}/orders/${enc(id)}/cancel`, { reason }),
  payOrder: (die: string, config: string, id: string, body: { paid_on?: string; reference?: string; proof_doc_id?: string }) =>
    call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/paid`, body),
  /** the number the shop gave the order; an empty one takes it off */
  setShopOrder: (die: string, config: string, id: string, body: { number: string; on?: string }) =>
    call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/shop-number`, body),
  receiveOrder: (die: string, config: string, id: string, body: { part_id: string; qty: number; date?: string; note?: string }) =>
    call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/receive`, body),
  /** the place window: nothing is changed or sent (owner 2026-12-16) */
  orderPlacePreview: (die: string, config: string, id: string) => call<OrderPlacePreview>('GET', `${base(die, config)}/orders/${enc(id)}/place/preview`),
  /** ONE confirmation: places the order, posts the message in the order thread and (``mail.send``) sends the mail the window showed */
  placeOrder: (die: string, config: string, id: string, body: { digest: string; ordered_on?: string;
    mail: { send: boolean; to?: string; save_address?: boolean; cc?: string[]; subject?: string; body?: string; confirm_resend?: boolean } }) =>
    call<OrderPlaceResult>('POST', `${base(die, config)}/orders/${enc(id)}/place`, body),
  orderSendPreview: (die: string, config: string, id: string) => call<OrderSendPreview>('GET', `${base(die, config)}/orders/${enc(id)}/send/preview`),
  sendOrderMail: (die: string, config: string, id: string, body: { digest?: string; to?: string; save_address?: boolean; cc: string[]; subject: string; body: string; confirm_resend?: boolean }) =>
    call<OrderSendRecord>('POST', `${base(die, config)}/orders/${enc(id)}/send`, body),
  attachToOrder: (die: string, config: string, id: string, file: File, kind: 'invoice' | 'payment_proof' | 'other') => {
    const f = new FormData();
    f.append('file', file, file.name);
    f.append('kind', kind);
    return call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/attachments`, f);
  },
  setNestingSettings: (die: string, config: string, id: string, settings: Partial<NestingSettings>) =>
    call<OrderDetail>('PUT', `${base(die, config)}/orders/${enc(id)}/nesting`, settings),
  /** The layout picture (PNG) of one nesting group; the same rights as the package. */
  nestingPreview: async (die: string, config: string, id: string, index: number): Promise<Blob> => {
    const r = await fetch(`${API}${base(die, config)}/orders/${enc(id)}/nesting/${index}/preview.png`);
    if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
    return r.blob();
  },
  runNesting: (die: string, config: string, id: string) => call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/nesting/run`, {}),
  setOrderPrices: (die: string, config: string, id: string, lines: Record<string, { unit_price: number; currency: string }>, reason?: string) =>
    call<OrderDetail>('PUT', `${base(die, config)}/orders/${enc(id)}/prices`, { lines, ...(reason ? { reason } : {}) }),
  /** take the "was X (invoice)" note off a line whose price a supplier quote replaced (the price and its history stay) */
  dismissReplacedPrice: (die: string, config: string, id: string, partId: string) =>
    call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/prices/${enc(partId)}/dismiss-replaced`),
  orderPricesFromInvoice: (die: string, config: string, id: string, docId: string) =>
    call<OrderDetail>('POST', `${base(die, config)}/orders/${enc(id)}/prices/from-invoice`, { doc_id: docId }),
  discardOrder: (die: string, config: string, id: string) => call<{ order: OrderSummary }>('POST', `${base(die, config)}/orders/${enc(id)}/discard`, {}),
  downloadOrderXlsx: (die: string, config: string, id: string) => saveBlob(`${base(die, config)}/orders/${enc(id)}/order.xlsx`, `order_${id.slice(-8)}.xlsx`),
  downloadOrderZip: (die: string, config: string, id: string) => saveBlob(`${base(die, config)}/orders/${enc(id)}/package.zip`, `order_${id.slice(-8)}_package.zip`),
  downloadOrderSums: (die: string, config: string, id: string) => saveBlob(`${base(die, config)}/orders/${enc(id)}/SHA256SUMS.txt`, `order_${id.slice(-8)}_SHA256SUMS.txt`),
  orderLine: (die: string, config: string, id: string, partId: string) => call<OrderLineFiles>('GET', `${base(die, config)}/orders/${enc(id)}/lines/${enc(partId)}`),
  downloadOrderLineZip: (die: string, config: string, id: string, partId: string, name: string) =>
    saveBlob(`${base(die, config)}/orders/${enc(id)}/lines/${enc(partId)}/package.zip`, name),

  threads: async (die: string, config: string) => unwrapList<Thread>(await call('GET', `${base(die, config)}/threads`), 'threads'),
  /** The caller has seen the thread up to message `upTo` (the server never moves the mark back). */
  /** editors: open a thread to the members of the project that links this motor, or make it factory-only again */
  setThreadCustomerVisible: (die: string, config: string, threadId: string, customerVisible: boolean) =>
    call<Thread>('PATCH', `${base(die, config)}/threads/${enc(threadId)}`, { customer_visible: customerVisible }),
  markThreadRead: (die: string, config: string, threadId: string, upTo: string) =>
    call<{ last_read_id: string; unread: number }>('POST', `${base(die, config)}/threads/${enc(threadId)}/read`, { up_to: upTo }),
  createThread: (die: string, config: string, partId: string | null) =>
    call<Thread>('POST', `${base(die, config)}/threads`, { part_id: partId }),
  /** multipart (text JSON + files) when there are attachments, plain JSON otherwise */
  /** a remark's state without a text (editors: any but rejected; the author: reopen) */
  setRemarkState: (die: string, config: string, threadId: string, messageId: string, state: string, fixedIn?: string) =>
    call<Thread>('PUT', `${base(die, config)}/threads/${enc(threadId)}/messages/${enc(messageId)}/state`, { state, ...(fixedIn ? { fixed_in: fixedIn } : {}) }),
  postMessage: (die: string, config: string, threadId: string, text: Bilingual, files: File[], replyTo?: string, state?: { state: string; fixedIn?: string }) => {
    const path = `${base(die, config)}/threads/${enc(threadId)}/messages`;
    if (!files.length) return call<Thread>('POST', path, { text, src_lang: text.src_lang, ...(replyTo ? { reply_to: replyTo } : {}), ...(state ? { state: state.state, ...(state.fixedIn ? { fixed_in: state.fixedIn } : {}) } : {}) });
    const f = new FormData();
    f.append('text', JSON.stringify(text));
    f.append('src_lang', text.src_lang);
    if (replyTo) f.append('reply_to', replyTo);
    if (state) { f.append('state', state.state); if (state.fixedIn) f.append('fixed_in', state.fixedIn); }
    files.forEach((x) => f.append('files', x, x.name));
    return call<Thread>('POST', path, f);
  },

  proposals: async (die: string, config: string) => unwrapList<Proposal>(await call('GET', `${base(die, config)}/proposals`), 'proposals'),

  revisions: async (die: string, config: string) => unwrapList<Revision>(await call('GET', `${base(die, config)}/revisions`), 'revisions'),
  /** the exact mail + recipients a publish would send; nothing is sent or written */
  previewRevision: (die: string, config: string, summary: Bilingual, changes: Bilingual[], supersedes: SupersedePair[] = [], urgent = false) =>
    call<RevisionPreview>('POST', `${base(die, config)}/revisions/preview`, { summary, changes, supersedes, urgent }),
  /** publishing records the revision and posts it in the Discussion at once; the e-mail waits for the daily digest, unless `urgent` (mail now) */
  publishRevision: (die: string, config: string, summary: Bilingual, changes: Bilingual[], supersedes: SupersedePair[] = [], urgent = false) =>
    call<Revision>('POST', `${base(die, config)}/revisions`, { summary, changes, supersedes, urgent }),
  ackRevision: (die: string, config: string, rev: string) =>
    call<Revision>('POST', `${base(die, config)}/revisions/${enc(rev)}/ack`, {}),

  retryTranslation: (die: string, config: string, ref: TranslationRef) =>
    call<unknown>('POST', `${base(die, config)}/translate/retry`, ref),
  /** confirm the machine translation as is, or replace it with an edited text (`text` + `lang`) */
  confirmTranslation: (die: string, config: string, ref: TranslationRef, lang: Lang, text?: string) =>
    call<unknown>('POST', `${base(die, config)}/translate/confirm`, text === undefined ? { ...ref, lang } : { ...ref, lang, text }),

  // -- admin routes ----------------------------------------------------------------------------------------------------
  adminList: async (): Promise<Production[]> => unwrapList<Production>(await call('GET', '/api/admin/production'), 'productions'),
  adminCreate: (die: string, config: string, title: Bilingual, orderQuantity: number, members: Member[]) =>
    call<Production>('POST', adminBase(die, config), { title, order_quantity: orderQuantity, members }),
  adminDelete: (die: string, config: string) => call<unknown>('DELETE', adminBase(die, config)),
  adminSetMembers: (die: string, config: string, members: Member[]) =>
    call<unknown>('PUT', `${adminBase(die, config)}/members`, { members }),
  /** ``companyId``: undefined = unchanged, null = removed, an id = the member's supplier company (owner 2026-12-16) */
  adminAddMember: (die: string, config: string, email: string, role: MemberRole, categories?: string[] | null, companyId?: string | null) =>
    call<unknown>('POST', `${adminBase(die, config)}/members`, {
      email, role, ...(categories === undefined ? {} : { categories }), ...(companyId === undefined ? {} : { company_id: companyId }) }),
  /** the Directory's companies, for the "Supplier company" of a factory member (admins only) */
  adminCompanies: async (): Promise<Array<{ id: string; legal_name: string; local_name?: string }>> =>
    unwrapList<{ id: string; legal_name: string; local_name?: string }>(await call('GET', '/api/admin/directory/companies'), 'companies'),
  /** ``categories`` null = All (the whole production), [] = no part, ids = those (three states, never mixed up) */
  adminScopePreview: (die: string, config: string, categories: string[] | null, email?: string) => {
    const q = [categories === null ? '' : `categories=${enc(categories.join(','))}`, email ? `email=${enc(email)}` : ''].filter(Boolean).join('&');
    return call<ScopePreview>('GET', `${adminBase(die, config)}/scope-preview${q ? `?${q}` : ''}`);
  },
  /** share ONE file with suppliers of these part categories (null / [] takes the share off) */
  /** ``add`` true: ADD these categories to what is in force (the per-member "Share with him"); false: replace it (null / [] clears) */
  shareFile: (die: string, config: string, fileId: string, categories: string[] | null, add = false) =>
    call<{ file_id: string; categories: string[] }>('PUT', `${base(die, config)}/files/${enc(fileId)}/share`, add ? { categories, add: true } : { categories }),
  adminRemoveMember: (die: string, config: string, email: string) =>
    call<unknown>('DELETE', `${adminBase(die, config)}/members/${enc(email)}`),
  // supplier quotes (owner 2026-12-15): the scoped supplier's own, and our side-by-side view
  myQuotes: (die: string, config: string) => call<MyQuotes>('GET', `${base(die, config)}/offers/mine`),
  myOrders: (die: string, config: string) => call<{ orders: SupplierOrder[] }>('GET', `${base(die, config)}/offers/orders`),
  /** "Submit prices" (owner 2026-12-16): his current quotes go into this order in one step, and our side gets one mail */
  /** his quotation file of one order: read by the site agent into a proposal (nothing saved) */
  importMyQuotation: (die: string, config: string, orderId: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    return call<QuoteImport>('POST', `${base(die, config)}/offers/orders/${enc(orderId)}/quotation`, fd);
  },
  /** the ticked lines become his quotes; ``submit`` then puts them into the order (one mail to MOTRES) */
  acceptMyQuotation: (die: string, config: string, orderId: string, importId: string, lines: Record<string, QuoteValues>, submit: boolean) =>
    call<{ saved: string[]; changed?: string[] }>('POST', `${base(die, config)}/offers/orders/${enc(orderId)}/quotation/${enc(importId)}/accept`, { lines, submit }),
  /** our side: the quotation files read for this order, and our upload of a supplier's mailed file (owner 2026-12-16) */
  /** the valid files of a placed order, the replaced ones, and what is known as issued / confirmed */
  orderFiles: (die: string, config: string, orderId: string) => call<OrderFilesView>('GET', `${base(die, config)}/orders/${enc(orderId)}/file-history`),
  renewOrderFiles: (die: string, config: string, orderId: string) => call<OrderFilesView>('POST', `${base(die, config)}/orders/${enc(orderId)}/file-history/renew`, {}),
  noteOrderFile: (die: string, config: string, orderId: string, body: { file_id: string; state: 'issued' | 'confirmed'; on?: string; note?: string; off?: boolean }) =>
    call<OrderFilesView>('POST', `${base(die, config)}/orders/${enc(orderId)}/file-history/note`, body),
  /** the package with exactly the files of one earlier set */
  downloadOrderSet: (die: string, config: string, id: string, set: number) => saveBlob(`${base(die, config)}/orders/${enc(id)}/package.zip?set=${set}`, `order_${id.slice(-8)}_files_${set}.zip`),
  orderQuotations: (die: string, config: string, orderId: string) => call<OrderQuotations>('GET', `${base(die, config)}/orders/${enc(orderId)}/quotations`),
  uploadSupplierQuotation: (die: string, config: string, orderId: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file, file.name);
    return call<QuoteImport>('POST', `${base(die, config)}/orders/${enc(orderId)}/quotations`, fd);
  },
  confirmSupplierQuotation: (die: string, config: string, orderId: string, importId: string, lines: Record<string, QuoteValues>) =>
    call<{ changed: string[]; without: Array<{ part_id: string; reason: string }>; mail: string }>('POST', `${base(die, config)}/orders/${enc(orderId)}/quotations/${enc(importId)}/confirm`, { lines }),
  submitMyPrices: (die: string, config: string, orderId: string) =>
    call<{ submitted_at: string; changed: string[]; without: Array<{ part_id: string; reason: string }>; orders: SupplierOrder[] }>('POST', `${base(die, config)}/offers/orders/${enc(orderId)}/submit`),
  putMyQuote: (die: string, config: string, partId: string, values: QuoteValues) => call<MyQuote>('PUT', `${base(die, config)}/offers/mine/${enc(partId)}`, values),
  deleteMyQuote: (die: string, config: string, partId: string) => call<unknown>('DELETE', `${base(die, config)}/offers/mine/${enc(partId)}`),
  uploadMyQuoteFile: (die: string, config: string, partId: string, file: File) => {
    const fd = new FormData(); fd.append('file', file);
    return call<MyQuote>('POST', `${base(die, config)}/offers/mine/${enc(partId)}/file`, fd);
  },
  ourQuotes: (die: string, config: string) => call<OurQuotes>('GET', `${base(die, config)}/offers`),
  copyQuoteToCosts: (die: string, config: string, offerId: string, qty: number) =>
    call<{ changes: unknown[] }>('POST', `${base(die, config)}/offers/${enc(offerId)}/copy-to-costs`, { qty }),
  myParts: async (): Promise<MyPartsProduction[]> => unwrapList<MyPartsProduction>(await call('GET', '/api/production/my-parts'), 'productions'),
  setShareCosts: (die: string, config: string, share: boolean) =>
    call<{ share_costs_with_oem: boolean }>('PUT', `${adminBase(die, config)}/share_costs`, { share_costs_with_oem: share }),
};

/** A file behind a production route that is not a production document (a quotation file, the My parts zip): fetched with the session,
 *  saved under its own name. */
export async function downloadUrl(path: string, name: string): Promise<void> {
  const r = await fetch(`${API}${path}`);
  if (!r.ok) throw new ProductionApiError(r.status, null, `HTTP ${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = safeFileName(name);
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** our side: one quotation file read for an order (his or ours) */
export const orderQuotationFilePath = (die: string, config: string, orderId: string, importId: string): string =>
  `${base(die, config)}/orders/${enc(orderId)}/quotations/${enc(importId)}/file`;
export const quoteFilePath = (die: string, config: string, partId: string | null, offerId?: string): string =>
  partId ? `${base(die, config)}/offers/mine/${enc(partId)}/file` : `${base(die, config)}/offers/${enc(offerId ?? '')}/file`;
export const myPartsZipPath = (die?: string, config?: string): string =>
  die && config ? `/api/production/my-parts.zip?die=${enc(die)}&config=${enc(config)}` : '/api/production/my-parts.zip';
