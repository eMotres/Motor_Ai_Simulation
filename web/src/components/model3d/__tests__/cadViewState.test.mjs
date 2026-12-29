import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { chooseCadView, hasTypedCadChanges, isCadAccessRevoked, designToShow } from '../cadViewState.ts';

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

const seen = (o) => designToShow({ mayDesign: true, pins: 0, right: 'none', rightVersion: 0, pinnedVersion: null, newest: 3, basedOn: 0, unsaved: false, ...o });

test('who may edit gets the design in the editor at once, without a turn; the others keep the web view', () => {
  assert.equal(seen({}), 3);
  assert.equal(seen({ right: 'waiting' }), 3);
  assert.equal(seen({ mayDesign: false }), null);
  assert.equal(seen({ pins: null }), null, 'not before it is known whether other models are pinned in it');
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

test('an assembly of other models is seen whole until it is edited', () => {
  assert.equal(seen({ pins: 2 }), null);
  assert.equal(seen({ pins: 2, right: 'editing', rightVersion: 3 }), 3);
  assert.equal(seen({ pins: 2, basedOn: 3 }), 0);
});

test('there is one picture of the model on the page: the web view only where the editor is not', () => {
  const page = readFileSync(new URL('../ProjectCadModels.tsx', import.meta.url), 'utf8');
  assert.match(page, /const web = !mayDesign \|\| whole;/);
  assert.match(page, /version=\{assemblyVersion\} view=\{web\}/);
  const list = readFileSync(new URL('../ProjectCadAssembly.tsx', import.meta.url), 'utf8');
  assert.ok(list.indexOf('if (!view) {') > 0 && list.indexOf('if (!view) {') < list.indexOf('loader.build('), 'no geometry is loaded for a picture nobody sees');
});
