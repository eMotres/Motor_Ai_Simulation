// node --test: "What you need to do" on top of the Production list (owner 2026-12-17), server-rendered with the real EN / zh-CN
// locale files: one sentence and one button per row, the NDA first, nothing waiting = one line.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const tmp = mkdtempSync(join(tmpdir(), 'todo-panel-'));
const out = join(tmp, 'bundle.mjs');
const rel = (p) => resolve(src, p).split('\\').join('/');
writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '${rel('i18n/core.ts')}';
import { TodoList } from '${rel('modules/production/components/TodoPanel.tsx')}';
import enP from '${rel('locales/en/production.json')}';
import zhP from '${rel('locales/zh-CN/production.json')}';
export const makeI18n = (lng) => createI18n({ lng, resources: { en: { production: enP }, 'zh-CN': { production: zhP } } });
export const view = (i18n, rows) => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n }, React.createElement(TodoList, { rows, onOpen() {} })));
`);
await build({ entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm', outfile: out, jsx: 'automatic', logLevel: 'error',
  nodePaths: [resolve(src, '..', 'node_modules')], define: { 'import.meta.env': '{"DEV":false,"VITE_API_URL":"http://api.test"}' },
  banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" } });
const m = await import(pathToFileURL(out).href);
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const ready = (i) => new Promise((r) => (i.isInitialized ? r() : i.on('initialized', () => r())));
const decode = (s) => s.replace(/<style[^>]*>[^<]*<\/style>/g, '').replace(/&#x27;|&#39;/g, "'").replace(/&quot;/g, '"').replace(/&amp;/g, '&');

const rows = [
  { kind: 'messages', die: 'CIANO28 80 ff3e', config: 'L8', designation: 'CIANO28 80_8 72R4SY', tab: 'discussion', count: 3 },
  { kind: 'prices', die: 'CIANO28 80 ff3e', config: 'L8', designation: 'CIANO28 80_8 72R4SY', tab: 'quotes', order_id: 'o1', number: 'PO-7', lines: 4 },
  { kind: 'nda', die: 'CILN28 200', config: 'L65', tab: null },
];

test('EN: one sentence and one button per row, the NDA first, the motor named by its designation', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const html = decode(m.view(i18n, rows));
  assert.ok(html.includes('What you need to do'), html);
  const at = (s) => html.indexOf(s);
  assert.ok(at('CILN28 200 / L65: sign the NDA') >= 0 && at('CILN28 200 / L65: sign the NDA') < at('order PO-7'), html);
  assert.ok(html.includes('CIANO28 80_8 72R4SY: order PO-7 waits for your prices (lines: 4).'), html);
  assert.ok(html.includes('new messages (unread: 3)'), html);
  for (const b of ['Sign the NDA', 'Enter prices', 'Read']) assert.ok(html.includes(`>${b}</button>`), b);
  assert.ok(!/variant="caption"|MuiFormHelperText/.test(html));
});

test('zh-CN: the same rows in Chinese', async () => {
  const i18n = m.makeI18n('zh-CN'); await ready(i18n);
  const html = decode(m.view(i18n, rows));
  assert.ok(html.includes('您需要处理的事项'), html);
  assert.ok(html.includes('订单 PO-7 等待您报价'), html);
  assert.ok(html.includes('>填写报价</button>'), html);
});

test('nothing waiting: one line says so', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const html = decode(m.view(i18n, []));
  assert.ok(html.includes('Nothing is waiting for you.'), html);
  assert.ok(!html.includes('<button'), html);
});
