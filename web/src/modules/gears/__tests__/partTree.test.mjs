// node --test: THE part tree in Gears -> 3-D (partTreeNodes.ts): group -> stage -> part -> instance from the assembly answer and the server's gearbox share of the tree;
// the leaves are the meshes the view draws, so the viewer's eyes (treeState.hiddenSceneNames) hide exactly those.
import test from 'node:test';
import assert from 'node:assert/strict';

let N = null, C = null, T = null, M = null;
try { N = await import('../partTreeNodes.ts'); C = await import('../construction.ts'); T = await import('../../viewer3d/internal/treeState.ts'); M = await import('../mesh.ts'); } catch { /* old Node */ }
const t = N ? test : test.skip;

const tree = { groups: [{ id: 'bearings', name: { en: 'Bearings', zh: '轴承' } }, { id: 'shaft', name: { en: 'Shaft', zh: '轴' } }, { id: 'fasteners', name: { en: 'Fasteners', zh: '紧固件' } },
  { id: 'gears', name: { en: 'Gears', zh: '齿轮' } }, { id: 'carriers', name: { en: 'Carriers & pins', zh: '行星架与销轴' } }],
  parts: [
    { id: 'gb_sun', group: 'gears', names: { en: 'Sun gear', zh: '太阳轮' }, role: 'sun' }, { id: 'gb_planet', group: 'gears', names: { en: 'Planet gears', zh: '行星轮' }, role: 'planet' },
    { id: 'gb_ring', group: 'gears', names: { en: 'Ring gear', zh: '齿圈' }, role: 'ring' },
    { id: 'gb_carrier_plate', group: 'carriers', names: { en: 'Carrier plate', zh: '行星架板' }, role: 'carrier_plate' }, { id: 'gb_planet_pin', group: 'carriers', names: { en: 'Planet pins', zh: '行星销' }, role: 'planet_pin' },
    { id: 'gb_planet_bearing', group: 'bearings', names: { en: 'Planet bearings', zh: '行星轮轴承' }, role: 'planet_bearing' }, { id: 'gb_input_shaft', group: 'shaft', names: { en: 'Input shaft', zh: '输入轴' }, role: 'input_shaft' },
  ], roles: {} };
tree.roles = Object.fromEntries(tree.parts.map((p) => [p.role, p.id]));

const gear = (name, role, stage) => ({ name, member_id: name, role, stage_index: stage, outline_id: '', outline: { z: 4, is_internal: role === 'ring', outer_diameter_mm: role === 'ring' ? 20 : null, outline_mm: [[5, 0], [0, 5], [-5, 0], [0, -5], [5, 0]], b_mm: 4 },
  center_mm: [0, 0, 0], face_width_mm: 4, reference_angle_deg: 0, speed_ratio_to_input: 1, carrier_speed_ratio_to_input: 0, carrier_center_mm: [0, 0, 0], orbital_radius_mm: 0, orbital_angle_ref_deg: 0 });
const mem = (id, role, stage, over = {}) => ({ member_id: id, name: id.replace('.', ' '), role, stage_index: stage, profile_mm: [[0, 0], [1, 0], [1, 1], [0, 1]], center_mm: [0, 0, 0], axis: [0, 0, 1], instances: 1, instance_orbit_mm: 0,
  instance_angle_ref_deg: 0, speed_ratio_to_input: 0, carrier_speed_ratio_to_input: 0, dims_mm: {}, mass_kg: 0.01, mass_basis: 'b', derived: false, derived_fields: [], source: 's', bearing_name: null, flags: [], ...over });
const asm = {
  members: [gear('stage0_s1.sun', 'sun', 0), gear('stage0_s1.ring', 'ring', 0), gear('stage0_s1.planet_0', 'planet', 0), gear('stage0_s1.planet_1', 'planet', 0), gear('stage0_s1.planet_2', 'planet', 0), gear('stage1_s2.sun', 'sun', 1)],
  outlines: {}, overall_ratio: 3,
  construction: [mem('stage0.carrier_plate_back', 'carrier_plate', 0, { name: 'stage 1 carrier plate (output side)', derived: true, derived_fields: ['plate_thickness_mm: rule'] }),
    mem('stage0.planet_pins', 'planet_pin', 0, { name: 'stage 1 planet pins', instances: 3, instance_orbit_mm: 10 }), mem('stage0.input_shaft', 'input_shaft', 0, { name: 'input shaft' }), mem('stage1.planet_bearing_0', 'planet_bearing', 1, { name: 'stage 2 planet bearing', instances: 3 })],
};
const tr = (k, o) => ({ 'role.sun': 'Sun', 'role.planet': 'Planet', 'role.ring': 'Ring', 'construction.derived': 'derived', 'construction.tree.stage': `Stage ${o?.n}` }[k] ?? k);
const nodes = () => N.buildTreeNodes(asm, tree, 'en', C.DEFAULT_VIEW, tr, ['s1', 's2']);

