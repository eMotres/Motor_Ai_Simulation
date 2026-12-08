import { test } from 'node:test';
import assert from 'node:assert/strict';
import { configListed, planContext } from '../staleContext.ts';

const dies = [{ name: 'CILNFA14 200', configs: [{ name: 'L150' }] }, { name: 'Other', configs: [{ name: 'L1' }] }];

test('a remembered configuration the tree lists is kept', () => {
  assert.deepEqual(planContext(dies, { die: 'CILNFA14 200', config: 'L150' }, null), { action: 'keep' });
  assert.equal(configListed(dies, 'cilnfa14 200', 'l150'), true);
});

test('a renamed configuration: the context follows the successor the manifests name', () => {
  assert.deepEqual(planContext(dies, { die: 'CILNFA14 200', config: 'L155' }, { die: 'CILNFA14 200', config: 'L150' }),
    { action: 'move', to: { die: 'CILNFA14 200', config: 'L150' } });
});

test('a configuration moved to another die follows it too', () => {
  assert.deepEqual(planContext(dies, { die: 'Gone', config: 'L9' }, { die: 'Other', config: 'L1' }), { action: 'move', to: { die: 'Other', config: 'L1' } });
});

test('gone with no successor: drop to the die when the die is listed, to nothing when it is not', () => {
  assert.deepEqual(planContext(dies, { die: 'CILNFA14 200', config: 'L155' }, null), { action: 'drop', die: 'CILNFA14 200' });
  assert.deepEqual(planContext(dies, { die: 'Archived die', config: 'L1' }, null), { action: 'drop', die: null });
});

test('a successor the tree does not list is not followed', () => {
  assert.deepEqual(planContext(dies, { die: 'CILNFA14 200', config: 'L155' }, { die: 'CILNFA14 200', config: 'L999' }), { action: 'drop', die: 'CILNFA14 200' });
});

test('an empty tree decides nothing', () => {
  assert.deepEqual(planContext([], { die: 'X', config: 'Y' }, null), { action: 'keep' });
});
