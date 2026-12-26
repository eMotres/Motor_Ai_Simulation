// node --test — pure helpers of the Production module (revisions, bilingual display, caller standing, BOM, replies).
// Imports helpers.ts itself (Node >= 22.18 / 24; else skipped). No network.
import test from 'node:test';
import assert from 'node:assert/strict';

let H = null;
try { H = await import('../helpers.ts'); } catch { /* old Node */ }
const t = H ? test : test.skip;

const bi = (en, zh, src, st) => ({ en, zh, src_lang: src, status: st });

t('revision numbers: parse, increment, numeric order', () => {
  assert.deepEqual(H.parseRevision('1.10'), [1, 10]);
  assert.equal(H.parseRevision('1'), null);
  assert.equal(H.parseRevision(null), null);
  assert.equal(H.nextRevision('1.1'), '1.2');
  assert.equal(H.nextRevision('1.9'), '1.10');
  assert.equal(H.nextRevision('2.0'), '2.1');
  assert.equal(H.nextRevision(''), '1.0');
  assert.ok(H.compareRevisions('1.10', '1.9') > 0);
  assert.ok(H.compareRevisions('1.0', '2.0') < 0);
  const revs = ['1.1', '1.10', '1.2'].map((number) => ({ number, acknowledgements: [] }));
  assert.deepEqual(H.sortRevisions(revs).map((r) => r.number), ['1.10', '1.2', '1.1']);
});

t('unacknowledged revisions of one account, oldest first, e-mail case ignored', () => {
  const revs = [
    { number: '1.1', acknowledgements: [{ email: 'A@B.com', time: 'x' }] },
    { number: '1.2', acknowledgements: [] },
    { number: '1.3', acknowledgements: [{ email: 'c@d.com', time: 'x' }] },
  ];
  assert.deepEqual(H.unackedRevisions(revs, 'a@b.com').map((r) => r.number), ['1.2', '1.3']);
  assert.equal(H.hasAcked(revs[0], 'a@b.com'), true);
});

t('the account that published a revision counts as having acknowledged it (no banner for the publisher)', () => {
  const revs = [
    { number: '1.1', author_email: 'Owner@x.com', acknowledgements: [] },
    { number: '1.2', author_email: 'owner@x.com', acknowledgements: [] },
    { number: '1.3', author_email: 'other@x.com', acknowledgements: [] },
  ];
  assert.deepEqual(H.unackedRevisions(revs, 'owner@x.com').map((r) => r.number), ['1.3']);       // the owner published 1.1 and 1.2
  assert.deepEqual(H.unackedRevisions(revs, 'factory@x.com').map((r) => r.number), ['1.1', '1.2', '1.3']);   // the people who build still have all three
  assert.deepEqual(H.unackedRevisions([{ number: '1.1', acknowledgements: [] }], 'a@b.com').map((r) => r.number), ['1.1']);   // no author recorded: nothing is assumed
});

t('costs are seen with the orders and prices right, never by the role alone (the factory only when shared)', () => {
  assert.equal(H.canViewCosts('engineer', false, true), true);
  assert.equal(H.canViewCosts('engineer', false, false), false);                 // an engineer of an `explicit` production without the right
  assert.equal(H.canViewCosts('owner', false, true), true);
  assert.equal(H.canViewCosts('admin', false, false), false);                    // the server answers true for an admin; the flag is what counts
  assert.equal(H.canViewCosts('engineer'), true);                                // an older server that sends no flag: as before
  assert.equal(H.canViewCosts('oem', true, false), true);
  assert.equal(H.canViewCosts('oem', false, true), true);
});

t('content language follows the interface language', () => {
  assert.equal(H.contentLang('zh-CN'), 'zh');
  assert.equal(H.contentLang('en'), 'en');
  assert.equal(H.contentLang(undefined), 'en');
  assert.equal(H.otherLang('zh'), 'en');
});

t('makeBilingual fills only the author side; the other side is pending', () => {
  const b = H.makeBilingual('Shaft', 'en');
  assert.deepEqual(b, { en: 'Shaft', zh: '', src_lang: 'en', status: { en: 'confirmed', zh: 'pending' } });
  assert.equal(H.needsConfirmation(b), true);
  assert.equal(H.needsConfirmation(bi('a', '甲', 'en', { en: 'confirmed', zh: 'confirmed' })), false);
});

t('displayText: reader language, machine badge, original toggle, pending fallback', () => {
  const b = bi('Shaft', '轴', 'zh', { en: 'machine', zh: 'confirmed' });
  const en = H.displayText(b, 'en');
  assert.equal(en.text, 'Shaft'); assert.equal(en.machine, true); assert.equal(en.isOriginal, false);
  const zh = H.displayText(b, 'zh');
  assert.equal(zh.text, '轴'); assert.equal(zh.machine, false); assert.equal(zh.isOriginal, true);
  const orig = H.displayText(b, 'en', true);
  assert.equal(orig.text, '轴'); assert.equal(orig.machine, false);
  // translation never arrived: the reader sees the original and a pending flag
  const p = H.displayText(bi('', '轴', 'zh', { en: 'pending', zh: 'confirmed' }), 'en');
  assert.equal(p.text, '轴'); assert.equal(p.pending, true); assert.equal(p.lang, 'zh');
  // confirmed translation: no badge
  const c = H.displayText(bi('Shaft', '轴', 'zh', { en: 'confirmed', zh: 'confirmed' }), 'en');
  assert.equal(c.machine, false); assert.equal(c.pending, false);
  assert.equal(H.displayText(null, 'en').text, '');
});

t('caller standing and what each role may do', () => {
  const members = [{ email: 'o@x.com', role: 'owner' }, { email: 'p@x.com', role: 'oem' }];
  assert.equal(H.callerRole(members, 'O@x.com', false), 'owner');
  assert.equal(H.callerRole(members, 'p@x.com', false), 'oem');
  assert.equal(H.callerRole(members, 'z@x.com', true), 'admin');
  assert.equal(H.callerRole(members, 'z@x.com', false), null);
  assert.equal(H.canEditRole('owner'), true);
  assert.equal(H.canEditRole('engineer'), true);
  assert.equal(H.canEditRole('admin'), true);
  assert.equal(H.canEditRole('oem'), false);
  assert.equal(H.canEditRole(null), false);
  assert.equal(H.canProposeRole('oem'), true);
  assert.equal(H.canProposeRole(null), false);
  assert.equal(H.canAckRole('oem'), true);
});

t('ZIP download visibility and route follow member role and selected language', () => {
  for (const role of ['owner', 'engineer', 'oem', 'admin']) assert.equal(H.canDownloadProductionDocuments(role), true);
  assert.equal(H.canDownloadProductionDocuments(null), false);
  assert.equal(H.productionDocumentsZipPath('L12/alpha', '40%', 'zh'), '/api/production/L12%2Falpha/40%25/documents.zip?lang=zh');
  assert.equal(H.productionDocumentsZipPath('L12', '40', 'en'), '/api/production/L12/40/documents.zip?lang=en');
});

t('ZIP filename prefers decoded RFC 5987 UTF-8 revision name and falls back safely', () => {
  assert.equal(H.productionZipFilename(
    `attachment; filename="L12_rev1.2_documents.zip"; filename*=UTF-8''L12_%E8%BD%B4_rev1.2_documents.zip`,
    'fallback.zip',
  ), 'L12_\u8f74_rev1.2_documents.zip');
  assert.equal(H.productionZipFilename(
    `attachment; filename="L12_rev1.2_documents.zip"; filename*=UTF-8''%E0%A4%A`,
    'fallback.zip',
  ), 'L12_rev1.2_documents.zip');
  assert.equal(H.productionZipFilename('attachment', 'fallback.zip'), 'fallback.zip');
});

t('ZIP error status maps to a localized UI message key', () => {
  assert.equal(H.productionZipErrorKey(413), 'tooLarge');
  assert.equal(H.productionZipErrorKey(403), 'access');
  assert.equal(H.productionZipErrorKey(503), 'unavailable');
  assert.equal(H.productionZipErrorKey(500), 'failed');
  assert.equal(H.productionZipErrorKey(null), 'failed');
});

t('process document view stays HTML while download requests and names a PDF', () => {
  assert.equal(H.productionProcessDocumentPath('L12', '40', 'en', 'view'),
    '/api/production/L12/40/process_document?lang=en');
  assert.equal(H.productionProcessDocumentPath('L12', '40', 'zh', 'download'),
    '/api/production/L12/40/process_document?lang=zh&download=true');
  assert.equal(H.productionProcessDocumentFilename('L12', '40', 'zh'), 'L12_40_process_zh.pdf');
  assert.equal(H.processDocumentErrorKey('download', 503), 'pdfUnavailable');
  assert.equal(H.processDocumentErrorKey('download', 413), 'pdfTooLarge');
  assert.equal(H.processDocumentErrorKey('view', 503), null);
  assert.equal(H.processDocumentErrorKey('view', 413), null);
  assert.equal(H.processDocumentErrorKey('download', 500), null);
});

t('OEM members without a signed NDA are flagged; other roles are not', () => {
  const p = {
    members: [{ email: 'p@x.com', role: 'oem' }, { email: 'e@x.com', role: 'engineer' }],
    members_without_nda: ['P@x.com', 'e@x.com', 'ghost@x.com'],
  };
  assert.deepEqual(H.oemWithoutNda(p), ['P@x.com']);
  assert.deepEqual(H.oemWithoutNda({ members: p.members }), []);
  assert.equal(H.memberLabel(p.members[0]), 'p@x.com (oem)');
  assert.equal(H.productionKey({ die: 'CIANO14 40 new', config: 'L12' }), 'CIANO14 40 new / L12');
});

