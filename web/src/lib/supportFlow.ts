// The pure rules of the help assistant's conversation: what a chat answer means,
// and the life of a ticket DRAFT the assistant proposes (edit, confirm, send).
//
// No imports (a node test loads this file itself, see lib/__tests__/supportFlow.test.mjs).
// The widget (components/support/SupportWidget.tsx) renders; this decides.
//
// The flow (owner 2026-10-05: every question and bug goes through the assistant):
//   user writes -> assistant answers; when it has a bug / feature / account issue
//   / unanswerable question it ends its reply with a TICKET DRAFT, which arrives
//   here as `ticketDraft` -> the widget shows it as a card -> the user may edit
//   it -> Send posts it WITH the conversation and the session context.  Nothing
//   is ever filed without that press.

import type { BoardQuestion, BoardSet, InvoiceAssistReport } from '../modules/production/types';

export type TicketType = 'bug' | 'feature' | 'question' | 'account';
export const TICKET_TYPES: readonly TicketType[] = ['bug', 'feature', 'question', 'account'];
export const MAX_TITLE = 120;
export const MAX_DESCRIPTION = 4000;

/** A specification card the assistant left (a proposal or an applied fill); its shape is the server's (development/specAssistant.ts). */
export interface SpecCard { id: string; field_id: string; status: string; [key: string]: unknown }
/** What the server did after [[CREATE_SPEC]] (owner 2026-11-11: the assistant creates the specification itself). */
export interface Handoff { token: string; status: 'agreement_required' | 'sign_up' | 'failed'; path?: string; message?: string }
/** The card of an operation the assistant named (owner 2026-12-25): built by the server from its own data, never by the model, and never sent back to it. */
export interface TwoNames { en: string; zh: string }
export interface OperationInput { [key: string]: string }
/** texts the server translated into English, and the request they came from: a corrected one prepares the card again */
export type OperationTranslated = { input: OperationInput; texts: Array<{ key: string; said: string; en: string }> };
export interface OperationLine {
  part_id: string; name: TwoNames; category: TwoNames; per_motor: number; per_order: boolean; spares: number; qty: number; edited: boolean; drawing: boolean; service: boolean;
  stock: number; received: number; shop_qty?: number; shop_orders?: string[]; marked_on?: string;
}
/** One position of a draft that is changed: `was` = the quantity before. */
export interface OperationChange extends OperationLine { change: 'same' | 'changed' | 'added' | 'removed'; was?: number }
/** One part of an answer about the BOM; `qty` = ordered, `came` = received, `coming` = ordered and not here yet, `late` = the expected day has passed. */
export interface OperationRow {
  part_id: string; name: TwoNames; shop_qty?: number; shop_orders?: string[]; marked_on?: string; ordered_on?: string;
  need?: number; qty?: number; came?: number; coming?: number; expected?: string; late?: boolean; stock?: number;
}
export interface OperationGroup { reason: string; list: string; number?: string; order_id?: string; supplier?: string; rows: OperationRow[] }
export interface OperationLeft { reason: string; name?: TwoNames; word?: string; number?: string; list?: string }
export interface OperationOption { label?: TwoNames; note?: string; /** what kind of thing it is, or `new`: none of those listed, a new one */ word?: 'project' | 'production' | 'new'; count?: number; all?: number; die?: string; config?: string; project_id?: string; input: OperationInput }
/** A file that is not in the proposed set of a board: `add` = the same operation with this file in it. */
export interface OperationFileOut { file_id?: string; name: string; role?: string | null; reason: string; add?: OperationInput | null }
/** What a card has written: an order (made, changed or numbered), or the file set of a board. */
export type OperationField = { of: TwoNames | null; field: TwoNames; was: TwoNames; now: TwoNames };
export type AssistantMade = { order_id: string; number: string } | { part_id: string; revision: string } | { tab: OperationTab; item: string }
  /** of a card without a project or production: where its result stands, or the language the page takes over */
  | { tab: OwnTab; project_id?: string; die?: string; config?: string; item?: string; locale?: string };
