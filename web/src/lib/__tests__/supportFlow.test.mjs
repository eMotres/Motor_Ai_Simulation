// node --test — the life of a TICKET DRAFT in the help widget (lib/supportFlow.ts).
// Imports the module itself (no runtime imports); needs a Node that strips
// TypeScript types (>= 22.18 / 23.6 / 24), else the suite is skipped.
//
// Owner 2026-10-05: every question and bug goes through the assistant, which
// drafts a ticket and shows the user a summary with a Send button; the user may
// edit it; nothing is filed without that press.  What it pins:
//   * a draft arrives with a reply and opens ONE card; a reply with no draft leaves none;
//   * edit: type / title / description change, bounded; a bad type is ignored; a sent card is frozen;
//   * confirm: needs a title; posts the EDITED draft with the conversation and the context;
//     goes sending -> sent (with the id) or sending -> error (and can be retried);
//   * a second press while sending posts nothing; dismiss removes the card;
//   * the payload carries no identity.
import test from 'node:test';
import assert from 'node:assert/strict';

let F = null;
try { F = await import('../supportFlow.ts'); } catch { /* old Node */ }
const { assistantPageHref } = F ? await import('../assistantPages.ts') : {};
const t = F ? test : test.skip;

const DRAFT = { type: 'bug', title: 'Efficiency reads 140 %', description: 'PWM, 8000 rpm, 30 A' };
const reply = (over = {}) => ({ reply: 'I prepared a ticket.', source: 'gemini', ticketDraft: DRAFT, ...over });

const talk = () => {
  let s = F.initialFlow();
  s = F.addUserMessage(s, 'Efficiency shows 140 % in PWM');
  return F.receiveReply(s, reply());
};

t('a reply with a draft opens one card, a plain reply opens none', () => {
  const s = talk();
  assert.deepEqual(s.draft.draft, DRAFT);
  assert.equal(s.draft.status, 'editing');
  assert.deepEqual(s.msgs.map((m) => m.role), ['user', 'assistant']);
  const plain = F.receiveReply(F.addUserMessage(F.initialFlow(), 'hi'), reply({ ticketDraft: null, reply: 'Hello' }));
  assert.equal(plain.draft, null);
});

t('a reply that is only the draft adds no empty message and flags the intro', () => {
  const s = F.receiveReply(F.addUserMessage(F.initialFlow(), 'it is broken'), reply({ reply: '' }));
  assert.deepEqual(s.msgs.map((m) => m.role), ['user']);
  assert.equal(s.draft.intro, true);
});

t('a newer draft replaces the card (one card at a time)', () => {
  let s = talk();
  s = F.receiveReply(s, reply({ reply: 'Another one', ticketDraft: { ...DRAFT, title: 'Second' } }));
  assert.equal(s.draft.draft.title, 'Second');
  assert.equal(s.draft.status, 'editing');
});

t('edit: fields change, are bounded, and a bad type is ignored', () => {
  let s = talk();
  s = F.editDraft(s, { title: 'New title', description: 'More words', type: 'feature' });
  assert.deepEqual(s.draft.draft, { type: 'feature', title: 'New title', description: 'More words' });
  s = F.editDraft(s, { type: 'rant' });
  assert.equal(s.draft.draft.type, 'feature');
  s = F.editDraft(s, { title: 'x'.repeat(500), description: 'y'.repeat(9000) });
  assert.equal(s.draft.draft.title.length, F.MAX_TITLE);
  assert.equal(s.draft.draft.description.length, F.MAX_DESCRIPTION);
});

t('Send needs a title', () => {
  let s = talk();
  assert.equal(F.canSend(s), true);
  s = F.editDraft(s, { title: '   ' });
  assert.equal(F.canSend(s), false);
  assert.equal(F.buildTicketPayload(s, {}), null);
});