t('BOM: order total follows the per-motor quantity and the order quantity', () => {
  assert.equal(H.orderTotal(2, 100), 200);
  assert.equal(H.orderTotal(0.5, 3), 1.5);
  assert.equal(H.orderTotal(NaN, 100), 0);
  const rows = [{ part_id: 'a', qty_per_motor: 1, order_total: 100 }, { part_id: 'b', qty_per_motor: 2, order_total: 200 }];
  const out = H.withQty(rows, 'b', 3, 100);
  assert.deepEqual(out[1], { part_id: 'b', qty_per_motor: 3, order_total: 300 });
  assert.deepEqual(out[0], rows[0]);
  assert.equal(rows[1].qty_per_motor, 2);   // the input is not mutated
  assert.deepEqual(H.sortByBom([{ id: 'c' }, { id: 'b' }, { id: 'a' }], rows).map((p) => p.id), ['a', 'b', 'c']);
});

t('list replies: array or keyed object; errors: string or {code, message} detail', () => {
  assert.deepEqual(H.unwrapList([1, 2], 'parts'), [1, 2]);
  assert.deepEqual(H.unwrapList({ parts: [3] }, 'parts'), [3]);
  assert.deepEqual(H.unwrapList({ other: [3] }, 'parts'), []);
  assert.deepEqual(H.unwrapList(null, 'parts'), []);
  assert.deepEqual(H.errorInfo(403, { detail: { code: 'nda_required', message: 'Sign the NDA' } }), { code: 'nda_required', message: 'Sign the NDA' });
  assert.deepEqual(H.errorInfo(404, { detail: 'Not found' }), { code: null, message: 'Not found' });
  assert.deepEqual(H.errorInfo(500, null), { code: null, message: 'HTTP 500' });
  assert.equal(H.safeFileName('a/b:c.pdf'), 'a_b_c.pdf');
  assert.equal(H.safeFileName('///'), '_');
});

t('costs: permissions and summary calculation including margin and warnings', () => {
  assert.equal(H.canViewCosts('owner'), true);
  assert.equal(H.canViewCosts('engineer'), true);
  assert.equal(H.canViewCosts('admin'), true);
  assert.equal(H.canViewCosts('oem', false), false);
  assert.equal(H.canViewCosts('oem', true), true);
  assert.equal(H.canViewCosts(null), false);

  assert.equal(H.canEditCosts('owner'), true);
  assert.equal(H.canEditCosts('engineer'), true);
  assert.equal(H.canEditCosts('admin'), true);
  assert.equal(H.canEditCosts('oem'), false);

  // prices: the right decides, the factory's named member included; an engineer without it and a viewer never
  assert.equal(H.canEditPrices('oem', false, true), true);
  assert.equal(H.canEditPrices('oem', false, false), false);
  assert.equal(H.canEditPrices('owner', true, true), true);
  assert.equal(H.canEditPrices('engineer', true, false), false);
  assert.equal(H.canEditPrices('viewer', false, true), false);

  // margin and selling price: never the factory's, even with costs shared, nor a project viewer's
  assert.equal(H.canViewPrice('owner'), true);
  assert.equal(H.canViewPrice('engineer'), true);
  assert.equal(H.canViewPrice('admin'), true);
  assert.equal(H.canViewPrice('oem'), false);
  assert.equal(H.canViewPrice('viewer'), false);
  assert.equal(H.canViewPrice(null), false);

  const bom = [
    { part_id: 'p1', qty_per_motor: 1, order_total: 10, unit_price: 100 },
    { part_id: 'p2', qty_per_motor: 2, order_total: 20, unit_price: 50 },
    { part_id: 'p3', qty_per_motor: 1, order_total: 10, unit_price: null },
  ];
  const extras = [
    { id: 'e1', name: { en: 'Packaging', zh: '包装', src_lang: 'en', status: { en: 'confirmed', zh: 'confirmed' } }, amount: 20 },
  ];
  const summary = H.calcCostSummary(bom, [], extras, 20, 10);
  assert.equal(summary.by_currency.length, 1);
  const c = summary.by_currency[0];
  assert.equal(c.currency, 'CNY');
  // parts subtotal = 100 + 50 = 150
  assert.equal(c.parts_subtotal, 150);
  assert.equal(c.extra_subtotal, 20);
  assert.equal(c.cost_per_motor, 170);
  // price = 170 / (1 - 0.20) = 170 / 0.8 = 212.5
  assert.equal(c.price_per_motor, 212.5);
  assert.equal(c.order_parts_total, 1500);
  assert.equal(c.order_extra_total, 200);
  assert.equal(c.order_cost_total, 1700);
  assert.equal(c.order_price_total, 2125);
  assert.equal(summary.missing_prices_count, 1);
  assert.equal(summary.warnings.length, 1);
});

t('formatAmount: 2 decimals, thin-space thousands, the same in every locale', () => {
  const T = ' ';
  assert.equal(H.formatAmount(325), '325.00');
  assert.equal(H.formatAmount(3.25), '3.25');
  assert.equal(H.formatAmount(1234), `1${T}234.00`);
  assert.equal(H.formatAmount(1234567.891), `1${T}234${T}567.89`);
  assert.equal(H.formatAmount(999.999), `1${T}000.00`);
  assert.equal(H.formatAmount(0), '0.00');
  assert.equal(H.formatAmount(-1234.5), `-1${T}234.50`);
  assert.equal(H.formatAmount(-0.001), '0.00');
  assert.equal(H.formatAmount(null), '—');
  assert.equal(H.formatAmount(undefined), '—');
  assert.equal(H.formatAmount(NaN), '—');
});

t('formatMoney / formatCurrencyAmounts: the currency code travels with the amount', () => {
  const T = ' ';
  const N = ' ';
  assert.equal(H.formatMoney(325, 'CNY'), `325.00${N}CNY`);
  assert.equal(H.formatMoney(325), `325.00${N}CNY`); // default currency
  assert.equal(H.formatMoney(12.5, 'EUR'), `12.50${N}EUR`);
  assert.equal(H.formatMoney(null, 'EUR'), '—');
  assert.equal(H.formatCurrencyAmounts([]), '—');
  assert.equal(H.formatCurrencyAmounts([{ currency: 'USD', amount: 1234 }]), `1${T}234.00${N}USD`);
  assert.equal(
    H.formatCurrencyAmounts([{ currency: 'CNY', amount: 1234 }, { currency: 'EUR', amount: 56 }]),
    `CNY${N}1${T}234.00 · EUR${N}56.00`,
  );
  assert.deepEqual(H.currencyOptions('USD'), ['CNY', 'USD', 'EUR']);
  assert.deepEqual(H.currencyOptions('JPY'), ['CNY', 'USD', 'EUR', 'JPY']);
  assert.deepEqual(H.currencyOptions(), ['CNY', 'USD', 'EUR']);
});

t('calcCostSummary: mixed currencies give one subtotal per currency, never one summed number', () => {
  const bom = [
    { part_id: 'a', qty_per_motor: 1, order_total: 100, unit_price: 3.25 },
    { part_id: 'b', qty_per_motor: 1, order_total: 100, unit_price: 10 },
    { part_id: 'c', qty_per_motor: 1, order_total: 100, unit_price: 5 },
    { part_id: 'd', qty_per_motor: 1, order_total: 100, unit_price: null },
  ];
  const costs = [
    { part_id: 'a', unit_price: 3.25, currency: 'CNY', note: null },
    { part_id: 'b', unit_price: 10, currency: 'EUR', note: null },
    { part_id: 'c', unit_price: 5, currency: 'CNY', note: null },
  ];
  const extras = [
    { id: 'e1', name: { en: 'Pack', zh: '包装', src_lang: 'en', status: { en: 'confirmed', zh: 'confirmed' } }, amount: 4, currency: 'EUR' },
    { id: 'e2', name: { en: 'Ship', zh: '运输', src_lang: 'en', status: { en: 'confirmed', zh: 'confirmed' } }, amount: 2 }, // default CNY
    { id: 'e3', name: { en: 'Tax', zh: '税', src_lang: 'en', status: { en: 'confirmed', zh: 'confirmed' } }, amount: 7, currency: 'USD' },
  ];
  const s = H.calcCostSummary(bom, costs, extras, 50, 100);
  assert.deepEqual(s.by_currency.map((x) => x.currency), ['CNY', 'USD', 'EUR']);
  const by = Object.fromEntries(s.by_currency.map((x) => [x.currency, x]));
  assert.equal(by.CNY.parts_subtotal, 8.25); // 3.25 + 5, not + 10
  assert.equal(by.CNY.extra_subtotal, 2);
  assert.equal(by.CNY.cost_per_motor, 10.25);
  assert.equal(by.CNY.price_per_motor, 20.5); // 10.25 / (1 - 0.5)
  assert.equal(by.CNY.order_price_total, 2050);
  assert.equal(by.EUR.parts_subtotal, 10);
  assert.equal(by.EUR.extra_subtotal, 4);
  assert.equal(by.EUR.cost_per_motor, 14);
  assert.equal(by.USD.parts_subtotal, 0);
  assert.equal(by.USD.extra_subtotal, 7);
  assert.equal(s.missing_prices_count, 1);
  const line = H.formatCurrencyAmounts(s.by_currency.map((x) => ({ currency: x.currency, amount: x.cost_per_motor })));
  assert.equal(line, 'CNY 10.25 · USD 7.00 · EUR 14.00');
  // nothing priced at all: still one (default) currency, zeros
  const empty = H.calcCostSummary([], [], [], 0, 5);
  assert.deepEqual(empty.by_currency.map((x) => [x.currency, x.cost_per_motor]), [['CNY', 0]]);
});