/** The tab a card of fields belongs to: of a production, or of a project ('' = the project itself); the stock is one for all productions. */
export type OperationTab = 'timeline' | 'checklist' | 'bom' | 'documents' | 'motors' | 'orders' | 'stock' | 'discussion' | 'tests' | 'specification' | '';
/** What changed answers of a specification bring with them: the recalculation they ask for (null = the sheet of a project without a motor asks for none), the version that is submitted already, answers that contradict each other. */
export interface OperationSpec { recalculation: { needed: boolean; text: TwoNames } | null; submitted: number | null; checks: Array<{ code: string; of: TwoNames; field: TwoNames }> }
export type OwnTab = 'list' | 'new_project' | 'directory' | 'tickets' | 'mine';
/** A position of a goods receipt: ordered, received before, coming in now. */
export interface OperationCame { part_id: string; name: TwoNames; qty: number; came: number; now: number }
export interface OperationShopOrder { number: string; on: string }
export interface OperationOpen { die: string; config: string; title: TwoNames; action: string; order: { id: string; number: string; status: string } | null }
/** A card belongs to a production (`die` + `config`), to a project (`project_id`) or to neither (`own`: the person's settings, the lists, the directory). */
export type Operation = { name: string; die?: string; config?: string; project_id?: string; own?: boolean } & (
  | { kind: 'draft'; id: string; die: string; config: string; title: TwoNames; list: string; motors: number; motors_from: string;
      supplier: { id: string | null; name: string; why: string; asked?: string }; lines: OperationLine[]; left_out: OperationLeft[]; stock_read: boolean; expires_at: number;
      /** the circuit boards a person has to answer for before the draft is made */ boards?: BoardQuestion[] }
  | { kind: 'edit'; id: string; die: string; config: string; title: TwoNames; list: string; order: { id: string; number: string }; motors: number; motors_was: number;
      supplier: { id: string | null; name: string; why: string; asked?: string }; supplier_was: string; lines: OperationChange[]; same: number; left_out: OperationLeft[];
      stock_read: boolean; expires_at: number }
  | { kind: 'parts'; about: string; die: string; config: string; title: TwoNames; categories: TwoNames[]; total: number; groups: OperationGroup[];
      /** the assembly: for how many motors, how many parts are here in full, the planned start */ motors?: number; motors_from?: string; here?: number; starts_on?: string;
      offer: { name: string; input: OperationInput } | null }
  | { kind: 'board_set'; /** "" = nothing to save, `blocked` says why */ id: string; die: string; config: string; title: TwoNames; part: { id: string; name: TwoNames }; revision_was: string;
      set: BoardSet | null; blocked: string; files_out: OperationFileOut[]; leave: Record<string, OperationInput | null>; unchanged: Record<string, OperationInput | null>; assembly: OperationInput }
  | { kind: 'board_check'; die: string; config: string; title: TwoNames; part: { id: string; name: TwoNames }; set: BoardSet | null;
      newer: Array<{ name: string; role: string | null; revision: string | null }>; offer: { name: string; input: OperationInput } | null }
  | { kind: 'shop_number'; id: string; die: string; config: string; title: TwoNames; order: { id: string; number: string; status: string }; supplier: string;
      shop: OperationShopOrder; was: OperationShopOrder | null; expires_at: number }
  | { kind: 'receipt'; id: string; die: string; config: string; title: TwoNames; order: { id: string; number: string; status: string }; supplier: string; on: string; note: string;
      lines: OperationCame[]; /** positions of the order that still wait after this receipt */ open: number; left_out: OperationLeft[]; translated?: OperationTranslated; expires_at: number }
  | { kind: 'fields'; id: string; title: TwoNames; tab: OperationTab | OwnTab; /** each value: what it is of, what stands there, what comes */ rows: OperationField[]; spec?: OperationSpec;
      left_out: OperationLeft[]; translated?: OperationTranslated; expires_at: number }
  /** the text of a message: the person puts it into the page and sends it there */
  | { kind: 'message'; title: TwoNames; tab: 'messages' | 'discussion'; text: string }
  /** a place of the application the person opens and presses there himself (lib/assistantPages.ts) */
  | { kind: 'page'; page: string; where: 'production' | 'project' | 'admin' | 'app'; view: string; title?: TwoNames }
  | { kind: 'choose'; about: string; word?: string; die?: string; config?: string; options: OperationOption[]; /** options that did not fit on the card */ more?: number }
  | ({ kind: 'open' } & OperationOpen)
  | { kind: 'orders'; action: string; orders: OperationOpen[] }
  | { kind: 'refused'; reason: string; value?: string; field?: string; words?: string[]; names?: TwoNames[]; categories?: TwoNames[]; left_out?: OperationLeft[]; message?: string });
