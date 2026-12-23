import test from 'node:test';
import assert from 'node:assert/strict';
const L = await import('../listTree.ts');

const p = (id, org, status = 'spec') => ({ id, org, status });

test('projects of one organisation hang under it; a lone project and a project without one stay rows', () => {
  const rows = [p('a', 'Acme'), p('b', 'Other Co'), p('c', ' acme ', 'design'), p('d', ''), p('e', 'Acme')];
  const out = L.groupRows(rows, (r) => r.org, (r) => (r.id === 'c' ? 2 : 0));
  assert.deepEqual(out.map((e) => (e.kind === 'group' ? `G:${e.label}:${e.rows.map((r) => r.id).join('')}` : e.row.id)), ['G:Acme:ace', 'b', 'd']);
  assert.equal(out[0].unread, 2);
  assert.deepEqual(out[0].statuses, [{ status: 'spec', count: 2 }, { status: 'design', count: 1 }]);
});

test('a customer whose projects all share his organisation gets the flat list, no parent at all', () => {
  const out = L.groupRows([p('a', 'Acme'), p('b', 'ACME'), p('c', 'Acme')], (r) => r.org, () => 0);
  assert.deepEqual(out.map((e) => e.kind), ['single', 'single', 'single']);
});