t('procurement permissions: OEM can edit procurement, only editors can edit schedule', () => {
  assert.equal(H.canEditProcurement('oem'), true);
  assert.equal(H.canEditProcurement('engineer'), true);
  assert.equal(H.canEditProcurement('admin'), true);
  assert.equal(H.canEditProcurement(null), false);

  assert.equal(H.canEditSchedule('oem'), false);
  assert.equal(H.canEditSchedule('engineer'), true);
  assert.equal(H.canEditSchedule('owner'), true);
  assert.equal(H.canEditScheduleOem('oem'), true);
});

t('ordered without a delivery time is not late the next day: only a date somebody set makes it late', () => {
  const line = { ordered_on: '2026-10-10', lead_time_days: 0, today: '2026-10-20' };
  assert.equal(H.computeClientProcurementStatus(line), 'ordered');
  assert.equal(H.computeClientProcurementStatus({ ...line, need_by: '2026-11-30' }), 'ordered');
  assert.equal(H.computeClientProcurementStatus({ ...line, need_by: '2026-10-15' }), 'late');
  assert.equal(H.computeClientProcurementStatus({ ...line, lead_time_days: 5 }), 'late');
});

t('procurement status calculation priority: received > partial > late > at_risk > confirmed > ordered > to_order > not_ordered', () => {
  const today = '2026-10-20';

  // not_ordered
  assert.equal(H.computeClientProcurementStatus({ today }), 'not_ordered');

  // to_order
  assert.equal(H.computeClientProcurementStatus({
    need_by: '2026-10-25',
    lead_time_days: 10,
    today,
  }), 'to_order');

  // ordered
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-16',
    need_by: '2026-10-30',
    lead_time_days: 5,
    today,
  }), 'ordered');

  // confirmed
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-16',
    confirmed_on: '2026-10-22',
    need_by: '2026-10-30',
    today,
  }), 'confirmed');

  // at_risk: arrival > need_by
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-16',
    confirmed_on: '2026-11-05',
    need_by: '2026-10-30',
    today,
  }), 'at_risk');

  // late: arrival < today and not received
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-10',
    confirmed_on: '2026-10-18',
    need_by: '2026-10-30',
    today,
  }), 'late');

  // partial: some accepted
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-10',
    confirmed_on: '2026-10-25',
    need_by: '2026-10-30',
    qty_ordered: 10,
    receipts: [{ accepted: 4, rejected: 0, date: '2026-10-18' }],
    today,
  }), 'partial');

  // received: accepted >= needed
  assert.equal(H.computeClientProcurementStatus({
    ordered_on: '2026-10-10',
    confirmed_on: '2026-10-25',
    need_by: '2026-10-30',
    qty_ordered: 10,
    receipts: [{ accepted: 10, rejected: 0, date: '2026-10-19' }],
    today,
  }), 'received');
});

t('Gantt date math: daysBetween, dateToPx, dateSpanToPx, formatShortDate', () => {
  assert.equal(H.daysBetween('2026-10-01', '2026-10-10'), 9);
  assert.equal(H.daysBetween('2026-10-10', '2026-10-01'), -9);
  assert.equal(H.daysBetween('', '2026-10-10'), 0);

  // dateToPx: 5 days offset * 24px = 120px
  assert.equal(H.dateToPx('2026-10-06', '2026-10-01', 24), 120);

  // dateSpanToPx: inclusive 5 days [Oct 1..Oct 5] * 20px = 100px
  assert.equal(H.dateSpanToPx('2026-10-01', '2026-10-05', 20), 100);

  assert.equal(H.formatShortDate('2026-10-15'), '10-15');
  assert.equal(H.formatShortDate(null), '—');
});

t('assembly tree: canonical mapping and default hierarchy', () => {
  assert.equal(H.matchDefaultParent('Stator core 40_12', '定子铁芯 40_12'), 'sub_stator');
  assert.equal(H.matchDefaultParent('Coil 40_12', '线圈 40_12'), 'sub_stator');
  assert.equal(H.matchDefaultParent('Slot insulation', '槽绝缘'), 'sub_stator');
  assert.equal(H.matchDefaultParent('Coil-fixing ring 40', '线圈固定环 40'), 'sub_stator');
  assert.equal(H.matchDefaultParent('Phase board 40 rev C', '相板 40 rev C'), 'sub_stator');
  assert.equal(H.matchDefaultParent('Lead wire', '引线'), 'sub_stator');

  assert.equal(H.matchDefaultParent('Rotor core 40_12', '转子铁芯 40_12'), 'sub_rotor');
  assert.equal(H.matchDefaultParent('Magnet 40_12', '磁钢 40_12'), 'sub_rotor');
  assert.equal(H.matchDefaultParent('Shaft 40_12', '轴 40_12'), 'sub_rotor');

  assert.equal(H.matchDefaultParent('Front holder 40', '前支架 40'), 'sub_housing');
  assert.equal(H.matchDefaultParent('Back holder 40', '后支架 40'), 'sub_housing');
  assert.equal(H.matchDefaultParent('Bearing 618/8-2Z C3', '轴承 618/8-2Z C3'), 'sub_housing');
  assert.equal(H.matchDefaultParent('Socket head screw M2.5', '内六角螺钉 M2.5'), 'sub_housing');
  assert.equal(H.matchDefaultParent('Prop_fix 40', '螺旋桨固定片 40'), 'sub_housing');

  // Build tree from raw unparented parts
  const rawParts = [
    { id: 'p_sc', name: { en: 'Stator core 40_12', zh: '定子铁芯 40_12' }, kind: 'made', qty_per_motor: 1 },
    { id: 'p_mg', name: { en: 'Magnet 40_12', zh: '磁钢 40_12' }, kind: 'purchased', qty_per_motor: 14 },
    { id: 'p_fh', name: { en: 'Front holder 40', zh: '前支架 40' }, kind: 'made', qty_per_motor: 1 },
  ];

  const tree = H.buildAssemblyTree(rawParts);
  assert.equal(tree.id, 'motor');
  assert.equal(tree.sub_assemblies.length, 3);
  const subIds = tree.sub_assemblies.map((s) => s.node.id);
  assert.ok(subIds.includes('sub_stator'));
  assert.ok(subIds.includes('sub_rotor'));
  assert.ok(subIds.includes('sub_housing'));

  const statorSub = tree.sub_assemblies.find((s) => s.node.id === 'sub_stator');
  assert.equal(statorSub.children.length, 1);
  assert.equal(statorSub.children[0].id, 'p_sc');
});

t('assembly cost roll-up: sub-assembly cost is the sum of children', () => {
  const parts = [
    { id: 'sub_s', name: { en: 'Stator assembly', zh: '定子总成' }, kind: 'assembly', qty_per_motor: 1, parent_id: 'motor' },
    { id: 'sub_r', name: { en: 'Rotor assembly', zh: '转子总成' }, kind: 'assembly', qty_per_motor: 1, parent_id: 'motor' },
    { id: 'p_core', name: { en: 'Stator core', zh: '定子铁芯' }, kind: 'made', qty_per_motor: 1, parent_id: 'sub_s' },
    { id: 'p_coil', name: { en: 'Coil', zh: '线圈' }, kind: 'made', qty_per_motor: 6, parent_id: 'sub_s' },
    { id: 'p_mag', name: { en: 'Magnet', zh: '磁钢' }, kind: 'purchased', qty_per_motor: 14, parent_id: 'sub_r' },
    { id: 'p_shaft', name: { en: 'Shaft', zh: '转轴' }, kind: 'made', qty_per_motor: 1, parent_id: 'sub_r' },
  ];

  const costRows = [
    { part_id: 'p_core', unit_price: 110, currency: 'CNY' },
    { part_id: 'p_coil', unit_price: 65, currency: 'CNY' },
    { part_id: 'p_mag', unit_price: 85, currency: 'CNY' },
    { part_id: 'p_shaft', unit_price: 40, currency: 'CNY' },
  ];

  const rollups = H.calcAssemblyRollup(parts, costRows);
  assert.equal(rollups.get('p_core'), 110);
  assert.equal(rollups.get('p_coil'), 65);
  // Stator assembly sum = 110 + 65 = 175
  assert.equal(rollups.get('sub_s'), 175);
  // Rotor assembly sum = 85 + 40 = 125
  assert.equal(rollups.get('sub_r'), 125);
  // Motor total = 175 + 125 = 300
  assert.equal(rollups.get('motor'), 300);

  // Formatted tree includes line_totals
  const tree = H.buildAssemblyTree(parts, costRows, 10);
  const sNode = tree.sub_assemblies.find((s) => s.node.id === 'sub_s').node;
  assert.equal(sNode.unit_price, 175);
  assert.equal(sNode.line_total, 1750);
});

