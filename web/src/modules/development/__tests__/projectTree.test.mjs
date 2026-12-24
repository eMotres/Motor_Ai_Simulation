import assert from 'node:assert/strict';
import test from 'node:test';
import { ancestorsOf, customerShown, partsOf, possibleParents, projectTree } from '../projectTree.ts';

const P = (id, parent_project) => ({ id, ...(parent_project ? { parent_project } : {}) });
const list = [P('battery', 'ugv'), P('ugv'), P('motor', 'wheel'), P('wheel', 'ugv'), P('gear', 'wheel'), P('other')];
const shape = (nodes) => nodes.map((n) => (n.children.length ? [n.project.id, shape(n.children)] : n.project.id));

test('several levels, every level in the order of the list', () => {
  assert.deepEqual(shape(projectTree(list)), [['ugv', ['battery', ['wheel', ['motor', 'gear']]]], 'other']);
  assert.deepEqual(partsOf(projectTree(list)[0]).map((p) => p.id), ['battery', 'wheel', 'motor', 'gear']);
});

test('a parent that is not in the list, or a loop, never hides a project', () => {
  assert.deepEqual(shape(projectTree([P('motor', 'wheel'), P('gear', 'wheel')])), ['motor', 'gear']);
  const loop = projectTree([P('a', 'b'), P('b', 'a'), P('c', 'a')]);
  assert.deepEqual([...loop.map((n) => n.project), ...loop.flatMap(partsOf)].map((p) => p.id).sort(), ['a', 'b', 'c']);
});

test('the path to the main project and the possible parents', () => {
  assert.deepEqual(ancestorsOf(list, list[2]).map((p) => p.id), ['ugv', 'wheel']);
  assert.deepEqual(ancestorsOf(list, list[1]), []);
  assert.deepEqual(possibleParents(list, 'wheel').map((p) => p.id), ['battery', 'ugv', 'other']);
});

test('our own company is not shown as a customer', () => {
  assert.deepEqual(['MOTRES', 'MOTRES d.o.o.', 'MOTRES (own design)', ' Motres ', 'Motresco', 'Acme', undefined].map(customerShown),
    ['', '', '', '', 'Motresco', 'Acme', '']);
});

test('on a phone the name fills the first line of a row, also of a project without a customer', async () => {
  const { readFile } = await import('node:fs/promises');
  const src = await readFile(new URL('../components/ProjectOverview.tsx', import.meta.url), 'utf8');
  assert.match(src, /data-col="title"\]': \{ flex: '1 1 calc\(100% - 56px\)'/);
});
