// Production module — data model (docs/PRODUCTION_MODULE_DESIGN.md section 4).

export type Lang = 'en' | 'zh';
export type TranslationStatus = 'machine' | 'confirmed' | 'pending';

/** Bilingual text: the author's language is the original, the other side is a machine translation until confirmed. */
export interface Bilingual {
  en: string;
  zh: string;
  src_lang: Lang;
  status: { en: TranslationStatus; zh: TranslationStatus };
}

export type MemberRole = 'owner' | 'engineer' | 'oem';
/** The caller's standing in one production ('admin' = platform admin who is not a member; 'viewer' = a member of the
 *  development project that links this motor: read-only documents, customer-visible discussions and tests, owner 2026-11-02). */
export type CallerRole = MemberRole | 'admin' | 'viewer' | null;

export interface Member { email: string; role: MemberRole; /** per-member rights beyond the role (owner 2026-11-30): 'orders_prices' */ rights?: string[];
  /** an oem member limited to these part categories (owner 2026-12-15); absent = the whole production */ categories?: string[];
  /** the supplier company (a Directory company id) of an oem member (owner 2026-12-16): the orders placed with it are his */ company_id?: string }

/** What a member limited to part categories would see (admin preview, before inviting). */
export interface ScopePreview {
  categories: string[]; whole_production?: boolean; choices: Array<{ id: string; en: string; zh: string }>;
  parts?: Array<{ id: string; name: Bilingual | string; number?: string | null; category: string | null }>;
  files?: Array<{ file_id: string; name: string; part_id: string | null }>;
  part_count?: number; file_count?: number;
  /** parts only PROPOSED in these categories (no confirmed category): hidden from him until an editor confirms */
  unconfirmed?: Array<{ id: string; name: Bilingual | string }>;
  /** files of his parts that are also linked to a part or place outside his scope: hidden from him unless shared with his category */
  shared_hidden?: Array<{ file_id: string; name: string; part_id: string | null }>;
  /** the member's stored value as it is, and its ids that are not known any more (to repair: a list or no part, never All) */
  current_raw?: unknown; current_unknown?: string[];
  current?: string[] | null; gains?: { parts: string[]; files: string[] }; loses?: { parts: string[]; files: string[] };
}

export interface Production {
  /** confirmation counts of the Production list (server: staff only, when switched on) */
  confirm?: import('./confirmations').ConfirmCounts;
  die: string;
  config: string;
  title: Bilingual;
  order_quantity: number;
  status: 'active' | 'paused' | 'archived';
  current_revision: string;
  /** the motor designation as the motor page shows it (list answer only; "" when it cannot be computed, absent on an older server) */
  designation?: string;
  /** unread discussion messages of the caller, all threads (list answer only) */
  unread_messages?: number;
  /** remarks of the Discussion that are still open (list answer only) */
  open_remarks?: number;
  /** the PRODUCT revision of the motor (Rev A, Rev B ...; the level above this production's own revisions); absent when none */
  product_revision?: { rev: string; label?: string; lineage?: string; latest?: boolean; frozen?: boolean } | null;
  /** the configuration of the same die the specification shows ("current"); absent = the as-built `config` of the URL */
  spec_config?: string | null;
  share_costs_with_oem?: boolean;
  /** 'legacy': the engineer role still implies the orders and prices right; 'explicit': only the owner, the admins and the members holding it */
  order_rights?: 'legacy' | 'explicit';
  /** the caller may create / change orders and see or change prices (server answer; absent on an older server) */
  can_order_and_price?: boolean;
  /** what this caller sees of the money: full (margin and selling price too) | purchase (cost rows, totals and price sources) | cost | none */
  cost_view?: 'full' | 'purchase' | 'cost' | 'none';
  /** what is produced: a motor (default) or electronics (the 800 V controller) */
  product_type?: 'motor' | 'electronics' | 'assembly';
  members: Member[];
  created_at: string;
  updated_at: string;
  /** 'project' = the caller reads this production through the project that links its motor (no member list, read-only) */
  access?: 'project';
  /** set for a factory member limited to part categories (owner 2026-12-15): he sees only those parts */
  scope?: { categories: string[] };
  project_id?: string;
  /** admin list only: members without a signed NDA (when the server reports it) */
  members_without_nda?: string[];
}

/** `stale` (set by the server on every read): archived, replaced, or not the last drawing of its kind - not shown as current */
export interface DrawingFile { file_id: string; kind: 'pdf' | 'png' | 'dxf'; name: string; stale?: boolean }

