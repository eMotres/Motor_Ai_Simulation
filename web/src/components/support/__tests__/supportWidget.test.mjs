// node --test — the help widget's contract, checked on its SOURCE and its strings
// (the repo's node tests cannot render React; the behaviour itself is in
// lib/supportFlow.ts, tested in lib/__tests__/supportFlow.test.mjs).
//
// Owner decisions 2026-10-05 pinned here:
//   * no separate Report form or tab: only Ask and My tickets;
//   * the draft card has Send, Dismiss and editable type / title / description;
//   * answers are rendered through the markdown renderer, never as raw HTML
//     (no dangerouslySetInnerHTML in the support components);
//   * UI strings: EN and a FULL ZH mirror, no mixed languages, none hard-coded in
//     the components, and no small print (no font size under 12 px);
//   * the widget sends the session context with chat and ticket and installs the
//     failed-call recorder.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = join(HERE, '..', '..', '..');
const read = (...p) => readFileSync(join(SRC, ...p), 'utf8');
const widget = read('components', 'support', 'SupportWidget.tsx');
const card = read('components', 'support', 'TicketDraftCard.tsx');
const operation = read('components', 'support', 'OperationCard.tsx');
const boards = read('components', 'support', 'BoardCards.tsx');
const md = read('components', 'support', 'SupportMarkdown.tsx');
const en = JSON.parse(read('locales', 'en', 'support.json'));
const zh = JSON.parse(read('locales', 'zh-CN', 'support.json'));

const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) =>
  v && typeof v === 'object' ? flat(v, p ? `${p}.${k}` : k) : [[p ? `${p}.${k}` : k, v]]);
const CJK = /[㐀-鿿]/;
const LATIN_WORD = /[A-Za-z]{3,}/g;

