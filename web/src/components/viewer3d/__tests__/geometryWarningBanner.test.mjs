// node --test: from the warning field of the server's mesh answer to the text on the picture, in English and Chinese, with the real
// locale files.  The samples are real answers of geometry_validation.slot_mouth_infeasibility (tests/test_slot_mouth_infeasible.py
// compares them), so a renamed field fails in one of the two.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '..', '..', '..');
const read = (p) => readFileSync(resolve(src, p), 'utf8');
const tmp = mkdtempSync(join(tmpdir(), 'geometry-warning-'));
const out = join(tmp, 'bundle.mjs');
const rel = (p) => resolve(src, p).split('\\').join('/');

writeFileSync(join(tmp, 'entry.jsx'), `
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { I18nextProvider } from 'react-i18next';
import { createI18n } from '${rel('i18n/core.ts')}';
import Banner from '${rel('components/viewer3d/GeometryWarningBanner.tsx')}';
import en from '${rel('locales/en/geometry.json')}';
import zh from '${rel('locales/zh-CN/geometry.json')}';
export { splitWarnings } from '${rel('stores/geometryWarningStore.ts')}';
export const makeI18n = (lng) => createI18n({ lng, resources: { en: { geometry: en }, 'zh-CN': { geometry: zh } } });
export { refusalOf, sectorTip } from '${rel('components/static3d/api.ts')}';
export const render = (i18n, warnings, refused) => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n }, React.createElement(Banner, { warnings, refused })));
`);
await build({
  entryPoints: [join(tmp, 'entry.jsx')], bundle: true, platform: 'node', format: 'esm',
  outfile: out, jsx: 'automatic', logLevel: 'error', nodePaths: [resolve(src, '..', 'node_modules')],
  define: { 'import.meta.env': '{"DEV":false}' },
  banner: { js: "import { createRequire } from 'module'; const require = createRequire(import.meta.url);" },
});
const m = await import(pathToFileURL(out).href);
process.on('exit', () => { try { rmSync(tmp, { recursive: true, force: true }); } catch { /* */ } });
const ready = (i) => new Promise((r) => (i.isInitialized ? r() : i.on('initialized', () => r())));

const samples = JSON.parse(read('stores/__tests__/fixtures/geometryWarnings.json'));
const mesh = { stator_core: { vertices: [[0, 0, 0]], faces: [] } };
const shown = async (lng, answer) => {
  const i18n = m.makeI18n(lng); await ready(i18n);
  return m.render(i18n, m.splitWarnings(answer).warnings).replace(/<style[\s\S]*?<\/style>/g, '').replace(/<[^>]+>/g, '');
};

test('a wire that is too wide: the picture says so with the server\'s numbers', async () => {
  const answer = { ...mesh, _warnings: [samples.wire.warning] };
  assert.equal(await shown('en', answer), 'The winding does not fit the slot: the wire is 2.48 mm wide, there is room for 2.30 mm (wire rows per slot: 6). This motor can be drawn, but not calculated or built.');
  assert.equal(await shown('zh-CN', answer), '绕组放不进槽内：线宽 2.48 mm，槽内只能容纳 2.30 mm（每槽导线层数：6）。该电机可以绘制，但无法计算或制造。');
});

test('too many strips side by side: how many, by how much, how many fit', async () => {
  const answer = { ...mesh, _warnings: [samples.split.warning] };
  const over = samples.split.warning.over_mm.toFixed(2);
  assert.equal(await shown('en', answer), `The winding does not fit the slot: 2 strips side by side are ${over} mm too wide, at most ${samples.split.warning.max} fit. This motor can be drawn, but not calculated or built.`);
  assert.ok((await shown('zh-CN', answer)).includes(`2 股并排超宽 ${over} mm`));
});

