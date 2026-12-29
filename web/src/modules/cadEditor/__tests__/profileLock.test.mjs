import test from 'node:test';
import assert from 'node:assert/strict';
import { profileValueChanged, lockedParameterNames, changedProfileNames, filledProfileBaseline, profileRestoreChanges, profileExpiryMs, profileUnlockActive, profileUnlockExpiry } from '../profileLock.ts';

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

test('polled grant opens another editor, then closes after use or expiry', () => {
  const now = 1_800_000_000_000;
  const grant = { profile: { unlock_expires_at: 1_800_000_900 } };
  const used = { profile: { unlock_expires_at: null } };
  const open = (model, time, mayEdit) => profileUnlockActive(
    profileUnlockExpiry(model?.profile?.unlock_expires_at, undefined, 0), time, mayEdit);
  assert.equal(open(grant, now, true), true);
  assert.equal(open(grant, now, false), false);
  assert.equal(open(used, now, true), false);
  assert.equal(open(grant, now + 900_000, true), false);
  assert.equal(open({}, now, true), false);
  assert.equal(profileUnlockExpiry(null, grant.profile.unlock_expires_at, now + 900_000), 0);
  assert.equal(profileUnlockExpiry(undefined, grant.profile.unlock_expires_at, 0), now + 900_000);
  assert.equal(profileUnlockExpiry(undefined, undefined, now + 900_000), now + 900_000);
});
