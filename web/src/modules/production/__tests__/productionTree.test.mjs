import test from 'node:test';
import assert from 'node:assert/strict';
const T = await import('../productionTree.ts');

const row = (die, config, status = 'active', open_remarks = 0, designation = null) => ({ die, config, status, open_remarks, designation });

test('the productions of one die become one parent; a single production stays a row', () => {
  const rows = [row('Thrust Stand', 'Stand rev1'), row('CIANO14 40', 'L12'), row('Thrust Stand', 'Control unit R09', 'paused', 2),
    row('Thrust Stand', 'U100 voltage meter', 'active', 1)];
  const unread = { 'Stand rev1': 3, 'U100 voltage meter': 1 };
  const out = T.groupByDie(rows, (p) => unread[p.config] ?? 0);
  assert.equal(out.length, 2);
  assert.equal(out[0].kind, 'group');
  assert.deepEqual(out[0].children.map((p) => p.config), ['Stand rev1', 'Control unit R09', 'U100 voltage meter']);
  assert.equal(out[0].unread, 4);
  assert.equal(out[0].openRemarks, 3);
  assert.deepEqual(out[0].statuses, [{ status: 'active', count: 2 }, { status: 'paused', count: 1 }]);
  assert.deepEqual(out[1], { kind: 'single', p: rows[1] });
});

test('a factory member sees only his rows, so a die with one of his productions is a single row', () => {
  const out = T.groupByDie([row('Thrust Stand', 'Control unit R09')], () => 0);
  assert.equal(out[0].kind, 'single');
});

test('a child is named by its designation, else its configuration', () => {
  assert.equal(T.childName(row('Thrust Stand', 'Stand rev1')), 'Stand rev1');
  assert.equal(T.childName(row('CIANO14 40', 'L12', 'active', 0, 'CILN14 40 L12 Rev B')), 'CILN14 40 L12');
});