t('assembly cost roll-up: a per-order line counts per motor, an assembly inside another one counts once', () => {
  const name = (en) => ({ en, zh: en });
  const parts = [
    { id: 'sub_s', name: name('Stator assembly'), kind: 'assembly', parent_id: 'motor' },
    { id: 'sub_w', name: name('Wound core'), kind: 'assembly', parent_id: 'sub_s' },
    { id: 'p_core', name: name('Stator core'), kind: 'made', parent_id: 'sub_w' },
    { id: 'p_pad', name: name('Gap pad sheet'), kind: 'purchased', parent_id: 'sub_s' },
  ];
  const costRows = [{ part_id: 'p_core', unit_price: 100, currency: 'CNY' }, { part_id: 'p_pad', unit_price: 300, currency: 'CNY' }];
  const bom = [{ part_id: 'p_core', qty_per_motor: 1, order_total: 10 }, { part_id: 'p_pad', qty_per_motor: 0, order_total: 3, per_order: true, fixed_qty: 3 }];
  const rollups = H.calcAssemblyRollup(parts, costRows, bom, 10);
  assert.equal(rollups.get('p_pad'), 30);                                      // 300 for the whole order of 10 motors
  assert.equal(rollups.get('sub_s'), 130);
  assert.equal(rollups.get('motor'), 130);                                     // the wound core is inside the stator assembly already
  assert.equal(H.calcCostSummary(bom, costRows, [], 0, 10).by_currency[0].cost_per_motor, 130);   // the same number as the summary under the table
  assert.equal(H.buildAssemblyTree(parts, costRows, 10, bom).sub_assemblies[0].node.unit_price, 130);
});

t('formatReceiptTime: formats ISO timestamp or returns date/dash', () => {
  assert.equal(H.formatReceiptTime('2026-10-17T14:30:00Z'), '2026-10-17 14:30');
  assert.equal(H.formatReceiptTime('2026-10-17T09:15'), '2026-10-17 09:15');
  assert.equal(H.formatReceiptTime('2026-10-17'), '2026-10-17');
  assert.equal(H.formatReceiptTime(''), '—');
  assert.equal(H.formatReceiptTime(null), '—');
});


t('discussion: active threads list only threads with messages, unread first, then newest; initial key follows', () => {
  const th = (part_id, times, unread = 0) => ({ part_id, unread, messages: times.map((c) => ({ created_at: c })) });
  const threads = [th(null, ['2026-10-20T10:00:00Z']), th('pt_a', []), th('pt_b', ['2026-10-28T06:07:07Z']),
    th('pt_c', ['2026-10-21T08:00:00Z', '2026-10-22T08:00:00Z'], 1)];
  const a = H.activeThreads(threads);
  assert.deepEqual(a.map((x) => x.key), ['pt_c', 'pt_b', '']);
  assert.deepEqual(a[0], { key: 'pt_c', count: 2, unread: 1, last: '2026-10-22T08:00:00Z' });
  assert.equal(H.initialThreadKey(threads), 'pt_c');
  assert.equal(H.initialThreadKey([th('pt_b', ['2026-10-28T06:07:07Z'])]), 'pt_b');
  assert.equal(H.initialThreadKey([th('pt_a', [])]), '');
  assert.equal(H.initialThreadKey([]), '');
});

// -- no Proposals tab (owner 2026-11-15) ------------------------------------------------------------------------------------
test('an old proposals link or remembered tab opens the Discussion; other ids are untouched', () => {
  assert.equal(H.legacyTab('proposals'), 'discussion');
  assert.equal(H.legacyTab('changes'), 'changes');
  assert.equal(H.legacyTab('bom'), 'bom');
});

test('the Production page has no Proposals tab and no way to raise or decide a proposal, but keeps Discussion, Changes and the read-only history', async () => {
  const { readFileSync, existsSync } = await import('node:fs');
  const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
  const page = src('../components/ProductionPage.tsx');
  assert.match(page, /const TABS = \[[^\]]*'discussion', 'changes'\] as const/);
  assert.doesNotMatch(page.match(/const TABS = \[[^\]]*\]/)[0], /proposals/);
  assert.match(page, /<LegacyProposals proposals=\{data\.proposals\}/);
  assert.match(page, /ctx\.canEdit && <LegacyProposals/);                      // staff only
  assert.equal(existsSync(new URL('../components/ProposalsPanel.tsx', import.meta.url)), false);
  const api = src('../api.ts');
  assert.doesNotMatch(api, /createProposal|decide:/);                          // nothing in the UI can raise or decide one
  assert.match(api, /proposals: async/);                                       // the history is still read
  const legacy = src('../components/LegacyProposals.tsx');
  assert.doesNotMatch(legacy, /productionApi|Button|TextField/);               // read-only: no controls, no calls
  assert.doesNotMatch(src('../components/PartCard.tsx'), /[Pp]roposal/);
});

test('Proposals strings: the tab and creation strings are gone from both locales, the history strings stay, key sets equal', async () => {
  const { readFileSync } = await import('node:fs');
  const rd = (l) => JSON.parse(readFileSync(new URL(`../../../locales/${l}/production.json`, import.meta.url), 'utf8'));
  const en = rd('en'), zh = rd('zh-CN');
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? keys(v, p + k + '.') : [p + k]));
  assert.deepEqual(keys(en).sort(), keys(zh).sort());
  for (const d of [en, zh]) {
    assert.equal('proposals' in d.tabs, false);
    for (const k of ['new', 'submit', 'forPart', 'accept', 'reject', 'implement']) assert.equal(k in d.proposals, false, k);
    for (const k of ['none', 'general', 'linked', 'earlier', 'status']) assert.ok(k in d.proposals, k);
  }
  assert.doesNotMatch(en.titleTip, /proposal/i);
  assert.doesNotMatch(zh.titleTip, /建议|提案/);
});

// -- revision alerts (owner 2026-11-15) -------------------------------------------------------------------------------------
test('replace rows: only complete pairs, an old file once, never a file replacing itself', () => {
  assert.deepEqual(H.supersedePairs([{ old: 'a', new: 'b' }, { old: 'a', new: 'c' }, { old: '', new: 'd' }, { old: 'e', new: 'e' }, { old: 'f', new: '' }, { old: 'g', new: 'h' }]),
    [{ old_doc_id: 'a', new_doc_id: 'b' }, { old_doc_id: 'g', new_doc_id: 'h' }]);
  assert.deepEqual(H.supersedePairs([]), []);
});

test('replaceable files: not internal, not superseded, not a step picture', () => {
  const docs = [{ id: 1 }, { id: 2, internal: true }, { id: 3, status: 'superseded' }, { id: 4, step_id: 's1' }, { id: 5, internal: false }];
  assert.deepEqual(H.replaceableDocs(docs).map((d) => d.id), [1, 5]);
});

test('alert summary counts sent, failed and not-sent mails', () => {
  assert.deepEqual(H.alertSummary(undefined), { total: 0, sent: 0, failed: 0, notConfigured: 0 });
  assert.deepEqual(H.alertSummary({ recipients: [{ mail: 'sent' }, { mail: 'failed' }, { mail: 'not_configured' }, { mail: 'sent' }] }), { total: 4, sent: 2, failed: 1, notConfigured: 1 });
});

test('every new Changes string exists in EN and zh-CN', async () => {
  const { readFileSync } = await import('node:fs');
  const rd = (l) => JSON.parse(readFileSync(new URL(`../../../locales/${l}/production.json`, import.meta.url), 'utf8')).changes;
  const en = rd('en'), zh = rd('zh-CN');
  assert.deepEqual(Object.keys(en).sort(), Object.keys(zh).sort());
  for (const k of ['review', 'reviewTitle', 'recipients', 'subject', 'cancel', 'sendPublish', 'cannotMail', 'addReplace', 'replaceOld', 'replaceNew', 'newFiles', 'superseded', 'alertLine'])
    assert.ok(en[k] && zh[k], k);
});

// -- superseded files (R2, owner 2026-11-15) -----------------------------------------------------------------------------------
test('the question before a superseded file is opened carries the server sentence and both languages', () => {
  const q = H.supersededPrompt("'a_v1.2.pdf' is SUPERSEDED by 'a_v1.3.pdf' (revision 1.1).");
  assert.match(q, /SUPERSEDED by 'a_v1.3.pdf'/);
  assert.match(q, /Open it anyway/);
  assert.match(q, /仍要打开吗/);
});