export interface ChatMsg {
  role: 'user' | 'assistant'; content: string;
  /** spec cards of this reply: fills (with Undo) and proposals (with Apply) */
  applied?: SpecCard[]; proposals?: SpecCard[];
  /** the hand-off of this reply, while it still needs the user (agreement, sign-up, retry) */
  handoff?: Handoff;
  /** the result of the invoice step on the Production tab (the server's own report; never sent back to the model) */
  invoice?: { die: string; config: string; report: InvoiceAssistReport };
  /** the card of an operation of the assistant */
  operation?: Operation;
}
export interface TicketDraft { type: TicketType; title: string; description: string; }
export interface ChatReply {
  reply: string; source: string; ticketDraft: TicketDraft | null;
  mode?: 'spec' | 'help'; applied?: SpecCard[]; proposals?: SpecCard[];
  /** the specification was submitted through the chat */
  submitted?: { version: number; unchanged?: boolean } | null;
  /** a project the assistant just created, and whether to open its Specification */
  project?: { id: string; title: string } | null; openSpec?: boolean; handoff?: Handoff | null;
  operation?: Operation;
  sources?: Array<{ url: string; title?: string }>;
}

/** A draft from the server, or null when it is not a usable one (a title is required). */
export function normalizeDraft(x: unknown): TicketDraft | null {
  const d = x as { type?: unknown; title?: unknown; description?: unknown } | null;
  if (!d || typeof d !== 'object') return null;
  const title = typeof d.title === 'string' ? d.title.trim().slice(0, MAX_TITLE) : '';
  if (!title) return null;
  const type = TICKET_TYPES.includes(d.type as TicketType) ? (d.type as TicketType) : 'question';
  const description = typeof d.description === 'string' ? d.description.trim().slice(0, MAX_DESCRIPTION) : '';
  return { type, title, description };
}

/**
 * What one /api/support/chat response MEANS.
 *
 * A 429 from this endpoint is an ANSWER, not a failure: the backend rate-limits
 * an anonymous visitor (per IP, and the anonymous audience as a whole) and
 * sends back a written, polite notice instead of calling the provider. Printing
 * the widget's generic "I couldn't answer just now" over it would throw
 * away the one sentence that tells the visitor what to do next — so any status
 * that carries a `reply` string is shown as the assistant's message, and only a
 * response WITHOUT one is an error.  The exception is a reply that is only a
 * ticket draft (empty text): the card IS the answer.
 */
const cards = (x: unknown): SpecCard[] => (Array.isArray(x) ? x : []).filter((c): c is SpecCard =>
  !!c && typeof c === 'object' && typeof (c as SpecCard).id === 'string' && typeof (c as SpecCard).field_id === 'string');