export interface Part {
  /** chosen category id (BOM); missing = the proposal shows */
  category?: string | null;
  /** sheet thickness in mm of a flat laser-cut part: the nesting groups by material + thickness */
  thickness_mm?: number | null;
  /** coating, free text in both languages (anodizing, epoxy ...) */
  coating?: { en: string; zh: string } | string | null;
  /** magnetisation direction of a magnet, free text */
  magnetisation?: string;
  id: string;
  name: Bilingual;
  kind: 'made' | 'purchased' | 'consumable' | 'assembly';
  /** the quantity of the part's line in the list, the number that is ordered (0 for a line with one quantity for the whole order) */
  qty_per_motor: number;
  /** the part's line has one quantity for the whole order: `fixed_qty` */
  per_order?: boolean;
  fixed_qty?: number;
  material: string;
  spec: string;
  material_i18n?: Record<Lang, string>;
  spec_i18n?: Record<Lang, string>;
  description: Bilingual;
  drawing_files: DrawingFile[];
  optional_step: { file_id: string; name?: string; stale?: boolean } | null;
  revision: string;
  parent_id?: string | null;
}

export interface AssemblyNode {
  id: string;
  name: Bilingual;
  kind: 'made' | 'purchased' | 'consumable' | 'assembly';
  qty_per_motor: number;
  parent_id?: string | null;
  unit_price?: number | null;
  line_total?: number | null;
  children?: AssemblyNode[];
}

export interface AssemblyTree {
  id: string;
  name: Bilingual;
  sub_assemblies: Array<{
    node: AssemblyNode;
    children: AssemblyNode[];
  }>;
}

export interface BomRow {
  part_id: string;
  qty_per_motor: number;
  order_total: number;
  /** ordered per ORDER (raw sheet material): `fixed_qty` for the whole order, not multiplied by the motors; `qty_per_motor` is 0 */
  per_order?: boolean;
  fixed_qty?: number;
  unit_price?: number | null;
  currency?: string;
  note?: string | null;
  line_total?: number | null;
  procurement?: ProcurementLine | null;
}

export interface BomImportChange {
  field: 'qty' | 'kind' | 'name_en' | 'name_zh' | 'material' | 'spec' | 'unit_price' | 'currency' | 'note';
  old: string | number | null;
  new: string | number | null;
}

/** What an uploaded Excel file would change; POST .../bom/import. */
export interface BomImportPlan {
  plan_id: string;
  sheet: string;
  skipped_rows: number;
  ignored_columns: string[];
  rows: Array<{ row: number; action: 'new' | 'update' | 'same'; part_id: string | null; name: string; changes: BomImportChange[]; /** a placed order holds the price: the file's price is not taken */ price_from_order?: string }>;
  errors: Array<{ row: number; code: string; value: string }>;
  missing: Array<{ part_id: string; name: string }>;
  summary: { new: number; update: number; same: number; missing: number; errors: number };
}

export type ProcurementStatus =
  | 'received'
  | 'partial'
  | 'late'
  | 'at_risk'
  | 'confirmed'
  | 'ordered'
  | 'partly_ordered'
  | 'to_order'
  | 'not_ordered';

export interface Receipt {
  date: string;
  timestamp?: string | null;
  qty: number;
  accepted: number;
  rejected: number;
  inspector: string;
  note: string;
}

/** The shop orders that bought a part, joined on reading; number and shop only for who reads the orders. */
export interface ProcurementShop {
  qty: number;
  received_qty: number;
  covered_qty: number;
  covered: boolean;
  ordered_on: string | null;
  orders: Array<{ number?: string; shop?: string; status: string; ordered_on: string | null; received_on: string | null; qty: number }>;
}

export interface ProcurementLine {
  part_id: string;
  supplier: string;
  po_number: string;
  lead_time_days: number;
  requested_on: string | null;
  confirmed_on: string | null;
  ordered_on: string | null;
  due_on: string | null;
  need_by: string | null;
  order_by?: string | null;
  expected_arrival?: string | null;
  qty_ordered: number | null;
  qty_needed?: number;
  qty_per_motor?: number;
  received_qty?: number;
  rejected_qty?: number;
  received_on?: string | null;
  receipts: Receipt[];
  status?: ProcurementStatus;
  is_late?: boolean;
  is_at_risk?: boolean;
  is_to_order?: boolean;
  shop?: ProcurementShop;
  has_quality_issue?: boolean;
  note: string | null;
  updated_by?: string;
  updated_at?: string;
  part_name?: Bilingual;
  part_kind?: 'made' | 'purchased' | 'consumable';
  material?: string;
  spec?: string;
  drawing_files?: DrawingFile[];
}

export interface AssemblyWarning {
  part_id: string;
  expected_arrival: string;
  assembly_planned_start: string;
  message: string;
}

export interface ReadinessSummary {
  parts_received_count: number;
  parts_total_count: number;
  received_pct: number;
  qty_received_total: number;
  qty_needed_total: number;
  qty_received_pct: number;
  late_count: number;
  at_risk_count: number;
  to_order_count: number;
  quality_issue_count: number;
  ready_for_assembly: boolean;
  latest_expected_arrival: string | null;
  status_message: string;
  assembly_warnings: AssemblyWarning[];
}

export interface ProcurementData {
  rows: ProcurementLine[];
  summary: ReadinessSummary;
}

