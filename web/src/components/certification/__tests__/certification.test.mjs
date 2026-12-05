// node --test: the project's Certification section (owner 2026-12-05), RENDERED server-side with the REAL EN and zh-CN locale files
// (esbuild bundles the real components, as catalogByDieRender.test.mjs does): the form for an editor, the read-only summary for a
// reader, the standards from the list in the reader's language, a removed standard still named, the history, no price word.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const tmp = mkdtempSync(join(tmpdir(), 'cert-test-'));
const out = join(tmp, 'bundle.mjs');
const rel = (p) => resolve(src, p).split('\\').join('/');

writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '${rel('i18n/core.ts')}';
import CertificationBody from '${rel('components/certification/CertificationBody.tsx')}';
export * as model from '${rel('components/certification/certificationModel.ts')}';
import en from '${rel('locales/en/certification.json')}';
import zh from '${rel('locales/zh-CN/certification.json')}';
export const makeI18n = (lng) => createI18n({ lng, resources: { en: { certification: en }, 'zh-CN': { certification: zh } } });
const noop = () => {};
export const render = (i18n, props) => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n },
  React.createElement(CertificationBody, { busy: false, err: null, saved: false, note: '', isAdmin: false, editorOpen: false,
    onPatch: noop, onSave: noop, onDiscard: noop, onErrClose: noop, onNote: noop, onUpload: noop, onRemove: noop, onDownload: noop, onEditor: noop, onStandards: noop, ...props })));
