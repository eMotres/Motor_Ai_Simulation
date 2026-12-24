// node --test: the edit state of a draft order's positions (modules/production/orderEdit.ts).  Owner 2026-11-30: add / remove positions while the order is a draft;
// ONE save for add / remove / quantity / spares / motors / manufacturer; the last position cannot be removed; a removed one can be undone until saved.
import test from 'node:test';
import assert from 'node:assert/strict';
import { initEdit, visibleIds, missingParts, totalOf, addParts, addCategory, removePart, undoRemove, summarise, isDirty, saveProblem, payload, totalShown, clearEmptyTotal, sameBase, carryPrices } from '../orderEdit.ts';

const line = (id, per, extra = {}) => ({ part_id: id, position: 1, name: { en: id, zh: id }, category: 'other', qty_per_motor: per, motors: 10, spares: 0, qty_computed: per * 10, qty: per * 10, qty_edited: false, received: 0, production: { die: 'D', config: 'C' }, ...extra });
const order = (lines = [line('a', 2), line('b', 1)]) => ({ id: 'o1', status: 'draft', motors: 10, supplier: { id: 's1', name: 'S' }, lines, list: '' });
const data = { categories: [{ id: 'fasteners' }, { id: 'magnets' }], parts: { a: { effective: 'fasteners' }, b: { effective: 'magnets' }, c: { effective: 'fasteners' }, d: { effective: 'fasteners' }, e: { effective: 'magnets' }, asm: { effective: 'other', assembly: true } } };
const bom = [{ part_id: 'a', qty_per_motor: 2 }, { part_id: 'b', qty_per_motor: 1 }, { part_id: 'c', qty_per_motor: 4 }, { part_id: 'd', qty_per_motor: 3 }, { part_id: 'e', qty_per_motor: 6 }, { part_id: 'asm', qty_per_motor: 1 }];

test('the picker offers the BOM parts that are not in the order, never an assembly, and shows the total it would get', () => {
  const o = order(); const s = initEdit(o);
  assert.deepEqual(missingParts(bom, data, o, s).map((c) => c.part_id), ['c', 'd', 'e']);
  assert.equal(totalOf({ qty_per_motor: 4 }, 10, 0, false), 40);
  assert.equal(totalOf({ qty_per_motor: 4 }, 10, 3, false), 43);
  assert.equal(totalOf({ qty_per_motor: 4 }, 10, 0, true), 4);                  // a tooling list is per list, not per motor
});

test('a line ordered per ORDER shows its fixed quantity plus the spares, whatever the motors; so does a tooling line', () => {
  assert.equal(totalOf({ qty_per_motor: 0, per_order: true, fixed_qty: 3 }, 10, 0, false), 3);     // it showed 0, and the order could not be made
  assert.equal(totalOf({ qty_per_motor: 0, per_order: true, fixed_qty: 3 }, 10, 1, false), 4);
  const o = order([line('sheet', 0, { per_order: true, spares: 1, qty_computed: 4, qty: 4 }), line('b', 1)]); let s = initEdit(o);
  assert.equal(totalShown(o.lines[0], s), '4');
  s = { ...s, spares: { ...s.spares, sheet: '2' }, motors: '20' };
  assert.equal(totalShown(o.lines[0], s), '5');
  assert.deepEqual(payload(o, s).items[0], { part_id: 'sheet', spares: 2 });                       // the server computes the same 5: no hand-typed total
  const tool = { ...order([line('jig', 2, { motors: 1, qty_computed: 2, qty: 2 })]), list: 'tooling', motors: 1 };
  assert.equal(totalShown(tool.lines[0], { ...initEdit(tool), motors: '3' }), '2');
});

test('add by part: the position joins the order with no spares, once; the picker no longer offers it', () => {
  const o = order(); let s = initEdit(o);
  s = addParts(s, ['c', 'e', 'c']);
  assert.deepEqual(s.added, ['c', 'e']);
  assert.deepEqual(visibleIds(o, s), ['a', 'b', 'c', 'e']);
  assert.deepEqual(missingParts(bom, data, o, s).map((c) => c.part_id), ['d']);
  assert.equal(addParts(s, ['c']), s);                                          // nothing new: the same state
});

