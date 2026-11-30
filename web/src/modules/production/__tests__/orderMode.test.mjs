// node --test: the Order mode state machine (modules/production/orderMode.ts).  Owner 2026-11-30: pressing "Order" with ticked rows made everything vanish.
import test from 'node:test';
import assert from 'node:assert/strict';
import { OFF, afterChip, pressOrder, pressClose, answerClose, afterCreate, selectionKey, readSelection, writeSelection } from '../orderMode.ts';

const mem = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) }; };

test('a category chip ticks the rows and opens the panel', () => {
  const s = afterChip(OFF, new Set(['a', 'b']));
  assert.equal(s.on, true);
  assert.deepEqual([...s.picked], ['a', 'b']);
});

test('"Order" pressed with ticked rows goes on with the order and keeps the selection', () => {
  const s = afterChip(OFF, new Set(['a', 'b']));
  const r = pressOrder(s);
  assert.equal(r.go, 'continue');
  assert.equal(r.state.on, true);
  assert.deepEqual([...r.state.picked], ['a', 'b']);
  assert.equal(pressOrder(r.state).go, 'continue');                       // as often as it is pressed
});

test('"Order" pressed with the mode off opens it; with nothing ticked it only stays', () => {
  assert.equal(pressOrder(OFF).go, 'open');
  assert.equal(pressOrder(OFF).state.on, true);
  const open = pressOrder(OFF).state;
  assert.equal(pressOrder(open).go, 'stay');
  assert.equal(pressOrder(open).state.on, true);
});

test('Close with ticks asks first; yes discards, no keeps; Close with nothing ticked just closes', () => {
  const s = afterChip(OFF, new Set(['a', 'b', 'c']));
  const c = pressClose(s);
  assert.equal(c.confirm, 3);
  assert.equal(c.state, s);                                                // nothing changed yet
  assert.deepEqual([...answerClose(s, false).picked], ['a', 'b', 'c']);
  assert.equal(answerClose(s, true).on, false);
  assert.equal(answerClose(s, true).picked.size, 0);
  const empty = pressOrder(OFF).state;
  assert.equal(pressClose(empty).confirm, null);
  assert.equal(pressClose(empty).state.on, false);
});

test('a created order leaves the mode, spends the selection and opens the order', () => {
  const r = afterCreate(afterChip(OFF, new Set(['a'])));
  assert.equal(r.openOrder, true);
  assert.equal(r.state.on, false);
  assert.equal(r.state.picked.size, 0);
});

test('the selection of the session survives a remount and is scoped to the motor and the list', () => {
  const st = mem();
  const key = selectionKey('D', 'C', 'motor');
  writeSelection(key, afterChip(OFF, new Set(['a', 'b'])), st);
  const back = readSelection(key, st);
  assert.equal(back.on, true);
  assert.deepEqual([...back.picked].sort(), ['a', 'b']);
  assert.equal(readSelection(selectionKey('D', 'C', 'tooling'), st).on, false);
  assert.equal(readSelection(selectionKey('D', 'C2', 'motor'), st).on, false);
  writeSelection(key, OFF, st);
  assert.equal(readSelection(key, st).on, false);
  assert.equal(st.getItem(key), null);
  st.setItem(key, 'not json');
  assert.equal(readSelection(key, st).on, false);
  assert.equal(readSelection(key, { getItem() { throw new Error('blocked'); } }).on, false);
});
