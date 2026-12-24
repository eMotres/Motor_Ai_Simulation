import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { hasMotorsTab } from '../projectTabs.ts';

const page = readFileSync(new URL('../components/DevelopmentPage.tsx', import.meta.url), 'utf8');

test('a motor and a controller project always have the tab', () => {
  for (const type of ['motor', 'controller']) for (const n of [0, 2]) assert.equal(hasMotorsTab(type, n), true);
});

test('a propeller or other project has it only while a motor is linked', () => {
  for (const type of ['propeller', 'other']) { assert.equal(hasMotorsTab(type, 0), false); assert.equal(hasMotorsTab(type, 1), true); }
});

test('the page: the tab follows the rule, a remembered or linked Motors view falls back, a first motor can still be linked', () => {
  assert.match(page, /\.\.\.\(motorsTab \? \[\{ id: 'motors' as const,/);
  assert.match(page, /if \(view === 'motors' && selected && !motorsTab\) setView\('specification'\);/);
  assert.match(page, /const motorsActions = [\s\S]*?: view === 'specification' && !motorsTab \? linkMotorButton : null;/);
});