test('there is no Report form or tab: only Ask and My tickets', () => {
  assert.ok(!/value="report"/.test(widget) && !/'report'/.test(widget));
  assert.ok(!/Report/.test(widget + card), 'no "Report" anywhere in the widget');
  assert.ok(!/submitTicket\(\{\s*type: rtype/.test(widget), 'the manual form is gone');
  const tabs = [...widget.matchAll(/<Tab label=\{t\('([^']+)'\)\} value="([^"]+)"/g)].map((m) => m[2]);
  assert.deepEqual(tabs, ['ask', 'tickets']);
  assert.match(widget, /\{user && \(\s*<Tabs/, 'a visitor sees no tab bar');
});

test('the draft card: editable type, title and description; Send and Dismiss', () => {
  for (const key of ['draft.send', 'draft.dismiss', 'draft.titleLabel', 'draft.descriptionLabel', 'draft.typeLabel', 'draft.attached']) {
    assert.ok(card.includes(`t('${key}'`), key);
  }
  assert.match(card, /onEdit\(\{ type: v \}\)/);
  assert.match(card, /onEdit\(\{ title: e\.target\.value \}\)/);
  assert.match(card, /onEdit\(\{ description: e\.target\.value \}\)/);
  assert.match(card, /onClick=\{onSend\}/);
  assert.match(card, /onClick=\{onDismiss\}/);
  assert.match(card, /disabled=\{!signedIn \|\| !canSend\(flow\)\}/, 'Send needs a title and a signed-in user');
  for (const k of ['bug', 'feature', 'question', 'account']) assert.ok(en.type[k] && zh.type[k], k);
});

test('Send goes through the confirm flow with the context; nothing is filed from the chat call', () => {
  assert.match(widget, /runConfirm\(flowRef\.current, submitTicket, context\(\), setFlow\)/);
  // ONE assistant (2026-11-11): the context rides only for a signed-in caller; inside a Specification the place (project, fill mode) too
  // a visitor sends only the language and the validated tab / sub ids (buildAnonContext), never the snapshot
  assert.match(widget, /askAssistant\(msgs, user \? context\(\) : buildAnonContext\(\{ tab: activeTab, lang: [^)]*\), lang, spec \? \{ projectId: spec\.projectId, fill: fill && canApply \}\s*: activeTab === 'development' && placeProject \? \{ projectHelpId: placeProject\.projectId \}\s*: activeTab === 'production' && placeProduction \? \{ production: placeProduction \} : undefined\)/);
  assert.match(widget, /await ask\(next\.msgs\)/);
  assert.doesNotMatch(widget, /t\('demo'\)/);
  assert.match(widget, /installFailedCallRecorder\(/);
  assert.ok(!/submitTicket\(/.test(widget.replace('runConfirm(flowRef.current, submitTicket', '')), 'submitTicket is only reachable through runConfirm');
});

test('assistant answers are rendered as sanitised markdown, user text as plain text', () => {
  assert.match(widget, /<SupportMarkdown text=\{m\.content\} \/>/);
  const code = (src) => src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');   // comments may talk about it
  for (const [name, src] of [['widget', widget], ['card', card], ['markdown', md]]) {
    assert.ok(!/dangerouslySetInnerHTML|innerHTML|insertAdjacentHTML|document\.write/.test(code(src)), `${name}: raw HTML sink`);
  }
  assert.match(md, /rel="noopener noreferrer"/);
  assert.match(md, /const place = linkPlace\(n\.href, inlineText\(n\.c\)\)/);
  assert.match(md, /from '\.\.\/\.\.\/lib\/supportMarkdown'/);
});

test('every t() key the components use exists in EN and in ZH', () => {
  // a call with { ns: 'common' } reads the common namespace, not support.json
  const calls = [...(widget + card).matchAll(/\bt\('([A-Za-z0-9_.]+)'(,\s*\{[^}]*ns:\s*'common'[^}]*\})?/g)];
  const keys = new Set(calls.filter((m) => !m[2]).map((m) => m[1]));
  const commonKeys = calls.filter((m) => m[2]).map((m) => m[1]);
  const enMap = new Map(flat(en));
  const zhMap = new Map(flat(zh));
  const common = (lg) => new Map(flat(JSON.parse(readFileSync(new URL(`../../../locales/${lg}/common.json`, import.meta.url), 'utf8'))));
  for (const k of commonKeys) assert.ok(common('en').has(k) && common('zh-CN').has(k), `common.json missing ${k}`);
  for (const k of keys) {
    assert.ok(enMap.has(k), `EN missing ${k}`);
    assert.ok(zhMap.has(k), `ZH missing ${k}`);
  }
  // template keys (type.<k>, status.<k>)
  for (const k of ['bug', 'feature', 'question', 'account']) assert.ok(enMap.has(`type.${k}`) && zhMap.has(`type.${k}`));
  for (const k of ['open', 'in_progress', 'resolved', 'closed']) assert.ok(enMap.has(`status.${k}`) && zhMap.has(`status.${k}`));
});

test('ZH is a full mirror: same keys, same placeholders, Chinese text, no mixed languages', () => {
  const enMap = new Map(flat(en));
  const zhMap = new Map(flat(zh));
  assert.deepEqual([...zhMap.keys()].sort(), [...enMap.keys()].sort(), 'identical key sets');
  const ph = (s) => [...String(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  const allowedLatin = new Set(['vadim', 'motresres', 'com', 'AeroStator', 'Google', 'Gemini', 'BOM', 'Gerber']);   // the Gemini notice names its provider; BOM and Gerber are the words of the Chinese pages too
  for (const [k, v] of zhMap) {
    assert.deepEqual(ph(v), ph(enMap.get(k)), `${k}: placeholders`);
    assert.ok(CJK.test(v), `${k}: the ZH string has no Chinese`);
    const latin = (v.replace(/\{\w+\}/g, '').replace(/[\w.+-]+@[\w-]+(\.[\w-]+)+/g, '').match(LATIN_WORD) ?? []).filter((w) => !allowedLatin.has(w));
    assert.deepEqual(latin, [], `${k}: English words inside the ZH string`);
  }
  for (const [k, v] of enMap) assert.ok(!CJK.test(v), `${k}: Chinese inside the EN string`);
});

test('no user-visible English is hard-coded in the components, and no small print', () => {
  for (const [name, src] of [['widget', widget], ['card', card], ['operation', operation.replaceAll('=> Promise<', '')], ['boards', boards]]) {
    const jsxText = [...src.matchAll(/>\s*([A-Za-z][A-Za-z ,.'’!?-]{3,})\s*</g)].map((m) => m[1]);
    assert.deepEqual(jsxText, [], `${name}: JSX text that is not translated`);
    const attrs = [...src.matchAll(/(?:label|placeholder|title|aria-label)="([^"{]+)"/g)].map((m) => m[1]);
    assert.deepEqual(attrs, [], `${name}: attribute text that is not translated`);
    for (const m of src.matchAll(/fontSize:\s*([0-9.]+)/g)) {
      assert.ok(Number(m[1]) >= 12, `${name}: font size ${m[1]} is small print`);
    }
  }
});

test('the namespace is registered, so the lazy loader finds support.json', () => {
  const core = read('i18n', 'core.ts');
  assert.match(core, /NAMESPACES = \[[^\]]*'support'[^\]]*\] as const/);
});

test('My tickets has a New ticket button that goes to Ask with the box focused (one path, no second form)', () => {
  assert.match(widget, /data-testid="new-ticket"/);
  assert.match(widget, /startNewTicket = \(\) => \{ setNewTicket\(true\); setTab\('ask'\); \}/);
  assert.match(widget, /inputRef\.current\?\.focus\(\)/);
  assert.match(widget, /newTicketPlaceholder/);
});

// The card of an operation (owner 2026-12-25)
test('the operation card: every word exists in both languages, the draft is written only by the button, the rest opens the page', () => {
  const words = [...operation.matchAll(/t\(\s*'([\w.]+)'/g), ...(operation + boards).matchAll(/'(operation\.[\w.]+)'/g)].map((m) => m[1]);
  assert.ok(words.length > 15);
  const known = new Set(flat(en).map(([k]) => k));
  for (const k of words) assert.ok(known.has(k), k);
  assert.equal([...operation.matchAll(/assistantConfirm(?:Own)?\(/g)].length, 3);
  assert.equal([...operation.matchAll(/try \{ setMade\(at\.own \? takeOver\(await developmentApi\.assistantConfirmOwn\([^;]*: at\.project_id \? await developmentApi\.assistantConfirm\([^;]*: await productionApi\.assistantConfirm\(/g)].length, 1, 'one press, of a project, of a production or of neither');
  assert.ok(!/postThread|createThread|addMessage|sendMessage/.test(operation), 'a prepared message is never sent from the card');
  assert.match(operation, /data-testid="operation-create"[^>]*onClick=\{\(\) => void create\(/);
  assert.ok(!/cancelOrder|deleteOrder|placeOrder|markPaid/.test(operation + boards), 'no step of an order is taken here');
  assert.ok(!/productionApi|recordBoardSet/.test(boards), 'a card of a board writes nothing itself');
  assert.match(widget, /user && [\s\S]{0,40}m\.operation/, 'a visitor sees no operation card');
});

const python = (f) => readFileSync(join(SRC, '..', '..', 'src', 'motor_ai_sim', 'production', f), 'utf8');
test('every reason and code the server can send has its words', () => {
  const server = ['assistant_orders.py', 'assistant_edit.py', 'assistant_routes.py', 'assistant_store.py', 'assistant_boards.py', 'assistant_receipts.py', 'assistant_fields.py', 'assistant_purchase.py', 'assistant_words.py',
    'assistant_life.py', '../assistant_mine.py', '../development/assistant_projects.py'].map(python).join('\n');
  const refused = new Set([...server.matchAll(/Refused\("(\w+)"/g)].map((m) => m[1]));
  const left = new Set([...server.matchAll(/"reason": "(\w+)"/g)].map((m) => m[1]).filter((r) => !refused.has(r) && !(r in en.operation.refused) && !(r in en.operation.board.out)));
  assert.ok(refused.size > 8 && left.size > 3);
  for (const r of refused) assert.ok(en.operation.refused[r], `refused.${r}`);
  for (const r of left) assert.ok(en.operation.left[r], `left.${r}`);
  const codes = [...server.matchAll(/"(\w+)": \(4\d\d, "/g)].map((m) => m[1]);
  assert.ok(codes.length >= 4);
  for (const c of codes) assert.ok(en.operation.error[c], `error.${c}`);
  // a circuit board: why a file is out of the set, why the set cannot be saved, why the order leaves the board out, what changed meanwhile
  const board = python('assistant_boards.py');
  const said = (from, to) => [...board.slice(board.indexOf(from), board.indexOf(to, board.indexOf(from))).matchAll(/"(\w+)" (?:if|else)|else "(\w+)"/g)].map((m) => m[1] ?? m[2]);
  const out = said('"reason": "no_role" if', '\n'), blocked = said('blocked = (', '\n    card =');
  assert.ok(out.length === 4 && blocked.length === 3, `${out} / ${blocked}`);
  for (const r of [...out, 'replaced', 'no_file']) assert.ok(en.operation.board.out[r], `board.out.${r}`);
  for (const r of [...blocked, 'same']) assert.ok(en.operation.board.blocked[r], `board.blocked.${r}`);
  for (const r of ['board', 'board_no_set', 'board_no_gerber']) assert.ok(en.operation.left[r] && (python('assistant_orders.py') + python('board_sets.py')).includes(`"${r}"`), `left.${r}`);
  for (const c of ['board_changed', 'shop_number_changed']) assert.ok(en.operation.error[c] && (python('board_sets.py') + python('order_flow.py')).includes(`"${c}"`), `error.${c}`);
  // a goods receipt: what the store itself refuses at the press
  for (const c of ['received_meanwhile', 'over_received', 'not_ordered', 'unknown_part']) assert.ok(en.operation.error[c] && (python('order_flow.py') + python('assistant_receipts.py')).includes(`"${c}"`), `error.${c}`);
  // every question of a card has its words
  const about = [...(server + python('assistant_reads.py')).matchAll(/Choose\((?:"(\w+)" if [^"]+(?:"add" )?else )?"(\w+)"(?! \+)/g)].flatMap((m) => [m[1], m[2]]).filter(Boolean);
  about.push(...[...python('../assistant_mine.py').matchAll(/_pick\(given, "\w+", "(\w+)"/g)].flatMap((m) => [m[1], `not_found_${m[1]}`]));   // one of several, or none of that name
  assert.ok(about.length >= 8 && about.includes('not_found_ticket') && about.includes('not_found_new') && about.includes('not_found_board') && about.includes('order'));
  for (const a of about) assert.ok(en.operation.choose[a], `choose.${a}`);
  // the answers about the BOM: the groups come from the tuples of reasons
  const reads = python('assistant_reads.py');
  for (const m of reads.matchAll(/Refused\("(\w+)"/g)) assert.ok(en.operation.refused[m[1]], `refused.${m[1]}`);
  const groups = new Set([...reads.matchAll(/for reason in \(([^)]*)\)/g)].flatMap((m) => [...m[1].matchAll(/"(\w+)"/g)].map((x) => x[1])));
  for (const m of reads.matchAll(/"(awaited_\w+|awaited)"/g)) groups.add(m[1]);
  groups.add('in_draft');
  assert.deepEqual([...groups].sort(), Object.keys(en.operation.parts.reason).sort());
  for (const a of ['not_ordered', 'gaps', 'several', 'drawing', 'supplier', 'price', 'awaited', 'missing']) assert.ok(en.operation.parts[a], a);
});

test('fields of a production and of a project: every refusal, choice and left-out row has its words', () => {
  const server = python('assistant_fields.py') + python('../development/assistant_projects.py') + python('../development/assistant_routes.py') + python('assistant_open.py') + python('../development/assistant_spec.py') + python('../development/assistant_sheets.py');
  const said = (re) => [...new Set([...server.matchAll(re)].map((m) => m[1]))];
  const refused = said(/Refused\("(\w+)"/g), choose = said(/Choose\("(\w+)"/g), left = [...said(/"reason": "(\w+)"/g), ...said(/"(spec_\w+)"/g), ...said(/"(sheet_\w+)"/g)], codes = said(/"(\w+)": \(4\d\d, "/g);
  assert.ok(refused.length > 25 && choose.length > 8 && left.length > 2, `${refused.length} ${choose.length} ${left.length}`);
  for (const r of refused) assert.ok(en.operation.refused[r], `refused.${r}`);
  for (const r of choose) assert.ok(en.operation.choose[r], `choose.${r}`);
  for (const r of left) assert.ok(en.operation.left[r] ?? en.operation.refused[r], `left.${r}`);
  for (const c of codes) assert.ok(en.operation.error[c], `error.${c}`);
  for (const c of [...python('../development/assistant_spec.py').matchAll(/\("(\w+)", models\.\w+_errors/g)].map((m) => m[1])) assert.ok(en.operation.spec.check[c], `spec.check.${c}`);
  const warned = [...python('../development/typed_spec.py').matchAll(/"level": "warning", "code": "(\w+)"/g)].map((m) => m[1]);
  assert.ok(warned.length > 7);
  for (const c of warned) assert.ok(en.operation.spec.check[c], `spec.check.${c}`);
});