test('every production file read goes through the superseded check, previews skip only the question', async () => {
  const { readFileSync } = await import('node:fs');
  const api = readFileSync(new URL('../api.ts', import.meta.url), 'utf8');
  assert.equal((api.match(/fetchProductionFile\(/g) || []).length, 5);          // the definition + download, blob, object url, new window
  assert.doesNotMatch(api.replace(/async function fetchProductionFile[\s\S]*?\n}\n/, ''), /\/files\/\$\{enc\(fileId\)\}`\);/);   // no other raw fetch of /files/<id>
  assert.match(api, /preview \? `\$\{url\}\?confirm=1`/);
  assert.match(api, /code === 'file\.superseded'/);
});

test('the superseded strings exist in both locales', async () => {
  const { readFileSync } = await import('node:fs');
  const rd = (l) => JSON.parse(readFileSync(new URL(`../../../locales/${l}/production.json`, import.meta.url), 'utf8')).docs;
  for (const k of ['superseded', 'supersededBy', 'supersededTip']) assert.ok(rd('en')[k] && rd('zh-CN')[k], k);
});

// -- acknowledgement tracking (R3, owner 2026-11-15) ----------------------------------------------------------------------------
const rev = (number, acks, extra = {}) => ({ number, date: '2026-11-10T08:00:00Z', author_email: 'e@x.com', summary: bi('s', 's', 'en', {}), changes: [],
  acknowledgements: acks.map(([email, time]) => ({ email, time })), ...extra });
const members = [{ email: 'f2@x.com', role: 'oem' }, { email: 'eng@x.com', role: 'engineer' }, { email: 'F1@x.com', role: 'oem' }, { email: 'own@x.com', role: 'owner' }];

test('ack status: every member once, owner first; only factory members are required; hours count from the alert', () => {
  const now = Date.parse('2026-11-12T10:30:00Z');
  const rows = H.ackStatus(members, rev('1.0', [['f1@x.com', '2026-11-11T09:00:00Z']], { alert: { sent_at: '2026-11-10T08:00:00Z', subject: '', recipients: [] } }), now);
  assert.deepEqual(rows.map((r) => r.email), ['own@x.com', 'eng@x.com', 'F1@x.com', 'f2@x.com']);
  assert.deepEqual(rows.map((r) => r.required), [false, false, true, true]);
  assert.equal(rows[2].ackedAt, '2026-11-11T09:00:00Z');                               // matched case-insensitively
  assert.equal(rows[2].waitingHours, null);                                           // acknowledged: nothing to wait for
  assert.equal(rows[3].waitingHours, 50);                                             // 2026-11-10 08:00 -> 2026-11-12 10:30
  assert.equal(rows[0].waitingHours, null);                                           // the owner is not asked
});

test('ack status counts from the publication when no alert was sent, and never goes negative', () => {
  const rows = H.ackStatus(members, rev('1.0', []), Date.parse('2026-11-10T07:00:00Z'));
  assert.equal(rows.find((r) => r.email === 'f2@x.com').waitingHours, 0);
});

test('files of an unacknowledged revision are marked until it is acknowledged', () => {
  const r1 = rev('1.1', [], { files: { new: [{ file_id: 'n1', name: 'a_v1.3.pdf', doc_id: 'd2', version: '1.3' }],
    superseded: [{ file_id: 'o1', name: 'a_v1.2.pdf', doc_id: 'd1', version: '1.2', replaced_by: { doc_id: 'd2', file_id: 'n1', name: 'a_v1.3.pdf', version: '1.3' } }], released: [] } });
  const r0 = rev('1.0', [['me@x.com', '2026-11-10T09:00:00Z']], { files: { new: [{ file_id: 'old0', name: 'z.pdf', doc_id: 'd0', version: null }], superseded: [], released: [] } });
  assert.deepEqual(H.unackedFiles([r0, r1], 'me@x.com'), { n1: '1.1', o1: '1.1' });          // 1.0 is acknowledged: its file is not marked
  assert.deepEqual(H.unackedFiles([r0, r1], 'other@x.com'), { old0: '1.0', n1: '1.1', o1: '1.1' });
  assert.deepEqual(H.unackedFiles([], 'me@x.com'), {});
});

test('the page banner and the file chip are wired and their strings exist in both locales', async () => {
  const { readFileSync } = await import('node:fs');
  const src = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
  // the page banner is the FACTORY's (owner 2026-12-08): the OEM role only, see factoryAck.test.mjs
  assert.match(src('../components/FactoryAckBanner.tsx'), /data-testid="production-ack-banner"/);
  assert.match(src('../components/ProductionPage.tsx'), /factoryAckRole\(ctx\.role\)/);
  assert.match(src('../components/ProductionPage.tsx'), /toAck > 0 && tab !== 'changes'/);
  assert.match(src('../components/DocumentsPanel.tsx'), /data-testid="doc-unacked"/);
  assert.match(src('../components/ChangesPanel.tsx'), /data-testid="rev-ack-status"/);
  const rd = (l) => JSON.parse(src(`../../../locales/${l}/production.json`));
  for (const k of ['ackRowDone', 'ackRowWaiting', 'pageBanner', 'open']) assert.ok(rd('en').changes[k] && rd('zh-CN').changes[k], k);
  assert.ok(rd('en').docs.changedUnacked && rd('zh-CN').docs.changedUnacked);
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? keys(v, p + k + '.') : [p + k]));
  assert.deepEqual(keys(rd('en')).sort(), keys(rd('zh-CN')).sort());
});

t('certification documents: the Documents list leaves them out, the tab groups them by label, newest first', () => {
  const d = (id, extra = {}) => ({ id, uploaded_at: '2026-11-19T10:00:00Z', name: id + '.pdf', ...extra });
  const docs = [d('a'), d('b', { section: 'certification', group: 'EU DoC', uploaded_at: '2026-11-18T10:00:00Z' }),
    d('c', { section: 'certification', group: 'EU DoC' }), d('e', { section: 'certification' }),
    d('f', { section: 'certification', group: 'Labelling', status: 'superseded' }), d('g', { section: 'certification', group: 'Technical file' })];
  assert.deepEqual(H.plainDocuments(docs).map((x) => x.id), ['a']);
  const g = H.certificationGroups(docs);
  assert.deepEqual(g.map((x) => x.group), ['EU DoC', 'Technical file', '']);
  assert.deepEqual(g[0].docs.map((x) => x.id), ['c', 'b']);
  assert.deepEqual(H.visibleProductionTabs(['documents', 'certification', 'tests'], 'viewer', 0), ['documents', 'tests']);
  assert.deepEqual(H.visibleProductionTabs(['documents', 'certification', 'tests'], 'oem', 0), ['documents', 'certification', 'tests']);
});

test('currentPdfDrawings: only the part\'s current PDFs, never a superseded or another kind', () => {
  const d = [{ file_id: 'a', name: 'p.pdf', kind: 'pdf' }, { file_id: 'b', name: 'p.png', kind: 'png' }, { file_id: 'c', name: 'old.pdf', kind: 'pdf' },
    { file_id: 'd', name: '[superseded] x.pdf', kind: 'pdf' }];
  const docs = [{ file_id: 'c', name: 'old.pdf', status: 'superseded' }];
  assert.deepEqual(H.currentPdfDrawings(d, docs).map((x) => x.file_id), ['a']);
  assert.deepEqual(H.currentPdfDrawings([{ file_id: 'b', name: 'p.png', kind: 'png' }], []), []);       // no PDF: nothing new
  assert.deepEqual(H.currentPdfDrawings(d).map((x) => x.file_id), ['a', 'c']);
});

test('currentPartStepId: the part\'s own current STEP, else none (a row without a STEP shows no viewer)', () => {
  assert.equal(H.currentPartStepId({ optional_step: { file_id: 's1' } }, []), 's1');
  assert.equal(H.currentPartStepId({ optional_step: null }, []), null);
  assert.equal(H.currentPartStepId({}, []), null);
  assert.equal(H.currentPartStepId({ optional_step: { file_id: 's1' } }, [{ file_id: 's1', name: 'x.step', status: 'superseded' }]), null);
  assert.equal(H.currentPartStepId({ optional_step: { file_id: 's1' } }, [{ file_id: 's1', name: '[superseded] x.step' }]), null);
});

test('the Orders tab is for the production editors only', () => {
  const tabs = ['bom', 'orders', 'documents'];
  assert.deepEqual(H.visibleProductionTabs(tabs, 'owner', 0), tabs);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'engineer', 0), tabs);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'admin', 0), tabs);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'oem', 0), ['bom', 'documents']);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'viewer', 0), ['documents']);
});

test('the factory\'s member holding the orders right sees the money and the Orders tab; margin only by the server\'s answer', () => {
  assert.equal(H.canViewCosts('oem', false, true), true);
  assert.equal(H.canViewCosts('oem', false, false), false);
  assert.equal(H.canViewPrice('oem', 'purchase'), false);                       // never margin or selling price
  assert.equal(H.canViewPrice('owner', 'full'), true);
  assert.equal(H.canViewPrice('engineer', 'purchase'), false);                  // a named engineer: purchase side only
  assert.equal(H.canViewPrice('engineer'), true);                               // an older server without the field: by role, as before
  const tabs = ['bom', 'orders', 'documents'];
  assert.deepEqual(H.visibleProductionTabs(tabs, 'oem', 0), ['bom', 'documents']);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'oem', 0, true), tabs);
  assert.deepEqual(H.visibleProductionTabs(tabs, 'engineer', 0), tabs);
});

test('calcCostSummary: the assembly cost is one line per motor, times the quantity, inside the cost per motor', () => {
  const bom = [{ part_id: 'a', unit_price: 100, currency: 'CNY', qty_per_motor: 1 }];
  const c = H.calcCostSummary(bom, [], [], 0, 10, { amount: 38.5, currency: 'CNY' }).by_currency[0];
  assert.equal(c.assembly_subtotal, 38.5);
  assert.equal(c.order_assembly_total, 385);
  assert.equal(c.cost_per_motor, 138.5);
  assert.equal(c.order_cost_total, 1385);
  const none = H.calcCostSummary(bom, [], [], 0, 10).by_currency[0];
  assert.equal(none.assembly_subtotal, 0);
  assert.equal(none.cost_per_motor, 100);
  const eur = H.calcCostSummary(bom, [], [], 0, 1, { amount: 5, currency: 'EUR' });
  assert.deepEqual(eur.by_currency.map((x) => x.currency), ['CNY', 'EUR']);        // never added across currencies
});

t('the file-name standard Part_Motor_kind_rev.ext: a warning, never a rename', () => {
  const part = (extra = {}) => ({ id: 'p1', name: { en: 'Rotor holder1' }, drawing_files: [{ file_id: 'f1', kind: 'pdf', name: 'Rotor_holder1_CILN28_200_65_drawing_revC.pdf' }], optional_step: null, ...extra });
  const doc = (file_id, name, extra = {}) => ({ file_id, name, part_id: 'p1', ...extra });
  const codes = (p, d) => H.fileNameIssues(p, d).map((i) => i.code);
  assert.deepEqual(H.parseFileName('Core_CILN28_200_65_flat_revC.dxf'), { name: 'Core_CILN28_200_65_flat_revC.dxf', ext: 'dxf', base: 'Core_CILN28_200_65_flat_revC', kind: 'flat', rev: 'revC', head: 'Core_CILN28_200_65' });
  assert.equal(H.parseFileName('Bolt_M3_CILN28_200_65_3d.step').rev, null);                               // a bought part may have no revision
  assert.deepEqual(H.fileNameIssues(part(), []), []);
  assert.deepEqual(H.fileNameIssues(part(), [doc('s1', 'Rotor_holder1_CILN28_200_65_3d_revC.step')]), []);   // kind differs, the rest agrees
  assert.deepEqual(codes(part(), [doc('s1', 'Rotor_holder1_CILN28_200_65_3d_revB.step')]), ['pair']);        // another revision
  assert.deepEqual(codes(part(), [doc('s1', 'Rotor_holder2_CILN28_200_65_3d_revC.step')]), ['part', 'pair']);  // not the BOM name
  assert.deepEqual(codes(part(), [doc('s1', 'Rotor_holder1_CILN28_200_65_drawing_revC.step')]), ['kind']);   // kind does not fit the extension
  assert.deepEqual(codes(part(), [doc('s1', 'rotor_holder1_CILN28_200_65_3d_revC.step')]), ['part', 'pair']); // letter for letter
  assert.deepEqual(codes(part(), [doc('s1', 'Rotor_holder1_old.step')]), ['kind', 'pair']);                 // no kind in the name
  assert.deepEqual(codes(part(), [doc('s1', 'Rotor_holder1_CILN28_150_35_3d_revC.step')]), ['motor', 'pair']);  // the middle part differs
  assert.deepEqual(H.fileNameIssues(part(), [doc('s1', 'junk.step', { internal: true })]), []);              // hidden from the factory: not checked
  assert.deepEqual(H.fileNameIssues(part(), [doc('s1', 'junk.step', { status: 'superseded' })]), []);       // superseded: not checked
  assert.deepEqual(H.fileNameIssues(part(), [doc('s1', 'junk.step', { part_id: 'p2' })]), []);              // another part's file
  assert.deepEqual(H.fileNameIssues(part({ optional_step: { file_id: 's2' } }), []), []);                    // a STEP with no known name
  assert.deepEqual(codes(part({ name: { en: 'Rotor holder1' }, optional_step: { file_id: 's2', name: 'other.step' } }), []), ['part', 'kind', 'pair']);
});

t('more than one current drawing or model is a warning; a drawing plus a calculation picture hides nothing', () => {
  const part = (extra = {}) => ({ id: 'p1', drawing_files: [{ file_id: 'a', kind: 'pdf', name: 'a.pdf' }, { file_id: 'q', kind: 'png', name: 'fem_q1.png' }], optional_step: null, ...extra });
  const doc = (file_id, name, extra = {}) => ({ file_id, name, part_id: 'p1', ...extra });
  assert.equal(H.extraCurrentFiles(part(), []), null);                                                         // one pdf and a png: fine
  assert.deepEqual(H.extraCurrentFiles(part(), [doc('b', 'b.pdf')]), { drawings: ['a.pdf', 'b.pdf'], models: [] });
  assert.equal(H.extraCurrentFiles(part(), [doc('b', 'calc.pdf', { topic: 'tests' })]), null);                 // another document by topic
  assert.equal(H.extraCurrentFiles(part(), [doc('b', 'b.pdf', { status: 'superseded' }), doc('c', 'c.pdf', { internal: true })]), null);
  assert.deepEqual(H.extraCurrentFiles(part(), [doc('s1', 'x.step'), doc('s2', 'y.stp')]), { drawings: [], models: ['x.step', 'y.stp'] });
});

t('a stale drawing or model is not current', () => {
  const pdfs = [{ file_id: 'a', kind: 'pdf', name: 'a.pdf', stale: true }, { file_id: 'b', kind: 'pdf', name: 'b.pdf' }];
  assert.deepEqual(H.currentPdfDrawings(pdfs, []).map((d) => d.file_id), ['b']);
  assert.equal(H.currentPartStepId({ optional_step: { file_id: 's', stale: true } }, []), null);
  assert.equal(H.currentPartStepId({ optional_step: { file_id: 's' } }, []), 's');
});

t('the name warnings speak only in a production where the standard is already applied', () => {
  const part = (extra = {}) => ({ id: 'p1', name: { en: 'Coil' }, drawing_files: [{ file_id: 'a', kind: 'pdf', name: 'coil_CIANO14_40_2026-10-17.pdf' }, { file_id: 'q', kind: 'png', name: 'coil_tests_2026-10-19.png' }], optional_step: null, ...extra });
  const doc = (file_id, name, extra = {}) => ({ file_id, name, part_id: 'p1', ...extra });
  const oldDocs = [doc('b', 'coil_second.pdf')];                                                             // old names, two pdfs: nothing to say
  assert.equal(H.standardApplied([part()], oldDocs), false);
  assert.deepEqual(H.partFileWarnings(part(), [part()], oldDocs), { issues: [], extra: null });
  const newDocs = [doc('s', 'Coil_CIANO28_200_65_3d_revC.step'), doc('b', 'coil_second.pdf')];                  // the standard is in use: both checks speak
  assert.equal(H.standardApplied([part()], newDocs), true);
  const w = H.partFileWarnings(part(), [part()], newDocs);
  assert.ok(w.issues.length > 0 && w.extra && w.extra.drawings.length === 2);
  assert.equal(H.standardApplied([part({ optional_step: { file_id: 's', name: 'Coil_X_3d.step' } })], []), true);   // a part's own STEP counts
  assert.equal(H.standardApplied([part()], [doc('s', 'Coil_X_3d_revA.step', { internal: true })]), false);       // not visible to the factory
  assert.equal(H.standardApplied([part()], [doc('s', 'Coil_X_3d_revA.step', { archived: true }), doc('t', 'Coil_X_3d_revA.step', { status: 'superseded' })]), false);
});

t('the title of a 3-D / drawing window is the name of the file it draws', () => {
  const part = { drawing_files: [{ file_id: 'p1', name: 'Rotor_holder1_CILN28_200_65_drawing_revC.pdf' }, { file_id: 'p2' }], optional_step: { file_id: 's1', name: 'Rotor_holder1_CILN28_200_65_3d_revC.step' } };
  assert.equal(H.viewFileTitle('s1', part, [], 'Rotor holder1'), 'Rotor_holder1_CILN28_200_65_3d_revC.step');
  assert.equal(H.viewFileTitle('p1', part, [], 'x'), 'Rotor_holder1_CILN28_200_65_drawing_revC.pdf');
  assert.equal(H.viewFileTitle('p2', part, [{ file_id: 'p2', name: 'from_document.pdf' }], 'x'), 'from_document.pdf');      // a link without a name: the document row
  assert.equal(H.viewFileTitle('s1', { optional_step: { file_id: 's1' } }, [{ file_id: 's1', name: 'doc.step' }], 'Rotor holder1'), 'doc.step');
  assert.equal(H.viewFileTitle('s1', { optional_step: { file_id: 's1' } }, [], 'Rotor holder1'), 'Rotor holder1');         // nobody knows: the part's name, as before
});

t('chat: the application notices are system lines, old and new', () => {
  assert.equal(H.isSystemMessage({ system: true, text: { en: 'x' } }), true);
  assert.equal(H.isSystemMessage({ text: { en: 'Revision 1.2 was published - action required' } }), true);        // an older notice has no flag
  assert.equal(H.isSystemMessage({ text: { en: 'Please check Revision 1.2 was published' } }), false);
});

t('chat: image attachments, author name and role', () => {
  assert.ok(H.isImageName('Shot.PNG') && H.isImageName('a.jpeg') && !H.isImageName('a.pdf') && !H.isImageName('a.png.step'));
  const members = [{ email: 'Anna.Lee@example.com', role: 'engineer' }];
  assert.deepEqual(H.chatAuthor('anna.lee@example.com', members), { name: 'Anna Lee', role: 'engineer', named: false });
  assert.deepEqual(H.chatAuthor('li_wei@example.com', members), { name: 'Li Wei', role: null, named: false });
});

t('chat: a day row before the first message of every local day, oldest first', () => {
  const m = (id, at) => ({ id, created_at: at });
  const rows = H.chatRows([m('b', '2026-12-03T10:00:00Z'), m('a', '2026-12-02T10:00:00Z'), m('c', '2026-12-03T11:00:00Z')]);
  assert.deepEqual(rows.map((r) => (r.kind === 'day' ? 'day' : r.message.id)), ['day', 'a', 'day', 'b', 'c']);
  assert.deepEqual(H.chatRows([]), []);
});

t('chat: the quote of a reply is the first lines, shortened; the reader\'s language first', () => {
  const m = { text: { en: 'Line one\n\nLine two\nLine three', zh: '第一行' } };
  assert.equal(H.replyQuote(m, 'en'), 'Line one\nLine two');
  assert.equal(H.replyQuote(m, 'zh'), '第一行');
  assert.equal(H.replyQuote({ text: { en: 'x'.repeat(300), zh: '' } }, 'zh').length, 140);
  assert.equal(H.replyQuote(undefined, 'en'), '');
});

t('chat: Enter sends, Shift+Enter and an input method composition do not', () => {
  assert.equal(H.enterSends({ key: 'Enter' }), true);
  assert.equal(H.enterSends({ key: 'Enter', shiftKey: true }), false);
  assert.equal(H.enterSends({ key: 'Enter', isComposing: true }), false);
  assert.equal(H.enterSends({ key: 'a' }), false);
});

t('chat: the signature changes only when a message arrives or the last one changes', () => {
  const th = (ids, text = 'a') => [{ id: 't', messages: ids.map((id) => ({ id, text })) }];
  assert.equal(H.messageSignature(th(['1', '2'])), H.messageSignature(th(['1', '2'])));
  assert.notEqual(H.messageSignature(th(['1', '2'])), H.messageSignature(th(['1', '2', '3'])));
  assert.notEqual(H.messageSignature(th(['1'], 'a')), H.messageSignature(th(['1'], 'a longer text')));
});

t('chat: the name is the account\'s, else the address part', () => {
  const members = [{ email: 'a@example.com', role: 'oem' }];
  const names = { 'a@example.com': { name: 'Account A' } };
  assert.deepEqual(H.chatAuthor('A@Example.com', members, names), { name: 'Account A', role: 'oem', named: true });
  assert.equal(H.chatAuthor('c@example.com', [], { 'c@example.com': { name: 'Account C' } }).name, 'Account C');       // not a listed member (a viewer): the server's map
  assert.deepEqual(H.chatAuthor('12345@example.com', members, names), { name: '12345', role: null, named: false });   // nothing known: the address part
  assert.equal(H.chatAuthor('12345@example.com', members, names, true).name, '12345@example.com');                     // a reader who sees addresses anyway: the address
});

t('remarks: answers nest under their remark, notices stay alone, an orphan answer is a remark', () => {
  const m = (id, at, extra = {}) => ({ id, created_at: at, ...extra });
  const g = H.groupRemarks([
    m('r2', '2026-12-03T02:00:00Z'), m('a1', '2026-12-03T03:00:00Z', { reply_to: 'r1' }), m('r1', '2026-12-03T01:00:00Z'),
    m('a2', '2026-12-03T04:00:00Z', { reply_to: 'a1' }), m('n1', '2026-12-03T00:30:00Z', { system: true }), m('s1', '2026-12-03T05:00:00Z', { system: true, reply_to: 'r1' }),
    m('lost', '2026-12-03T06:00:00Z', { reply_to: 'gone' }),
  ]);
  assert.deepEqual(g.map((x) => (x.kind === 'notice' ? `notice:${x.message.id}` : `${x.remark.id}[${x.replies.map((r) => r.id).join(',')}]`)), ['notice:n1', 'r1[a1,a2,s1]', 'r2[]', 'lost[]']);
});

t('remarks: an older message is open; the counter counts open remarks of all', () => {
  const m = (id, extra = {}) => ({ id, created_at: `2026-12-03T0${id}:00:00Z`, ...extra });
  const msgs = [m('1'), m('2', { state: 'fixed' }), m('3', { state: 'rejected' }), m('4', { state: 'accepted' }), m('5', { system: true }), m('6', { reply_to: '1' })];
  assert.equal(H.remarkState(msgs[0]), 'open');
  assert.equal(H.remarkState({ state: 'nonsense' }), 'open');
  assert.deepEqual(H.remarkCounts(msgs), { open: 2, total: 4 });                      // the dropped "accepted" reads as open
});

t('remarks: finished remarks fold to a line unless opened by a click or holding something new; "only open" hides them', () => {
  const rem = (state) => ({ kind: 'remark', remark: { id: 'r', created_at: 'x', state }, replies: [{ id: 'a', created_at: 'y', reply_to: 'r' }] });
  const none = new Set();
  assert.equal(H.groupView(rem('open'), { onlyOpen: false, expanded: none, unread: none }), 'full');
  assert.equal(H.groupView(rem('fixed'), { onlyOpen: false, expanded: none, unread: none }), 'folded');
  assert.equal(H.groupView(rem('fixed'), { onlyOpen: false, expanded: new Set(['r']), unread: none }), 'full');
  assert.equal(H.groupView(rem('answered'), { onlyOpen: false, expanded: none, unread: new Set(['a']) }), 'full');
  assert.equal(H.groupView(rem('rejected'), { onlyOpen: true, expanded: none, unread: none }), 'hidden');
  assert.equal(H.groupView(rem('accepted'), { onlyOpen: true, expanded: none, unread: none }), 'full');      // outside the list = open
  assert.equal(H.groupView({ kind: 'notice', message: { id: 'n', created_at: 'z' } }, { onlyOpen: true, expanded: none, unread: none }), 'hidden');
});

t('remarks: editors may set any other state, the author only reopens a remark that is not open', () => {
  assert.deepEqual(H.allowedStates({ editor: true, author: false, current: 'open' }), ['fixed', 'rejected', 'answered']);
  assert.deepEqual(H.allowedStates({ editor: false, author: true, current: 'fixed' }), ['open']);
  assert.deepEqual(H.allowedStates({ editor: false, author: true, current: 'open' }), []);
  assert.deepEqual(H.allowedStates({ editor: false, author: false, current: 'fixed' }), []);
});

t('remarks: an old revision notice without the flag is a notice, not a remark, and is not counted', () => {
  const m = (id, at, extra = {}) => ({ id, created_at: at, ...extra });
  const old = m('old', '2026-11-30T10:00:00Z', { text: { en: 'Revision 1.1 was published - action required: acknowledge it in the Changes tab.' } });
  const person = m('p1', '2026-12-01T10:00:00Z', { text: { en: 'Please check the radius' } });
  assert.deepEqual(H.groupRemarks([person, old]).map((g) => g.kind), ['notice', 'remark']);
  assert.deepEqual(H.remarkCounts([old, person]), { open: 1, total: 1 });
});

t('numbers: a remark is #n, its answers #n.1, #n.2, a state line carries its remark\'s label, a notice none', () => {
  const m = (id, at, extra = {}) => ({ id, created_at: at, ...extra });
  const labels = H.itemLabels([m('r7', '2026-12-03T01:00:00Z', { number: 7 }), m('a1', '2026-12-03T02:00:00Z', { reply_to: 'r7' }), m('s1', '2026-12-03T03:00:00Z', { reply_to: 'r7', system: true }),
    m('a2', '2026-12-03T04:00:00Z', { reply_to: 'a1' }), m('n', '2026-12-03T00:00:00Z', { system: true }), m('old', '2026-12-03T05:00:00Z')]);
  assert.deepEqual([...labels.entries()], [['r7', '7'], ['a1', '7.1'], ['s1', '7'], ['a2', '7.2']]);
});

t('numbers: ?item= is read as 7 or 7.2 and found across the threads the reader has; an unknown or hidden one is null', () => {
  assert.deepEqual(H.parseItem('7'), { number: 7 });
  assert.deepEqual(H.parseItem('7.2'), { number: 7, reply: 2 });
  assert.equal(H.parseItem('th_1'), null);
  assert.equal(H.parseItem('7.'), null);
  const threads = [
    { id: 'g', part_id: null, messages: [{ id: 'r1', created_at: '1', number: 1 }] },
    { id: 'p', part_id: 'pt_a', messages: [{ id: 'r2', created_at: '2', number: 2 }, { id: 'a', created_at: '3', reply_to: 'r2' }] },
  ];
  assert.deepEqual(H.findItem(threads, '2.1'), { threadKey: 'pt_a', messageId: 'a', rootId: 'r2' });
  assert.deepEqual(H.findItem(threads, '1'), { threadKey: '', messageId: 'r1', rootId: 'r1' });
  assert.equal(H.findItem(threads, '9'), null);                                           // a thread the reader cannot see is simply not in the list
  assert.equal(H.findItem([threads[0]], '2'), null);
});

t('numbers: "#7" in a text becomes a mention only when item 7 exists and is not glued to a word', () => {
  const known = new Set(['7', '7.2']);
  assert.deepEqual(H.linkifyRefs('See #7 and #7.2, not #8 or C#7.', known), [
    { text: 'See ' }, { text: '#7', ref: '7' }, { text: ' and ' }, { text: '#7.2', ref: '7.2' }, { text: ', not #8 or C#7.' }]);
  assert.deepEqual(H.linkifyRefs('no mention', known), [{ text: 'no mention' }]);
  assert.deepEqual(H.linkifyRefs('#7', known), [{ text: '#7', ref: '7' }]);
  assert.deepEqual(H.linkifyRefs('#7 ', new Set()), [{ text: '#7 ' }]);
});

t('BOM rows group by the stored category: fixed order, empty groups dropped, list order kept inside, numbering by list position', () => {
    const rows = ['a', 'b', 'c', 'd', 'e'].map((part_id) => ({ part_id }));
    const cat = { a: 'fastener', b: 'cnc', c: null, d: 'gone', e: 'cnc' };
    const g = H.groupBomRows(rows, (id) => cat[id]);
    assert.deepEqual(g.map((x) => x.id), ['cnc', 'fastener', 'other']);
    assert.deepEqual(g[0].items.map((x) => [x.row.part_id, x.index]), [['b', 1], ['e', 4]]);
    assert.deepEqual(g[2].items.map((x) => x.row.part_id), ['c', 'd']);                 // no category and an id that left the list read as other
    assert.deepEqual(H.groupBomRows([], () => null), []);
});

t('a part file link is labelled by the kind of the file: drawing, model, nesting / flat DXF, preview', () => {
    const k = H.fileKindLabelKey;
    assert.equal(k('Rotor_holder1_CILN28_200_65_drawing_revA.pdf'), 'drawing');
    assert.equal(k('PCB_x_nesting_revA.dxf'), 'nesting');
    assert.equal(k('PCB_x_flat_revB.DXF'), 'flat');
    assert.equal(k('cut.dxf'), 'dxf');
    assert.equal(k('PCB_x_nesting_revA.png'), 'preview');
    assert.equal(k('x_3d_revA.step'), 'model');
    assert.equal(k('notes.txt'), 'other');
});

t('the change list of a model version: names grouped with a count, the nodes to light up are the changed and the added ones', () => {
    assert.equal(H.changeNames([{ name: 'FR4 disc', count: 4 }, { name: 'Coil', count: 1 }]), 'FR4 disc ×4, Coil');
    assert.equal(H.changeNames(undefined), '');
    assert.deepEqual(H.changedNodes({ changed: ['Part_2', 'Part_3'], added: ['Part_9'] }), ['Part_2', 'Part_3', 'Part_9']);
    assert.deepEqual(H.changedNodes(null), []);
});

t('a BOM row ordered per order: a fixed quantity, not multiplied by the motors; marking and unmarking; the roll-up divides the line by the motors', () => {
    const rows = [{ part_id: 'a', qty_per_motor: 3, order_total: 30 }, { part_id: 'b', qty_per_motor: 1, order_total: 10 }];
    const on = H.withPerOrder(rows, 'a', true, 10);
    assert.deepEqual(on[0], { part_id: 'a', per_order: true, fixed_qty: 30, qty_per_motor: 0, order_total: 30 });
    assert.equal(on[1], rows[1]);                                                          // the other rows are the same objects
    assert.deepEqual(H.withQty(on, 'a', 3, 10)[0], { part_id: 'a', per_order: true, fixed_qty: 3, qty_per_motor: 0, order_total: 3 });
    assert.deepEqual(H.withPerOrder(H.withQty(on, 'a', 3, 10), 'a', false, 10)[0], { part_id: 'a', qty_per_motor: 1, order_total: 10 });
    assert.equal(H.withPerOrder(rows, 'a', false, 10)[0], rows[0]);                          // already per motor: untouched
    const s = H.calcCostSummary([{ part_id: 'a', qty_per_motor: 0, order_total: 3, per_order: true, fixed_qty: 3 }, { part_id: 'b', qty_per_motor: 1, order_total: 10 }],
      [{ part_id: 'a', unit_price: 300, currency: 'CNY' }, { part_id: 'b', unit_price: 10, currency: 'CNY' }], [], 0, 10);
    assert.equal(s.by_currency[0].cost_per_motor, 40);          // 300 / 10 motors + 10
});

t('the model revision label: a number gets its v, an installed model names its whole version', () => {
    assert.equal(H.modelRevisionLabel({ template: '1.2', built_at: '2026-12-04T10:00:00' }).label, 'v1.2 · 2026-12-04');
    assert.equal(H.modelRevisionLabel({ template: 'Fusion CILN28 200 L65 v53', built_at: '2026-12-04T10:00:00' }).label, 'Fusion CILN28 200 L65 v53 · 2026-12-04');
    assert.equal(H.modelRevisionLabel(null).label, '');
});

t('the scroll target of a part card: its top lands under the sticky bar, never above the start of the page', () => {
    assert.equal(H.scrollTargetTop(5948, 40, 0, 56), 5852);                          // a card far below the table, the container not scrolled
    assert.equal(H.scrollTargetTop(120, 40, 900, 56), 924);                          // a container scrolled down: the element's offset in the content
    assert.equal(H.scrollTargetTop(60, 40, 0, 56), 0);                               // already near the top: no negative scroll
    assert.equal(H.scrollTargetTop(-300, 40, 1000, 56), 604);                        // a card above the view scrolls the container back up
});

t('the NDA gate: no NDA offers the online NDA, a signed NDA shows the check, never "sign" again', () => {
    assert.equal(H.ndaGateKind(null), 'loading');
    assert.equal(H.ndaGateKind({ state: 'nda', nda_signed: false }), 'sign');
    assert.equal(H.ndaGateKind({ state: 'in_progress', nda_signed: true }), 'verification');
    assert.equal(H.ndaGateKind({ state: 'need_info', nda_signed: true }), 'verification');
    assert.equal(H.ndaGateKind({ state: 'nda', nda_signed: true }), 'verification');     // signed, the access answer not updated yet
    assert.equal(H.ndaGateKind({ state: 'denied', nda_signed: false }), 'denied');        // the request was closed: only that status,
    assert.equal(H.ndaGateKind({ state: 'denied', nda_signed: true }), 'denied');         // never "you signed the NDA"
});

t('the production list leads with the designation, the keys beside it; no designation = the keys', () => {
    assert.deepEqual(H.productionListName({ die: 'CIANO28 80 ff3e', config: 'L8-F450-FL', designation: 'CIANO28 80_8 72R4SY' }),
        { name: 'CIANO28 80_8 72R4SY', keys: 'CIANO28 80 ff3e / L8-F450-FL' });
    assert.equal(H.productionListName({ die: 'd', config: 'c', designation: 'CIANO28 80_8 72R4SY Rev B' }).name, 'CIANO28 80_8 72R4SY');
    assert.deepEqual(H.productionListName({ die: 'd', config: 'c', designation: '' }), { name: 'd / c', keys: null });
    assert.deepEqual(H.productionListName({ die: 'd', config: 'c' }), { name: 'd / c', keys: null });
});

t('the 3-D printed parts group sits before "everything else" (owner 2026-12-17)', () => {
    const cat = { a: 'print3d', b: 'other', c: 'cnc' };
    const g = H.groupBomRows([{ part_id: 'a' }, { part_id: 'b' }, { part_id: 'c' }], (id) => cat[id]);
    assert.deepEqual(g.map((x) => x.id), ['cnc', 'print3d', 'other']);
});

t('tooling and set-up lines: their own subtotal, no part of the assembly tree, last in the BOM', () => {
  const bom = [{ part_id: 't', qty_per_motor: 0, order_total: 1, per_order: true, fixed_qty: 1 }, { part_id: 'a', qty_per_motor: 1, order_total: 10 }];
  const costs = [{ part_id: 't', unit_price: 500, currency: 'CNY' }, { part_id: 'a', unit_price: 10, currency: 'CNY' }];
  const extras = [{ id: 'x', name: bi('Labour', '', 'en', 'confirmed'), amount: 5, currency: 'CNY' }];
  const c = H.calcCostSummary(bom, costs, extras, 0, 10, null, new Set(['t'])).by_currency[0];
  assert.deepEqual([c.parts_subtotal, c.tooling_subtotal, c.extra_subtotal, c.cost_per_motor], [10, 50, 5, 65]);
  assert.deepEqual([c.order_parts_total, c.order_tooling_total, c.order_cost_total], [100, 500, 650]);
  const old = H.calcCostSummary(bom, costs, extras, 0, 10).by_currency[0];          // without the category: a per-order component, as before
  assert.deepEqual([old.parts_subtotal, old.tooling_subtotal, old.cost_per_motor], [60, 0, 65]);
  const part = (id, category) => ({ id, name: bi(id, id, 'en', 'confirmed'), kind: 'made', ...(category ? { category } : {}) });
  assert.equal(JSON.stringify(H.buildAssemblyTree([part('t', 'tooling_setup'), part('a')])).includes('"id":"t"'), false);
  const cat = { t: 'tooling_setup', a: null };
  assert.deepEqual(H.groupBomRows(bom, (id) => cat[id]).map((g) => g.id), ['other', 'tooling_setup']);
  assert.equal(H.isServicePart(part('t', 'tooling_setup')), true);
  assert.equal(H.isServicePart(part('a')), false);
});

t('the kind of a part is a word, also for the stored word "bought"', () => {
  assert.equal(H.kindLabelKey('bought'), 'parts.kindValue.purchased');
  assert.equal(H.kindLabelKey('made'), 'parts.kindValue.made');
});

t('the BOM numbers: components count on without the tooling lines, which have numbers of their own', () => {
  const rows = ['a', 't', 'b', 'u'].map((part_id) => ({ part_id }));
  assert.deepEqual(H.bomRowNumbers(rows, new Set(['t', 'u'])), ['1', 'S1', '2', 'S2']);
  assert.deepEqual(H.bomRowNumbers(rows, new Set()), ['1', '2', '3', '4']);
});

test('the part card orders what the line orders: a per-order line has its fixed quantity, and only a changed number is sent', () => {
  assert.equal(H.partOrderQty({ qty_per_motor: 4 }, 10), 40);
  assert.equal(H.partOrderQty({ qty_per_motor: 0, per_order: true, fixed_qty: 3 }, 10), 3);
  assert.deepEqual(H.quantityPatch({ qty_per_motor: 4 }, ' 4 '), {});
  assert.deepEqual(H.quantityPatch({ qty_per_motor: 4 }, '6'), { qty_per_motor: 6 });
  assert.deepEqual(H.quantityPatch({ qty_per_motor: 0, per_order: true }, '6'), {});
  assert.equal(JSON.stringify(H.quantityPatch({ qty_per_motor: 4 }, 'four')), '{"qty_per_motor":null}');   // the server refuses it with the reason
  assert.equal(H.buildAssemblyTree([{ id: 'c', name: { en: 'Coil', zh: '线圈' }, kind: 'made', qty_per_motor: 0, per_order: true, fixed_qty: 3 }])
    .sub_assemblies.flatMap((s) => s.children).find((n) => n.id === 'c')?.qty_per_motor, 0);
});
