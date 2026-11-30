// node --test: the state of the Order panel (owner 2026-11-30: the "Make order" button was grey and said nothing).
import test from 'node:test';
import assert from 'node:assert/strict';
import { orderReason, preselectSupplier } from '../orderReadiness.ts';

const ok = { picked: 2, supplier: 's1', motorsOk: true, qtysOk: true, sparesOk: true };

test('no part ticked -> disabled with its reason; a part but no manufacturer -> disabled with the reason; both -> enabled', () => {
  assert.equal(orderReason({ ...ok, picked: 0, supplier: '' }), 'nothing_picked');
  assert.equal(orderReason({ ...ok, supplier: '' }), 'no_supplier');
  assert.equal(orderReason(ok), null);
});

test('the other inputs have their own reasons, in a fixed order', () => {
  assert.equal(orderReason({ ...ok, motorsOk: false }), 'bad_motors');
  assert.equal(orderReason({ ...ok, qtysOk: false }), 'bad_qty');
  assert.equal(orderReason({ ...ok, sparesOk: false }), 'bad_spares');
  assert.equal(orderReason({ ...ok, motorsOk: false, qtysOk: false }), 'bad_motors');
});

test('exactly one manufacturer is preselected, several are not, a choice is kept', () => {
  assert.equal(preselectSupplier([{ id: 'a' }], ''), 'a');
  assert.equal(preselectSupplier([{ id: 'a' }, { id: 'b' }], ''), '');
  assert.equal(preselectSupplier([], ''), '');
  assert.equal(preselectSupplier([{ id: 'a' }], 'z'), 'z');
});

// ── the panel as rendered: the reason is IN WORDS next to the disabled button (no tooltip needed) ───────────────────────────────────────
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const tmp = mkdtempSync(join(tmpdir(), 'order-panel-'));
const out = join(tmp, 'bundle.mjs');
const rel = (p) => resolve(src, p).split('\\').join('/');
writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '${rel('i18n/core.ts')}';
import BomOrder from '${rel('modules/production/components/BomOrder.tsx')}';
import enP from '${rel('locales/en/production.json')}';
import zhP from '${rel('locales/zh-CN/production.json')}';
export const makeI18n = (lng) => createI18n({ lng, resources: { en: { production: enP }, 'zh-CN': { production: zhP } } });
export const panel = (i18n, picked) => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n }, React.createElement(BomOrder, {
  ctx: { die: 'D', config: 'C', role: 'engineer', email: 'a@b', uiLang: 'en', canEdit: true, reload() {} }, parts: [{ id: 'p1', name: { en: 'Shaft', zh: '轴' } }],
  rows: [{ part_id: 'p1', qty_per_motor: 2, order_total: 20 }], picked: new Set(picked), orderQuantity: 10, lang: 'en', onUnpick() {}, onDone() {} })));
`);
await build({ entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm', outfile: out, jsx: 'automatic', logLevel: 'error',
  nodePaths: [resolve(src, '..', 'node_modules')], define: { 'import.meta.env': '{"DEV":false,"VITE_API_URL":"http://api.test"}' },
  banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" } });
const m = await import(pathToFileURL(out).href);
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const ready = (i) => new Promise((r) => (i.isInitialized ? r() : i.on('initialized', () => r())));

test('rendered: a part is ticked, no manufacturer chosen -> the button is disabled and the words say why', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const html = m.panel(i18n, ['p1']);
  assert.match(html, /data-testid="order-make"[^>]*disabled|disabled[^>]*data-testid="order-make"/);
  assert.match(html, /data-testid="order-why"[^>]*>Choose a manufacturer\.</);
  assert.ok(html.includes('Shaft') && !html.includes('data-testid="order-result"'));
});

test('rendered: nothing ticked -> the other reason; in Chinese too', async () => {
  const en = m.makeI18n('en'); await ready(en);
  assert.match(m.panel(en, []), />Tick at least one part\.</);
  const zh = m.makeI18n('zh-CN'); await ready(zh);
  assert.match(m.panel(zh, []), />请至少勾选一个零件。</);
});
