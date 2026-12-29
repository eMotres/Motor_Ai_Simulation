import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { chooseCadView, guardedCadStore, hasTypedCadChanges, isCadAccessRevoked, designToShow, mayStoreCad } from '../cadViewState.ts';

test('the page store callback cannot save whole bytes through turn or frame changes', async () => {
  let state = { whole: true, origin: 'whole', right: 'editing', canSave: true };
  const saved = [];
  const store = guardedCadStore(() => state, async (text) => { saved.push(text); return text; }, () => 'Read only');
  for (const next of [
    state,
    { ...state, right: 'lost' },
    { ...state, right: 'editing' },
    { ...state, canSave: true }, // a changed event from the frame
    { ...state, whole: false }, // Edit was pressed; own load has not finished
    { ...state, whole: false, origin: 'unknown' }, // a failed or late own load
  ]) {
    state = next;
    await assert.rejects(() => store('whole bytes'));
  }
  assert.deepEqual(saved, []);
  state = { whole: false, origin: 'own', right: 'editing', canSave: true };
  assert.equal(await store('own bytes'), 'own bytes');
  assert.deepEqual(saved, ['own bytes']);
  assert.equal(mayStoreCad({ whole: true, origin: 'own', right: 'editing', canSave: true }), false);
  assert.equal(mayStoreCad({ whole: false, origin: undefined, right: 'editing', canSave: true }), false);
});

test('CAD view selection keeps the newest build state and previous ready view distinct', () => {
  const result = chooseCadView([
    { version: 9, files: { state: 'building', message: 'queued' } },
    { version: 8, files: { state: 'done', message: '', view_sha256: 'ready' } },
  ]);
  assert.equal(result.newest.version, 9);
  assert.equal(result.newest.files.state, 'building');
  assert.equal(result.ready.version, 8);
  assert.equal(result.ready.files.view_sha256, 'ready');
  assert.equal(chooseCadView([{ version: 10, files: { state: 'building', message: '' } }]).ready, null);
  assert.equal(chooseCadView([{ version: 11, files: { state: 'done', message: '', view_sha256: 'new' } }]).ready.version, 11);
});

test('access revocation is distinct from a transient network failure', () => {
  for (const status of [401, 403, 404]) assert.equal(isCadAccessRevoked({ status }), true);
  assert.equal(isCadAccessRevoked({ status: 500 }), false);
  assert.equal(isCadAccessRevoked(new TypeError('offline')), false);
});

test('typed parameter input counts as unsaved before the SDK revision changes', () => {
  const rows = [{ name: 'length', value: 10 }];
  assert.equal(hasTypedCadChanges({}, rows), false);
  assert.equal(hasTypedCadChanges({ length: '10' }, rows), false);
  assert.equal(hasTypedCadChanges({ length: '11' }, rows), true);
  assert.equal(hasTypedCadChanges({ length: '' }, rows), true);
});

const seen = (o) => designToShow({ mayDesign: true, whole: false, right: 'none', rightVersion: 0, pinnedVersion: null, newest: 3, basedOn: 0, unsaved: false, ...o });

test('who may edit gets the design in the editor at once, without a turn; the others keep the web view', () => {
  assert.equal(seen({}), 3);
  assert.equal(seen({ right: 'waiting' }), 3);
  assert.equal(seen({ mayDesign: false }), null);
});

test('a version is opened once, a newer one of somebody else follows, and changed work is never replaced', () => {
  assert.equal(seen({ basedOn: 3 }), null);
  assert.equal(seen({ basedOn: 3, newest: 4 }), 4);
  assert.equal(seen({ basedOn: 3, newest: 4, unsaved: true }), null);
  assert.equal(seen({ basedOn: 4 }), null, 'the own save stands there before the list knows it');
  assert.equal(seen({ basedOn: 3, right: 'editing', rightVersion: 5 }), 5);
});

test('an older version is shown as chosen, and the newest again afterwards', () => {
  assert.equal(seen({ basedOn: 3, pinnedVersion: 1 }), 1);
  assert.equal(seen({ basedOn: 1, pinnedVersion: 1 }), null);
  assert.equal(seen({ basedOn: 1 }), 3);
});

test('an assembly of other models opens in the editor too, and is seen whole on request', () => {
  assert.equal(seen({ whole: true }), 3);
  assert.equal(seen({ whole: true, basedOn: 3 }), null);
  assert.equal(seen({ whole: true, basedOn: 3, newest: 4 }), 4);
  assert.equal(seen({ whole: true, basedOn: 3, unsaved: true }), null);
});

test('there is one picture of the model on the page: the web view only where the editor is not', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /const whole = mayDesign && !!pinned && wholeOf !==/);
  assert.match(page, /const web = !mayDesign;/);
  assert.match(page, /version=\{assemblyVersion\} view=\{web\}/);
  assert.match(page, /pinned !== 0 \|\| pinnedRef\.current !== null/);
  assert.match(page, /onOrigin=\{\(next\) =>/);
  assert.match(page, /guardedCadStore\(/);
  assert.match(page, /cad-whole-preparing/);
  const list = readFileSync(new URL('../ProjectCadAssembly.tsx', import.meta.url), 'utf8');
  assert.ok(list.indexOf('if (!view) {') > 0 && list.indexOf('if (!view) {') < list.indexOf('loader.build('), 'no geometry is loaded for a picture nobody sees');
});

test('the viewer remains interactive and whole origin stays protected until own opening succeeds', () => {
  const editor = readFileSync(new URL('../../../modules/cadEditor/SolidCraftEditor.tsx', import.meta.url), 'utf8');
  assert.match(editor, /if \(next\.whole\) loadedWhole\.current = true/);
  assert.match(editor, /loadedWhole\.current = !!design\.current\?\.whole/);
  assert.match(editor, /if \(loadedWhole\.current\) throw new Error\(tr\('noRight'\)\)/);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /look=\{whole \|\|/);
});

test('the CAD control row stays a single scrollable line at narrow widths', () => {
  const shell = readFileSync(new URL('../ProjectModel3D.tsx', import.meta.url), 'utf8');
  assert.match(shell, /source === 'parametric'.*overflowX: 'auto'/s);
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /flexWrap: 'nowrap', overflowX: 'auto'/);
});

test('preparation text exists in both languages at the key used by the page', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /t\('cad\.preparing'\)/);
  for (const language of ['en', 'zh-CN']) {
    const locale = JSON.parse(readFileSync(new URL(`../../../locales/${language}/model3d.json`, import.meta.url), 'utf8'));
    assert.equal(typeof locale.cad.preparing, 'string');
    assert.ok(locale.cad.preparing.length > 0);
    assert.ok(locale.cad.wholeReadOnly.length > 0);
  }
});