test('add by chip: every missing part of that category, not the ones already there, not an assembly', () => {
  const o = order(); let s = initEdit(o);
  s = addCategory(s, data, missingParts(bom, data, o, s), 'fasteners');
  assert.deepEqual(s.added, ['c', 'd']);                                        // "a" is already in the order
  s = addCategory(s, data, missingParts(bom, data, o, s), 'fasteners');
  assert.deepEqual(s.added, ['c', 'd']);                                        // a second press adds nothing
  s = addCategory(s, data, missingParts(bom, data, o, s), 'magnets');
  assert.deepEqual(s.added, ['c', 'd', 'e']);
});

test('remove: a saved position is struck through and Undo brings it back; an added one just goes', () => {
  const o = order([line('a', 2), line('b', 1), line('x', 5)]); let s = addParts(initEdit(o), ['c']);
  let r = removePart(o, s, 'b'); s = r.state;
  assert.equal(r.refused, null);
  assert.deepEqual(s.removed, ['b']);
  assert.deepEqual(visibleIds(o, s), ['a', 'x', 'c']);
  s = undoRemove(s, 'b');
  assert.deepEqual(visibleIds(o, s), ['a', 'b', 'x', 'c']);
  s = removePart(o, s, 'c').state;
  assert.deepEqual(s.added, []);
  assert.deepEqual(s.removed, []);
});

test('the last position is refused (delete the draft instead), also when others are only struck through', () => {
  const o = order(); let s = initEdit(o);
  s = removePart(o, s, 'a').state;
  const r = removePart(o, s, 'b');
  assert.equal(r.refused, 'last');
  assert.equal(r.state, s);
  assert.deepEqual(visibleIds(o, r.state), ['b']);
  s = addParts(s, ['c']);
  assert.equal(removePart(o, s, 'b').refused, null);                            // another position exists now
});

test('the summary counts what the save will change', () => {
  const o = order(); let s = initEdit(o);
  assert.equal(isDirty(o, s), false);
  s = addParts(s, ['c', 'd']);
  s = removePart(o, s, 'b').state;
  s = { ...s, spares: { ...s.spares, a: '3' } };
  assert.deepEqual(summarise(o, s), { added: 2, removed: 1, quantities: 1, motors: false, supplier: false, count: 4 });
  s = { ...s, motors: '12', supplier: 's2' };
  const m = summarise(o, s);
  assert.equal(m.motors, true); assert.equal(m.supplier, true); assert.equal(m.count, 6);
  assert.equal(isDirty(o, s), true);
});

test('a typed total counts as a quantity change; the computed one after a motors change does not', () => {
  const o = order(); let s = initEdit(o);
  s = { ...s, motors: '12' };
  assert.equal(summarise(o, s).quantities, 0);
  s = { ...s, totals: { ...s.totals, a: '99' } };
  assert.equal(summarise(o, s).quantities, 1);
});

test('the save payload is ONE body: motors, every position as it should be, the manufacturer only when it changed', () => {
  const o = order(); let s = initEdit(o);
  s = addParts(s, ['c']);
  s = removePart(o, s, 'b').state;
  s = { ...s, spares: { ...s.spares, a: '2', c: '1' }, totals: { ...s.totals, a: '50' } };
  assert.deepEqual(payload(o, s), { motors: 10, items: [{ part_id: 'a', spares: 2, qty: 50 }, { part_id: 'c', spares: 1 }] });
  assert.deepEqual(payload(o, { ...s, supplier: 'none' }).supplier_id, 'none');
  assert.deepEqual(payload(o, { ...s, motors: '12' }).items[0], { part_id: 'a', spares: 2, qty: 50 });
});

