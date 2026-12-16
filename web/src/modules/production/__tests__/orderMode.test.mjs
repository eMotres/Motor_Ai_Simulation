// node --test: the ticked rows of the BOM's order (modules/production/orderMode.ts).  Owner 2026-11-30: no order mode and no header button; the panel exists
// exactly while a part is ticked; Make order is the one button.
import test from 'node:test';
import assert from 'node:assert/strict';
import { EMPTY, panelOpen, withPicked, pressClear, answerClear, afterCreate, selectionKey, readSelection, writeSelection } from '../orderMode.ts';

const mem = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) }; };

test('the panel is open exactly while something is ticked (by a chip or by hand)', () => {
  assert.equal(panelOpen(EMPTY), false);
  const one = withPicked(EMPTY, new Set(['a']));
  assert.equal(panelOpen(one), true);
  assert.equal(panelOpen(withPicked(one, new Set(['a', 'b']))), true);
  assert.equal(panelOpen(withPicked(one, new Set())), false);              // unticking the last part closes it
});

test('Clear selection: one part clears at once, several ask first (yes clears, no keeps)', () => {
  const one = withPicked(EMPTY, new Set(['a']));
  assert.equal(pressClear(one).confirm, null);
  assert.equal(panelOpen(pressClear(one).state), false);
  const three = withPicked(EMPTY, new Set(['a', 'b', 'c']));
  const c = pressClear(three);
  assert.equal(c.confirm, 3);
  assert.equal(c.state, three);                                            // nothing changed yet
  assert.deepEqual([...answerClear(three, false).picked], ['a', 'b', 'c']);
  assert.equal(panelOpen(answerClear(three, true)), false);
});

test('a created order spends the selection (the panel closes) and the app opens the order', () => {
  const r = afterCreate(withPicked(EMPTY, new Set(['a'])));
  assert.equal(r.openOrder, true);
  assert.equal(panelOpen(r.state), false);
});

test('the selection of the session survives a remount and is scoped to the motor and the list', () => {
  const st = mem();
  const key = selectionKey('D', 'C', 'motor');
  writeSelection(key, withPicked(EMPTY, new Set(['a', 'b'])), st);
  assert.deepEqual([...readSelection(key, st).picked].sort(), ['a', 'b']);
  assert.equal(panelOpen(readSelection(selectionKey('D', 'C', 'tooling'), st)), false);
  assert.equal(panelOpen(readSelection(selectionKey('D', 'C2', 'motor'), st)), false);
  writeSelection(key, EMPTY, st);
  assert.equal(st.getItem(key), null);
  st.setItem(key, 'not json');
  assert.equal(panelOpen(readSelection(key, st)), false);
  assert.equal(panelOpen(readSelection(key, { getItem() { throw new Error('blocked'); } })), false);
  st.setItem(key, JSON.stringify({ on: true, picked: ['x'] }));            // the older shape (#981) still reads
  assert.deepEqual([...readSelection(key, st).picked], ['x']);
});
