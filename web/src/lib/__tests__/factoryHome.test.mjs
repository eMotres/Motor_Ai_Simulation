// node --test: a factory account starts on Production and sees only pages that have something for it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { factoryLandingTab, factoryTabShown, isFactoryAccount, NOTHING_KNOWN } from '../factoryHome.ts';

const MENU = ['motors', 'compare', 'model3d', 'production', 'development', 'orders'];
const shown = (c) => MENU.filter((id) => factoryTabShown(id, c));

test('only the factory role on an enforcing server is a factory account', () => {
  assert.equal(isFactoryAccount(true, false, 'oem'), true);
  for (const a of [[false, false, 'oem'], [true, true, 'oem'], [true, false, 'user'], [true, false, 'engineer'], [true, false, 'anon']]) assert.equal(isFactoryAccount(...a), false, a.join());
});

test('empty pages are not in the menu, pages with content are', () => {
  assert.deepEqual(shown({ motors: 0, projects: 0, settled: true }), ['production', 'orders']);
  assert.deepEqual(shown({ motors: 2, projects: 0, settled: true }), ['motors', 'compare', 'model3d', 'production', 'orders']);
  assert.deepEqual(shown({ motors: 0, projects: 1, settled: true }), ['production', 'development', 'orders']);
});

test('before the answers the pages wait; a failed question hides nothing', () => {
  assert.deepEqual(shown(NOTHING_KNOWN), ['production', 'orders']);
  assert.deepEqual(shown({ motors: null, projects: null, settled: true }), MENU);
});

test('the start page is Production instead of the catalog; a remembered page stays', () => {
  assert.equal(factoryLandingTab('motors'), 'production');
  for (const id of ['production', 'orders', 'development', 'compare']) assert.equal(factoryLandingTab(id), null);
});
