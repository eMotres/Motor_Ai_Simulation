// node --test: the colour of a rotor safety factor follows the required factor.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SF_ACCEPT, areaText, belowLimit, sfAccent } from '../sfLimits.ts';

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

test('the area shown belongs to the lowest limit that is broken anywhere', () => {
  const rows = (need, broken) => [{ limit: 3, elements: need }, { limit: 1, elements: broken }];
  assert.equal(belowLimit(rows(70, 56)).limit, 1);
  assert.equal(belowLimit(rows(70, 0)).limit, 3);
  assert.equal(belowLimit(rows(0, 0)), null);
  assert.equal(belowLimit(undefined), null);
  assert.deepEqual([0.0004, 0.1501, 4.23, 123.4].map(areaText), ['<0.001', '0.15', '4.2', '123']);
});

test('the solver counts at the factor the page asks for', () => {
  const py = readFileSync(new URL('../../../../../src/motor_ai_sim/simulation/mechanical/rotor_stress.py', import.meta.url), 'utf8');
  assert.deepEqual(/^SF_LIMITS = \(([0-9.]+), ([0-9.]+)\)/m.exec(py).slice(1).map(Number), [SF_ACCEPT, 1]);
});