export type SchedulePhaseStatus = 'not_started' | 'in_progress' | 'done' | 'blocked';
export type ScheduleOwnerRole = 'us' | 'factory';

export interface SchedulePhase {
  id: string;
  key: string;
  title: { en: string; zh: string };
  planned_start: string;
  planned_end: string;
  actual_start: string;
  actual_end: string;
  status: SchedulePhaseStatus;
  depends_on: string[];
  percent_complete: number;
  owner_role: ScheduleOwnerRole;
  note: string;
  duration_days?: number;
  early_start_day?: number;
  early_finish_day?: number;
  slack_days?: number;
  is_critical?: boolean;
}

export interface Milestone {
  id: string;
  title: { en: string; zh: string };
  date: string;
  done: boolean;
  rule?: string | null;
}

export interface ScheduleBaseline {
  phases?: Array<{
    id: string;
    key?: string;
    planned_start: string;
    planned_end: string;
  }>;
  milestones?: Array<{
    id: string;
    date: string;
  }>;
  frozen_at?: string;
  frozen_by?: string;
}

export interface ScheduleData {
  phases: SchedulePhase[];
  tasks: SchedulePhase[];
  milestones: Milestone[];
  baseline: ScheduleBaseline;
  procurement_summary?: ReadinessSummary;
}

export interface TimelineProduction {
  config: string;
  title: Bilingual;
  order_quantity: number;
  status: 'active' | 'paused' | 'archived';
  procurement: ProcurementData;
  schedule: ScheduleData;
}

export interface TimelineData {
  die: string;
  productions: TimelineProduction[];
}

export interface CostRow {
  part_id: string;
  unit_price: number | null;
  currency: string;
  note: string | null;
  line_total?: number | null;
  /** where the price comes from, while the row still holds that price (an order or an invoice) */
  price_source?: { kind: 'order' | 'invoice' | 'offer'; released?: boolean | string; order_id?: string; number?: string; placed_on?: string | null; doc_id?: string; at?: string; by?: string } | null;
  /** the placed order that holds this price: it is changed only there (owner 2026-12-22); only for who sees order prices */
  order_lock?: { id: string; number: string; status: string } | null;
}

/** A row as it is saved: without the price keys the stored price stays. */
export type CostRowSave = Pick<CostRow, 'part_id' | 'note'> & Partial<Pick<CostRow, 'unit_price' | 'currency'>>;

/** The production's ONE assembly cost per motor (owner 2026-12-01); null / absent = nothing entered. */
export interface AssemblyCost { amount: number; currency: string; note?: string | null }

export interface ExtraCost {
  id: string;
  name: Bilingual;
  amount: number;
  /** same columns as a BOM line (owner 2026-10-18) */
  currency?: string;
  note?: string | null;
}

/** Totals of one currency; amounts in different currencies are never added together. */
export interface CurrencyTotals {
  currency: string;
  parts_subtotal: number;
  /** tooling and set-up lines of the motor list: no components, paid per order (absent in a reply of an older server) */
  tooling_subtotal?: number;
  extra_subtotal: number;
  assembly_subtotal?: number;
  cost_per_motor: number;
  price_per_motor: number;
  order_parts_total: number;
  order_tooling_total?: number;
  order_extra_total: number;
  order_assembly_total?: number;
  order_cost_total: number;
  order_price_total: number;
}

export interface CostSummary {
  margin_pct: number;
  order_quantity: number;
  /** the server's summary: true when the lines use several currencies (its flat totals are then null) */
  mixed_currency?: boolean;
  /** one entry per currency in use (the default currency when nothing is priced), in display order */
  by_currency: CurrencyTotals[];
  missing_prices_count: number;
  warnings: string[];
}

export interface CostsData {
  rows: CostRow[];
  extras: ExtraCost[];
  assembly_cost?: AssemblyCost | null;
  /** absent for the factory: it sees costs (when shared), never our margin */
  margin_pct?: number;
  summary: CostSummary;
}

export type ProcessKind = 'fits' | 'assembly' | 'winding' | 'tests';
export interface ProcessSection {
  id: string;
  kind: ProcessKind;
  title: Bilingual;
  body: Bilingual;
  tables: string[][][];
  tables_i18n?: {
    zh?: string[][][];
    en?: string[][][];
  };
}

export type CertStatus = 'draft' | 'signed' | 'evidence_received';

