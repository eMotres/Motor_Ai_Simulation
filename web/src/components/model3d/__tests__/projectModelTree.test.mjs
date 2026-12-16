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

test('tree: the groups of the Materials tab, a single body is its own row, repeated bodies are counted and nested', () => {
  const full = modelTree(assembly, false);
  assert.deepEqual(full.map((r) => r.label), ['Stator', 'Winding', 'Rotor', 'Magnets (2)', 'Shaft', 'Housing & holders', 'Bearings', 'Fasteners']);
  const magnets = full.find((r) => r.label.startsWith('Magnets'));
  assert.equal(magnets.label, 'Magnets (2)');
  assert.deepEqual(magnets.children.map((r) => r.label), ['Magnet 1', 'Magnet 43']);
  assert.equal(full.find((r) => r.label === 'Stator').children, undefined);                    // one body: the group is the row
  assert.deepEqual(modelTree(assembly, true).map((r) => r.label), ['Stator', 'Winding', 'Rotor', 'Magnets (2)', 'Housing & holders']);
  assert.equal(modelTree([g('Part_1'), g('Part_2')], false), null);
  assert.deepEqual(modelTree(assembly, false, '…', undefined, (id) => `<${id}>`).map((r) => r.label).slice(0, 2), ['<stator>', '<winding>']);
});

test('a CAD file of 82 flat solids reads as groups, never as one flat list', () => {
  const solids = [g('c', 'Core001'), g('r', 'Rotor001'), g('x', 'Mystery part'),
    ...Array.from({ length: 22 }, (_, i) => g(`m${i}`, `Magnet${String(i + 28).padStart(3, '0')}`)),
    ...Array.from({ length: 18 }, (_, i) => g(`k${i}`, `Coil${i + 1}`)),
    ...Array.from({ length: 6 }, (_, i) => g(`b${i}`, `Bolt_${i + 1}`))];
  const rows = modelTree(solids, false, 'Other parts');
  assert.deepEqual(rows.map((r) => r.label), ['Stator', 'Winding (18)', 'Rotor', 'Magnets (22)', 'Fasteners (6)', 'Other']);
  assert.equal(rows[3].children[0].label, 'Magnet 28');
  assert.equal(rows[1].children[0].label, 'Coil 1');
  assert.equal(rows[5].sceneNames[0], 'x');
  assert.ok(rows.every((r) => r.colour));
});

const every = (rows) => rows.flatMap((r) => [...(r.sceneNames ?? []), ...every(r.children ?? [])]);
const rowCount = (rows) => rows.reduce((n, r) => n + 1 + rowCount(r.children ?? []), 0);

test('20 000 instances of one component: one row, no quadratic copy, every part still switched', () => {
  const many = Array.from({ length: 20000 }, (_x, i) => g(`Part_${i}`, `Magnet:${i}`));
  const t0 = performance.now();
  const tree = modelTree(many, false);
  assert.ok(performance.now() - t0 < 250, `grouping took ${performance.now() - t0} ms`);
  assert.equal(tree.length, 1);
  assert.equal(tree[0].children, undefined);                                                    // over the budget: the group row switches them all
  assert.equal(every(tree).length, 20000);
});

test('20 000 different components: a bounded number of rows, the rest in one row', () => {
  const many = Array.from({ length: 20000 }, (_x, i) => g(`Part_${i}`, `c${i}x`));
  const tree = modelTree(many, false, 'Other');
  assert.equal(tree.length, 1);
  assert.equal(tree[0].label, 'Other');
  assert.equal(tree[0].children.length, MAX_ROWS + 1);
  assert.equal(tree[0].children.at(-1).label, `Other (${20000 - MAX_ROWS})`);
  assert.equal(new Set(every(tree)).size, 20000);
});

test('many middle-sized groups: the instance rows of the whole tree are bounded too', () => {
  const many = Array.from({ length: 100 * 150 }, (_x, i) => g(`Part_${i}`, `c${i % 100}x:${i}`));
  const tree = modelTree(many, false);
  assert.ok(150 <= MAX_INSTANCES && rowCount(tree) <= 100 + MAX_INSTANCE_ROWS);
  assert.equal(new Set(every(tree)).size, 15000);
});

test('the assemblies a STEP nests its parts in do not make rows: the groups are the structure, every key is unique', () => {
  const p = (name, label, path) => ({ ...g(name, label), path });
  const rows = modelTree([p('Part_1', 'Magnet:1', ['Rotor']), p('Part_2', 'Magnet:2', ['Rotor']), p('Part_3', 'Coil:1', ['Stator', 'Windings']),
    p('Part_4', 'Core:1', ['Stator']), p('Part_5', 'Bolt:1', [])], false);
  assert.deepEqual(rows.map((r) => r.label), ['Stator', 'Winding', 'Magnets (2)', 'Fasteners']);
  const keys = [];
  const walk = (list) => list.forEach((r) => { keys.push(r.key); if (r.children) walk(r.children); });
  walk(rows);
  assert.equal(new Set(keys).size, keys.length);
});

test('full limits: every part is a row of its own down to the single body, however many there are', () => {
  const many = Array.from({ length: 3000 }, (_, i) => ({ name: `P${i}`, family: `P${i}`, explode: 0, label: `Screw:${i + 1}` }));
  const flat = modelTree(many, false);
  assert.equal(flat[0].children, undefined);                                                    // over the default budget: one row that switches them all
  const full = modelTree(many, false, '…', FULL_LIMITS);
  assert.equal(full[0].children.length, 3000);
  assert.deepEqual(full[0].children[7].sceneNames, ['P7']);
  assert.equal(full[0].children[7].label, 'Screw 8');
});

test('instances take the number of their CAD name; names that repeat get a running number, the node id is the tooltip', () => {
  const p = (name, label) => ({ name, family: name, explode: 0, label });
  const same = modelTree([p('Part_10', 'Coil:1'), p('Part_11', 'Coil:1'), p('Part_12', 'Coil:1')], false)[0].children;
  assert.deepEqual(same.map((r) => r.label), ['Coil 1', 'Coil 2', 'Coil 3']);
  assert.equal(same[1].hint, 'Coil:1 · Part_11');
  const distinct = modelTree([p('A', 'Coil:5'), p('B', 'Coil:9')], false)[0].children;
  assert.deepEqual(distinct.map((r) => r.label), ['Coil 5', 'Coil 9']);
});
