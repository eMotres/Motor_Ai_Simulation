import test from 'node:test';
import assert from 'node:assert/strict';
import { shownSource, solidCraftModelOf, viewShown, waitsForFiles } from '../solidCraftFiles.ts';

const model = { id: 'm', die: 'D', config: 'C', version: 'v0002.sc' };

test('the present model is shown unless the other one is chosen and exists', () => {
  assert.equal(shownSource('present', true), 'present');
  assert.equal(shownSource('solidcraft', false), 'present');
  assert.equal(shownSource('solidcraft', true), 'solidcraft');
});

test('only the model of the open motor', () => {
  assert.equal(solidCraftModelOf([model], 'D', 'C'), model);
  assert.equal(solidCraftModelOf([model], 'D', 'X'), null);
  assert.equal(solidCraftModelOf([model], null, null), null);
  assert.equal(solidCraftModelOf(null, 'D', 'C'), null);
});

test('one model of several configurations stands for each of them and no other', () => {
  const both = { ...model, configs: { C: { motor_length: '12 mm' }, X: { motor_length: '20 mm' } } };
  assert.equal(solidCraftModelOf([both], 'D', 'X'), both);
  assert.equal(solidCraftModelOf([both], 'D', 'C'), both);
  assert.equal(solidCraftModelOf([both], 'D', 'Y'), null);
  assert.equal(solidCraftModelOf([both], 'E', 'X'), null);
});

test('a failed or finished build is not asked for again', () => {
  for (const state of ['waiting', 'building', 'lost']) assert.equal(waitsForFiles({ state, message: '' }), true);
  for (const state of ['failed', 'done']) assert.equal(waitsForFiles({ state, message: '' }), false);
  assert.equal(viewShown({ state: 'done', message: '' }), true);
  assert.equal(viewShown({ state: 'failed', message: 'x' }), false);
});
