// Pure helpers of the Production module (no React, no I/O): revision numbers, bilingual display, caller standing.
// Imported by __tests__/helpers.test.mjs (Node >= 22.18 strips the types).
import type {
  AssemblyNode, AssemblyStep, CertStatus, DocumentRec, AssemblyTree, Bilingual, BomRow, CallerRole, CostRow, CostSummary, CurrencyTotals, ExtraCost, Lang, Member, Part, PartFiles, Production, Revision, Thread, TranslationStatus,
} from './types';

// -- revisions --------------------------------------------------------------------------------------------------------

/** "1.10" -> [1, 10]; null when it is not "<major>.<minor>". */
export function parseRevision(rev: string | null | undefined): [number, number] | null {
  const m = /^\s*(\d+)\.(\d+)\s*$/.exec(rev ?? '');
  return m ? [Number(m[1]), Number(m[2])] : null;
}

/** Numeric order: "1.10" > "1.9". Unparseable numbers sort first. */
export function compareRevisions(a: string, b: string): number {
  const pa = parseRevision(a) ?? [-1, -1];
  const pb = parseRevision(b) ?? [-1, -1];
  return pa[0] - pb[0] || pa[1] - pb[1];
}

/** The number the next published revision gets: "1.1" -> "1.2"; nothing yet -> "1.0". */
export function nextRevision(current: string | null | undefined): string {
  const p = parseRevision(current);
  return p ? `${p[0]}.${p[1] + 1}` : '1.0';
}

/** Newest first. */
export const sortRevisions = (revs: readonly Revision[]): Revision[] =>
  [...revs].sort((a, b) => compareRevisions(b.number, a.number));

export const hasAcked = (rev: Revision, email: string): boolean =>
  rev.acknowledgements.some((a) => a.email.toLowerCase() === email.toLowerCase());

/** The account that published a revision wrote the change: it counts as acknowledged at publish time (owner 2026-11-30: the banner "read what changed and
 *  acknowledge it before you build" was shown to the owner on every tab of a production he had published himself). */
export const isPublisher = (rev: Revision, email: string): boolean =>
  !!rev.author_email && rev.author_email.toLowerCase() === (email || '').toLowerCase();

/** Revisions this account still has to acknowledge, oldest first (its own publications excluded). */
export const unackedRevisions = (revs: readonly Revision[], email: string): Revision[] =>
  sortRevisions(revs).reverse().filter((r) => !hasAcked(r, email) && !isPublisher(r, email));

// -- bilingual text -----------------------------------------------------------------------------------------------------

/** The interface language (i18next "zh-CN", "en", ...) as a content language. */
export const contentLang = (ui: string | null | undefined): Lang => ((ui ?? '').toLowerCase().startsWith('zh') ? 'zh' : 'en');

export const otherLang = (l: Lang): Lang => (l === 'en' ? 'zh' : 'en');

/** What a writer sends: only his own language filled; the server translates the other side. */
export function makeBilingual(text: string, srcLang: Lang): Bilingual {
  const status: Record<Lang, TranslationStatus> = { en: 'pending', zh: 'pending' };
  status[srcLang] = 'confirmed';
  return { en: srcLang === 'en' ? text : '', zh: srcLang === 'zh' ? text : '', src_lang: srcLang, status };
}

export const emptyBilingual = (lang: Lang = 'en'): Bilingual => makeBilingual('', lang);

export interface ShownText {
  text: string;
  lang: Lang;
  status: TranslationStatus;
  /** the shown side is a machine translation nobody has confirmed */
  machine: boolean;
  /** the translation of the reader's side has not arrived (provider failed / no key) */
  pending: boolean;
  /** the shown side is the author's original */
  isOriginal: boolean;
}

/** The text to show for the reader's language, or the author's original when `original` is set.
 *  A side that is still empty falls back to the original so a reader never sees a blank. */
export function displayText(b: Bilingual | null | undefined, ui: Lang, original = false): ShownText {
  if (!b) return { text: '', lang: ui, status: 'confirmed', machine: false, pending: false, isOriginal: true };
  const want: Lang = original ? b.src_lang : ui;
  const empty = want !== b.src_lang && !(b[want] ?? '').trim();
  const lang: Lang = empty ? b.src_lang : want;
  const status: TranslationStatus = lang === b.src_lang ? 'confirmed' : (b.status?.[lang] ?? 'pending');
  return {
    text: b[lang] ?? '', lang, status,
    machine: status === 'machine',
    pending: empty || status === 'pending',
    isOriginal: lang === b.src_lang,
  };
}

/** Does this bilingual object still hold a side nobody confirmed? */
export const needsConfirmation = (b: Bilingual | null | undefined): boolean =>
  !!b && (b.status.en !== 'confirmed' || b.status.zh !== 'confirmed');

// -- caller standing ------------------------------------------------------------------------------------------------------

export function callerRole(members: readonly Member[], email: string, isAdmin: boolean): CallerRole {
  const m = members.find((x) => x.email.toLowerCase() === email.toLowerCase());
  return m ? m.role : isAdmin ? 'admin' : null;
}

/** owner / engineer / admin edit parts, BOM, process, documents and decide proposals. */
export const canEditRole = (r: CallerRole): boolean => r === 'owner' || r === 'engineer' || r === 'admin';
/** oem and the editors may raise proposals and acknowledge revisions. */
export const canProposeRole = (r: CallerRole): boolean => r === 'oem' || canEditRole(r);
export const canAckRole = canProposeRole;

export const memberLabel = (m: Member): string => `${m.email} (${m.role})`;

export const productionKey = (p: { die: string; config: string }): string => `${p.die} / ${p.config}`;

/** OEM members without a signed NDA cannot open the production (the server answers 403 nda_required). */
export const oemWithoutNda = (p: Pick<Production, 'members' | 'members_without_nda'>): string[] =>
  (p.members_without_nda ?? []).filter((e) => p.members.some((m) => m.role === 'oem' && m.email.toLowerCase() === e.toLowerCase()));

// -- BOM ------------------------------------------------------------------------------------------------------------------

export const orderTotal = (qtyPerMotor: number, orderQuantity: number): number => {
  const q = Number.isFinite(qtyPerMotor) ? qtyPerMotor : 0;
  const n = Number.isFinite(orderQuantity) ? orderQuantity : 0;
  return Math.round(q * n * 1000) / 1000;
};

/** Change a row's per-motor quantity and keep its order total in step with the production's order quantity. */
export const withQty = (rows: readonly BomRow[], partId: string, qty: number, orderQuantity: number): BomRow[] =>
  rows.map((r) => (r.part_id !== partId ? r
    : r.per_order ? { ...r, fixed_qty: Math.max(1, qty), order_total: Math.max(1, qty) }          // a per-order row: the fixed quantity of the whole order
      : { ...r, qty_per_motor: qty, order_total: orderTotal(qty, orderQuantity) }));

/** Mark a row "per order" (its quantity is fixed for the whole order, not per motor) or take the mark off (back to 1 per motor). */
export const withPerOrder = (rows: readonly BomRow[], partId: string, on: boolean, orderQuantity: number): BomRow[] =>
  rows.map((r) => {
    if (r.part_id !== partId || !!r.per_order === on) return r;
    if (on) { const fixed = Math.max(1, r.order_total || 1); return { ...r, per_order: true, fixed_qty: fixed, qty_per_motor: 0, order_total: fixed }; }
    const { per_order: _p, fixed_qty: _f, ...rest } = r;
    return { ...rest, qty_per_motor: 1, order_total: orderTotal(1, orderQuantity) };
  });

/** Parts in BOM order first, then the rest. */
export function sortByBom<T extends { id: string }>(parts: readonly T[], rows: readonly BomRow[]): T[] {
  const idx = new Map(rows.map((r, i) => [r.part_id, i] as const));
  return [...parts].sort((a, b) => (idx.get(a.id) ?? 1e9) - (idx.get(b.id) ?? 1e9));
}

// -- Costs ----------------------------------------------------------------------------------------------------------------

/** The factory sees costs when they are shared, or when its member holds the orders and prices right (``canOrder``, the server's own answer); the owner / engineer / admin
 *  only with the right (a production still in `legacy` mode answers true for every engineer). */
export const canViewCosts = (role: CallerRole, shareWithOem = false, canOrder?: boolean): boolean =>
  ((role === 'owner' || role === 'engineer' || role === 'admin') && (canOrder ?? true)) || (role === 'oem' && (shareWithOem || canOrder === true));

export const canEditCosts = (role: CallerRole): boolean =>
  role === 'owner' || role === 'engineer' || role === 'admin';

/** Who types the prices (PUT /costs, /assembly-cost, /orders/{id}/prices): whoever holds the orders and prices right, the factory's named member included; the server asks for that right only. */
export const canEditPrices = (role: CallerRole, canEditRole: boolean, canOrder: boolean): boolean =>
  canOrder && ((canEditRole && canEditCosts(role)) || role === 'oem');

/** Our margin and selling price: never the factory's (even with costs shared) nor a project viewer's (owner 2026-11-02). */
export const canViewPrice = (role: CallerRole, costView?: string): boolean =>
  costView !== undefined ? costView === 'full' : (role === 'owner' || role === 'engineer' || role === 'admin');

// -- money ----------------------------------------------------------------------------------------------------------------

/** Currency of a price line that names none. */
export const DEFAULT_CURRENCY = 'CNY';
/** Currencies offered in the editing dropdown (a currency already stored on a line is always offered too). */
export const KNOWN_CURRENCIES: readonly string[] = ['CNY', 'USD', 'EUR'];
/** U+2009 THIN SPACE: the thousands separator in every locale (EN and zh-CN read the same). */
export const THIN_SPACE = ' ';

