// node --test: the colour of a rotor safety factor follows the required factor.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SF_ACCEPT, sfAccent } from '../sfLimits.ts';

const RED = '#f87171', AMBER = '#fbbf24', GREEN = '#4ade80';

test('green only from the required factor up', () => {
  assert.equal(sfAccent(0.9), RED);
  assert.equal(sfAccent(1.6), AMBER);
  assert.equal(sfAccent(2.85), AMBER);
  assert.equal(sfAccent(SF_ACCEPT), GREEN);
  assert.equal(sfAccent(null), 'var(--text-0)');
});

test('the page and the report ask for the same factor', () => {
  const py = readFileSync(new URL('../../../../../src/motor_ai_sim/report.py', import.meta.url), 'utf8');
  assert.equal(Number(/^SF_ACCEPT = ([0-9.]+)/m.exec(py)[1]), SF_ACCEPT);
});
