import test from 'node:test';
import assert from 'node:assert/strict';
import { ancestorKeys, hiddenKeysByDefault, hiddenSceneNames, isolateHiddenKeys, pathToScene, selectedKeyForScene, selectedSceneNames } from '../internal/treeState.ts';

const rows = [
  { key: 'coils', sceneNames: ['g:winding'], children: [
    { key: 'coil_0', sceneNames: ['coil:0'] }, { key: 'coil_1', sceneNames: ['coil:1'], defaultVisible: false },
  ] },
  { key: 'shaft', sceneNames: ['Shaft'] },
];

test('default hidden state walks all nested rows', () => {
  assert.deepEqual([...hiddenKeysByDefault(rows)], ['coil_1']);
});

test('a hidden ancestor hides descendants even when their own keys are visible', () => {
  const hidden = new Set(['coils']);
  assert.deepEqual([...hiddenSceneNames(rows, hidden)].sort(), ['coil:0', 'coil:1', 'g:winding'].sort());
});

test('scene selection prefers the deepest matching row for host part assignment', () => {
  assert.equal(selectedKeyForScene(rows, 'coil:0'), 'coil_0');
  assert.deepEqual([...selectedSceneNames(rows, 'coils')].sort(), ['coil:0', 'coil:1', 'g:winding'].sort());
  assert.deepEqual([...selectedSceneNames(rows, 'coil_0')], ['coil:0']);
  assert.equal(selectedKeyForScene(rows, 'Shaft'), 'shaft');
});

test('isolate hides every row except the chosen one, what is inside it and the rows it sits in', () => {
  assert.deepEqual([...isolateHiddenKeys(rows, 'coil_0')].sort(), ['coil_1', 'shaft']);
  assert.deepEqual([...isolateHiddenKeys(rows, 'coils')].sort(), ['shaft']);
  assert.deepEqual([...isolateHiddenKeys(rows, 'shaft')].sort(), ['coil_0', 'coil_1', 'coils']);
  assert.equal(isolateHiddenKeys(rows, 'nope'), null);
  const names = hiddenSceneNames(rows, isolateHiddenKeys(rows, 'coil_0'));
  assert.deepEqual([...names].sort(), ['Shaft', 'coil:1']);
});

test('the path of keys to a scene node: ancestors first, the row last; none when no row holds it', () => {
  assert.deepEqual(pathToScene(rows, 'coil:0'), ['coils', 'coil_0']);
  assert.deepEqual(pathToScene(rows, 'g:winding'), ['coils']);
  assert.deepEqual(pathToScene(rows, 'Shaft'), ['shaft']);
  assert.equal(pathToScene(rows, 'nope'), null);
  assert.deepEqual(ancestorKeys(rows, 'coil_1'), ['coils']);
  assert.deepEqual(ancestorKeys(rows, 'coils'), []);
  assert.equal(ancestorKeys(rows, 'nope'), null);
  const deep = [{ key: 'a', children: [{ key: 'b', children: [{ key: 'c', sceneNames: ['P1'] }] }] }];
  assert.deepEqual(pathToScene(deep, 'P1'), ['a', 'b', 'c']);
  assert.deepEqual(ancestorKeys(deep, 'c'), ['a', 'b']);
});
