// node --test: the specification of a project that is not a motor reads as ONE table on the motor's own page (owner 2026-12-25:
// "take the same interface and do everything on its basis", "the table view, no wizard here").  The lines come from the real
// schemas of the server; the table is the real component with the app's texts, rendered server-side.  Made-up values.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { controllerSheet, editorLayout, nextNo, typedSheet } from '../specSheet.ts';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const json = (p) => JSON.parse(readFileSync(p, 'utf8'));
const schemaOf = (kind) => json(resolve(src, '..', '..', `src/motor_ai_sim/development/${kind}_schema.json`));
const other = schemaOf('other'), propeller = schemaOf('propeller'), controller = schemaOf('controller');
const texts = { yes: 'Yes', no: 'No', source: (v) => `Source: ${v}`, nominal: (v) => `nominal ${v}` };
const field = (schema, id) => schema.sections.flatMap((s) => s.fields).find((f) => f.id === id);

const LONG = 'The unit asks to remove the current before it disconnects; it opens at once by itself only in an emergency, and says so on the bus.';
const VALUES = {
  title: 'Example unit', purpose: 'Line one.\nLine two.',
  requirements: [
    { no: 'R1', group: 'Electrical', parameter: 'Voltage', value: '48', unit: 'V', tolerance: '±2', priority: 'must', verification: 'test', source: 'proposal', note: 'Two units.', status: 'open' },
    { no: 'R2', group: 'Mechanical', parameter: 'Mass', value: '12', unit: 'kg', tolerance: 'at most', priority: 'should', verification: 'inspection', source: '', note: '', status: 'decided' },
    { no: 'R9', group: 'Electrical', parameter: 'Current', value: '30', unit: 'A', tolerance: '', priority: 'must', verification: 'calc', source: '', note: '', status: 'decided' },
  ],
  safety: [{ no: 'S1', item: LONG, status: 'open' }],
  acceptance_tests: [{ no: 'T1', test: 'Voltage at load', pass: 'Within limits', requirements: 'R1', status: 'open' }],
  open_questions: [{ no: 'Q1', question: 'One unit or two?', who: 'customer', state: 'answered', answer: 'Two.' }],
};
const sheet = typedSheet(other, VALUES, 'en', texts);
const section = (id, from = sheet) => from.find((s) => s.id === id);

test('requirements: one line each under its group, value with its tolerance, unit apart, the rest in small under them', () => {
  const [block] = section('requirements').blocks;
  assert.equal(block.kind, 'rows');
  assert.equal(block.heads, null, 'the page header already says Parameter | Value | Unit');
  assert.deepEqual(block.groups.map((g) => [g.title, g.lines.map((l) => l.no)]), [['Electrical', ['R1', 'R9']], ['Mechanical', ['R2']]], 'a group named again joins its first place');
  const [r1, r9] = block.groups[0].lines, r2 = block.groups[1].lines[0];
  assert.deepEqual([r1.label, r1.value, r1.unit, r1.detail, r1.note, r1.state, r1.stateText], ['Voltage', '48 ±2', 'V', 'Must · Test', 'Two units. Source: proposal', 'open', 'Open']);
  assert.deepEqual([r2.value, r2.state, r2.note], ['12 (at most)', 'answered', '']);
  assert.equal(r9.row, 2, 'a line opens ITS row of the stored table, not its place on the page');
});

test('the other tables: a statement takes the whole width, a test and a question stand beside their answer', () => {
  const safety = section('safety').blocks[0].groups[0].lines[0];
  assert.deepEqual([safety.wide, safety.label, safety.state], [true, LONG, 'open']);
  const tests = section('acceptance').blocks[0];
  assert.deepEqual(tests.heads, ['Test', 'Pass criterion']);
  assert.equal(tests.groups[0].lines[0].detail, 'Requirements: R1');
  const q = section('questions').blocks[0].groups[0].lines[0];
  assert.deepEqual([q.label, q.value, q.detail, q.state], ['One unit or two?', 'Two.', 'Who answers: customer', 'answered']);
});

