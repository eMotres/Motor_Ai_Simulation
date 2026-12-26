// The knee as the pages show it, held to the numbers of the server's rule (demag_limit.knee_point).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { KNEE_LOST_PCT, kneePoint } from '../magnetKnee.ts';

const root = new URL('../../../../', import.meta.url);
const read = (p) => readFileSync(new URL(p, root), 'utf8');
const { cases } = JSON.parse(read('tests/fixtures/magnet_knee_cases.json'));

for (const c of cases) {
  test(`the server's knee: ${c.name}`, () => {
    const got = kneePoint(c.curve);
    if (c.knee === null) return assert.equal(got, null);
    for (const k of ['H', 'B']) assert.ok(Math.abs(got[k] - c.knee[k]) <= 1e-6 * Math.max(1, Math.abs(c.knee[k])), `${k}: ${got[k]} / ${c.knee[k]}`);
  });
}

test('one limit, one rule: the server\'s 2 %, and no page takes a curve point itself', () => {
  assert.match(read('src/motor_ai_sim/demag_limit.py'), new RegExp(`BR_LOSS_LIMIT_PCT = ${KNEE_LOST_PCT}\\.0`));
  assert.match(read('web/src/components/simulation/SimulationPanel.tsx'), /kneeOf = \(bh: unknown\) => kneePoint\(bh\)\?\.H/);
  assert.match(read('web/src/components/simulation/BHCurveChart.tsx'), /kneePoint\(/);
  assert.equal(kneePoint(undefined), null);
  assert.equal(kneePoint([[0, 'x'], [1, 2]]), null);
});