export interface DocumentRec {
  id: string;
  uploader_email: string;
  uploaded_at: string;
  part_id: string | null;
  file_id: string;
  name: string;
  /** our own working document: hidden from the factory (OEM members) */
  internal?: boolean;
  /** a picture posted to one assembly step */
  step_id?: string | null;
  /** `certification`: filed in the Certification tab; missing = the normal Documents list */
  section?: 'certification';
  /** Certification tab: free-text group label the list is grouped by */
  group?: string;
  /** Certification tab: draft / signed / evidence received (`status` stays reserved for `superseded`) */
  cert_status?: CertStatus;
  /** `superseded`: replaced by a newer file in a published revision; the file is kept, downloads warn */
  status?: 'superseded';
  superseded_by?: { doc_id: string; name: string; version: string | null; revision: string };
  archived_at?: string;
  archived?: boolean;
  /** earlier names of the same file (a rename keeps the old name here) */
  previous_names?: string[];
  archive_reason?: string;
  /** an old version whose file the retention rule removed: the row stays, nothing to download */
  file_deleted?: { at: string; rule: string; size: number; sha256: string };
  /** the topic an editor filed the document under (Documents tab); missing = derived (documentTopics.topicOf) */
  topic?: 'process' | 'drawings' | 'tooling' | 'tests' | 'packaging' | 'photos' | 'general';
  /** `invoice`: a factory invoice - internal and price-restricted, read only by who may edit the costs */
  kind?: 'invoice';
  price_restricted?: boolean;
  /** the mark of the public site; sent to a global admin only */
  public?: PublicMark;
}

export type PublicDocKind = 'manual' | 'declaration' | 'datasheet';
export interface PublicTitle { en: string; sl: string; zh: string }
/** `live`: on the site; `waiting`: replaces a document that is on the site and is not shown yet; `blocked`: marked, but closed in Production right now. */
export interface PublicMark {
  id: string;
  state: 'live' | 'waiting' | 'blocked';
  sku: string;
  kind: PublicDocKind;
  title: PublicTitle;
  order: number;
  revision: string;
}
/** What an admin sees before the yes: the PDF's own metadata (`flag` = a visitor should probably not read it) and the hash the yes is bound to. */
export interface PublicReview {
  sha256: string;
  bytes: number;
  pdf: { pages: number; fields: Array<{ key: string; value: string; flag: 'path' | 'email' | 'person' | 'internal_name' | null }>; attachments: string[] };
  revision: string;
  public: PublicMark | null;
}
export interface PublicApproval { sku: string; kind: PublicDocKind; title: PublicTitle; order: number; revision: string; sha256: string; replace?: true }

export type InvoiceFlag = 'review' | 'ambiguous' | 'qty_mismatch' | 'no_qty';
export interface InvoiceLine {
  line_id: string;
  part_id: string;
  /** the invoice's price PER PIECE */
  piece_price: number | null;
  /** quantity per motor of the BOM row */
  qty_per_motor: number;
  /** what is stored: per motor on the motor list (piece price x quantity), per piece on the tooling list; null = cannot be converted */
  unit_price: number | null;
  price_basis: 'per_motor' | 'per_piece' | 'per_order';
  currency: string | null;
  lead_time_days: number | null;
  ordered_on: string | null;
  qty_invoice: number | null;
  qty_expected: number;
  flags: InvoiceFlag[];
  status: 'pending' | 'applying' | 'applied';
  /** a placed order holds the price: only the lead time was taken */
  price_from_order?: string;
  source: { line_no: number; text: string };
}
export interface InvoiceUnmatched {
  reason: string;
  source: { line_no: number; text: string };
  unit_price: number | null;
  currency: string | null;
  lead_time_days: number | null;
}
export interface InvoiceProposalSummary {
  id: string; doc_id: string; doc_name: string; sha256: string; list: string; status: 'ready' | 'failed' | 'confirmed' | 'discarded';
  error: string | null; created_at: string; created_by: string; lines: number; pending: number; unmatched: number;
}
export interface InvoiceProposal extends Omit<InvoiceProposalSummary, 'lines' | 'pending' | 'unmatched'> {
  invoice_date: string | null;
  lines: InvoiceLine[];
  unmatched: InvoiceUnmatched[];
}
/** a reviewer's correction of one proposal line before it is confirmed */
/** `piece_price`: the invoice's price per piece (stored value derived); `unit_price`: the value to store as it is (per motor on the motor list) - never both */
export interface InvoiceEdit { line_id: string; piece_price?: number | null; unit_price?: number | null; currency?: string; lead_time_days?: number | null; ordered_on?: string | null; part_id?: string }

/** The assistant's invoice step (owner 2026-11-30): what was read, set and left; the lines of `questions` are NOT written until a person applies them. */
export interface InvoiceAssistLine {
  line_id: string; part_id: string; part: { name?: string; name_zh?: string; spec?: string }; source_text: string; match: 'part_number' | 'name';
  piece_price: number | null; currency: string | null; lead_time_days: number | null; ordered_on: string | null; old_piece_price: number | null; old_currency: string | null;
  qty_invoice: number | null; qty_expected: number | null; reason?: string;
}
export interface InvoiceAssistReport {
  proposal_id: string; status: 'ready' | 'failed'; error: string | null; invoice_date: string | null;
  applied: InvoiceAssistLine[]; questions: InvoiceAssistLine[]; unmatched: InvoiceUnmatched[]; payment_date_stored: false;
}
export interface InvoiceUndoResult { restored: Array<{ part_id: string; what: string }>; skipped: Array<{ part_id: string; what: string; reason: string }> }