test('an empty required answer has a marked line, an empty optional one has none; every section keeps its buttons', () => {
  const header = section('header');
  assert.deepEqual(header.blocks.map((b) => [b.line.field, b.line.state]), [['title', 'answered'], ['deliverable_type', 'missing'], ['purpose', 'answered']]);
  assert.equal(header.plain, true); assert.deepEqual(header.tables, []);
  assert.deepEqual(section('interfaces').blocks, []);
  assert.deepEqual(section('interfaces').tables.map((t) => [t.field, t.full]), [['interfaces', false]]);
  assert.equal(section('requirements').plain, false, 'only a table: Add row, no Edit');
});

test('propeller: plain answers with their units, the design points as a small table without its empty columns', () => {
  const s = typedSheet(propeller, { diameter_max_mm: 381, ducted: false, ambient_temp_C: { min: -20, max: 40 }, design_points: [{ name: 'hover', thrust_N: 5.9, rpm: 6000 }, { name: 'cruise', thrust_N: 3 }] }, 'en', texts);
  const line = (id) => s.flatMap((x) => x.blocks).find((b) => b.kind === 'line' && b.line.field === id).line;
  assert.deepEqual([line('diameter_max_mm').value, line('diameter_max_mm').unit], ['381 (15.0 in)', 'mm']);
  assert.equal(line('ducted').value, 'No');
  assert.deepEqual([line('ambient_temp_C').value, line('ambient_temp_C').unit], ['-20 … 40', '°C']);
  const grid = section('points', s).blocks[0];
  assert.equal(grid.kind, 'grid'); assert.equal(grid.grid.heads.length, 3); assert.match(grid.grid.heads[1], /, N$/);
  assert.deepEqual(grid.grid.rows[1].cells, ['Cruise', '3', '']);
});

test('controller: the requirement with its source; one line per build only where the builds differ', () => {
  const req = (value, ref = '') => ({ values: { requirement: { value, ref }, model: { value: 99, ref: 'model' } } });
  const s = controllerSheet(controller, { builds: { value: ['6S', '12S'] }, bus_voltage: { builds: { '6S': req({ min: 18, nom: 22.2, max: 25.2 }, 'six cells'), '12S': req({ min: 36, nom: 44.4, max: 50.4 }) } },
    ov_trip: { builds: { '6S': req(58), '12S': req(58) } }, input_cap: req(600, 'bank'), protections: { value: { stall: { unit: 's', values: { requirement: { value: 2 } } } } },
    tests: { value: [{ name: 'Thermal', pass: 'below 100 °C' }] } }, 'en', texts);
  const lines = s.flatMap((x) => x.blocks).flatMap((b) => (b.kind === 'line' ? [b.line] : b.groups.flatMap((g) => g.lines)));
  const of = (id) => lines.filter((l) => l.field === id);
  assert.deepEqual(of('bus_voltage').map((l) => [l.label.split(' · ')[1], l.value, l.unit, l.note]), [['6S', '18 … 25.2 (nominal 22.2)', 'V', 'Source: six cells'], ['12S', '36 … 50.4 (nominal 44.4)', 'V', '']]);
  assert.deepEqual(of('ov_trip').map((l) => [l.label.includes('6S'), l.value]), [[false, '58']], 'the same for every build: one line');
  assert.deepEqual(of('protections').map((l) => [l.label, l.value, l.unit]), [['Stall', '2', 's']]);
  assert.deepEqual(of('tests').map((l) => [l.label, l.value, l.row]), [['Thermal', 'below 100 °C', undefined]]);
  assert.ok(!lines.some((l) => l.value === '99'), 'a model value is not a requirement');
});

test('a new row gets the next number; the edit window has every column once, in lines that fill the width', () => {
  assert.equal(nextNo([{ no: 'R8' }, { no: 'R19' }, { no: '' }]), 'R20');
  assert.equal(nextNo([{ no: '7' }]), '8'); assert.equal(nextNo([]), ''); assert.equal(nextNo([{ no: 'A' }]), '');
  for (const schema of [other, propeller]) for (const f of schema.sections.flatMap((s) => s.fields).filter((x) => x.kind === 'rows')) {
    const ids = editorLayout(f.columns).map((x) => x.col.id);
    assert.deepEqual([...ids].sort(), f.columns.map((c) => c.id).sort(), f.id);
  }
  const spans = editorLayout(field(other, 'requirements').columns).map((x) => [x.col.id, x.span]);
  assert.deepEqual(spans, [['no', 1], ['group', 5], ['parameter', 6], ['value', 3], ['unit', 1], ['tolerance', 2], ['priority', 2], ['verification', 2], ['status', 2], ['source', 6], ['note', 6]]);
});

