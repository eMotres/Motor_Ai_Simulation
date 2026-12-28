import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chooseCadView, hasTypedCadChanges, isCadAccessRevoked } from '../cadViewState.ts';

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
