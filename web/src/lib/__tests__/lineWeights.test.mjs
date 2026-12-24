// node --test - the worth of 1 pp of efficiency on the baseline line is the one of the run on screen.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { lineWeightText } from '../lineWeights.ts';

const F = (l, td, eff) => l.w_td * td + l.w_eff * eff;

test('the number is the exchange rate of the run\'s own line', () => {
  for (const [line, want] of [[{ w_eff: 0.497, w_td: 0.001 }, 4.97], [{ w_eff: 0.8, w_td: 0.016 }, 0.5], [{ w_eff: 1.2, w_td: 0.00004 }, 300]]) {
    const v = Number(lineWeightText(line).match(/as much as ([\d.]+) Nm\/kg/)[1]);
    assert.equal(v, want);
    assert.ok(Math.abs(F(line, v, 0) - F(line, 0, 0.01)) < 1e-9);
  }
});

test('a flat axis is said, an unknown line says nothing', () => {
  assert.match(lineWeightText({ w_eff: 0.5, w_td: 0 }), /only efficiency/);
  assert.match(lineWeightText({ w_eff: 0, w_td: 0.01 }), /only torque per mass/);
  for (const l of [null, undefined, {}, { w_eff: 0, w_td: 0 }]) assert.equal(lineWeightText(l), null);
});

test('no card carries the number of one motor', () => {
  for (const f of ['DescentPanel.tsx', 'AutoOptimizePanel.tsx']) {
    const src = readFileSync(new URL(`../../components/sweep/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /4\.97|99\.9998|500×/, f);
    assert.match(src, /lineWeightText\(/, f);
  }
});
