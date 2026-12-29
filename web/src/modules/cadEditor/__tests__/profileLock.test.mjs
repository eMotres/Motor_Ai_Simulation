import test from 'node:test';
import assert from 'node:assert/strict';
import { profileValueChanged, lockedParameterNames, changedProfileNames, filledProfileBaseline, profileRestoreChanges, canConfirmProfileUnlock, profileExpiryMs } from '../profileLock.ts';

test('equivalent evaluated numeric spellings are unchanged', () => {
  assert.equal(profileValueChanged('40 mm', 40), false);
  assert.equal(profileValueChanged('40', '40.0'), false);
  assert.equal(profileValueChanged('90 deg', '90.0 deg'), false);
  assert.equal(profileValueChanged('40 mm', 41), true);
  assert.equal(profileValueChanged(40, 40.00000001), true);
});

test('locked values include additions and missing names; restore preserves free parameters', () => {
  const locked = new Set(['bore', 'gap', 'new_locked']);
  const before = { bore: 40, gap: 0.2 };
  const live = { bore: 41, new_locked: 7, wire: 19 };
  assert.deepEqual(changedProfileNames(before, live, locked), ['bore', 'gap', 'new_locked']);
  assert.deepEqual(profileRestoreChanges(before, live, locked), { bore: '40', gap: '0.2' });
  assert.deepEqual(profileRestoreChanges(before, live, locked, { bore: '20 mm + 20 mm' }), { bore: '20 mm + 20 mm', gap: '0.2' });
  assert.deepEqual(profileRestoreChanges({ gap: null }, { gap: 1 }, new Set(['gap']), { gap: 'unknown + 1 mm' }), { gap: 'unknown + 1 mm' });
  assert.deepEqual(lockedParameterNames([{ name: 'bore' }, { name: 'wire' }], locked), ['bore']);
});

test('unlock requires the exact die name and a reason', () => {
  assert.equal(canConfirmProfileUnlock('Die A', 'Die A', 'need a revision'), true);
  assert.equal(canConfirmProfileUnlock(' die a', 'Die A', 'need a revision'), false);
  assert.equal(canConfirmProfileUnlock('Die A', 'Die A', '  '), false);
  assert.equal(canConfirmProfileUnlock('Die A', 'Die A', 'line one\nline two'), false);
  assert.equal(canConfirmProfileUnlock('Die A', 'Die A', 'x'.repeat(501)), false);
});

test('unlock accepts the exact trusted model title when no die is assigned', () => {
  assert.equal(canConfirmProfileUnlock('Rotor model', 'Rotor model', 'review geometry'), true);
  assert.equal(canConfirmProfileUnlock('Rotor Model', 'Rotor model', 'review geometry'), false);
  assert.equal(canConfirmProfileUnlock('Rotor model', null, 'review geometry'), false);
});

test('Unix second expiry is converted for browser timers', () => {
  assert.equal(profileExpiryMs(1_800_000_000), 1_800_000_000_000);
  assert.equal(profileExpiryMs(null), 0);
});

test('a formula the server cannot work out is no change; a later edit of it is', () => {
  const locked = new Set(['bore', 'angle_mag']);
  const server = { bore: 40, angle_mag: null };
  const opened = { bore: 40, angle_mag: 12.857142857, wire: 3 };
  const baseline = filledProfileBaseline(server, opened);
  assert.deepEqual(baseline, { bore: 40, angle_mag: 12.857142857 });
  assert.deepEqual(changedProfileNames(baseline, opened, locked), []);
  assert.deepEqual(changedProfileNames(baseline, { ...opened, angle_mag: 13 }, locked), ['angle_mag']);
  assert.deepEqual(filledProfileBaseline(baseline, { bore: 41, angle_mag: 13 }), baseline);
  assert.deepEqual(changedProfileNames(filledProfileBaseline(server, { ...opened, bore: 41 }), { ...opened, bore: 41 }, locked), ['bore']);
});