export interface Attachment { file_id: string; name: string }

export interface Message {
  id: string;
  author_email: string;
  src_lang: Lang;
  text: Bilingual;
  attachments: Attachment[];
  created_at: string;
  /** the id of the message of the same thread this one answers; absent on older messages */
  reply_to?: string;
  /** the permanent number of a remark in its production (#7); absent on answers and notices - see `itemLabels` */
  number?: number;
  /** a notice written by the application (a published revision); absent on older notices - see `isSystemMessage` */
  system?: boolean;
  /** a remark's state (top-level messages only); absent = open - see `remarkState` */
  state?: 'open' | 'fixed' | 'rejected' | 'answered';
  state_by?: string;
  state_at?: string;
  /** the revision the remark was fixed in (state fixed) */
  fixed_in?: string;
  /** a system line written by a state change */
  state_change?: { from?: string; to: string; fixed_in?: string };
}

export interface Thread {
  id: string;
  part_id: string | null;
  created_at: string;
  messages: Message[];
  /** opened to the members of the project that links this motor; absent / false = factory-only (owner 2026-11-02) */
  customer_visible?: boolean;
  /** the thread of a placed order (owner 2026-12-16): between us and that order's supplier only, never General, never opened to the customer */
  order_id?: string | null; order_number?: string | null;
  /** a project viewer's list only: the name of the thread's part (a viewer gets no parts list) */
  part_name?: Bilingual | null;
  /** the people's names for the authors of this thread (list answer only): the account's display name (what the person typed at registration, or the Google profile name) */
  names?: Record<string, { name: string }>;
  /** the caller's unread messages in this thread: their number and ids (list answer only; owner 2026-10-28) */
  unread?: number;
  unread_ids?: string[];
}

