import test from 'node:test';
import assert from 'node:assert/strict';
import { FULL_LIMITS, MAX_INSTANCES, MAX_INSTANCE_ROWS, MAX_ROWS, componentName, hasFrameless, isFramelessPart, modelTree, notFrameless } from '../projectModelTree.ts';

const g = (name, label) => ({ name, family: name, explode: 0, ...(label ? { label } : {}) });
const assembly = [g('Part_1', 'Core:1'), g('Part_2', 'Rotor:1'), g('Part_3', 'Magnet:1'), g('Part_4', 'Magnet:43'), g('Part_5', 'Coil_01'), g('Part_6', 'Ring:2'),
  g('Part_7', 'Shaft1:1'), g('Part_8', 'Stator_holder:1'), g('Part_9', 'Stator_holder_back:1'), g('Part_10', 'w_61707-2rs1:2'),
  g('Part_11', 'Hexagon Socket Head Cap Screw DIN 912 - M2.5 x 0.45 x 20 Steel 4.6 Plain:3'), g('Part_12', 'Sealing_ring:1')];

test('the instance number is dropped, the name kept', () => {
  assert.equal(componentName('Magnet:43'), 'Magnet');
  assert.equal(componentName('Coil_07'), 'Coil');
  assert.equal(componentName('Stator_holder:1'), 'Stator holder');
  assert.equal(componentName('12'), '12');
});

test('frameless keeps stator, coils, rotor, magnets and rings only', () => {
  assert.deepEqual(assembly.filter(isFramelessPart).map((x) => x.name), ['Part_1', 'Part_2', 'Part_3', 'Part_4', 'Part_5', 'Part_6']);
  assert.deepEqual([...notFrameless(assembly)], ['Part_7', 'Part_8', 'Part_9', 'Part_10', 'Part_11', 'Part_12']);
});

test('the button is offered only when it changes something', () => {
  assert.equal(hasFrameless(assembly), true);
  assert.equal(hasFrameless(assembly.slice(0, 6)), false);       // already frameless
  assert.equal(hasFrameless(assembly.slice(6)), false);          // no active part: nothing would be left
  assert.equal(hasFrameless([g('Part_1'), g('Part_2')]), false); // a file without names
});

test('tree: one row per component, instances nested, the other parts removed in the frameless view', () => {
  const full = modelTree(assembly, false);
  assert.equal(full.find((r) => r.label === 'Magnet (2)').children.length, 2);
  assert.ok(full.some((r) => r.label === 'Stator holder'));
  assert.deepEqual(modelTree(assembly, true).map((r) => r.label), ['Core', 'Rotor', 'Magnet (2)', 'Coil', 'Ring']);
  assert.equal(modelTree([g('Part_1'), g('Part_2')], false), null);
});

const every = (rows) => rows.flatMap((r) => [...(r.sceneNames ?? []), ...every(r.children ?? [])]);
const rowCount = (rows) => rows.reduce((n, r) => n + 1 + rowCount(r.children ?? []), 0);

test('20 000 instances of one component: one row, no quadratic copy, every part still switched', () => {
  const many = Array.from({ length: 20000 }, (_x, i) => g(`Part_${i}`, `Magnet:${i}`));
  const t0 = performance.now();
  const tree = modelTree(many, false);
  assert.ok(performance.now() - t0 < 250, `grouping took ${performance.now() - t0} ms`);
  assert.equal(tree.length, 1);
  assert.equal(tree[0].children, undefined);
  assert.equal(every(tree).length, 20000);
});

test('20 000 different components: a bounded number of rows, the rest in one row', () => {
  const many = Array.from({ length: 20000 }, (_x, i) => g(`Part_${i}`, `c${i}x`));
  const tree = modelTree(many, false, 'Other');
  assert.equal(tree.length, MAX_ROWS + 1);
  assert.equal(tree.at(-1).label, `Other (${20000 - MAX_ROWS})`);
  assert.equal(new Set(every(tree)).size, 20000);
});

test('many middle-sized groups: the instance rows of the whole tree are bounded too', () => {
  const many = Array.from({ length: 100 * 150 }, (_x, i) => g(`Part_${i}`, `c${i % 100}x:${i}`));
  const tree = modelTree(many, false);
  assert.ok(150 <= MAX_INSTANCES && rowCount(tree) <= 100 + MAX_INSTANCE_ROWS);
  assert.equal(new Set(every(tree)).size, 15000);
});

test('parts that know their assemblies get a tree that follows them; the assembly row switches everything below it', () => {
  const p = (name, label, path) => ({ ...g(name, label), path });
  const parts = [p('Part_1', 'Magnet:1', ['Rotor']), p('Part_2', 'Magnet:2', ['Rotor']), p('Part_3', 'Coil:1', ['Stator', 'Windings']),
    p('Part_4', 'Core:1', ['Stator']), p('Part_5', 'Bolt:1', [])];
  const rows = modelTree(parts, false);
  assert.deepEqual(rows.map((r) => r.label), ['Rotor (2)', 'Stator (2)', 'Bolt']);
  const stator = rows[1];
  assert.deepEqual(stator.children.map((r) => r.label), ['Windings (1)', 'Core']);
  assert.deepEqual(stator.sceneNames, []);
  assert.deepEqual(rows[0].children.map((r) => r.label), ['Magnet (2)']);
  const keys = [];
  const walk = (list) => list.forEach((r) => { keys.push(r.key); if (r.children) walk(r.children); });
  walk(rows);
  assert.equal(new Set(keys).size, keys.length);
  // the same component name in two assemblies stays two rows with two keys
  const twice = modelTree([p('A', 'Screw:1', ['X']), p('B', 'Screw:2', ['X']), p('C', 'Screw:3', ['Y']), p('D', 'Screw:4', ['Y'])], false);
  assert.notEqual(twice[0].children[0].key, twice[1].children[0].key);
  // no paths: the flat tree as before
  assert.deepEqual(modelTree(assembly, false).map((r) => r.key).slice(0, 2), ['part:Part_1', 'part:Part_2']);
});

test('full limits: every part is a row of its own down to the single body, however many there are', () => {
  const many = Array.from({ length: 3000 }, (_, i) => ({ name: `P${i}`, family: `P${i}`, explode: 0, label: `Screw:${i + 1}`, path: ['Fasteners'] }));
  const flat = modelTree(many, false);
  assert.equal(flat[0].children[0].children, undefined);                                        // over the default budget: one row that switches them all
  const full = modelTree(many, false, '…', FULL_LIMITS);
  assert.equal(full[0].children.length, 1);
  assert.equal(full[0].children[0].children.length, 3000);
  assert.deepEqual(full[0].children[0].children[7].sceneNames, ['P7']);
});

test('bodies that share one component name get a running number in model order, with the node id as the tooltip', () => {
  const p = (name) => ({ name, family: name, explode: 0, label: 'Coil:1', path: ['Winding'] });
  const rows = modelTree([p('Part_10'), p('Part_11'), p('Part_12')], false)[0].children[0].children;
  assert.deepEqual(rows.map((r) => r.label), ['Coil:1 #1', 'Coil:1 #2', 'Coil:1 #3']);
  assert.equal(rows[1].hint, 'Coil:1 · Part_11');
  const distinct = modelTree([{ ...p('A'), label: 'Coil:1' }, { ...p('B'), label: 'Coil:2' }], false)[0].children[0].children;
  assert.deepEqual(distinct.map((r) => r.label), ['Coil:1', 'Coil:2']);
});
