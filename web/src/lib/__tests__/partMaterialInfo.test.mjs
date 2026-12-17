import test from 'node:test';
import assert from 'node:assert/strict';
const M = await import('../partMaterialInfo.ts');

const tree = [
  { key: 'g:winding', label: 'Winding', colour: '', sceneNames: ['Coils'], children: [
    { key: 'slot', label: 'Winding copper', colour: '', sceneNames: ['Coils'], children: [
      { key: 'n:Coil_01', label: 'Coil 1', colour: '', sceneNames: ['Coil_01'] }] }] },
  { key: 'g:housing', label: 'Housing', colour: '', sceneNames: ['Holder'], children: [
    { key: 'holder', label: 'Holder', colour: '', sceneNames: ['Holder'] }] },
];
const parts = [
  { key: 'slot', id: 'slot', name: 'Winding copper', names: { en: 'Winding copper', zh: '绕组铜' }, glb: ['Coils', 'Coil_01'], material_id: 'Copper_C11000', material_known: true },
  { key: 'wire_insulation', id: 'wire_insulation', name: 'Wire enamel', glb: ['Coils', 'Coil_01'], material_id: 'polyimide', material_known: true },
  { key: 'holder', id: 'holder', name: 'Holder', glb: ['Holder'], material_id: 'Al_6061', material_known: false },
  { key: 'other_7', id: 'other_7', name: 'BOM row 7', glb: ['Holder'], material_id: 'Unspecified_BOM_part', material_known: false },
];
const choices = [{ id: 'Copper_C11000', name: 'Copper C11000' }];

test('a part shows its known material and the parts sharing its mesh', () => {
  assert.deepEqual(M.materialsForSelection('slot', tree, parts, choices, 'en'),
    [{ part: 'Winding copper', material: 'Copper C11000' }, { part: 'Wire enamel', material: 'polyimide' }]);
  assert.deepEqual(M.materialsForSelection('n:Coil_01', tree, parts, choices, 'zh-CN')[0], { part: '绕组铜', material: 'Copper C11000' });
});

test('defaults, unidentified rows and groups show nothing', () => {
  assert.deepEqual(M.materialsForSelection('holder', tree, parts, choices, 'en'), []);
  assert.deepEqual(M.materialsForSelection('g:winding', tree, parts, choices, 'en'), []);
  assert.deepEqual(M.materialsForSelection(null, tree, parts, choices, 'en'), []);
  assert.deepEqual(M.materialsForSelection('slot', tree, null, choices, 'en'), []);
});
