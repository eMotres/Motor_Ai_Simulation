import test from 'node:test';
import assert from 'node:assert/strict';
import { CAD_CATEGORIES, categoryLabeller, categoryOfCadName } from '../cadCategories.ts';

test('CAD names land in the Materials groups', () => {
  const want = {
    'Core001': 'stator', 'Core:1': 'stator', 'Stator lamination': 'stator', 'Rotor001': 'rotor', 'Rotor_sleeve': 'rotor',
    'Magnet028': 'magnets', 'Magnet:43': 'magnets', 'Coil_07': 'winding', 'Winding': 'winding', 'Coil ring': 'winding',
    'Shaft1:1': 'shaft', 'Shaft': 'shaft', 'Stator_holder:1': 'housing', 'Stator_holder_back:1': 'housing', 'Housing': 'housing', 'Ring:2': 'housing',
    'w_61707-2rs1:2': 'bearings', 'Bearings_front_balls': 'bearings', 'Sealing_ring:1': 'bearings',
    'Hexagon Socket Head Cap Screw DIN 912 - M2.5 x 0.45 x 20 Steel 4.6 Plain:3': 'fasteners', 'Bolt_3': 'fasteners', 'Nut': 'fasteners',
    'PhaseBoard_pins_3': 'electronics', 'PCB': 'electronics',
    'Mystery part': 'other', 'x': 'other',
  };
  for (const [name, id] of Object.entries(want)) assert.equal(categoryOfCadName(name), id, name);
});

test('the categories keep the order and the names of the server groups, with a Chinese mirror', () => {
  assert.deepEqual(CAD_CATEGORIES.map((c) => c.id), ['stator', 'winding', 'rotor', 'magnets', 'shaft', 'housing', 'bearings', 'electronics', 'fasteners', 'other']);
  assert.ok(CAD_CATEGORIES.every((c) => c.names.en && c.names.zh));
  assert.equal(categoryLabeller('zh-CN')('magnets'), '磁钢');
  assert.equal(categoryLabeller('de')('magnets'), 'Magnets');
});