t('confirm posts the EDITED draft with the conversation and the context, then marks it sent', async () => {
  let s = talk();
  s = F.editDraft(s, { title: 'Edited by the user', type: 'question' });
  const ctx = { tab: 'compare', configure: { preset: 'L12' } };
  const posted = [];
  const seen = [];
  const out = await F.runConfirm(s, async (p) => { posted.push(p); return { id: 't_abc' }; }, ctx, (x) => seen.push(x.draft.status));
  assert.deepEqual(seen, ['sending', 'sent']);
  assert.equal(out.draft.status, 'sent');
  assert.equal(out.draft.ticketId, 't_abc');
  assert.equal(posted.length, 1);
  const p = posted[0];
  assert.equal(p.title, 'Edited by the user');
  assert.equal(p.type, 'question');
  assert.deepEqual(p.context, ctx);
  assert.deepEqual(p.conversation.map((m) => m.role), ['user', 'assistant']);
  assert.deepEqual(Object.keys(p).sort(), ['context', 'conversation', 'description', 'title', 'type'],
    'no identity field is sent: the server reads the caller from the token');
});

t('a refusal marks the card as an error, keeps the edits and can be retried', async () => {
  let s = talk();
  s = F.editDraft(s, { title: 'Keep my edit' });
  const failed = await F.runConfirm(s, async () => { throw new Error('ticket limit reached (20 per 24 h)'); }, {}, () => {});
  assert.equal(failed.draft.status, 'error');
  assert.match(failed.draft.error, /limit/);
  assert.equal(failed.draft.draft.title, 'Keep my edit');
  assert.equal(F.canSend(failed), true);
  const retry = await F.runConfirm(failed, async () => ({ id: 't_2' }), {}, () => {});
  assert.equal(retry.draft.status, 'sent');
  assert.equal(retry.draft.error, undefined);
});

t('pressing Send while sending, or after it was sent, posts nothing', async () => {
  const s = talk();
  let n = 0;
  const submit = async () => { n++; return { id: 't_1' }; };
  const sent = await F.runConfirm(s, submit, {}, () => {});
  assert.equal(n, 1);
  assert.equal(F.canSend(sent), false);
  await F.runConfirm(sent, submit, {}, () => {});
  assert.equal(n, 1, 'a sent card is not sent twice');
  const sending = { ...s, draft: { ...s.draft, status: 'sending' } };
  await F.runConfirm(sending, submit, {}, () => {});
  assert.equal(n, 1);
});

t('a sent card cannot be edited; dismiss removes the card', async () => {
  const sent = await F.runConfirm(talk(), async () => ({ id: 't_1' }), {}, () => {});
  assert.equal(F.editDraft(sent, { title: 'x' }), sent);
  assert.equal(F.dismissDraft(talk()).draft, null);
});

t('the conversation sent with a ticket is the last 30 turns', () => {
  let s = F.initialFlow();
  for (let i = 0; i < 40; i++) s = F.addUserMessage(s, `m${i}`);
  s = F.receiveReply(s, reply());
  const p = F.buildTicketPayload(s, {});
  assert.equal(p.conversation.length, 30);
  assert.equal(p.conversation[29].role, 'assistant');
});

t('normalizeDraft: a title is required, an unknown type becomes a question, text is bounded', () => {
  assert.equal(F.normalizeDraft({ type: 'bug', title: '', description: 'x' }), null);
  assert.equal(F.normalizeDraft(null), null);
  assert.equal(F.normalizeDraft('x'), null);
  assert.equal(F.normalizeDraft({ type: 'zzz', title: ' t ' }).type, 'question');
  assert.equal(F.normalizeDraft({ type: 'account', title: 't' }).description, '');
  assert.equal(F.normalizeDraft({ type: 'bug', title: 'x'.repeat(300) }).title.length, F.MAX_TITLE);
});

t('chatReplyFrom: a draft-only reply is an answer; a 429 never carries a draft', () => {
  const only = F.chatReplyFrom(200, { reply: '', source: 'gemini', ticketDraft: DRAFT });
  assert.equal(only.reply, '');
  assert.deepEqual(only.ticketDraft, DRAFT);
  assert.equal(F.chatReplyFrom(200, { reply: '', ticketDraft: { type: 'bug' } }), null, 'a draft with no title is no draft');
  const limited = F.chatReplyFrom(429, { reply: 'Slow down', ticketDraft: DRAFT });
  assert.equal(limited.ticketDraft, null);
});