`);
await build({
  entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm', outfile: out, jsx: 'automatic', logLevel: 'error',
  nodePaths: [resolve(src, '..', 'node_modules')], define: { 'import.meta.env': '{"DEV":false,"VITE_API_URL":"http://api.test"}' },
  banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" },
});
const m = await import(pathToFileURL(out).href);
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const ready = (i) => new Promise((r) => (i.isInitialized ? r() : i.on('initialized', () => r())));
const decode = (s) => s.replace(/&#x27;|&#39;/g, "'").replace(/&quot;/g, '"').replace(/&amp;/g, '&');

const STANDARDS = [
  { id: 'ce-lvd', code: 'CE - Low Voltage Directive 2014/35/EU', title: 'CE marking, Low Voltage Directive', description: 'Electrical safety.', zh: { title: 'CE 标志,低压指令', description: '电气安全。' } },
  { id: 'rohs', code: 'RoHS 2011/65/EU', title: 'Restriction of hazardous substances', description: 'Limits hazardous substances.' },
];
const FORM = { markets: ['EU', 'UK'], markets_other: 'Brazil', standards: ['ce-lvd', 'old-removed'], standards_other: 'ISO 13849', scope: 'complete_product',
  certifier: 'help_needed', wanted_date: '2027-03-31', notes: 'Outdoor use.' };
const view = (over = {}) => ({ project_id: 'p1', version: 2, form: FORM, can_edit: true, standards: STANDARDS, markets: m.model.MARKETS, max_file_mb: 20,
  files: [{ id: 'f1', name: 'requirements.pdf', note: 'our list', size: 2048, sha256: 'abc', uploaded_at: '2026-12-05T10:00:00+00:00', uploader_email: 'member@example.test', archived: false }],
  history: [{ at: '2026-12-05T10:05:00+00:00', by: 'owner@example.test', version: 2, changes: [{ field: 'scope', from: 'machine_only', to: 'complete_product' },
    { field: 'standards', from: [], to: ['ce-lvd'] }] }], ...over });

for (const [lng, words] of [['en', { markets: 'Target markets', save: 'Save', ro: 'View only', complete: 'Complete product with our machine inside' }],
  ['zh-CN', { markets: '目标市场', save: '保存', ro: '仅查看', complete: '内含我们电机的完整产品' }]]) {
  test(`${lng}: an editor sees the form with the standards from the list, the files and the history`, async () => {
    const i18n = m.makeI18n(lng); await ready(i18n);
    const html = decode(m.render(i18n, { view: view(), draft: FORM }));
    assert.ok(html.includes(words.markets) && html.includes(words.complete) && html.includes('data-testid="cert-save"'), html);
    for (const id of ['ce-lvd', 'rohs']) assert.ok(html.includes(`data-testid="cert-standard-${id}"`), id);
    assert.ok(html.includes('data-testid="cert-standard-old-removed"'), 'a standard removed from the list stays, named by its id');
    assert.ok(html.includes('RoHS 2011/65/EU') && html.includes('CE - Low Voltage Directive 2014/35/EU'), html);
    for (const mk of ['EU', 'UK', 'USA', 'Canada', 'China', 'other']) assert.ok(html.includes(`data-testid="cert-market-${mk}"`), mk);
    assert.ok(html.includes('requirements.pdf') && html.includes('our list') && html.includes('data-testid="cert-upload"'), html);
    assert.ok(html.includes('data-testid="cert-history"') && html.includes('owner@example.test'), html);
    assert.ok(!html.includes(words.ro) && !/cert-edit-standards/.test(html), 'no read-only chip, no list editor for a non-admin');
    assert.ok(!/certification\\.|[a-z]+\\.[a-z_]+Tip/.test(html.replace(/https?:[^"]+/g, '')), 'no raw translation key');
  });
  test(`${lng}: a reader sees the read-only summary: the values as text, no inputs, no upload or remove`, async () => {
    const i18n = m.makeI18n(lng); await ready(i18n);
    const html = decode(m.render(i18n, { view: view({ can_edit: false }), draft: FORM }));
    assert.ok(html.includes(words.ro) && html.includes('data-testid="cert-readonly"'), html);
    assert.ok(!html.includes('data-testid="cert-save"') && !html.includes('type="checkbox"') && !html.includes('data-testid="cert-upload"'), html);
    assert.ok(!html.includes('aria-label="' + (lng === 'en' ? 'Remove' : '移除') + '"'), html);
    assert.ok(html.includes('Brazil') && html.includes('ISO 13849') && html.includes('2027-03-31') && html.includes('Outdoor use.'), html);
    assert.ok(html.includes('CE - Low Voltage Directive 2014/35/EU') && html.includes('old-removed'), html);
  });
}

test('the standards list reads in the reader\'s language, falling back to English when there is no ZH text', () => {
  assert.equal(m.model.localized(STANDARDS[0], 'zh-CN').title, 'CE 标志,低压指令');
  assert.equal(m.model.localized(STANDARDS[0], 'en').title, 'CE marking, Low Voltage Directive');
  assert.equal(m.model.localized(STANDARDS[1], 'zh-CN').title, 'Restriction of hazardous substances');
});

test('the pure helpers: changed fields, picked standards (a removed one stays), history values, new ids', () => {
  const a = { ...FORM }; const b = { ...FORM, notes: 'x', markets: ['EU'] };
  assert.deepEqual(m.model.changedFields(a, b), ['markets', 'notes']);
  assert.deepEqual(m.model.changedFields(a, a), []);
  assert.deepEqual(m.model.pickedStandards(FORM, STANDARDS).map((p) => [p.id, !!p.standard]), [['ce-lvd', true], ['old-removed', false]]);
  assert.equal(m.model.valueText('standards', ['rohs'], STANDARDS), 'RoHS 2011/65/EU');
  assert.equal(m.model.valueText('markets', [], STANDARDS), '—');
  assert.equal(m.model.valueText('notes', '', STANDARDS), '—');
  assert.equal(m.model.newStandardId('UL 1004-1 (motors)', []), 'ul-1004-1-motors');
  assert.equal(m.model.newStandardId('UL 1004-1 (motors)', ['ul-1004-1-motors']), 'ul-1004-1-motors-2');
  assert.equal(m.model.newStandardId('###', []), 'standard');
});

test('the locale files carry no price word and the ZH mirror has every EN key', () => {
  const en = JSON.parse(readFileSync(resolve(src, 'locales/en/certification.json'), 'utf8'));
  const zh = JSON.parse(readFileSync(resolve(src, 'locales/zh-CN/certification.json'), 'utf8'));
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? keys(v, `${p}${k}.`) : [`${p}${k}`]));
  assert.deepEqual(keys(zh).sort(), keys(en).sort());
  assert.ok(!/price|quote|cost|\$|€|EUR|USD|价格|报价|费用/i.test(JSON.stringify(en) + JSON.stringify(zh)));
});