const HANDOFF = ['agreement_required', 'sign_up', 'failed'];
const SIGN_UP_PATH = /^(\/zh-cn)?\/projects\?new=spec&handoff=[A-Za-z0-9_-]{16,64}$/;
/** A hand-off from the server, kept only when it is usable; a sign-up path must be the app's own /projects?new=spec link. */
export function normalizeHandoff(x: unknown): Handoff | null {
  const h = x as Partial<Handoff> | null;
  if (!h || typeof h !== 'object' || typeof h.token !== 'string' || !/^[A-Za-z0-9_-]{16,64}$/.test(h.token)) return null;
  if (!HANDOFF.includes(String(h.status))) return null;
  const path = typeof h.path === 'string' && SIGN_UP_PATH.test(h.path) ? h.path : undefined;
  if (h.status === 'sign_up' && !path) return null;
  return { token: h.token, status: h.status as Handoff['status'], ...(path ? { path } : {}), ...(typeof h.message === 'string' ? { message: h.message } : {}) };
}

/** The list each kind of card draws from; a card without it is not shown. */
const OPERATION_LISTS: Record<string, string | null> = { draft: 'lines', edit: 'lines', parts: 'groups', choose: 'options', orders: 'orders', board_set: 'files_out', board_check: 'newer', shop_number: null, receipt: 'lines', fields: 'rows', message: null, page: null, open: null, refused: null };
const IN_PRODUCTION = ['draft', 'edit', 'parts', 'board_set', 'board_check', 'shop_number', 'receipt', 'open'];
const IN_PRODUCTION_OR_PROJECT = ['fields', 'message'];
const WRITTEN_BY_PRESS = ['draft', 'edit', 'board_set', 'shop_number', 'receipt', 'fields'];
export function normalizeOperation(x: unknown): Operation | null {
  const o = x as Record<string, unknown> | null;
  if (!o || typeof o !== 'object' || typeof o.name !== 'string' || typeof o.kind !== 'string' || !(o.kind in OPERATION_LISTS)) return null;
  const list = OPERATION_LISTS[o.kind];
  if (list && !Array.isArray(o[list])) return null;
  if (o.kind === 'refused' ? typeof o.reason !== 'string' : IN_PRODUCTION.includes(o.kind) && (typeof o.die !== 'string' || typeof o.config !== 'string')) return null;
  if (IN_PRODUCTION_OR_PROJECT.includes(o.kind) && !(o.kind === 'fields' && o.own === true) && typeof o.project_id !== 'string' && (typeof o.die !== 'string' || typeof o.config !== 'string')) return null;
  if (o.kind === 'message' && typeof o.text !== 'string') return null;
  if (o.kind === 'page' && (typeof o.page !== 'string' || typeof o.where !== 'string' || typeof o.view !== 'string')) return null;
  if (WRITTEN_BY_PRESS.includes(o.kind) && typeof o.id !== 'string') return null;
  if (o.kind.startsWith('board_') && (!o.part || typeof o.part !== 'object')) return null;
  if ((o.kind === 'shop_number' && (!o.order || !o.shop)) || (o.kind === 'receipt' && !o.order)) return null;
  return x as Operation;
}

/** What a draft leaves out, one line per reason (and per order that already holds the parts). */
export function groupLeftOut(rows: OperationLeft[]): Array<{ reason: string; number?: string; rows: OperationLeft[] }> {
  const out = new Map<string, { reason: string; number?: string; rows: OperationLeft[] }>();
  for (const r of rows) {
    const key = `${r.reason}|${r.number ?? ''}`;
    const group = out.get(key) ?? { reason: r.reason, ...(r.number ? { number: r.number } : {}), rows: [] };
    group.rows.push(r); out.set(key, group);
  }
  return [...out.values()];
}

