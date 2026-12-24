// node --test - the line voltages of the charts are the ones of the summary, in star and in delta.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { isDelta, lineVoltages } from '../lineVoltages.ts';

/** 100 V fundamental with 20 V third harmonic, one period. */
const wave = (delta) => Array.from({ length: 360 }, (_, i) => {
  const v = (k) => { const t = (i * Math.PI) / 180 - (k * 2 * Math.PI) / 3; return 100 * Math.sin(t) + 20 * Math.sin(3 * t); };
  return lineVoltages(v(0), v(1), v(2), delta);
});
const peak = (rows, k) => Math.max(...rows.map((r) => Math.abs(r[k])));

test('delta: the line is the winding without its third harmonic; star: root three of it', () => {
  for (const k of [0, 1, 2]) {
    assert.ok(Math.abs(peak(wave(true), k) - 100) < 0.05);
    assert.ok(Math.abs(peak(wave(false), k) - 100 * Math.sqrt(3)) < 0.05);
  }
  assert.deepEqual(lineVoltages(NaN, 1, undefined, false), [-1, 1, 0]);
});

test('the connection is read as the server writes it, a run without one is star', () => {
  assert.deepEqual(['delta', 'Delta', 'D', 'star', null, undefined].map(isDelta), [true, true, true, false, false, false]);
});

test('both charts use the rule', () => {
  const src = readFileSync(new URL('../../components/simulation/TransientCharts.tsx', import.meta.url), 'utf8');
  assert.equal(src.match(/lineVoltages\(/g).length, 2);
  assert.doesNotMatch(src, /data\.V_A\[i\] - data\.V_B\[i\]/);
});