test('the total on the screen follows the spares and the motors at once; a hand-typed one stays', () => {
  const o = order([line('a', 12, { motors: 2, qty: 24, qty_computed: 24 }), line('h', 1, { qty: 7, qty_edited: true })]); o.motors = 2;
  let s = initEdit(o); const [a, h] = o.lines;
  assert.equal(totalShown(a, s), '24');
  s = { ...s, spares: { ...s.spares, a: '4' } };
  assert.equal(totalShown(a, s), '28');
  assert.deepEqual(payload(o, s).items[0], { part_id: 'a', spares: 4 });
  s = { ...s, motors: '3' };
  assert.equal(totalShown(a, s), '40');
  assert.equal(totalShown(h, s), '7');
  assert.equal(totalShown(a, { ...s, motors: '' }), '');
  s = { ...s, motors: '2', totals: { ...s.totals, a: '24' } };                          // the old total typed back by hand is a real edit
  assert.deepEqual(payload(o, s).items[0], { part_id: 'a', spares: 4, qty: 24 });
});

test('an emptied total goes back to the computation, also one saved as a hand edit', () => {
  const o = order([line('a', 2, { qty: 99, qty_edited: true }), line('b', 1)]); let s = initEdit(o);
  assert.equal(isDirty(o, s), false);
  s = { ...s, totals: { ...s.totals, a: '' } };
  assert.equal(totalShown(o.lines[0], s), '');
  s = clearEmptyTotal(s, 'a');
  assert.equal(totalShown(o.lines[0], s), '20');
  assert.equal(summarise(o, s).quantities, 1);
  assert.deepEqual(payload(o, s).items[0], { part_id: 'a', spares: 0 });
  assert.equal(clearEmptyTotal(s, 'b'), s);
});

test('a total that equals the computed one is not sent as a hand edit', () => {
  const o = order(); let s = initEdit(o);
  s = { ...s, spares: { ...s.spares, a: '2' }, totals: { ...s.totals, a: '22' } };         // 10 x 2 + 2 = 22: the computed value
  assert.deepEqual(payload(o, s).items[0], { part_id: 'a', spares: 2 });
});

test('what cannot be saved is named: motors, spares, a quantity', () => {
  const o = order(); const s = initEdit(o);
  assert.equal(saveProblem(o, s), null);
  assert.equal(saveProblem(o, { ...s, motors: '0' }), 'motors');
  assert.equal(saveProblem(o, { ...s, spares: { ...s.spares, a: '-1' } }), 'spares');
  assert.equal(saveProblem(o, { ...s, totals: { ...s.totals, a: '1.5' } }), 'qty');
});

test('the order read again while its nesting runs keeps what was typed; a change of the positions by somebody else does not', () => {
  const o = { ...order(), version: 'v1', nesting: { status: 'running' } };
  assert.equal(sameBase(null, o), false);                                                    // opened: the working copy is made
  const again = { ...order(), version: 'v1', nesting: { status: 'ready' }, history: [{}] };
  assert.equal(sameBase(o, again), true);
  assert.equal(sameBase(o, { ...again, version: 'v2', motors: 12 }), false);
  assert.equal(sameBase(o, { ...again, status: 'ordered' }), false);
  assert.equal(sameBase({ ...o, version: undefined }, { ...again, version: undefined }), true);
  assert.equal(sameBase({ ...o, version: undefined }, { ...again, version: undefined, lines: [line('a', 2, { qty: 21, qty_edited: true }), line('b', 1)] }), false);
});

test('a typed price stays while the saved one does not change; a new saved price takes its place', () => {
  const priced = (a, b) => ({ ...order(), lines: [line('a', 2, { price: a }), line('b', 1, { price: b })] });
  const before = priced({ unit_price: 3, currency: 'CNY' }, null);
  const typed = { a: { unit_price: '3.5', currency: 'CNY' }, b: { unit_price: '7', currency: 'EUR' } };
  assert.deepEqual(carryPrices({}, null, before), { a: { unit_price: '3', currency: 'CNY' }, b: { unit_price: '', currency: 'CNY' } });
  assert.deepEqual(carryPrices(typed, before, priced({ unit_price: 3, currency: 'CNY' }, null)), typed);
  assert.deepEqual(carryPrices(typed, before, priced({ unit_price: 4, currency: 'CNY' }, null)), { a: { unit_price: '4', currency: 'CNY' }, b: typed.b });
});

test('the save names the version of the order it was made from', () => {
  const o = { ...order(), version: 'v1' };
  assert.equal(payload(o, { ...initEdit(o), motors: '12' }).version, 'v1');
  assert.equal('version' in payload(order(), initEdit(order())), false);
});