export function chatReplyFrom(status: number, body: unknown): ChatReply | null {
  const b = body as Record<string, unknown> | null;
  const reply = typeof b?.reply === 'string' ? b.reply.trim() : '';
  const ticketDraft = normalizeDraft(b?.ticketDraft);
  if (!reply && !ticketDraft) return null;
  if (status >= 200 && status < 300) {
    const project = b?.project as { id?: unknown; title?: unknown } | undefined;
    const submitted = b?.submitted as { version?: unknown; unchanged?: unknown } | undefined;
    const sources = (Array.isArray(b?.sources) ? b.sources : []) as Array<{ url?: unknown; title?: unknown }>;
    // only what the reply carries: a plain help answer stays {reply, source, ticketDraft}
    const applied = cards(b?.applied), proposals = cards(b?.proposals), handoff = normalizeHandoff(b?.handoff), operation = normalizeOperation(b?.operation);
    const links = sources.filter((x) => typeof x?.url === 'string' && /^https?:\/\//.test(x.url))
      .map((x) => ({ url: String(x.url), ...(typeof x.title === 'string' ? { title: x.title } : {}) }));
    return {
      reply, source: String(b?.source ?? ''), ticketDraft,
      ...(b?.mode === 'spec' ? { mode: 'spec' as const } : {}),
      ...(applied.length ? { applied } : {}), ...(proposals.length ? { proposals } : {}),
      ...(submitted && typeof submitted.version === 'number' ? { submitted: { version: submitted.version, unchanged: !!submitted.unchanged } } : {}),
      ...(project && typeof project.id === 'string' ? { project: { id: project.id, title: String(project.title ?? project.id) }, openSpec: b?.openSpec === true } : {}),
      ...(handoff ? { handoff } : {}), ...(operation ? { operation } : {}), ...(links.length ? { sources: links } : {}),
    };
  }
  if (status === 429) return { reply, source: String(b?.source ?? 'rate_limited'), ticketDraft: null };
  return null;
}

// ── the draft card ───────────────────────────────────────────────────────────
export type DraftStatus = 'editing' | 'sending' | 'sent' | 'error';

export interface DraftState {
  draft: TicketDraft;
  status: DraftStatus;
  /** the filed ticket's id once sent */
  ticketId?: string;
  /** the server's refusal text, when status is 'error' */
  error?: string;
  /** the assistant's reply was only the draft (no text of its own): the card says "I prepared a ticket" itself */
  intro?: boolean;
}

export interface FlowState {
  /** the conversation as it goes to the model and into a ticket (no greeting) */
  msgs: ChatMsg[];
  draft: DraftState | null;
}

export const initialFlow = (): FlowState => ({ msgs: [], draft: null });

export const addUserMessage = (s: FlowState, text: string): FlowState =>
  ({ ...s, msgs: [...s.msgs, { role: 'user', content: text }] });

/** An answer arrives: its text joins the conversation (when there is any) and a
 *  draft opens the card.  There is one card at a time: a newer draft replaces
 *  the one before it, whatever state that one was in. */
export function receiveReply(s: FlowState, r: ChatReply): FlowState {
  const extra = {
    ...(r.applied?.length ? { applied: r.applied } : {}), ...(r.proposals?.length ? { proposals: r.proposals } : {}),
    ...(r.handoff ? { handoff: r.handoff } : {}), ...(r.operation ? { operation: r.operation } : {}),
  };
  const msgs = r.reply ? [...s.msgs, { role: 'assistant' as const, content: r.reply, ...extra }] : s.msgs;
  if (!r.ticketDraft) return { ...s, msgs };
  return { msgs, draft: { draft: r.ticketDraft, status: 'editing', intro: !r.reply } };
}

/** The user edits a field of the card. Only while it can still be sent. */
export function editDraft(s: FlowState, patch: Partial<TicketDraft>): FlowState {
  const d = s.draft;
  if (!d || (d.status !== 'editing' && d.status !== 'error')) return s;
  const next: TicketDraft = { ...d.draft };
  if (patch.type !== undefined && TICKET_TYPES.includes(patch.type)) next.type = patch.type;
  if (patch.title !== undefined) next.title = String(patch.title).slice(0, MAX_TITLE);
  if (patch.description !== undefined) next.description = String(patch.description).slice(0, MAX_DESCRIPTION);
  return { ...s, draft: { draft: next, status: 'editing', intro: d.intro } };
}

export const canSend = (s: FlowState): boolean =>
  !!s.draft && (s.draft.status === 'editing' || s.draft.status === 'error')
  && s.draft.draft.title.trim().length > 0;

export const dismissDraft = (s: FlowState): FlowState => (s.draft ? { ...s, draft: null } : s);

/** What POST /api/support/tickets receives: the (edited) draft, the conversation
 *  and the session context.  The identity is never in it - the server reads it
 *  from the caller's token. */
export interface TicketPayload {
  type: TicketType; title: string; description: string;
  conversation: ChatMsg[]; context: Record<string, unknown>;
}

export function buildTicketPayload(s: FlowState, context: Record<string, unknown>): TicketPayload | null {
  if (!canSend(s) || !s.draft) return null;
  const d = s.draft.draft;
  return {
    type: d.type, title: d.title.trim(), description: d.description.trim(),
    conversation: s.msgs.slice(-30), context,
  };
}

/**
 * Press Send: mark the card as sending, post, then mark it sent or failed.
 * `onState` receives every state in order, so a React `setState` can be passed
 * straight in.  Returns the final state.  A second press while sending, or on a
 * card with no title, does nothing.
 */
export async function runConfirm(
  s: FlowState,
  submit: (p: TicketPayload) => Promise<{ id?: string }>,
  context: Record<string, unknown>,
  onState: (s: FlowState) => void,
): Promise<FlowState> {
  const payload = buildTicketPayload(s, context);
  if (!payload || !s.draft) return s;
  const sending: FlowState = { ...s, draft: { ...s.draft, status: 'sending', error: undefined } };
  onState(sending);
  let done: FlowState;
  try {
    const t = await submit(payload);
    done = { ...sending, draft: { ...sending.draft!, status: 'sent', ticketId: t?.id } };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    done = { ...sending, draft: { ...sending.draft!, status: 'error', error: msg } };
  }
  onState(done);
  return done;
}

// ── the ONE assistant: what a reply asks the widget to do next ─────────────────────────────────────────────────────────────
export type NextStep =
  | { kind: 'open-spec'; projectId: string }           // a project was created: open its Specification, the chat goes on there
  | { kind: 'create'; token: string }                  // the Platform Agreement first: the create call shows the dialog, then retries
  | { kind: 'reload' }                                 // the form changed (fills or a submit): reload it
  | null;

export function nextStep(r: ChatReply): NextStep {
  if (r.project && r.openSpec) return { kind: 'open-spec', projectId: r.project.id };
  if (r.handoff?.status === 'agreement_required') return { kind: 'create', token: r.handoff.token };
  if ((r.applied?.length ?? 0) > 0 || r.submitted) return { kind: 'reload' };
  return null;
}

/** What goes back to the server as the conversation: role and text only (the cards and the hand-off are the server's own). */
export const forServer = (msgs: ChatMsg[]): Array<{ role: ChatMsg['role']; content: string }> =>
  msgs.map((m) => ({ role: m.role, content: m.content }));

/** Rows of a kept conversation (GET history) as chat messages, with the cards of each reply. */
export function fromHistory(rows: unknown): ChatMsg[] {
  return (Array.isArray(rows) ? rows : []).flatMap((r) => {
    const m = r as { role?: unknown; text?: unknown; applied?: unknown; proposals?: unknown };
    if ((m.role !== 'user' && m.role !== 'assistant') || typeof m.text !== 'string' || !m.text.trim()) return [];
    const applied = cards(m.applied), proposals = cards(m.proposals);
    return [{ role: m.role as ChatMsg['role'], content: m.text, ...(applied.length ? { applied } : {}), ...(proposals.length ? { proposals } : {}) }];
  });
}

/** Replace one card everywhere in the conversation (after Apply / Undo / Dismiss). */
export function updateCard(s: FlowState, card: SpecCard): FlowState {
  const swap = (list?: SpecCard[]) => list?.map((c) => (c.id === card.id ? { ...c, ...card } : c));
  return { ...s, msgs: s.msgs.map((m) => (m.applied || m.proposals ? { ...m, applied: swap(m.applied), proposals: swap(m.proposals) } : m)) };
}