// ── the ONE assistant (owner 2026-11-11): spec cards, the hand-off to a new specification, the kept conversation ──────────────
const TOKEN = 'AbCdEfGhIjKlMnOpQrSt12';
t('a spec reply keeps its cards on the message; the next step opens the new project or the agreement', () => {
  const body = { reply: 'Filled.', source: 'claude', mode: 'spec', applied: [{ id: 'p-1', field_id: '1_6', status: 'applied' }], submitted: { version: 2 } };
  const r = F.chatReplyFrom(200, body);
  assert.equal(r.mode, 'spec');
  assert.deepEqual(r.submitted, { version: 2, unchanged: false });
  const s = F.receiveReply(F.addUserMessage(F.initialFlow(), 'yes, submit'), r);
  assert.equal(s.msgs[1].applied[0].field_id, '1_6');
  assert.deepEqual(F.nextStep(r), { kind: 'reload' });
  const made = F.chatReplyFrom(200, { reply: 'Created.', project: { id: 'p-42', title: 'Drone motor' }, openSpec: true });
  assert.deepEqual(F.nextStep(made), { kind: 'open-spec', projectId: 'p-42' });
  const gate = F.chatReplyFrom(200, { reply: 'Agreement first.', handoff: { token: TOKEN, status: 'agreement_required' } });
  assert.deepEqual(F.nextStep(gate), { kind: 'create', token: TOKEN });
  assert.equal(F.nextStep(F.chatReplyFrom(200, { reply: 'Hi' })), null);
});

t('a visitor sign-up hand-off must be our own /projects?new=spec link; anything else is dropped', () => {
  const ok = F.normalizeHandoff({ token: TOKEN, status: 'sign_up', path: `/projects?new=spec&handoff=${TOKEN}` });
  assert.equal(ok.path, `/projects?new=spec&handoff=${TOKEN}`);
  assert.equal(F.normalizeHandoff({ token: TOKEN, status: 'sign_up', path: 'https://evil.test/projects?new=spec' }), null);
  assert.equal(F.normalizeHandoff({ token: 'short', status: 'failed' }), null);
  assert.equal(F.normalizeHandoff({ token: TOKEN, status: 'whatever' }), null);
});

t('the conversation goes to the server as text only; a kept history comes back with its cards; a card updates everywhere', () => {
  const msgs = [{ role: 'user', content: 'hi' }, { role: 'assistant', content: 'ok', applied: [{ id: 'p-1', field_id: '3_2', status: 'applied' }] }];
  assert.deepEqual(F.forServer(msgs), [{ role: 'user', content: 'hi' }, { role: 'assistant', content: 'ok' }]);
  const rows = F.fromHistory([{ role: 'user', text: 'hi' }, { role: 'assistant', text: 'ok', applied: [{ id: 'p-1', field_id: '3_2', status: 'applied' }] }, { role: 'x', text: 'no' }]);
  assert.equal(rows.length, 2);
  assert.equal(rows[1].applied[0].id, 'p-1');
  const s = F.updateCard({ msgs: rows, draft: null }, { id: 'p-1', field_id: '3_2', status: 'undone' });
  assert.equal(s.msgs[1].applied[0].status, 'undone');
});

// ── the card of an operation (owner 2026-12-25) ──────────────────────────────
const OP = { name: 'order_draft.create', kind: 'draft', id: 'card_1', die: 'Demo die', config: 'M1', lines: [] };

t('an operation arrives with the reply; a broken or unknown one is dropped, the text stays', () => {
  assert.deepEqual(F.chatReplyFrom(200, { reply: 'Below.', operation: OP }).operation, OP);
  for (const bad of [null, 'x', [], {}, { ...OP, kind: 'execute' }, { ...OP, kind: 'toString' }, { ...OP, lines: null }, { ...OP, id: 7 }, { ...OP, die: undefined },
    { name: 'x', kind: 'refused' }, { name: 'x', kind: 'choose', options: 'none' }]) {
    const r = F.chatReplyFrom(200, { reply: 'Below.', operation: bad });
    assert.equal(r.reply, 'Below.');
    assert.equal(r.operation, undefined, JSON.stringify(bad));
  }
  assert.equal(F.normalizeOperation({ name: 'x', kind: 'refused', reason: 'no_right' }).kind, 'refused');
});