export type ProposalStatus = 'open' | 'accepted' | 'rejected' | 'implemented';
export interface Proposal {
  id: string;
  part_id: string | null;
  author_email: string;
  text: Bilingual;
  status: ProposalStatus;
  decision_note: Bilingual | null;
  linked_revision: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface Acknowledgement { email: string; time: string }
/** One file a revision brings (`new`) or retires (`superseded`, with `replaced_by`). */
export interface RevisionFileRow {
  doc_id: string; file_id: string; name: string; version: string | null; part_id?: string | null;
  replaced_by?: { doc_id: string; name: string; version: string | null };
}

/** Who was mailed when the revision was published (publishing sends; owner 2026-11-15). `mail`: sent | failed | not_configured. */
export interface RevisionAlert {
  sent_at: string; subject: string; thread_id?: string | null; message_id?: string | null;
  recipients: Array<{ email: string; role: string; mail: string }>;
}

export interface Revision {
  number: string;
  date: string;
  author_email: string;
  summary: Bilingual;
  changes: Bilingual[];
  acknowledgements: Acknowledgement[];
  files?: { new: RevisionFileRow[]; superseded: RevisionFileRow[]; released: string[] };
  alert?: RevisionAlert;
}

/** The exact message the publish would send (nothing is sent or written by asking for it). */
export interface RevisionPreview {
  number: string; subject: string; body: string; link: string; will_send: boolean; mode?: 'digest' | 'urgent';
  /** `when`: a supplier limited to part categories gets his notice at the publish, or none when his parts are not touched */
  recipients: Array<{ email: string; role: string; when?: 'now' | 'daily' | 'not_his_parts' }>;
  files: { new: RevisionFileRow[]; superseded: RevisionFileRow[] };
}

export interface SupersedePair { old_doc_id: string; new_doc_id: string }

/** Which bilingual field a confirm/retry call addresses. */
export interface TranslationRef {
  entity: 'production' | 'part' | 'process' | 'thread' | 'proposal' | 'revision';
  entity_id: string;
  /** dotted path inside the entity, e.g. "name", "text", "changes.2" */
  field: string;
  /** message id inside a thread, when entity is "thread" */
  message_id?: string;
}

/** Everything a panel needs to know about who is looking at which production. */
/** One file of a part for the Tooling tab: a drawing (pdf / picture) or the STEP file (shown in 3-D at files/<id>/model.glb). */
export interface PartFile {
  file_id: string;
  name: string;
  kind: 'pdf' | 'image' | 'step';
}

export interface PartFiles {
  part_id: string;
  files: PartFile[];
}

export interface ProdCtx {
  die: string;
  config: string;
  role: CallerRole;
  email: string;
  uiLang: Lang;
  canEdit: boolean;
  /** may create / change orders and see prices: the owner, the admins and the members holding the right (lib: server flag `can_order_and_price`) */
  canOrder: boolean;
  /** the server's answer for the money view; absent (an older server) = by role */
  costView?: 'full' | 'purchase' | 'cost' | 'none';
  /** 'electronics' and 'assembly' productions have no motor CAD model: no per-part 3-D view */
  productType?: 'motor' | 'electronics' | 'assembly';
  /** 'tooling' = the separate tooling / fixtures order list next to the motor BOM (owner 2026-10-19); absent = the motor BOM */
  list?: 'tooling';
  reload: () => void;
}


/** One step of the assembly PROCESS (owner 2026-10-17). */
export interface AssemblyStep {
  id: string;
  n: number;
  title: Bilingual;
  kind: 'operation' | 'check';
  parts: string[];
  after: string[];
  /** the process sections of this step by id (empty = matched by title keywords) */
  sections?: string[];
  /** the step's own documents by id (a test drawing for a check step), shown with its parts' drawings */
  documents?: string[];
  note: Bilingual | null;
  parts_resolved?: Array<{ id: string; name: Bilingual }>;
}
export interface AssemblyProcessTemplate { id: string; title: Bilingual }
/** ``templates`` / ``default_template``: what an editor may start the process from (GET only, owner 2026-12-14) */
export interface AssemblyProcessView { default: boolean; steps: AssemblyStep[]; templates?: AssemblyProcessTemplate[]; default_template?: string }

/** GET /api/production/{die}/{config}/access - the answer behind a shared documents link. */
export type ProductionAccess =
  | { access: 'member'; role: MemberRole | 'admin' | 'viewer'; can_share: boolean; factory: boolean }
  | { access: 'none'; requested: boolean };

/** Part categories of the BOM (owner 2026-11-30): the list is data from the server (`GET categories`). */
export interface PartCategory { id: string; en: string; zh: string; colour: string; dxf: boolean }
export interface PartCategoryInfo { assembly?: boolean; category: string | null; proposed: string; reason: string | null; effective: string; source: 'manual' | 'proposal' | 'none'; coating_proposed: { en: string; zh: string } | null }
export interface CategoriesData { categories: PartCategory[]; parts: Record<string, PartCategoryInfo> }
/** The file set of one revision of a circuit board (owner 2026-12-25). */
export interface BoardWarning { key: string; code: string; file?: string; /** the designators a warning is about */ refs?: string }
/** What the bare board is made of and how it is assembled; every field is optional. */
export interface BoardParams { layers?: number; thickness_mm?: number; copper_oz?: number; inner_copper_oz?: number; finish?: string; colour?: string; sides?: string }
export interface BoardSetFile { file_id: string; name: string; role: string; sha256: string; variants: string[]; unchanged: boolean; stale: boolean }
export interface BoardSet { id: string; part_id: string; revision: string; assembly: boolean; params?: BoardParams; created_at: string; created_by: string; files: BoardSetFile[];
  /** one variant with an empty name when the board is assembled in one way only */ variants: Array<{ name: string; gerber: boolean; warnings: BoardWarning[]; /** the BOM and the placement file name the same parts: how many */ placed?: number }> }
/** a file a set can be made of: ``role`` and ``revision`` as its name suggests them; ``own`` false = it hangs on another part */
export interface BoardFile { file_id: string; name: string; role: string | null; revision: string | null; own: boolean; uploaded_at: string }
export interface BoardInfo { roles: string[]; sets: BoardSet[]; files: BoardFile[]; choices: { finish: string[]; colour: string[]; sides: string[] } }
export interface BoardQuestion { part_id: string; name: { en: string; zh: string }; reason: 'choose' | 'confirm' | 'no_set' | 'newer'; set: BoardSet | null }
export interface BoardAnswer { set_id: string; variant: string; confirmed: string[] }
export interface SupplierRec { id: string; name: string; roles: string[]; own?: boolean }
export interface SupplierForm { legal_name: string; local_name?: string; country?: string; city?: string; contact_person?: string; email?: string; phone?: string; role: 'supplier' | 'oem_producer' }
export type OrderStatus = 'draft' | 'ordered' | 'paid' | 'cancelled';
export interface OrderSummary { id: string; number: string; created_at: string; created_by: string; list: string; status: OrderStatus; supplier: { id: string | null; name: string };
  po: { company_id: string; doc_id: string; number: string } | null; motors: number; placed_at: string | null; placed_on: string | null; paid_on?: string | null;
  cancel_reason?: string | null; /** the number the shop gave this order on its own site */ shop_order?: { number: string; on: string; by: string; at: string }; lines: number; pieces: number; categories: Record<string, number>; files: number; has_package: boolean;
  /** only for who sees order prices (owner 2026-12-16): the order's total per currency and how many of its lines are priced */
  totals?: Record<string, number>; priced?: number }
export interface OrderLine { part_id: string; position: number; name: { en: string; zh: string }; category: string; qty_per_motor: number; motors: number; spares: number;
  /** ordered per ORDER: a fixed quantity that does not follow the motors (`qty_per_motor` is 0) */ per_order?: boolean;
  qty_computed: number; qty: number; qty_edited: boolean; received: number; production: { die: string; config: string };
  /** a circuit board: the recorded file set it is ordered from and what the person confirmed */ board?: { set_id: string; revision: string; variant: string; assembly: boolean; confirmed: string[]; params?: BoardParams };
  price?: { unit_price: number; currency: string; source: string; doc_id: string | null; by?: string; at?: string; history?: PriceChange[];
    /** a supplier quote (owner 2026-12-16): its break and date; "replaced" = what the line had before, shown until dismissed; "part_changed" = quoted before the part changed */
    offer_id?: string; qty_break?: number; quoted_at?: string; replaced?: { unit_price: number | null; currency: string | null; source: string; at?: string } | null; part_changed?: boolean;
    /** our quantity edit moved the line to another break of his submitted quote: waiting for his submit */ break_moved?: boolean } | null }
/** One recorded change of an order price (who, when, old -> new, where from, why). */
export interface PriceChange { at: string; by: string; old: { unit_price: number | null; currency: string | null } | null; new: { unit_price: number; currency: string }; source: string; reason: string }
export interface OrderAttachment { doc_id: string; kind: 'invoice' | 'payment_proof' | 'other'; name: string; at: string; by: string }
export interface NestingGroup { key: string; material: string; thickness_mm: number; width_mm: number; length_mm: number; gap_mm: number; utilisation: number; parts: number;
  files: { dxf: { name: string }; png: { name: string } } }
export interface NestingState { key?: string | null; status: 'queued' | 'running' | 'ready' | 'failed' | 'blocked'; groups: NestingGroup[]; held: Array<{ key: string; material: string; thickness_mm: number; reasons: string[] }>;
  blocked: Array<{ part_id: string; name: string; code: string; message: string }>; failed: Array<{ key: string; code: string; message: string; material?: string | null; thickness_mm?: number | null }>; error: { code: string; message: string } | null }
export interface NestingSettings { default_width_mm: number; sheet_width_mm: Record<string, number>; gap_mm: number; mirror: boolean }
export interface OrderDetail extends Omit<OrderSummary, 'lines' | 'pieces' | 'categories' | 'files' | 'has_package'> {
  lines: OrderLine[]; notes: string; supplier_note?: string; attachments: OrderAttachment[];
  /** the state of the positions, motors, manufacturer and notes; an edit sends it back and is refused when somebody saved in between */
  version?: string;
  /** earlier numbers of this order (an admin gave a draft a fresh global number, 2026-12-17); staff see "was PO-…" */
  number_was?: string[];
  /** the supplier's last submit of prices (owner 2026-12-16), and whether its mail reached our side */
  supplier_submit?: { at: string; by: string; changes: number; mail: string | null }; history: Array<{ status: string; at: string; by: string; reason?: string; quantities?: Array<{ part_id: string; old: number; new: number }> }>;
  /** a draft whose boards need an answer before it is placed (a newer set, a file replaced since) */ board_questions?: BoardQuestion[];
  payment_reference?: string; payment_proof?: string | null; cancelled_at?: string; totals?: Record<string, number>;
  nesting?: NestingState | null; nesting_settings?: NestingSettings }

/** What "Send to supplier" would send (``GET /orders/{id}/send/preview``): nothing has left yet. */
export interface OrderSendPreview {
  to: string | null; to_missing?: boolean; can_save_address?: boolean; cc: string[]; reply_to: string; subject: string; body: string;
  files: Array<{ name: string; bytes: number; kind: 'order_sheet' | 'package'; sha256?: string; contains?: string[] }>;
  mode: 'attachment' | 'link' | 'none'; limit_bytes: number; link_days: number;
  prices: { included: boolean; line_en: string; line_zh: string };
  previous_sends: Array<{ at: string; by: string; to: string; result: string; sha256: string | null; mode: string }>;
  disabled: string[]; can_send: boolean;
  /** what the window showed (lines, recipient, package): sent back with Send, refused when the order changed since */
  digest?: string;
}
/** The place window (owner 2026-12-16): the mail as Send shows it, the message of the order thread, who of the supplier reads it, and the digest to send back. */
export interface OrderPlacePreview {
  /** the message with the e-mail sentence (posted when the mail went out) and without it (no mail, or the mail failed) */
  mail: OrderSendPreview; message: { mail: { en: string; zh: string }; no_mail: { en: string; zh: string } }; readers: string[]; readers_missing: boolean; digest: string; disabled: string[]; can_place: boolean;
}
export interface OrderPlaceResult {
  order: OrderSummary; message: { thread_id: string; message_id: string; new_thread: boolean; mailed_text: boolean };
  mail: OrderSendRecord | { result: 'skipped' } | { result: 'failed'; code: string; message: string };
}
export interface OrderSendRecord { at: string; by: string; to: string; cc: string[]; subject: string; mode: string; result: 'sent' | 'failed' | 'not_configured'; sha256: string | null; files: string[] }

// ── supplier quotes (owner 2026-12-15, TASK_oem_category_scope_and_quotes PR B) ─────────────────────────────────────────────

export type QuoteState = 'not_quoted' | 'quoted' | 'expired';
export interface QuoteBreak { qty: number; unit_price: number }
export interface QuoteValues { breaks: QuoteBreak[]; currency: string; lead_time_days: number | null; moq: number | null; tooling_nre: number | null;
  valid_until: string | null; note: string }
/** A quotation file of one order read by the site agent (owner 2026-12-16): a proposal per order line; nothing is saved before his click. */
export interface QuoteImport { id: string; order_id: string; name: string; at: string; status: 'ready' | 'failed'; error?: string | null; quote_date?: string | null;
  lines: Array<{ part_id: string; values: QuoteValues | null; flags: Array<'review' | 'ambiguous' | 'unreadable'>; source_text: string }>; unmatched: string[];
  accepted?: { at: string; parts: string[] } | null; uploaded_by_us?: boolean }
/** Our side's list of the quotation files read for one order (owner 2026-12-16): who uploaded each, and what happens next after OUR upload. */
/** How it is known that a file was issued or confirmed. */
export interface OrderFileState { at: string | null; how: 'mail' | 'opened' | 'announced' | 'noted' | 'acknowledged' | 'agreed' | 'disagreed'; by?: string | null; note?: string }
export interface OrderFileRow { part_id: string; position: number; name: { en: string; zh: string }; kind: string; file_id: string; file: string; revision: string | null;
  issued: OrderFileState | null; confirmed: OrderFileState | null; refused: OrderFileState | null;
  /** only in the history */ set?: number; until?: string; replaced_by?: string | null; replaced_in?: string | null }
export interface OrderFileSet { no: number; from: string | null; until: string | null; revision: string | null }
export interface OrderFilesView { set: number; sets: OrderFileSet[]; active: OrderFileRow[]; history: OrderFileRow[];
  behind: Array<{ part_id: string; kind: string; old: string; new: string | null; revision: string }> }
export interface OrderQuotations { imports: Array<QuoteImport & { supplier?: string | null; uploaded_by?: string | null }>;
  next: 'supplier' | 'ours' | null; can_upload: boolean }
export interface MyQuote extends QuoteValues { id: string; part_id: string; file?: { file_id: string; name: string } | null; updated_at?: string; state: QuoteState }
export interface QuotePart { id: string; name: Bilingual | string; number?: string | null; revision?: string | null; material?: Bilingual | string | null;
  finish?: Bilingual | string | null; qty_per_motor: number | null; order_total: number | null }
export interface MyQuotes { currencies: string[]; order_quantity: number; parts: Array<QuotePart & { offer: MyQuote | null; state: QuoteState; from_order?: boolean }> }
/** A placed order of the supplier's own company as he reads it (owner 2026-12-16): every line with his quote state, no price of ours. */
export interface SupplierOrderLine { part_id: string; position: number; name: Bilingual; material: Bilingual; spec: Bilingual; coating: Bilingual; revision: string; qty: number; state: QuoteState;
  /** HIS numbers only (owner 2026-12-16): his price now for this line, why there is none, what he submitted last, and whether it waits for his submit */
  price_now?: { unit_price: number; currency: string; qty_break: number } | null; no_price?: 'no_quote' | 'expired' | 'below_break' | 'currency' | null;
  submitted?: { unit_price: number; currency: string; qty_break: number } | null; pending?: boolean }
export interface SupplierOrder { id: string; number: string; status: 'ordered' | 'paid'; placed_on?: string | null; motors?: number; supplier_note: string;
  lines: SupplierOrderLine[]; unpriced: number; pending?: number; submitted_at?: string | null }
export interface OurQuote extends MyQuote { supplier: string; created_by?: string; updated_by?: string }
export interface OurQuotes { prices: boolean; parts: Array<{ part_id: string; name: Bilingual | string; state: QuoteState; offers?: OurQuote[]; count?: number }>;
  log?: Array<{ at: string; by: string; action: string; offer_id: string; part_id: string }> }
export interface MyPartsProduction { die: string; config: string; title: Bilingual; order_quantity: number; current_revision: string;
  nda: { ok: boolean; message?: string | null };
  parts?: Array<QuotePart & { files: Array<{ file_id: string; name: string; kind?: string }>; state: QuoteState }>;
  orders?: Array<{ id: string; number: string; status: string; placed_on?: string | null; unpriced: number; pending?: number; submitted_at?: string | null; lines: number }> }

/** One order line on its own (owner 2026-12-15): what was ordered and the part's CURRENT drawing and STEP (one per kind). */
export interface OrderLineFiles {
  order_id: string; number: string; status: string; part_id: string; position: number; name: Bilingual; revision: string;
  qty_per_motor: number; motors: number; spares: number; qty: number;
  /** a circuit board lists the files of its set: the kind is their role (gerber, drill, bom ...) */
  files: Array<{ file_id: string; name: string; kind: string }>;
}
