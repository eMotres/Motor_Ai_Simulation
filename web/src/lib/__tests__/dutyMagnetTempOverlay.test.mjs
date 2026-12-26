// Loading a duty puts its stored magnet temperature into the field, then this browser's own unsaved edits of that duty on top.  A panel that
// was mounted without a temperature files an EMPTY one there, and that emptied the stored value: the next run was solved at the temperature of
// the magnet card.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = new Map();
globalThis.localStorage = {
  getItem: (k) => (mem.has(k) ? mem.get(k) : null),
  setItem: (k, v) => { mem.set(k, String(v)); },
  removeItem: (k) => { mem.delete(k); },
};
const { dutyKey, noteDutyOpEdit, restoreDutyOp } = await import('../dutySettings.ts');

const KEY = dutyKey('die', 'config', 'rated');
const FIELD = 'sim.magnetTempC';
const field = () => JSON.parse(localStorage.getItem(FIELD));
/** what lib/dutyLocalApply does: the stored value first, the unsaved edits after it */
const load = (stored) => { localStorage.setItem(FIELD, JSON.stringify(stored)); restoreDutyOp(KEY); return field(); };

beforeEach(() => mem.clear());

for (const empty of ['', '  ', null]) {
  test(`an empty remembered temperature (${JSON.stringify(empty)}) leaves the stored one`, () => {
    noteDutyOpEdit(KEY, FIELD, empty);
    assert.equal(load('87.7'), '87.7');
    assert.equal(load('87.7'), '87.7', 'and again on the second load');
  });
}

test('a typed temperature still wins over the stored one', () => {
  noteDutyOpEdit(KEY, FIELD, '120');
  assert.equal(load('87.7'), '120');
});

test('a duty without a stored temperature stays empty: the card as quoted', () => {
  noteDutyOpEdit(KEY, FIELD, '');
  assert.equal(load(''), '');
});

test('the other fields come back as they were left, zero and empty ones too', () => {
  noteDutyOpEdit(KEY, 'sim.gamma', 0);
  noteDutyOpEdit(KEY, 'sim.targetValue', '');
  localStorage.setItem('sim.gamma', '25');
  localStorage.setItem('sim.targetValue', '"4"');
  restoreDutyOp(KEY);
  assert.equal(localStorage.getItem('sim.gamma'), '0');
  assert.equal(localStorage.getItem('sim.targetValue'), '""');
});