t('the tree is group -> stage -> part -> instance in the server\'s group order, with the server\'s names', () => {
  const n = nodes();
  assert.deepEqual(n.map((g) => g.label), ['Bearings', 'Shaft', 'Gears', 'Carriers & pins']);                // the server's order: bearings, shaft, fasteners (empty, skipped), gears, carriers
  const gears = n.find((g) => g.key === 'grp:gears');
  assert.deepEqual(gears.children.map((s) => s.label), ['Stage 1 s1', 'Stage 2 s2']);
  const s1 = gears.children[0].children;
  assert.deepEqual(s1.map((p) => p.label), ['Sun', 'Planet gears', 'Ring']);                                   // sun, planets (a group of three), ring: the server's part order
  assert.deepEqual(s1[1].children.map((i) => i.label), ['Planet 1', 'Planet 2', 'Planet 3']);
  assert.deepEqual(s1[1].children.map((i) => i.sceneNames[0]), ['stage0_s1.planet_0', 'stage0_s1.planet_1', 'stage0_s1.planet_2']);
  const carriers = n.find((g) => g.key === 'grp:carriers').children[0].children;
  assert.deepEqual(carriers.map((p) => p.label), ['stage 1 carrier plate (output side) (derived)', 'Planet pins']);
  assert.equal(carriers[0].derived, true); assert.match(carriers[0].hint, /plate_thickness_mm/);              // the derived mark stays in the row, its rule is the tooltip
  assert.deepEqual(carriers[1].children.map((i) => i.sceneNames[0]), ['stage0.planet_pins#0', 'stage0.planet_pins#1', 'stage0.planet_pins#2']);
});

t('every leaf key is exactly the key of a mesh the view draws, and every mesh has a row', () => {
  const meshKeys = [...M.buildParts(asm, null).map((p) => p.key), ...C.buildConstructionParts(asm, null, C.DEFAULT_VIEW).map((p) => p.key)].sort();
  const leafKeys = nodes().flatMap(N.meshKeys).sort();
  assert.deepEqual(leafKeys, meshKeys);
});

t('the viewer\'s eyes hide what the rows say: a group eye, a stage eye, one instance', () => {
  const n = nodes();
  const gearKeys = ['stage0_s1.sun', 'stage0_s1.ring', 'stage0_s1.planet_0', 'stage0_s1.planet_1', 'stage0_s1.planet_2', 'stage1_s2.sun'];
  assert.deepEqual([...T.hiddenSceneNames(n, new Set(['grp:gears']))].sort(), gearKeys.sort());
  assert.deepEqual([...T.hiddenSceneNames(n, new Set(['stg:gears:1']))], ['stage1_s2.sun']);
  assert.deepEqual([...T.hiddenSceneNames(n, new Set(['stage0.planet_pins#1']))], ['stage0.planet_pins#1']);
  assert.deepEqual([...T.hiddenSceneNames(n, new Set())], []);
  assert.deepEqual([...T.selectedSceneNames(n, 'stage0.planet_pins#2')], ['stage0.planet_pins#2']);            // a tap on a row lights its part
});

t('zh-CN names, an answer without parts and a missing tree give no rows', () => {
  assert.equal(N.buildTreeNodes(asm, tree, 'zh-CN', C.DEFAULT_VIEW, tr, ['s1', 's2']).find((g) => g.key === 'grp:gears').label, '齿轮');
  assert.deepEqual(N.buildTreeNodes(null, tree, 'en', C.DEFAULT_VIEW, tr), []);
  assert.deepEqual(N.buildTreeNodes(asm, null, 'en', C.DEFAULT_VIEW, tr), []);
  const plain = { members: [gear('stage0_s1.sun', 'sun', 0)], outlines: {}, overall_ratio: 1 };
  assert.deepEqual(N.buildTreeNodes(plain, tree, 'en', C.DEFAULT_VIEW, tr, ['s1']).map((g) => g.key), ['grp:gears']);       // no construction: the toothed parts are still in the tree
});

t('a stage whose name already says "Stage N" is shown by the name alone; a plain name gets the "Stage N" prefix', () => {
  assert.equal(N.stageRowLabel(0, 'Stage 1 (motor side)', tr), 'Stage 1 (motor side)');
  assert.equal(N.stageRowLabel(1, 'stage 2', tr), 'stage 2');
  assert.equal(N.stageRowLabel(1, '第 2 级(输出)', tr), '第 2 级(输出)');
  assert.equal(N.stageRowLabel(0, 's1', tr), 'Stage 1 s1');
  assert.equal(N.stageRowLabel(2, undefined, tr), 'Stage 3');
  assert.equal(N.stageRowLabel(0, 'Stagecoach', tr), 'Stage 1 Stagecoach');                    // only "Stage" + a number is a stage label
});
