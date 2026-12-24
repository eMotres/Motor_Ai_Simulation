// node --test: what the lift-off tiles of the Mechanical tab say (liftOff.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { liftOffView } from '../liftOff.ts';

test('a speed is judged against the speed the joint has to reach', () => {
  assert.deepEqual(liftOffView(5200, { status: 'found' }, 4700), { kind: 'speed', rpm: 5200, tone: 'good' });
  assert.deepEqual(liftOffView(4100, { status: 'found' }, 4700), { kind: 'speed', rpm: 4100, tone: 'bad' });
  assert.equal(liftOffView(0, { status: 'from_standstill' }, 4700).kind, 'standstill');
});

test('a joint that never opened is good news, not a red dash', () => {
  assert.deepEqual(liftOffView(null, { status: 'not_observed', solved_to_rpm: 5640 }, 4700),
    { kind: 'above', rpm: 5640, tone: 'good' });
});

test('a search that did not settle or ran out of solves is not known', () => {
  for (const status of ['failed', 'not_computed']) {
    assert.deepEqual(liftOffView(null, { status }, 4700), { kind: 'unknown', rpm: null, tone: 'warn' });
  }
});

test('no joint, or an answer stored without a status, stays neutral', () => {
  for (const info of [undefined, { status: 'absent' }, { status: 'not_applicable' }, { status: 'no_tension' }]) {
    assert.deepEqual(liftOffView(null, info, 4700), { kind: 'none', rpm: null, tone: 'neutral' });
  }
});
