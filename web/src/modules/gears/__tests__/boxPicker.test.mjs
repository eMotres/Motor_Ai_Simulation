// node --test: the gearbox picker as rendered (components/BoxPicker.tsx): the selector, the table of the chosen scope, the stages and ratio in a row, the Open button.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';

let build = null;
try { ({ build } = await import('esbuild')); } catch { /* no bundler */ }
const t = build ? test : test.skip;
const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const rel = (p) => resolve(src, p).split('\\').join('/');
const tmp = mkdtempSync(join(tmpdir(), 'box-picker-'));
let m = null;
if (build) {
  writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '${rel('i18n/core.ts')}';
import BoxPicker from '${rel('modules/gears/components/BoxPicker.tsx')}';
import enG from '${rel('locales/en/gears.json')}';
export const makeI18n = (lng) => createI18n({ lng, resources: { en: { gears: enG } } });
export const picker = (i18n, props) => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n }, React.createElement(BoxPicker, props)));
`);
  await build({ entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm', outfile: join(tmp, 'bundle.mjs'), jsx: 'automatic', logLevel: 'error',
    nodePaths: [resolve(src, '..', 'node_modules')], define: { 'import.meta.env': '{"DEV":false,"VITE_API_URL":"http://api.test"}' },
    banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" } });
  m = await import(pathToFileURL(join(tmp, 'bundle.mjs')).href);
}
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const ready = (i) => new Promise((r) => (i.isInitialized ? r() : i.on('initialized', () => r())));

const item = (id, scope, over = {}) => ({ id, name: `box ${id}`, scope, state: 'active', version: 1, created_at: '2026-11-01T10:00:00Z', updated_at: '2026-11-01T10:00:00Z', author: 'a', updated_by: 'a',
  core_version: 'c', request_hash: 'h', flags: [], response_stale: false, has_response: true, project_title: scope === '_workspace' ? null : `Title ${scope}`, ratio: 3,
  stages: [{ name: 's', kind: 'spur_pair', z: { gear1: 20, gear2: 60 }, module_mm: 1 }], ...over });
const index = { items: [item('gb_00000000000000a1', 'alpha'), item('gb_00000000000000a2', 'alpha', { state: 'archived', name: 'old box' }),
  item('gb_00000000000000b1', 'beta', { name: 'Planetary drive', stages: [{ name: 'p', kind: 'planetary', z: { sun: 20, planet: 15, ring: 50 }, module_mm: 1.5 }], ratio: null })],
  scopes: [{ scope: 'alpha', project_title: 'Title alpha', active: 1, archived: 1, updated_at: 'x' }, { scope: 'beta', project_title: 'Title beta', active: 1, archived: 0, updated_at: 'x' }], unreadable: [] };

t('All projects lists every scope with project, stages, ratio and an Open button; the archived one stays behind the toggle', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const html = m.picker(i18n, { index, sel: '*', onSel() {}, showArchived: false, onShowArchived() {}, onOpen() {}, onToggleState() {} });
  assert.match(html, /data-testid="gears-box-gb_00000000000000a1"/);
  assert.match(html, /data-testid="gears-box-gb_00000000000000b1"/);
  assert.doesNotMatch(html, /gears-box-gb_00000000000000a2/);
  assert.match(html, /Title alpha \(alpha\)/);
  assert.match(html, /spur_pair 20\/60 m1/);
  assert.match(html, /planetary sun 20 planet 15 ring 50 m1\.5/);
  assert.match(html, /3:1/);
  assert.match(html, /data-testid="gears-open-gb_00000000000000a1"/);
  assert.match(html, /All projects \(2\)/);                                               // the selector's current value
});

t('one project: only its gearboxes; with the toggle its archived ones too; an empty project says so', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const one = m.picker(i18n, { index, sel: 'beta', onSel() {}, showArchived: true, onShowArchived() {}, onOpen() {} });
  assert.match(one, /gb_00000000000000b1/); assert.doesNotMatch(one, /gb_00000000000000a1/);
  const arch = m.picker(i18n, { index, sel: 'alpha', onSel() {}, showArchived: true, onShowArchived() {}, onOpen() {} });
  assert.match(arch, /gb_00000000000000a2/); assert.match(arch, /data-state="archived"/);
  const none = m.picker(i18n, { index, sel: 'newproject', onSel() {}, showArchived: false, onOpen() {} });
  assert.match(none, /data-testid="gears-picker-empty"/);
});

t('the "With motor" use (no archive button) offers Open only', async () => {
  const i18n = m.makeI18n('en'); await ready(i18n);
  const html = m.picker(i18n, { index, sel: '*', onSel() {}, showArchived: false, onOpen() {}, testId: 'gears-motor-picker' });
  assert.match(html, /gears-motor-picker-table/); assert.doesNotMatch(html, /gears-toggle-/);
});