t('a change of a draft and an answer about the BOM: each needs its place and its list', () => {
  const edit = { name: 'order_draft.edit', kind: 'edit', id: 'card_2', die: 'Demo die', config: 'M1', lines: [] };
  const parts = { name: 'bom.gaps', kind: 'parts', die: 'Demo die', config: 'M1', groups: [] };
  for (const good of [edit, parts]) assert.deepEqual(F.normalizeOperation(good), good);
  for (const bad of [{ ...edit, id: undefined }, { ...edit, lines: undefined }, { ...edit, config: 3 }, { ...parts, groups: {} }, { ...parts, die: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('the cards of a circuit board and of a shop number: place, part or order, and an id even when there is nothing to save', () => {
  const at = { die: 'Demo die', config: 'M1' }, part = { id: 'pt_1', name: { en: 'Board', zh: '' } };
  const set = { name: 'board.record', kind: 'board_set', id: '', ...at, part, files_out: [], set: null, blocked: 'no_gerber' };
  const check = { name: 'board.check', kind: 'board_check', ...at, part, newer: [], set: null, offer: null };
  const shop = { name: 'order.shop_number', kind: 'shop_number', id: 'card_3', ...at, order: { id: 'po_1', number: 'PO-1' }, shop: { number: 'W1', on: '2026-12-25' }, was: null };
  for (const good of [set, check, shop]) assert.deepEqual(F.normalizeOperation(good), good);
  for (const bad of [{ ...set, id: undefined }, { ...set, part: null }, { ...set, files_out: undefined }, { ...check, newer: null }, { ...check, die: 1 }, { ...shop, shop: undefined }, { ...shop, id: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('a goods receipt: its order, its positions and an id', () => {
  const card = { name: 'order.receive', kind: 'receipt', id: 'card_4', die: 'Demo die', config: 'M1', order: { id: 'po_1', number: 'PO-1', status: 'placed' }, supplier: '', on: '2026-12-25', note: '',
    lines: [{ part_id: 'pt_1', name: { en: 'Shaft', zh: '' }, qty: 20, came: 5, now: 10 }], open: 1, left_out: [], expires_at: 1 };
  assert.deepEqual(F.normalizeOperation(card), card);
  for (const bad of [{ ...card, id: undefined }, { ...card, order: undefined }, { ...card, lines: undefined }, { ...card, die: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('fields of a production: their rows and an id', () => {
  const yes = { en: 'Done', zh: '已完成' }, card = { name: 'schedule.fill', kind: 'fields', id: 'card_5', die: 'Demo die', config: 'M1', title: yes, tab: 'timeline',
    rows: [{ of: yes, field: yes, was: { en: '', zh: '' }, now: yes }], left_out: [], expires_at: 1 };
  assert.deepEqual(F.normalizeOperation(card), card);
  for (const bad of [{ ...card, id: undefined }, { ...card, rows: undefined }, { ...card, config: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('prices and purchases: the same card, its tab says where the result stands', () => {
  const x = { en: 'x', zh: '' }, card = { name: 'order.prices', kind: 'fields', id: 'card_7', die: 'Demo die', config: 'M1', title: x, tab: 'orders', order: { id: 'po_1', number: 'PO-1', status: 'draft' },
    rows: [{ of: x, field: x, was: x, now: x }], left_out: [], expires_at: 1 };
  for (const good of [card, { ...card, name: 'shop_order.record', order: undefined }, { ...card, name: 'stock.correct', tab: 'stock', order: undefined }]) assert.deepEqual(F.normalizeOperation(good), good);
  assert.equal(F.normalizeOperation({ ...card, rows: undefined }), null);
});

t('fields of a project: the project instead of the die and the configuration', () => {
  const yes = { en: 'Quote', zh: '报价' }, card = { name: 'project.fields', kind: 'fields', id: 'card_6', project_id: 'demo', title: yes, tab: '', rows: [{ of: null, field: yes, was: yes, now: yes }], left_out: [], expires_at: 1 };
  assert.deepEqual(F.normalizeOperation(card), card);
  for (const bad of [{ ...card, project_id: undefined }, { ...card, project_id: 7 }, { ...card, rows: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('a prepared message: a text and its place, nothing to write', () => {
  const card = { name: 'message.prepare', kind: 'message', project_id: 'demo', title: { en: 'Demo', zh: '' }, tab: 'messages', text: 'Hello' };
  const there = { ...card, project_id: undefined, die: 'Demo die', config: 'M1', tab: 'discussion' };
  for (const good of [card, there]) assert.deepEqual(F.normalizeOperation(good), good);
  for (const bad of [{ ...card, project_id: undefined }, { ...card, text: undefined }, { ...there, config: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('a place to open: the name of the place, nothing to write', () => {
  const card = { name: 'page.open', kind: 'page', page: 'tests', where: 'production', view: 'tests', die: 'Demo die', config: 'M1', title: { en: 'Demo', zh: '' } };
  assert.deepEqual(F.normalizeOperation(card), card);
  for (const bad of [{ ...card, page: undefined }, { ...card, where: 7 }, { ...card, view: undefined }]) assert.equal(F.normalizeOperation(bad), null);
  assert.equal(assistantPageHref(card), '/production/Demo%20die/M1/tests');
  assert.equal(assistantPageHref({ page: 'contract', where: 'project', view: 'contract', project_id: 'demo' }), '/projects/demo/contract');
  assert.equal(assistantPageHref({ page: 'companies', where: 'admin', view: 'directory' }), '/?tab=admin&section=directory');
  assert.equal(assistantPageHref({ page: 'companies', where: 'admin', view: '//elsewhere' }), null);
  assert.equal(assistantPageHref({ page: 'catalog', where: 'app', view: 'motors' }), null);
  assert.equal(assistantPageHref({ page: 'tests', where: 'production', view: 'tests' }), null);
});

t('an answer about the BOM: its groups are a list, the numbers of the assembly stay as they came', () => {
  const card = { name: 'bom.missing', kind: 'parts', about: 'missing', die: 'Demo die', config: 'M1', categories: [], total: 6, here: 2, motors: 2, motors_from: 'person', starts_on: '', offer: null,
    groups: [{ reason: 'coming', list: '', rows: [{ part_id: 'pt_1', name: { en: 'Shaft', zh: '' }, need: 4, came: 1, coming: 3, expected: '2026-12-30' }] }] };
  assert.deepEqual(F.normalizeOperation(card), card);
  for (const bad of [{ ...card, groups: undefined }, { ...card, config: undefined }]) assert.equal(F.normalizeOperation(bad), null);
});

t('the content of a card never goes back to the model', () => {
  let s = F.addUserMessage(F.initialFlow(), 'order CNC');
  s = F.receiveReply(s, F.chatReplyFrom(200, { reply: 'Below.', operation: OP }));
  assert.deepEqual(s.msgs[1].operation, OP);
  assert.deepEqual(F.forServer(s.msgs), [{ role: 'user', content: 'order CNC' }, { role: 'assistant', content: 'Below.' }]);
});

t('what is left out is grouped by reason and by the order that holds it', () => {
  const rows = [{ reason: 'in_order', number: 'PO-1', word: 'a' }, { reason: 'no_quantity', word: 'b' }, { reason: 'in_order', number: 'PO-1', word: 'c' }, { reason: 'in_order', number: 'PO-2', word: 'd' }];
  assert.deepEqual(F.groupLeftOut(rows).map((g) => [g.reason, g.number, g.rows.length]), [['in_order', 'PO-1', 2], ['no_quantity', undefined, 1], ['in_order', 'PO-2', 1]]);
});