test('an unknown warning is shown in the server\'s words; no warning, no banner', async () => {
  assert.equal(await shown('en', { ...mesh, _warnings: [{ code: 'something_new', field: 'x', message: 'the server says so' }] }), 'the server says so');
  assert.equal(await shown('en', mesh), '');
});

test('the banner is on both pictures, and the warning goes with the picture it came with', () => {
  assert.match(read('components/viewer3d/UnifiedActiveMotorScene.tsx'), /hostExtras=\{<><GeometryWarningBanner warnings=\{warnings\} \/>/);
  assert.match(read('App.tsx'), /<UnifiedActiveMotorScene \/>[\s\S]*<UnifiedActiveMotorScene force3d \/>/);            // Geometry and Materials
  const mesh3d = read('components/viewer3d/ApiMotorMesh.tsx');
  assert.match(mesh3d, /if \(result && live\) useGeometryWarningStore\.getState\(\)\.setWarnings\(warningCache\.get\(`ext:\$\{geometryKey\}`\) \?\? \[\]\)/);
  // Configure: the warnings are taken out of the answer before the parts are drawn, and shown over the drawing
  const cross = read('components/compare/GeometryProjections.tsx');
  assert.match(cross, /splitWarnings\(answer \?\? \{\}\)/);
  assert.match(cross, /<GeometryWarningBanner warnings=\{warnings\} \/>/);
  assert.match(cross, /geoOverrideBody\(storeGeo\)/);
});

test('3D > Geometry and Mesh: a refused motor says why in the same words, without the promise of a picture', async () => {
  const plain = async (lng, e) => { const i18n = m.makeI18n(lng); await ready(i18n); return m.render(i18n, e.warnings, true).replace(/<style[\s\S]*?<\/style>/g, '').replace(/<[^>]+>/g, ''); };
  const e = m.refusalOf(422, JSON.stringify({ detail: { error: '1 geometry violation', warnings: [samples.wire.warning] } }));
  assert.equal(e.message, '1 geometry violation');
  assert.equal(await plain('en', e), 'The winding does not fit the slot: the wire is 2.48 mm wide, there is room for 2.30 mm (wire rows per slot: 6). The 3-D model needs a winding that fits.');
  assert.ok((await plain('zh-CN', e)).endsWith('三维模型需要能放进槽内的绕组。'));
  assert.ok((await plain('en', m.refusalOf(422, JSON.stringify({ detail: { error: 'x', warnings: [samples.split.warning] } })))).endsWith('The 3-D model needs a winding that fits.'));
  // another refusal keeps the server's words; an answer that is no JSON keeps its text
  assert.deepEqual(m.refusalOf(422, JSON.stringify({ detail: { error: 'two parts overlap', warnings: [] } })).warnings, []);
  assert.equal(m.refusalOf(502, 'Bad gateway').message, 'HTTP 502: Bad gateway');
  assert.match(read('components/static3d/Static3DPanel.tsx'), /<GeometryWarningBanner warnings=\{err\.warnings\} refused \/>/);
  // and the sector line is only there for a motor that was built
  assert.match(read('components/static3d/Static3DPanel.tsx'), /\{sector && <Box[^]{0,400}° sector/);
});

test('the tooltip of the sector line speaks of the motor that is open', () => {
  assert.ok(m.sectorTip({ num_slots: 12, num_poles: 14, sector_deg: 180, antiperiodic: true }).startsWith('12 slots / 14 poles repeats every 180°: a 180° rotation maps the machine onto itself, with every magnet reversed (the sector holds an odd number of poles). '));
  assert.ok(m.sectorTip({ num_slots: 24, num_poles: 20, sector_deg: 90, antiperiodic: true }).startsWith('24 slots / 20 poles repeats every 90°'));
  assert.ok(m.sectorTip({ num_slots: 18, num_poles: 16, sector_deg: 180, antiperiodic: false }).includes('maps the machine onto itself. The solver'));
  assert.doesNotMatch(read('components/static3d/Static3DPanel.tsx'), /12 slots/);
});