// ── the page itself ──────────────────────────────────────────────────────────────────────────────────────────────────────────
const tmp = mkdtempSync(join(tmpdir(), 'specsheet-test-'));
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const rel = (p) => resolve(src, p).split('\\').join('/');
writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import SpecSheet, { sheetTexts } from '${rel('modules/development/components/SpecSheet.tsx')}';
export { SpecSheet, sheetTexts };
export const render = (props) => renderToStaticMarkup(React.createElement(SpecSheet, props));
`);
await build({ entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm', outfile: join(tmp, 'bundle.mjs'), jsx: 'automatic', logLevel: 'error',
  nodePaths: [resolve(src, '..', 'node_modules')], banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" } });
const page = await import(pathToFileURL(join(tmp, 'bundle.mjs')).href);
const wordsOf = (lang) => json(resolve(src, `locales/${lang}/controllerProject.json`));
const ctOf = (lang) => { const words = wordsOf(lang); return (key, args = {}) => { const text = key.split('.').reduce((o, k) => o?.[k], words); assert.equal(typeof text, 'string', `${lang}: ${key}`); return text.replace(/\{(\w+)\}/g, (_m, k) => String(args[k])); }; };
const html = (lang, onOpen) => { const ct = ctOf(lang); return page.render({ label: 'x', ct, onOpen, onEditSection() {}, onAddRow() {}, sections: typedSheet(other, VALUES, lang, page.sheetTexts(ct)) }); };

test('the page: the motor table look, long texts whole, no input box, the open and missing lines marked', () => {
  const out = html('en', () => {});
  assert.ok(!/<(input|textarea)/.test(out), 'reading shows no input boxes');
  assert.ok(out.includes(LONG), 'a long sentence is not cut');
  assert.ok(!/ellipsis|nowrap/.test(readFileSync(resolve(src, 'modules/development/components/SpecSheet.tsx'), 'utf8')), 'no text of a line is shortened');
  for (const h of ['>Parameter<', '>Value<', '>Unit<', '>Electrical<', '>Open<', '>required<']) assert.ok(out.includes(h), h);
  assert.match(out, /data-field="requirements\.2"[^>]*>|<tr[^>]*role="button"[^>]*data-field="requirements\.2"/);
  assert.ok(out.includes('data-testid="typed-spec-add-requirements"') && out.includes('data-testid="section-edit"'));
  assert.match(out, /@container \(max-width: ?640px\)/, 'narrow: the value goes under its name');
});

test('a reader gets no button, no pressable line and no empty section', () => {
  const out = html('en', null);
  assert.ok(!out.includes('role="button"') && !out.includes('<button'));
  assert.ok(!out.includes('data-section="interfaces"') && out.includes('data-section="requirements"'));
});

test('zh-CN: every word of the page is there', () => {
  const out = html('zh-CN', () => {});
  for (const h of ['>参数<', '>数值<', '>单位<', '来源：proposal', '>必填<']) assert.ok(out.includes(h), h);
  assert.deepEqual(Object.keys(wordsOf('en').typedSpec).sort(), Object.keys(wordsOf('zh-CN').typedSpec).sort());
});

test('both forms use the table and the shared head; the steps and the input rows are gone from the specification page', () => {
  const read = (p) => readFileSync(resolve(src, 'modules/development/components', p), 'utf8');
  const typed = read('TypedSpecForm.tsx'), ctl = read('ControllerSpecForm.tsx');
  for (const s of [typed, ctl]) assert.ok(s.includes('<SpecSheet ') && s.includes('<SpecHead '));
  // after a save Cancel goes back to what the server holds, never to the answers from before it (they would be saved again under the new revision)
  assert.match(ctl, /before\.current = next\.before;[\s\S]*if \(!next\.dirty\) setFields/);
  assert.match(typed, /before\.current = saved\.fields \?\? \{\};[\s\S]*setDirty\(more\)/);
  assert.ok(!typed.includes('<Tabs') && !typed.includes('RowsTable'));
  assert.match(ctl, /\{results \? <>\s*<Tabs value=\{step\}/, 'the steps stay only in the Controller sim tab');
  assert.ok(read('specWizard/SpecTable.tsx').includes("from './specTableUi'"), 'the motor page is drawn from the same parts');
});