/** "1234.5" -> "1 234.50" (2 decimals, thin-space thousands, locale independent). Non-finite -> "—". */
export function formatAmount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const fixed = Math.abs(value).toFixed(2);
  const [int, frac] = fixed.split('.');
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, THIN_SPACE);
  const negative = value < 0 && Number(fixed) !== 0;
  return `${negative ? '-' : ''}${grouped}.${frac}`;
}

/** "325.00 CNY"; the amount alone ("—") when it is missing. */
export function formatMoney(value: number | null | undefined, currency?: string | null): string {
  const amount = formatAmount(value);
  if (amount === '—') return amount;
  return `${amount} ${currency || DEFAULT_CURRENCY}`;
}

/** Orders currency codes: the known ones first (CNY, USD, EUR), then the rest alphabetically. */
export function compareCurrencies(a: string, b: string): number {
  const ia = KNOWN_CURRENCIES.indexOf(a);
  const ib = KNOWN_CURRENCIES.indexOf(b);
  if (ia >= 0 || ib >= 0) return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * One amount per currency: "325.00 CNY" when only one currency is in use,
 * "CNY 1 234.00 · EUR 56.00" when they are mixed (never one summed number).
 */
export function formatCurrencyAmounts(items: ReadonlyArray<{ currency: string; amount: number }>): string {
  if (items.length === 0) return '—';
  if (items.length === 1) return formatMoney(items[0].amount, items[0].currency);
  return items.map((i) => `${i.currency} ${formatAmount(i.amount)}`).join(' · ');
}

/** Options for a currency dropdown: the known ones plus the line's own currency when it is something else. */
export function currencyOptions(current?: string | null): string[] {
  const list = [...KNOWN_CURRENCIES];
  if (current && !list.includes(current)) list.push(current);
  return list;
}

export function calcCostSummary(
  bomRows: readonly BomRow[],
  costRows: readonly CostRow[],
  extras: readonly ExtraCost[],
  marginPct = 0,
  orderQuantity = 0,
  assembly: { amount: number; currency?: string } | null = null,
  serviceIds: ReadonlySet<string> = new Set(),
): CostSummary {
  const qty = Math.max(0, Number.isFinite(orderQuantity) ? orderQuantity : 0);
  const margin = Math.max(0, Math.min(99.99, Number.isFinite(marginPct) ? marginPct : 0));
  const costMap = new Map(costRows.map((r) => [r.part_id, r]));

  // Amounts are summed per currency only: CNY and EUR are never added into one number.
  const parts = new Map<string, number>();
  const tooling = new Map<string, number>();          // the lines of `serviceIds`: tooling and set-up, no components
  const extra = new Map<string, number>();
  const asm = new Map<string, number>();
  if (assembly && Number.isFinite(assembly.amount) && assembly.amount > 0) asm.set(assembly.currency || DEFAULT_CURRENCY, assembly.amount);
  let missingPricesCount = 0;

  for (const br of bomRows) {
    const cr = costMap.get(br.part_id);
    const p = cr ? cr.unit_price : br.unit_price;
    if (p !== null && p !== undefined && Number.isFinite(p)) {
      const cur = (cr?.currency || br.currency || DEFAULT_CURRENCY);
      // a per-order line is the price of the whole order's quantity: per motor it is that over the motors (the line as it is when there is no order quantity)
      const into = serviceIds.has(br.part_id) ? tooling : parts;
      into.set(cur, (into.get(cur) ?? 0) + (br.per_order && qty > 0 ? p / qty : p));
    } else {
      missingPricesCount += 1;
    }
  }

  for (const e of extras) {
    const cur = e.currency || DEFAULT_CURRENCY;
    extra.set(cur, (extra.get(cur) ?? 0) + (Number.isFinite(e.amount) ? Math.max(0, e.amount) : 0));
  }

  const currencies = [...new Set([...parts.keys(), ...tooling.keys(), ...extra.keys(), ...asm.keys()])].sort(compareCurrencies);
  if (currencies.length === 0) currencies.push(DEFAULT_CURRENCY);

  const priceFactor = 1 - margin / 100;
  const round2 = (v: number) => Math.round(v * 100) / 100;
  const by_currency: CurrencyTotals[] = currencies.map((currency) => {
    const partsSubtotal = parts.get(currency) ?? 0;
    const toolingSubtotal = tooling.get(currency) ?? 0;
    const extraSubtotal = extra.get(currency) ?? 0;
    const assemblySubtotal = asm.get(currency) ?? 0;
    const costPerMotor = partsSubtotal + toolingSubtotal + extraSubtotal + assemblySubtotal;
    const pricePerMotor = priceFactor > 0 ? costPerMotor / priceFactor : costPerMotor;
    return {
      currency,
      parts_subtotal: round2(partsSubtotal),
      tooling_subtotal: round2(toolingSubtotal),
      extra_subtotal: round2(extraSubtotal),
      assembly_subtotal: round2(assemblySubtotal),
      cost_per_motor: round2(costPerMotor),
      price_per_motor: round2(pricePerMotor),
      order_parts_total: round2(partsSubtotal * qty),
      order_tooling_total: round2(toolingSubtotal * qty),
      order_extra_total: round2(extraSubtotal * qty),
      order_assembly_total: round2(assemblySubtotal * qty),
      order_cost_total: round2(costPerMotor * qty),
      order_price_total: round2(pricePerMotor * qty),
    };
  });

  const warnings: string[] = [];
  if (missingPricesCount > 0) {
    warnings.push(`${missingPricesCount} BOM item(s) have missing prices; parts subtotal is incomplete.`);
  }

  return {
    margin_pct: round2(margin),
    order_quantity: qty,
    by_currency,
    missing_prices_count: missingPricesCount,
    warnings,
  };
}

// -- API replies ------------------------------------------------------------------------------------------------------------

/** A list reply is either the array itself or an object that holds it under `key`. */
export function unwrapList<T>(j: unknown, key: string): T[] {
  if (Array.isArray(j)) return j as T[];
  const v = j && typeof j === 'object' ? (j as Record<string, unknown>)[key] : undefined;
  return Array.isArray(v) ? (v as T[]) : [];
}

/** The server's refusal as {code, message}: `detail` is a string or {code, message}. */
export function errorInfo(status: number, body: unknown): { code: string | null; message: string } {
  const b = (body && typeof body === 'object' ? body : {}) as Record<string, unknown>;
  const d = b.detail ?? b;
  if (typeof d === 'string') return { code: typeof b.code === 'string' ? b.code : null, message: d };
  const o = (d && typeof d === 'object' ? d : {}) as Record<string, unknown>;
  return {
    code: typeof o.code === 'string' ? o.code : null,
    message: typeof o.message === 'string' ? o.message : `HTTP ${status}`,
  };
}

/** Safe file name for a download. */
export const safeFileName = (name: string): string => name.replace(/[\\/:*?"<>|]+/g, '_').trim() || 'file';

/** Only a known production member or administrator can start the bundle request. */
export const canDownloadProductionDocuments = (role: CallerRole): boolean => role !== null && role !== 'viewer';

/** The sub-tabs a project viewer may open (owner 2026-11-02): documents, tests, discussion - never BOM, costs, parts, process. */
export const VIEWER_TABS = ['documents', 'tests', 'discussion'] as const;
// '3d' is NOT a viewer tab (owner 2026-11-25): a project viewer never saw the motor model in Production (no model row in Documents).

/** The caller's role in a production: the derived 'viewer' when the server answered through the project link. */
export function productionRole(prod: { members: readonly Member[]; access?: 'project' } | null, email: string, isAdmin: boolean): CallerRole {
  if (!prod) return null;
  return prod.access === 'project' ? 'viewer' : callerRole(prod.members, email, isAdmin);
}

/** Which of ``tabs`` the caller sees: a viewer only VIEWER_TABS; the tooling list only when it has rows or the caller edits it. */
export function visibleProductionTabs<T extends string>(tabs: readonly T[], role: CallerRole, toolingRows: number, canOrder = false): T[] {
  // the certification tab is for members only; a project viewer never gets it (it is not in VIEWER_TABS)
  if (role === 'viewer') return tabs.filter((id) => (VIEWER_TABS as readonly string[]).includes(id));
  // the Orders tab (owner 2026-11-30) is for the production's editors and for the factory's member who holds the orders right; every other factory member never sees it
  return tabs.filter((id) => (id !== 'tooling' || toolingRows > 0 || canEditRole(role)) && (id !== 'orders' || canEditRole(role) || (role === 'oem' && canOrder)));
}

/** Relative route shared by the production ZIP client and its contract tests. */
export const productionDocumentsZipPath = (die: string, config: string, lang: Lang): string =>
  `/api/production/${encodeURIComponent(die)}/${encodeURIComponent(config)}/documents.zip?lang=${lang}`;

/** Prefer the UTF-8 RFC 5987 name while retaining the ASCII filename fallback if decoding fails. */
export function productionZipFilename(disposition: string, fallbackName: string): string {
  const fallback = disposition.match(/filename\s*=\s*"?([^";]+)"?/i)?.[1] || fallbackName;
  const encoded = disposition.match(/filename\*\s*=\s*([^']*)'[^']*'([^;]+)/i);
  if (encoded && encoded[1].toLowerCase() === 'utf-8') {
    try { return safeFileName(decodeURIComponent(encoded[2].trim())); } catch { /* keep ASCII fallback */ }
  }
  return safeFileName(fallback);
}

export const productionZipErrorKey = (status: number | null): 'tooLarge' | 'access' | 'unavailable' | 'failed' =>
  status === 413 ? 'tooLarge' : status === 403 ? 'access' : status === 503 ? 'unavailable' : 'failed';

/** Process preview stays HTML; the download action asks the server for its PDF form. */
export const productionProcessDocumentPath = (die: string, config: string, lang: Lang, mode: 'view' | 'download'): string =>
  `/api/production/${encodeURIComponent(die)}/${encodeURIComponent(config)}/process_document?lang=${lang}${mode === 'download' ? '&download=true' : ''}`;

export const productionProcessDocumentFilename = (die: string, config: string, lang: Lang): string =>
  safeFileName(`${die}_${config}_process_${lang}.pdf`);

export const processDocumentErrorKey = (mode: 'view' | 'download', status: number | null): 'pdfTooLarge' | 'pdfUnavailable' | null =>
  mode !== 'download' ? null : status === 413 ? 'pdfTooLarge' : status === 503 ? 'pdfUnavailable' : null;

// -- Procurement & Timeline ------------------------------------------------------------------------------------------------

export const canEditProcurement = (role: CallerRole): boolean =>
  role === 'owner' || role === 'engineer' || role === 'admin' || role === 'oem';

export const canEditSchedule = (role: CallerRole): boolean =>
  role === 'owner' || role === 'engineer' || role === 'admin';

export const canEditScheduleOem = (role: CallerRole): boolean =>
  role === 'oem' || canEditSchedule(role);

export function getStatusColor(status: string | undefined): { bg: string; text: string; border: string } {
  switch (status) {
    case 'received':
      return { bg: 'rgba(16, 185, 129, 0.15)', text: '#10b981', border: 'rgba(16, 185, 129, 0.4)' };
    case 'partial':
      return { bg: 'rgba(59, 130, 246, 0.15)', text: '#3b82f6', border: 'rgba(59, 130, 246, 0.4)' };
    case 'late':
      return { bg: 'rgba(239, 68, 68, 0.15)', text: '#ef4444', border: 'rgba(239, 68, 68, 0.4)' };
    case 'at_risk':
      return { bg: 'rgba(245, 158, 11, 0.15)', text: '#f59e0b', border: 'rgba(245, 158, 11, 0.4)' };
    case 'confirmed':
      return { bg: 'rgba(139, 92, 246, 0.15)', text: '#8b5cf6', border: 'rgba(139, 92, 246, 0.4)' };
    case 'ordered':
      return { bg: 'rgba(6, 182, 212, 0.15)', text: '#06b6d4', border: 'rgba(6, 182, 212, 0.4)' };
    case 'partly_ordered':
    case 'to_order':
      return { bg: 'rgba(249, 115, 22, 0.15)', text: '#f97316', border: 'rgba(249, 115, 22, 0.4)' };
    case 'not_ordered':
    default:
      return { bg: 'rgba(107, 114, 128, 0.15)', text: '#9ca3af', border: 'rgba(107, 114, 128, 0.4)' };
  }
}

/** Number of days between two ISO dates (YYYY-MM-DD). */
export function daysBetween(d1: string, d2: string): number {
  if (!d1 || !d2) return 0;
  const t1 = new Date(d1).getTime();
  const t2 = new Date(d2).getTime();
  if (isNaN(t1) || isNaN(t2)) return 0;
  return Math.round((t2 - t1) / (1000 * 60 * 60 * 24));
}

/** Offset in px of a date relative to minDate. */
export function dateToPx(dateStr: string, minDate: string, pxPerDay: number): number {
  const d = daysBetween(minDate, dateStr);
  return Math.max(0, d * pxPerDay);
}

/** Width in px for a date span [start, end]. */
export function dateSpanToPx(startDate: string, endDate: string, pxPerDay: number): number {
  const d = Math.max(1, daysBetween(startDate, endDate) + 1);
  return d * pxPerDay;
}

/** Format YYYY-MM-DD to short display e.g. "Oct 12" / "10-12". */
export function formatShortDate(d: string | null | undefined): string {
  if (!d) return '—';
  const parts = d.split('-');
  if (parts.length === 3) {
    return `${parts[1]}-${parts[2]}`;
  }
  return d;
}

/** Compute procurement line status client-side matching the ERP priority order. */
export function computeClientProcurementStatus(line: {
  qty_ordered?: number | null;
  qty_needed?: number;
  qty_per_motor?: number;
  receipts?: Array<{ accepted: number; rejected: number; date: string }>;
  received_qty?: number;
  confirmed_on?: string | null;
  requested_on?: string | null;
  ordered_on?: string | null;
  need_by?: string | null;
  due_on?: string | null;
  lead_time_days?: number;
  today?: string;
}, orderQuantity = 1): string {
  const today = line.today ?? new Date().toISOString().slice(0, 10);
  const qtyNeeded = line.qty_ordered && line.qty_ordered > 0
    ? line.qty_ordered
    : (line.qty_needed ?? (line.qty_per_motor ?? 1) * orderQuantity);

  const receipts = line.receipts ?? [];
  const acceptedSum = receipts.reduce((sum, r) => sum + (Number(r.accepted) || 0), 0);
  const receivedQty = receipts.length > 0 ? acceptedSum : (Number(line.received_qty) || 0);

  const needBy = line.need_by || line.due_on;
  const leadTime = Number(line.lead_time_days) || 0;

  let orderBy: string | null = null;
  if (needBy) {
    const d = new Date(needBy);
    if (!isNaN(d.getTime())) {
      d.setDate(d.getDate() - leadTime);
      orderBy = d.toISOString().slice(0, 10);
    }
  }

  let expectedArrival: string | null = null;
  if (line.confirmed_on) {
    expectedArrival = line.confirmed_on;
  } else if (line.requested_on) {
    expectedArrival = line.requested_on;
  } else if (line.ordered_on && leadTime > 0) {   // 0 = no delivery time was given: the order date is not the arrival
    const d = new Date(line.ordered_on);
    if (!isNaN(d.getTime())) {
      d.setDate(d.getDate() + leadTime);
      expectedArrival = d.toISOString().slice(0, 10);
    }
  } else if (line.due_on || line.need_by) {
    expectedArrival = line.due_on || line.need_by || null;
  }

  const isFullyReceived = (qtyNeeded > 0 && receivedQty >= qtyNeeded) || (qtyNeeded === 0 && receivedQty > 0);
  const isPartiallyReceived = 0 < receivedQty && receivedQty < qtyNeeded;
  const isLate = Boolean(expectedArrival && expectedArrival < today && !isFullyReceived);
  const isAtRisk = Boolean(expectedArrival && needBy && expectedArrival > needBy && !isFullyReceived);
  const isToOrder = Boolean(!line.ordered_on && orderBy && today >= orderBy);

  if (isFullyReceived) return 'received';
  if (isPartiallyReceived) return 'partial';
  if (isLate) return 'late';
  if (isAtRisk) return 'at_risk';
  if (line.confirmed_on) return 'confirmed';
  if (line.ordered_on) return 'ordered';
  if (isToOrder) return 'to_order';
  return 'not_ordered';
}

// -- Assembly Tree & Roll-up ------------------------------------------------------------------------------------------------

export const DEFAULT_SUBASSEMBLY_PARTS: readonly Part[] = [
  {
    id: 'sub_stator',
    name: {
      en: 'Stator assembly',
      zh: '定子总成',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    kind: 'assembly',
    qty_per_motor: 1,
    material: '',
    spec: '',
    description: {
      en: 'Stator core, coils, insulation, rings and phase board',
      zh: '定子铁芯、线圈、绝缘、固定环与相板',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    drawing_files: [],
    optional_step: null,
    revision: '1.0',
    parent_id: 'motor',
  },
  {
    id: 'sub_rotor',
    name: {
      en: 'Rotor assembly',
      zh: '转子总成',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    kind: 'assembly',
    qty_per_motor: 1,
    material: '',
    spec: '',
    description: {
      en: 'Rotor core, magnets and shaft',
      zh: '转子铁芯、永磁体与电机轴',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    drawing_files: [],
    optional_step: null,
    revision: '1.0',
    parent_id: 'motor',
  },
  {
    id: 'sub_housing',
    name: {
      en: 'Housing',
      zh: '机壳与结构件',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    kind: 'assembly',
    qty_per_motor: 1,
    material: '',
    spec: '',
    description: {
      en: 'Holders, bearings, screws and propeller fix',
      zh: '端盖支架、轴承、螺钉与螺旋桨固定片',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    drawing_files: [],
    optional_step: null,
    revision: '1.0',
    parent_id: 'motor',
  },
];

export function matchDefaultParent(nameEn?: string, nameZh?: string): string {
  const en = (nameEn ?? '').trim().toLowerCase();
  const zh = (nameZh ?? '').trim();

  // Check housing first (to avoid "轴" matching "轴承")
  if (
    ['holder', 'bearing', 'screw', 'bolt', 'prop_fix', 'prop fix', 'housing'].some((k) => en.includes(k)) ||
    ['支架', '端盖', '轴承', '螺钉', '螺栓', '固定片', '机壳'].some((k) => zh.includes(k))
  ) {
    return 'sub_housing';
  }

  // Check rotor
  if (
    ['rotor core', 'magnet', 'shaft'].some((k) => en.includes(k)) ||
    ['转子', '磁钢', '磁体'].some((k) => zh.includes(k)) ||
    (zh.includes('轴') && !zh.includes('轴承'))
  ) {
    if (!en.includes('stator') && !zh.includes('定子')) {
      return 'sub_rotor';
    }
  }

  // Check stator
  if (
    ['stator core', 'coil', 'insulation', 'phase board', 'lead wire', 'varnish', 'epoxy'].some((k) => en.includes(k)) ||
    ['定子', '线圈', '绝缘', '相板', '引线', '浸漆', '环氧'].some((k) => zh.includes(k))
  ) {
    return 'sub_stator';
  }

  return 'sub_housing';
}

export function ensureDefaultAssemblyParts(parts: readonly Part[]): Part[] {
  if (!parts || parts.length === 0) return [];
  const hasAssemblies = parts.some((p) => p.kind === 'assembly');
  const hasParentIds = parts.some((p) => Boolean(p.parent_id));
  if (hasAssemblies || hasParentIds) return [...parts];

  const subMap = new Map(DEFAULT_SUBASSEMBLY_PARTS.map((s) => [s.id, { ...s }]));
  const updated = parts.map((p) => {
    const parent = matchDefaultParent(p.name?.en, p.name?.zh);
    return { ...p, parent_id: parent };
  });

  return [...subMap.values(), ...updated];
}

/** Costs per motor of every part and assembly.  A per-order line of `bomRows` counts with its price over the motors, as the summary does (`calcCostSummary`). */
export function calcAssemblyRollup(
  parts: readonly Part[],
  costRows: readonly CostRow[],
  bomRows: readonly BomRow[] = [],
  orderQuantity = 0,
): Map<string, number> {
  const perOrder = new Set(orderQuantity > 0 ? bomRows.filter((r) => r.per_order).map((r) => r.part_id) : []);
  const costMap = new Map(costRows.map((r) => [r.part_id, (Number(r.unit_price) || 0) / (perOrder.has(r.part_id) ? orderQuantity : 1)]));
  const rollup = new Map<string, number>();

  // Leaf costs
  for (const p of parts) {
    if (p.kind !== 'assembly') {
      if (costMap.has(p.id)) {
        rollup.set(p.id, costMap.get(p.id)!);
      }
    }
  }

  // Assembly nodes (parent -> children)
  const childrenMap = new Map<string, Part[]>();
  for (const p of parts) {
    if (p.parent_id) {
      const list = childrenMap.get(p.parent_id) ?? [];
      list.push(p);
      childrenMap.set(p.parent_id, list);
    }
  }

  for (let iter = 0; iter < 5; iter++) {
    let changed = false;
    for (const p of parts) {
      if (p.kind === 'assembly') {
        const children = childrenMap.get(p.id) ?? [];
        const sum = Math.round(children.reduce((acc, c) => acc + (rollup.get(c.id) ?? 0), 0) * 100) / 100;
        if (rollup.get(p.id) !== sum) {
          rollup.set(p.id, sum);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }

  // Motor total: an assembly inside another assembly is in that one's sum already
  const known = new Set(parts.map((p) => p.id));
  const motorChildren = parts.filter((p) => p.parent_id === 'motor' || (p.kind === 'assembly' && !known.has(p.parent_id ?? '')));
  const motorSum = Math.round(motorChildren.reduce((acc, c) => acc + (rollup.get(c.id) ?? 0), 0) * 100) / 100;
  rollup.set('motor', motorSum);

  return rollup;
}

/** Pieces of a part the order needs: a per-order line has one quantity for the whole order, any other line its quantity per motor times the motors. */
export const partOrderQty = (part: Pick<Part, 'qty_per_motor' | 'per_order' | 'fixed_qty'>, orderQuantity: number): number =>
  (part.per_order ? Math.max(1, part.fixed_qty ?? 1) : part.qty_per_motor * orderQuantity);

/** The quantity of the part form as it is sent: only when it was changed there, never for a per-order line (its quantity belongs to the table).  What is no
 *  number goes out as "no number", and the server refuses it with the reason. */
export const quantityPatch = (part: Pick<Part, 'qty_per_motor' | 'per_order'>, typed: string): { qty_per_motor?: number } =>
  (part.per_order || typed.trim() === String(part.qty_per_motor) ? {} : { qty_per_motor: Number(typed.trim()) });

export function buildAssemblyTree(
  parts: readonly Part[],
  costRows: readonly CostRow[] = [],
  orderQuantity = 1,
  bomRows: readonly BomRow[] = [],
): AssemblyTree {
  const structuredParts = ensureDefaultAssemblyParts(parts.filter((p) => !isServicePart(p)));
  const rollups = calcAssemblyRollup(structuredParts, costRows, bomRows, orderQuantity);

  const byParent = new Map<string, Part[]>();
  for (const p of structuredParts) {
    const pid = p.parent_id || 'motor';
    const list = byParent.get(pid) ?? [];
    list.push(p);
    byParent.set(pid, list);
  }

  const toAssemblyNode = (p: Part): AssemblyNode => {
    const unitPrice = rollups.has(p.id) ? rollups.get(p.id)! : null;
    const lineTotal = unitPrice !== null ? Math.round(unitPrice * orderQuantity * 100) / 100 : null;
    return {
      id: p.id,
      name: p.name,
      kind: p.kind,
      qty_per_motor: p.qty_per_motor,
      parent_id: p.parent_id,
      unit_price: unitPrice,
      line_total: lineTotal,
    };
  };

  const subAssemblies: Array<{ node: AssemblyNode; children: AssemblyNode[] }> = [];
  const directSubs = byParent.get('motor') ?? [];

  for (const sub of directSubs) {
    const subNode = toAssemblyNode(sub);
    const childrenParts = byParent.get(sub.id) ?? [];
    const childrenNodes = childrenParts.map(toAssemblyNode);
    subAssemblies.push({
      node: subNode,
      children: childrenNodes,
    });
  }

  return {
    id: 'motor',
    name: {
      en: 'Motor',
      zh: '电机整机',
      src_lang: 'en',
      status: { en: 'confirmed', zh: 'confirmed' },
    },
    sub_assemblies: subAssemblies,
  };
}

export function formatReceiptTime(val: string | null | undefined): string {
  if (!val) return '—';
  if (val.includes('T')) {
    const [d, t] = val.split('T');
    const timePart = t.slice(0, 5);
    return `${d} ${timePart}`;
  }
  return val;
}

// -- 3-D model of an assembly step ---------------------------------------------------------------------------------------

/** The CAD groups of the motor model (cad/fc_scripts/glb_writer.py families) that make one BOM part, by its canonical
 *  English name; a part without 3-D geometry (lead wire, insulation, packaging) has none. */
const PART_FAMILIES: Array<[string, string[]]> = [
  ['Stator core', ['Core']], ['Rotor core', ['Rotor']], ['Magnet', ['Magnets']], ['Coil-fixing ring', ['Ring_front', 'Ring_back']],
  ['Coil', ['Coils']], ['Shaft', ['Shaft']], ['Front holder', ['Holder_front']], ['Back holder', ['Holder_back']],
  ['Prop_fix', ['Prop_fix']], ['Bearing', ['Bearings_front', 'Bearings_back']], ['Socket head screw', ['Screws']],
  ['Phase board', ['PhaseBoard']],
];

export function partFamilies(nameEn: string): string[] {
  return PART_FAMILIES.find(([prefix]) => nameEn.startsWith(prefix))?.[1] ?? [];
}

/** The model groups a step shows (owner 2026-10-18): `own` = the families of the parts this step assembles, `context` =
 *  the families of the parts of every earlier step in the graph (its `after` ancestors) that this step does not add. */
export function stepModelFamilies(steps: readonly AssemblyStep[], stepId: string): { own: string[]; context: string[] } {
  const byId = new Map(steps.map((s) => [s.id, s] as const));
  const famsOf = (s: AssemblyStep): string[] => (s.parts_resolved ?? []).flatMap((p) => partFamilies(p.name.en || ''));
  const own = [...new Set(byId.has(stepId) ? famsOf(byId.get(stepId)!) : [])];
  const seen = new Set<string>([stepId]);
  const todo = [...(byId.get(stepId)?.after ?? [])];
  const earlier = new Set<string>();
  while (todo.length) {                                    // transitive `after`, cycle-safe
    const id = todo.pop()!;
    if (seen.has(id)) continue;
    seen.add(id);
    const s = byId.get(id);
    if (!s) continue;
    famsOf(s).forEach((f) => earlier.add(f));
    todo.push(...s.after);
  }
  return { own, context: [...earlier].filter((f) => !own.includes(f)) };
}

/** What the "3D" tab draws (owner 2026-11-25): the whole model, one part of it, or what one assembly step assembles.
 *  `only` = the families shown (null = everything), `highlight` = the ones that glow over faint earlier ones (null = no ghosting),
 *  `noParts` = a step with no parts at all (nothing to draw), `explode` = the viewer's start value.  An electronics production has
 *  no part families: always the full model.  A part with no family falls back to the full model. */
export interface ModelViewFamilies { only: string[] | null; highlight: string[] | null; noParts: boolean; explode: number; legend: 'own' | 'ghost' | 'upTo' | null }
export function modelViewFamilies(o: { electronics: boolean; steps: readonly AssemblyStep[]; stepId: string | null; part: { name: { en?: string } } | null }): ModelViewFamilies {
  const all: ModelViewFamilies = { only: null, highlight: null, noParts: false, explode: 0, legend: null };
  if (o.electronics) return all;
  if (o.part) {
    const fams = partFamilies(o.part.name.en || '');
    return fams.length ? { ...all, only: fams } : all;
  }
  if (o.stepId && o.steps.some((s) => s.id === o.stepId)) {
    const { own, context } = stepModelFamilies(o.steps, o.stepId);
    const shown = [...own, ...context];
    if (shown.length === 0) return { ...all, noParts: true };
    return { only: shown, highlight: own.length > 0 && context.length > 0 ? own : null, noParts: false, explode: 0.25,
      legend: own.length === 0 ? 'upTo' : context.length > 0 ? 'ghost' : 'own' };
  }
  return all;
}

/** The 3D tab's selection as a link item and back (owner 2026-11-25): `step.<id>` or `part.<id>`; null / anything else = the whole model. */
export function modelItemOf(sel: { stepId: string | null; partId: string | null }): string | null {
  return sel.partId ? `part.${sel.partId}` : sel.stepId ? `step.${sel.stepId}` : null;
}
export function modelSelectionOf(item: string | null | undefined): { stepId: string | null; partId: string | null } {
  const m = /^(step|part)\.(.+)$/.exec(item ?? '');
  return { stepId: m && m[1] === 'step' ? m[2] : null, partId: m && m[1] === 'part' ? m[2] : null };
}

/** The revision / date label of a built model, from /api/model3d/models `version` (template version, build time, parameter hash). */
export function modelRevisionLabel(v: { template?: string | null; built_at?: string | null; param_hash?: string } | null | undefined): { label: string; hash: string } {
  const day = (v?.built_at ?? '').slice(0, 10);
  // a built model's template version is a number ("1.2" -> "v1.2"); an installed one names its whole version ("Fusion CILN28 200 L65 v53"): no prefix then
  const label = [v?.template ? (/^\d/.test(v.template) ? `v${v.template}` : v.template) : '', day].filter(Boolean).join(' · ');
  return { label, hash: v?.param_hash ?? '' };
}

/** The Discussion threads that HAVE messages, for the strip above the thread (owner 2026-10-28: a part thread hidden in a
 *  36-part dropdown was invisible).  Unread first, then the newest last message first; `key` = '' for the general thread,
 *  else the part id (the Discussion selector's value). */
export interface ActiveThread { key: string; count: number; unread: number; last: string }
/** The key of a thread in the Discussion picker: its part id, ``order:<id>`` for the thread of a placed order (owner 2026-12-16), '' for General. */
export const threadKeyOf = (t: { part_id: string | null; order_id?: string | null }): string => (t.order_id ? `order:${t.order_id}` : t.part_id ?? '');

export function activeThreads(threads: readonly { part_id: string | null; order_id?: string | null; messages: readonly { created_at: string }[]; unread?: number }[]): ActiveThread[] {
  const out: ActiveThread[] = [];
  for (const th of threads) {
    if (!th.messages.length) continue;
    const last = th.messages.reduce((m, x) => (x.created_at > m ? x.created_at : m), '');
    out.push({ key: threadKeyOf(th), count: th.messages.length, unread: Math.max(0, th.unread ?? 0), last });
  }
  return out.sort((a, b) => (b.unread > 0 ? 1 : 0) - (a.unread > 0 ? 1 : 0) || b.last.localeCompare(a.last));
}

/** The thread the Discussion tab opens on: one with unread messages, else the newest active one, else the general thread. */
export const initialThreadKey = (threads: Parameters<typeof activeThreads>[0]): string => activeThreads(threads)[0]?.key ?? '';

/** The part threads the thread picker offers: every part for a member; for a project viewer (no parts list) only the threads it
 *  received, named by the part name the server attached. */
export function threadChoices(threads: readonly Thread[], parts: readonly Part[], viewer: boolean): { key: string; label: string }[] {
  if (!viewer) return parts.map((p) => ({ key: p.id, label: p.name.en || p.name.zh }));       // the order threads are listed apart (orderThreads)
  return threads.filter((t) => !!t.part_id).map((t) => ({ key: t.part_id as string, label: t.part_name?.en || t.part_name?.zh || (t.part_id as string) }));
}

/** The threads of placed orders the reader may see (the server lists only those), newest first: key ``order:<id>`` and the order number. */
export const orderThreads = (threads: readonly Thread[]): { key: string; number: string }[] =>
  threads.filter((t) => !!t.order_id).sort((a, b) => b.created_at.localeCompare(a.created_at))
    .map((t) => ({ key: threadKeyOf(t), number: t.order_number || (t.order_id as string).slice(-8) }));

// -- tooling files ------------------------------------------------------------------------------------------------------

/** A drawing's name without its extension, lower case, so "press_2026-11-06.pdf" and "press_2026-11-06.PNG" are one drawing. */
export const drawingStem = (name: string): string => name.replace(/\.[A-Za-z0-9]{1,5}$/, '').trim().toLowerCase();

/** The Tooling tab's file cards in the order of the tooling BOM: one entry per BOM row (a part listed twice once), with the server's files
 *  for it (empty when the server named none).  Rows the server answered for but the BOM does not list are not shown. */
export function toolingFileRows(rows: readonly Pick<BomRow, 'part_id'>[], data: readonly PartFiles[]): PartFiles[] {
  const byPart = new Map(data.map((d) => [d.part_id, d.files]));
  const seen = new Set<string>();
  const out: PartFiles[] = [];
  for (const r of rows) {
    if (seen.has(r.part_id)) continue;
    seen.add(r.part_id);
    out.push({ part_id: r.part_id, files: byPart.get(r.part_id) ?? [] });
  }
  return out;
}

/** Picture file extensions the page can show, and the lower-case extension of a file name. */
export const IMAGE_EXT = ['png', 'jpg', 'jpeg', 'webp', 'gif'];
export const extOf = (name: string): string => (name.split('.').pop() || '').toLowerCase();


/** Tab ids that no longer exist and where an old link / remembered tab goes instead (owner 2026-11-15: no Proposals tab). */
export const LEGACY_TABS: Readonly<Record<string, string>> = { proposals: 'discussion' };
export const legacyTab = (id: string): string => LEGACY_TABS[id] ?? id;

/** The "replaces" rows of the publish form as the request wants them: only complete pairs, an old file once, never a file replacing itself. */
export function supersedePairs(rows: ReadonlyArray<{ old: string; new: string }>): Array<{ old_doc_id: string; new_doc_id: string }> {
  const seen = new Set<string>();
  const out: Array<{ old_doc_id: string; new_doc_id: string }> = [];
  for (const r of rows) {
    if (!r.old || !r.new || r.old === r.new || seen.has(r.old)) continue;
    seen.add(r.old);
    out.push({ old_doc_id: r.old, new_doc_id: r.new });
  }
  return out;
}

/** Files that can still be replaced or can replace: not internal, not already superseded. */
export function replaceableDocs<T extends { internal?: boolean; status?: string; step_id?: string | null }>(docs: readonly T[]): T[] {
  return docs.filter((d) => !d.internal && d.status !== 'superseded' && !d.step_id);
}

/** The PDF drawings of a part that are CURRENT (owner 2026-11-30: opened inline under the BOM row): the part's own PDF drawings, never one of a
 *  document that is superseded (status, or a name that starts with "[superseded") or that a newer file replaced. */
export function currentPdfDrawings<D extends { file_id: string; name?: string; kind?: string }>(
  drawings: readonly D[], documents: readonly { file_id: string; name?: string; status?: string }[] = []): D[] {
  const old = new Set(documents.filter((d) => d.status === 'superseded' || /^\[superseded/i.test(d.name ?? '')).map((d) => d.file_id));
  return drawings.filter((d) => d.kind === 'pdf' && !(d as { stale?: boolean }).stale && !old.has(d.file_id) && !/^\[superseded/i.test(d.name ?? ''));
}

/** The file id of the part's own STEP when it is current (not the file of a superseded document), else null: only then the opened BOM row shows
 *  the part's own 3-D view.  No STEP, no viewer. */
export function currentPartStepId(part: { optional_step?: { file_id?: string; stale?: boolean } | null }, documents: readonly { file_id: string; name?: string; status?: string }[] = []): string | null {
  const id = part.optional_step?.file_id;
  if (!id || part.optional_step?.stale) return null;
  const old = documents.some((d) => d.file_id === id && (d.status === 'superseded' || /^\[superseded/i.test(d.name ?? '')));
  return old ? null : id;
}

/** The production file-name standard (owner 2026-12-02): ``<Part>_<Motor>_<kind>_<rev>.<ext>``, e.g. ``Rotor_holder1_CILN28_200_65_drawing_revC.pdf``.  ``Part`` is
 *  the BOM name (EN) with its spaces turned into underscores, ``Motor`` the short motor name likewise, ``kind`` one of the closed list below (with the extensions
 *  it may have), ``rev`` ``revA`` ... and absent on a bought part.  No date in the name. */
export const FILE_KINDS: Readonly<Record<string, readonly string[]>> = { '3d': ['step', 'stp'], drawing: ['pdf'], flat: ['dxf'], nesting: ['dxf', 'png'] };
const KIND_TAIL = /_(3d|drawing|flat|nesting)(?:_(rev[A-Za-z0-9]+))?$/;

export interface ParsedFileName { name: string; ext: string; base: string; kind: string | null; rev: string | null; head: string }

/** A file name split at its kind: ``head`` = everything before ``_<kind>[_<rev>]`` (part and motor), ``kind`` null when the name carries none. */
export function parseFileName(name: string): ParsedFileName {
  const file = (name || '').replace(/^.*[\\/]/, '');
  const dot = file.lastIndexOf('.');
  const ext = dot > 0 ? file.slice(dot + 1).toLowerCase() : '';
  const base = dot > 0 ? file.slice(0, dot) : file;
  const m = KIND_TAIL.exec(base);
  return { name: file, ext, base, kind: m ? m[1] : null, rev: m ? m[2] ?? null : null, head: m ? base.slice(0, m.index) : base };
}

export type NameIssueCode = 'part' | 'kind' | 'motor' | 'pair';
export interface NameIssue { code: NameIssueCode; files: string[] }

/** The files of one part the factory can see and the standard applies to: its own PDF drawings and STEP plus the documents tagged with it; internal, step
 *  pictures and superseded files are not checked, and a STEP whose name nobody knows is not either. */
function visibleFileNames(
  part: { id: string; drawing_files?: readonly { file_id: string; name?: string; kind?: string }[]; optional_step?: { file_id?: string; name?: string } | null },
  documents: readonly { file_id: string; name?: string; status?: string; part_id?: string | null; step_id?: string | null; internal?: boolean }[],
): string[] {
  const live = (n?: string, status?: string) => status !== 'superseded' && !/^\[superseded/i.test(n ?? '');
  const names = new Map<string, string>();
  const hidden = new Set(documents.filter((d) => d.internal).map((d) => d.file_id));
  for (const d of currentPdfDrawings(part.drawing_files ?? [], documents)) if (d.name && !hidden.has(d.file_id)) names.set(d.file_id, d.name);
  for (const d of documents) {
    if (d.part_id === part.id && !d.step_id && !d.internal && d.name && live(d.name, d.status)) names.set(d.file_id, d.name);
  }
  const own = part.optional_step;
  if (own?.file_id && !hidden.has(own.file_id) && currentPartStepId(part, documents)) {
    const n = own.name || documents.find((d) => d.file_id === own.file_id)?.name;
    if (n) names.set(own.file_id, n);
  }
  return [...new Set(names.values())];
}

/** Does this part's set of files keep the standard?  A warning only, nothing is renamed.  (a) the name starts with the BOM name of the part (spaces as
 *  underscores, letter for letter); (b) the kind in the name fits the extension; (c) the motor part is the same in every file of the part, and the PDF and the STEP
 *  agree on part + motor + revision (the kind left out of the comparison).  The motor name is never derived from the die: the middle part only has to agree. */
export function fileNameIssues(
  part: { id: string; name?: { en?: string }; drawing_files?: readonly { file_id: string; name?: string; kind?: string }[]; optional_step?: { file_id?: string; name?: string } | null },
  documents: readonly { file_id: string; name?: string; status?: string; part_id?: string | null; step_id?: string | null; internal?: boolean }[] = [],
): NameIssue[] {
  const files = visibleFileNames(part, documents).map(parseFileName);
  if (files.length === 0) return [];
  const token = (part.name?.en ?? '').trim().replace(/\s+/g, '_');
  const issues: NameIssue[] = [];
  const add = (code: NameIssueCode, list: ParsedFileName[]) => { if (list.length) issues.push({ code, files: list.map((f) => f.name) }); };
  const starts = (f: ParsedFileName) => f.head === token || f.head.startsWith(token + '_');
  if (token) add('part', files.filter((f) => !starts(f)));
  add('kind', files.filter((f) => f.kind === null || !FILE_KINDS[f.kind].includes(f.ext)));
  const motorOf = (f: ParsedFileName) => (token && f.kind !== null && starts(f) ? f.head.slice(token.length).replace(/^_/, '') : null);
  const motors = new Set(files.map(motorOf).filter((m): m is string => m !== null));
  if (motors.size > 1) add('motor', files.filter((f) => motorOf(f) !== null));
  const key = (f: ParsedFileName) => `${f.head}|${f.rev ?? ''}`;
  const pdf = files.filter((f) => f.ext === 'pdf'), step = files.filter((f) => f.ext === 'step' || f.ext === 'stp');
  if (pdf.length && step.length) {
    const pk = new Set(pdf.map(key)), sk = new Set(step.map(key));
    add('pair', [...pdf.filter((f) => !sk.has(key(f))), ...step.filter((f) => !pk.has(key(f)))]);
  }
  return issues;
}

/** Owner 2026-12-02: one drawing, one 3D model per part.  The current PDF drawings (the part's own plus the documents tagged with it as drawings: a document filed
 *  under another topic is "another document") and the current STEP files, when there is more than one of a kind.  Nothing is hidden by order or by kind; this
 *  only feeds a warning.  ``null`` = at most one of each. */
export function extraCurrentFiles(
  part: { id: string; drawing_files?: readonly { file_id: string; name?: string; kind?: string; stale?: boolean }[]; optional_step?: { file_id?: string; name?: string; stale?: boolean } | null },
  documents: readonly { file_id: string; name?: string; status?: string; part_id?: string | null; step_id?: string | null; internal?: boolean; topic?: string | null }[] = [],
): { drawings: string[]; models: string[] } | null {
  const drawings = new Map<string, string>();
  const models = new Map<string, string>();
  const live = (d: { name?: string; status?: string }) => d.status !== 'superseded' && !/^\[superseded/i.test(d.name ?? '');
  for (const d of currentPdfDrawings(part.drawing_files ?? [], documents)) drawings.set(d.file_id, d.name ?? d.file_id);
  for (const d of documents) {
    if (d.part_id !== part.id || d.step_id || d.internal || !live(d) || (d.topic && d.topic !== 'drawings')) continue;
    const e = extOf(d.name ?? '');
    if (e === 'pdf') drawings.set(d.file_id, d.name ?? d.file_id);
    else if (e === 'step' || e === 'stp') models.set(d.file_id, d.name ?? d.file_id);
  }
  const own = part.optional_step;
  if (own?.file_id && currentPartStepId(part, documents)) models.set(own.file_id, own.name || documents.find((d) => d.file_id === own.file_id)?.name || own.file_id);
  return drawings.size > 1 || models.size > 1
    ? { drawings: drawings.size > 1 ? [...drawings.values()] : [], models: models.size > 1 ? [...models.values()] : [] } : null;
}

/** Owner 2026-12-02: «Старые производства не меняем, только новый с новыми файлами».  The name checks speak only in a production where the standard is already in
 *  use: at least one file the factory can see (a current, non-internal document, a part's current drawing or STEP with a known name) ends in ``_3d`` / ``_drawing`` /
 *  ``_flat`` / ``_nesting`` (+ revision).  No such file: the production keeps its old names and the cards stay silent. */
export function standardApplied(
  parts: readonly { drawing_files?: readonly { name?: string; stale?: boolean }[]; optional_step?: { name?: string; stale?: boolean } | null }[],
  documents: readonly { name?: string; status?: string; internal?: boolean; archived?: boolean; step_id?: string | null }[] = [],
): boolean {
  const named = (n?: string) => !!n && parseFileName(n).kind !== null;
  if (documents.some((d) => !d.internal && !d.archived && !d.step_id && d.status !== 'superseded' && !/^\[superseded/i.test(d.name ?? '') && named(d.name))) return true;
  return parts.some((p) => (p.drawing_files ?? []).some((f) => !f.stale && named(f.name)) || (!!p.optional_step && !p.optional_step.stale && named(p.optional_step.name)));
}

/** What the part card warns about: the name checks and the "more than one current drawing / model" check - both only where the standard is applied. */
export function partFileWarnings(
  part: Parameters<typeof fileNameIssues>[0] & Parameters<typeof extraCurrentFiles>[0],
  allParts: Parameters<typeof standardApplied>[0],
  documents: Parameters<typeof fileNameIssues>[1] & Parameters<typeof extraCurrentFiles>[1] = [],
): { issues: NameIssue[]; extra: ReturnType<typeof extraCurrentFiles> } {
  if (!standardApplied([...allParts, part], documents)) return { issues: [], extra: null };
  return { issues: fileNameIssues(part, documents), extra: extraCurrentFiles(part, documents) };
}

/** The file name of the file a part's view draws (owner 2026-12-02: the title of the 3-D and drawing windows is the name of the STEP / PDF, not only the part's).
 *  The part as the server resolved it (``resolve_part_files``: its own link, else its current document) carries the name; a link with no name takes it from the
 *  document row of the same file; ``fallback`` (the part's name) when nobody knows it. */
export function viewFileTitle(
  fileId: string,
  part: { drawing_files?: readonly { file_id: string; name?: string }[]; optional_step?: { file_id?: string; name?: string } | null },
  documents: readonly { file_id: string; name?: string }[] = [],
  fallback = '',
): string {
  const own = part.optional_step?.file_id === fileId ? part.optional_step?.name : (part.drawing_files ?? []).find((f) => f.file_id === fileId)?.name;
  return own || documents.find((d) => d.file_id === fileId)?.name || fallback;
}

/** One line per recipient of a published alert: who, role and what happened to the mail. */
export function alertSummary(alert: { recipients: ReadonlyArray<{ mail: string }> } | undefined): { total: number; sent: number; failed: number; notConfigured: number } {
  const rec = alert?.recipients ?? [];
  return { total: rec.length, sent: rec.filter((r) => r.mail === 'sent').length, failed: rec.filter((r) => r.mail === 'failed').length,
    notConfigured: rec.filter((r) => r.mail === 'not_configured').length };
}


/** The question asked before a SUPERSEDED file is opened or downloaded (the server's sentence, then the question in both languages). */
export const supersededPrompt = (detail: string): string =>
  `${detail}\n\nOpen it anyway, only to look at it? / 仍要打开吗（仅供查看）？`;


// -- acknowledgement tracking (owner 2026-11-15) -------------------------------------------------------------------------------

/** Who must acknowledge: the factory (oem) members.  The owner and the engineers see the status but are not asked. */
export const REQUIRED_ACK_ROLES = ['oem'] as const;

export interface AckRow { email: string; role: string; required: boolean; ackedAt: string | null; waitingHours: number | null }

/** Every member with whether and when they acknowledged ``rev``; ``waitingHours`` counts from the alert (or the publication) for those who
 *  must acknowledge and have not yet. */
export function ackStatus(members: readonly Member[], rev: Revision, nowMs: number): AckRow[] {
  const acks = new Map(rev.acknowledgements.map((a) => [a.email.toLowerCase(), a.time]));
  const sinceStr = rev.alert?.sent_at ?? rev.date;
  const since = Date.parse(sinceStr);
  const order: Record<string, number> = { owner: 0, engineer: 1, oem: 2 };
  return [...members].sort((a, b) => (order[a.role] ?? 9) - (order[b.role] ?? 9) || a.email.localeCompare(b.email)).map((m) => {
    const at = acks.get(m.email.toLowerCase()) ?? null;
    const required = (REQUIRED_ACK_ROLES as readonly string[]).includes(m.role);
    return { email: m.email, role: m.role, required, ackedAt: at,
      waitingHours: required && !at && Number.isFinite(since) ? Math.max(0, Math.floor((nowMs - since) / 3_600_000)) : null };
  });
}

/** ``file_id -> revision number`` of every file a revision of THIS person's open list brings or retires (so the file can say "changed in
 *  revision X, not acknowledged" until the revision is acknowledged). */
export function unackedFiles(revs: readonly Revision[], email: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const r of unackedRevisions(revs, email)) {
    for (const f of r.files?.new ?? []) if (f.file_id && !(f.file_id in out)) out[f.file_id] = r.number;
    for (const f of r.files?.superseded ?? []) {
      if (f.file_id && !(f.file_id in out)) out[f.file_id] = r.number;
      if (f.replaced_by?.file_id && !(f.replaced_by.file_id in out)) out[f.replaced_by.file_id] = r.number;
    }
  }
  return out;
}


// -- certification documents (owner 2026-11-19) -------------------------------------------------------------------------

export const CERT_STATUSES: readonly CertStatus[] = ['draft', 'signed', 'evidence_received'];

/** A document filed in the Certification tab (`section: "certification"`); a row without `section` is a normal document. */
export const isCertificationDoc = (d: Pick<DocumentRec, 'section'>): boolean => d.section === 'certification';

/** The Documents tab lists everything except the certification documents (no duplicates). */
export const plainDocuments = (docs: readonly DocumentRec[]): DocumentRec[] => docs.filter((d) => !isCertificationDoc(d));

/** Certification documents grouped by their free-text label, groups in first-seen order alphabetically, the unlabelled group last;
 *  inside a group the newest upload first. */
export function certificationGroups(docs: readonly DocumentRec[]): { group: string; docs: DocumentRec[] }[] {
  const map = new Map<string, DocumentRec[]>();
  for (const d of docs) {
    if (!isCertificationDoc(d) || d.status === 'superseded') continue;
    const key = (d.group || '').trim();
    map.set(key, [...(map.get(key) ?? []), d]);
  }
  return [...map.entries()]
    .sort(([a], [b]) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)))
    .map(([group, list]) => ({ group, docs: list.sort((x, y) => y.uploaded_at.localeCompare(x.uploaded_at)) }));
}

// ── Discussion as a group chat (owner 2026-12-03) ────────────────────────────

type ChatMessage = { id: string; author_email: string; created_at: string; text: { en?: string; zh?: string; src_lang?: string }; system?: boolean; reply_to?: string; attachments?: readonly { file_id: string; name: string }[] };

/** The application's own notice (a published revision), not a person's message: flagged `system`, or - an older notice - its text. */
export function isSystemMessage(m: Pick<ChatMessage, 'system' | 'text'>): boolean {
  return m.system === true || /^Revision \S+ was published/i.test(m.text?.en ?? '');
}

export const isImageName = (name: string): boolean => /\.(png|jpe?g|gif|webp)$/i.test(name);

/** The name to show above a bubble (owner 2026-12-03): the name of the ACCOUNT (what the person typed at registration, or Google's profile name; the server
 *  answers it in `names`), else the address - the whole address for a reader who sees addresses anyway (`showAddress`), otherwise the part before the @ split into capitalised words.  The role is the member's role in the production. */
export function chatAuthor(
  email: string,
  members: readonly { email: string; role: string }[] = [],
  names: Readonly<Record<string, { name?: string }>> = {},
  showAddress = false,
): { name: string; role: string | null; named: boolean } {
  const low = email.toLowerCase();
  const set = (names[low]?.name ?? '').trim();
  const fallback = (email.split('@')[0] ?? '').split(/[._-]+/).filter(Boolean).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ') || email;
  return { name: set || (showAddress ? email : fallback), role: members.find((m) => m.email.toLowerCase() === low)?.role ?? null, named: !!set };
}

/** The local calendar day of a timestamp (the reader's time zone), `YYYY-MM-DD`. */
export function localDayKey(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export type ChatRow<M> = { kind: 'day'; key: string; at: string } | { kind: 'message'; message: M };

/** The messages oldest first with a day row before the first message of every local day. */
export function chatRows<M extends { id: string; created_at: string }>(messages: readonly M[]): ChatRow<M>[] {
  const sorted = [...messages].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const out: ChatRow<M>[] = [];
  let day = '';
  for (const m of sorted) {
    const k = localDayKey(m.created_at);
    if (k !== day) { day = k; out.push({ kind: 'day', key: k, at: m.created_at }); }
    out.push({ kind: 'message', message: m });
  }
  return out;
}

/** The first lines of the message a reply answers, in the reader's language (the original when that language is empty). */
export function replyQuote(m: Pick<ChatMessage, 'text'> | undefined, lang: 'en' | 'zh', maxLines = 2, maxChars = 140): string {
  if (!m) return '';
  const raw = (m.text?.[lang] || m.text?.en || m.text?.zh || '').trim();
  const lines = raw.split(/\r?\n/).filter((l) => l.trim()).slice(0, maxLines).join('\n');
  return lines.length > maxChars ? `${lines.slice(0, maxChars - 1).trimEnd()}…` : lines;
}

/** Enter sends, Shift+Enter breaks the line; never while an input method (Chinese, Japanese) is composing. */
export function enterSends(e: { key: string; shiftKey?: boolean; isComposing?: boolean; ctrlKey?: boolean; altKey?: boolean; metaKey?: boolean }): boolean {
  return e.key === 'Enter' && !e.shiftKey && !e.isComposing && !e.ctrlKey && !e.altKey && !e.metaKey;
}

/** The ids of the messages of all threads, to tell whether a poll brought something new. */
export function messageSignature(threads: readonly { id: string; messages: readonly { id: string; text?: unknown }[] }[]): string {
  return threads.map((t) => `${t.id}:${t.messages.length}:${t.messages[t.messages.length - 1]?.id ?? ''}:${JSON.stringify(t.messages[t.messages.length - 1]?.text ?? '').length}`).join('|');
}

// ── Remarks: states and answers nested under their remark (owner 2026-12-03) ─

/** The states, in ONE list (owner 2026-12-03: "accepted" dropped; removing another is a one-line change here and in the server's `remarks.STATES`).  The quick
 *  buttons and the colours follow it; a stored value outside it reads as open. */
export const REMARK_STATES = ['open', 'fixed', 'rejected', 'answered'] as const;
export type RemarkState = typeof REMARK_STATES[number];

type RemarkMessage = { id: string; created_at: string; reply_to?: string; system?: boolean; state?: string; text?: { en?: string } };

export const remarkState = (m: { state?: string }): RemarkState => ((REMARK_STATES as readonly string[]).includes(m.state ?? '') ? m.state as RemarkState : 'open');

/** fixed, rejected and answered remarks are finished: shown folded to one line until clicked. */
export const isClosedState = (s: RemarkState): boolean => s === 'fixed' || s === 'rejected' || s === 'answered';

export type ChatGroup<M> = { kind: 'remark'; remark: M; replies: M[] } | { kind: 'notice'; message: M };

/** The thread as remarks with their answers under them, oldest first.  A top-level person's message is a remark; every message that answers it (directly or an answer
 *  to an answer) and the system lines of its state changes go under it in time order; a top-level application notice stays alone; an answer whose original is
 *  missing is a remark of its own. */
export function groupRemarks<M extends RemarkMessage>(messages: readonly M[]): ChatGroup<M>[] {
  const sorted = [...messages].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const byId = new Map(sorted.map((m) => [m.id, m]));
  const rootOf = (m: M): M => { let cur = m; const seen = new Set<string>(); while (cur.reply_to && byId.has(cur.reply_to) && !seen.has(cur.id)) { seen.add(cur.id); cur = byId.get(cur.reply_to) as M; } return cur; };
  const groups = new Map<string, { kind: 'remark'; remark: M; replies: M[] }>();
  const out: ChatGroup<M>[] = [];
  for (const m of sorted) {
    const root = rootOf(m);
    if (root === m) {
      if (isSystemMessage({ system: m.system, text: { en: m.text?.en } })) { out.push({ kind: 'notice', message: m }); continue; }
      const g = { kind: 'remark' as const, remark: m, replies: [] as M[] };
      groups.set(m.id, g); out.push(g);
    } else if (isSystemMessage({ system: root.system, text: { en: root.text?.en } })) out.push({ kind: 'notice', message: m });
    else groups.get(root.id)?.replies.push(m);
  }
  return out;
}

/** Open remarks and all remarks of a thread (the counter "open N of M"). */
export function remarkCounts(messages: readonly RemarkMessage[]): { open: number; total: number } {
  const g = groupRemarks(messages).filter((x): x is { kind: 'remark'; remark: RemarkMessage; replies: RemarkMessage[] } => x.kind === 'remark');
  return { open: g.filter((x) => remarkState(x.remark) === 'open').length, total: g.length };
}

/** What the list shows of a group: hidden by the "only open" filter, folded to one line (finished, not opened by a click, nothing new in it), or complete. */
export function groupView(g: ChatGroup<RemarkMessage>, opts: { onlyOpen: boolean; expanded: ReadonlySet<string>; unread: ReadonlySet<string> }): 'hidden' | 'folded' | 'full' {
  if (g.kind === 'notice') return opts.onlyOpen ? 'hidden' : 'full';
  const st = remarkState(g.remark);
  if (opts.onlyOpen && isClosedState(st)) return 'hidden';
  if (!isClosedState(st) || opts.expanded.has(g.remark.id)) return 'full';
  return [g.remark, ...g.replies].some((m) => opts.unread.has(m.id)) ? 'full' : 'folded';
}

/** The states the caller may choose for a remark: editors any; the author of the remark only "open" (reopen), and only when it is not open now. */
export function allowedStates(opts: { editor: boolean; author: boolean; current: RemarkState }): RemarkState[] {
  if (opts.editor) return REMARK_STATES.filter((s) => s !== opts.current);
  return opts.author && opts.current !== 'open' ? ['open'] : [];
}

// ── Message numbers: #7, #7.2, links and mentions (owner 2026-12-03) ─────────

type NumberedMessage = { id: string; created_at: string; number?: number; reply_to?: string; system?: boolean; text?: { en?: string } };

/** The label of every message of one thread: a remark "7", its answers "7.1", "7.2" in order, a state line the label of its remark; an unnumbered remark and a
 *  notice have none. */
export function itemLabels(messages: readonly NumberedMessage[]): Map<string, string> {
  const out = new Map<string, string>();
  for (const g of groupRemarks(messages as NumberedMessage[])) {
    if (g.kind !== 'remark' || typeof g.remark.number !== 'number') continue;
    out.set(g.remark.id, String(g.remark.number));
    let i = 0;
    for (const r of g.replies) out.set(r.id, isSystemMessage({ system: r.system, text: { en: r.text?.en } }) ? String(g.remark.number) : `${g.remark.number}.${++i}`);
  }
  return out;
}

/** "7" -> {7}, "7.2" -> {7, 2}; anything else (a thread id of an older link) -> null. */
export function parseItem(raw: string | null | undefined): { number: number; reply?: number } | null {
  const m = /^(\d{1,6})(?:\.(\d{1,4}))?$/.exec(String(raw ?? ''));
  return m ? { number: Number(m[1]), ...(m[2] ? { reply: Number(m[2]) } : {}) } : null;
}

/** Where a label lives among the threads: the thread (its part id or ''), the message and its remark.  null when the reader's threads do not hold it. */
export function findItem(threads: readonly { id: string; part_id: string | null; order_id?: string | null; messages: readonly NumberedMessage[] }[], raw: string | null | undefined):
  { threadKey: string; messageId: string; rootId: string } | null {
  if (!parseItem(raw)) return null;
  for (const th of threads) {
    const labels = itemLabels(th.messages);
    for (const m of th.messages) {
      if (labels.get(m.id) !== raw || (m.system)) continue;
      let root: NumberedMessage = m; const byId = new Map(th.messages.map((x) => [x.id, x]));
      while (root.reply_to && byId.has(root.reply_to)) root = byId.get(root.reply_to) as NumberedMessage;
      return { threadKey: threadKeyOf(th), messageId: m.id, rootId: root.id };
    }
  }
  return null;
}

export type TextPiece = { text: string; ref?: string };

/** The text split at "#7" / "#7.2" mentions that name an existing item (`known` = the labels the reader can see); the rest stays plain.  A "#" glued to a
 *  word ("C#7", "&#7;") is not a mention. */
export function linkifyRefs(text: string, known: ReadonlySet<string>): TextPiece[] {
  const out: TextPiece[] = [];
  let last = 0;
  const re = /#(\d{1,6}(?:\.\d{1,4})?)(?![\w.]*\w)/g;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    const before = m.index > 0 ? text[m.index - 1] : ' ';
    if (/[\w&#]/.test(before) || !known.has(m[1])) continue;
    if (m.index > last) out.push({ text: text.slice(last, m.index) });
    out.push({ text: m[0], ref: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out.length ? out : [{ text }];
}

/** The part categories of the BOM in the order the server lists them (``categories.CATEGORIES``); a part with no stored category, or one that left the list, is `other`. */
export const BOM_GROUP_ORDER = ['cnc', 'lamination', 'magnet', 'coil', 'copper_plate', 'fr4_insulation', 'fastener', 'board', 'print3d', 'other', 'tooling_setup'] as const;

/** The categories that are services and work of the ORDER, not components (``categories.is_service`` on the server). */
const SERVICE_CATEGORIES: readonly string[] = ['tooling_setup'];
export const isServiceCategory = (id: string | null | undefined): boolean => !!id && SERVICE_CATEGORIES.includes(id);
export const isServicePart = (p: { category?: string | null } | null | undefined): boolean => isServiceCategory(p?.category);

/** The key of a part's kind under ``parts.kindValue``: a word stored before the server checked the value never shows as a raw key. */
export function kindLabelKey(kind: string | null | undefined): string {
  const k = kind === 'bought' ? 'purchased' : kind;
  return `parts.kindValue.${k && ['made', 'purchased', 'consumable', 'assembly'].includes(k) ? k : 'made'}`;
}

/** BOM rows grouped by the stored category of their part: groups in `BOM_GROUP_ORDER`, empty groups left out, the order inside a group as in the list.
 *  `index` is the row's place in the whole list, so the numbering on screen does not restart in each group. */
export function groupBomRows<R extends { part_id: string }>(rows: R[], categoryOfPart: (partId: string) => string | null | undefined): Array<{ id: string; items: Array<{ row: R; index: number }> }> {
  const known = new Set<string>(BOM_GROUP_ORDER);
  const by = new Map<string, Array<{ row: R; index: number }>>();
  rows.forEach((row, index) => {
    const c = categoryOfPart(row.part_id) ?? '';
    const id = known.has(c) ? c : 'other';
    if (!by.has(id)) by.set(id, []);
    by.get(id)!.push({ row, index });
  });
  return BOM_GROUP_ORDER.filter((id) => by.has(id)).map((id) => ({ id, items: by.get(id)! }));
}

/** The numbers of the BOM rows on screen, in the list's order: components 1, 2, 3 ..., services and work S1, S2 ... of their own (owner 2026-12-22), so a
 *  tooling line never carries on the component numbering. */
export function bomRowNumbers(rows: Array<{ part_id: string }>, serviceIds: Set<string>): string[] {
  let component = 0;
  let service = 0;
  return rows.map((r) => (serviceIds.has(r.part_id) ? `S${++service}` : String(++component)));
}

/** How a part's file link is labelled next to the drawing (owner 2026-12-04: one current file per kind): the key of ``parts.fileKind.*`` from the file's name kind
 *  and extension - ``nesting`` / ``flat`` / ``dxf`` for a cutting file, ``preview`` for a picture, ``drawing`` for a PDF, ``model`` for a STEP. */
export function fileKindLabelKey(name: string): 'drawing' | 'model' | 'nesting' | 'flat' | 'dxf' | 'preview' | 'other' {
  const { ext, kind } = parseFileName(name);
  if (ext === 'pdf') return 'drawing';
  if (ext === 'step' || ext === 'stp') return 'model';
  if (ext === 'dxf') return kind === 'nesting' || kind === 'flat' ? kind : 'dxf';
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'].includes(ext)) return 'preview';
  return 'other';
}

/** The change list of a model version against the previous one (``<motor>_changes.json``, written by production/install_model.py). */
export interface ModelChanges {
  from: string; to: string; changed: string[]; added: string[];
  changed_names: { name: string; count: number }[]; added_names: { name: string; count: number }[]; removed_names: { name: string; count: number }[];
  counts: { changed: number; added: number; removed: number; unchanged: number };
}

/** "FR4 disc ×4, Coil" - the names of a change list, a repeated solid counted once. */
export function changeNames(groups: readonly { name: string; count: number }[] | undefined): string {
  return (groups ?? []).map((g) => (g.count > 1 ? `${g.name} ×${g.count}` : g.name)).join(', ');
}

/** The nodes of the model to light up for a change list: the changed and the added solids (the removed ones are not in the new model). */
export function changedNodes(c: Pick<ModelChanges, 'changed' | 'added'> | null | undefined): string[] {
  return c ? [...c.changed, ...c.added] : [];
}

/** Where to scroll a container so that an element's top lands just under the sticky bar (owner 2026-12-05: the part card opened far below the BOM table and the click
 *  looked like nothing happened).  Positions are viewport coordinates (``getBoundingClientRect().top``); the result is the container's new ``scrollTop``, never negative. */
export function scrollTargetTop(elTop: number, containerTop: number, containerScrollTop: number, offset = 56): number {
  return Math.max(0, Math.round(elTop - containerTop + containerScrollTop - offset));
}

// -- the NDA gate -----------------------------------------------------------------------------------------------------

/** What the production's NDA gate offers (``/api/nda/mine`` -> lib/verification ``parseAccess``): ``loading`` until it is known, ``sign`` = no NDA yet (the
 *  button opens the online NDA), ``verification`` = signed and the check is not complete (where the person stands, never "sign" again),
 *  ``denied`` = an administrator closed the request (only that status; never "you signed the NDA" to someone who may not have). */
export type NdaGateKind = 'loading' | 'sign' | 'verification' | 'denied';
export function ndaGateKind(access: { state: string; nda_signed: boolean } | null | undefined): NdaGateKind {
  if (!access) return 'loading';
  if (access.state === 'denied') return 'denied';
  return access.nda_signed || access.state !== 'nda' ? 'verification' : 'sign';
}

// -- the production list --------------------------------------------------------------------------------------------

/** The name a production list row leads with (owner 2026-12-17): the motor designation as the motor page shows it, without its
 *  "Rev X" (the row's revision label shows that); the die / configuration keys stay as ``keys`` beside it.  No designation (an
 *  older server, electronics, not computable) = the keys themselves, and ``keys`` null. */
export function productionListName(p: { die: string; config: string; designation?: string | null }): { name: string; keys: string | null } {
  const keys = `${p.die} / ${p.config}`;
  const d = String(p.designation ?? '').replace(/\s+Rev\s+[A-Z]+$/, '').trim();
  return d ? { name: d, keys } : { name: keys, keys: null };
}
