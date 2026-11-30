// node --test: the gearbox construction in the 3-D view (construction.ts): revolve, instances carried by the carrier, the toggles (Construction / group / stage), the part list,
// the envelope, the key of a tapped part.
import test from 'node:test';
import assert from 'node:assert/strict';

let C = null;
try { C = await import('../construction.ts'); } catch { /* old Node */ }
const t = C ? test : test.skip;

const member = (over) => ({ member_id: 'stage0.x', name: 'x', role: 'carrier_plate', stage_index: 0, profile_mm: [[0, 0], [10, 0], [10, 2], [0, 2]], center_mm: [0, 0, 5], axis: [0, 0, 1], instances: 1,
  instance_orbit_mm: 0, instance_angle_ref_deg: 0, speed_ratio_to_input: 0, carrier_speed_ratio_to_input: 0, dims_mm: { od: 20, thickness: 2 }, mass_kg: 0.01, mass_basis: 'b', derived: false,
  derived_fields: [], source: 'carrier', bearing_name: null, flags: [], ...over });
const gear = { name: 'g', member_id: 'g', role: 'sun', stage_index: 0, outline_id: '', outline: { z: 4, is_internal: false, outer_diameter_mm: null, outline_mm: [[5, 0], [0, 5], [-5, 0], [0, -5], [5, 0]], b_mm: 10 },
  center_mm: [0, 0, 0], face_width_mm: 10, reference_angle_deg: 0, speed_ratio_to_input: 1, carrier_speed_ratio_to_input: 0, carrier_center_mm: [0, 0, 0], orbital_radius_mm: 0, orbital_angle_ref_deg: 0 };
const asm = (construction) => ({ members: [gear], outlines: {}, overall_ratio: 3, construction });
const members = [
  member({ member_id: 'stage0.carrier_plate_back', name: 'plate' }),
  member({ member_id: 'stage0.planet_pins', name: 'pins', role: 'planet_pin', instances: 3, instance_orbit_mm: 20, carrier_speed_ratio_to_input: 0.25, profile_mm: [[0, 0], [2, 0], [2, 14], [0, 14]], dims_mm: { od: 4, length: 14 }, mass_kg: 0.003 }),
  member({ member_id: 'stage0.input_bearing', name: 'bearing', role: 'input_bearing', profile_mm: [[3, 0], [8, 0], [8, 4], [3, 4]], dims_mm: { id: 6, od: 16, width: 4 }, bearing_name: '618/8', derived: true, derived_fields: ['x: rule'] }),
  member({ member_id: 'stage1.housing', name: 'housing', role: 'housing', stage_index: 1, profile_mm: [[30, 0], [33, 0], [33, 10], [30, 10]], dims_mm: { od: 66, length: 10 } }),
];

t('a profile is revolved into a closed mesh: segments x points vertices, two triangles per profile edge per step', () => {
  const m = C.revolve([[0, 0], [10, 0], [10, 2], [0, 2]], 12);
  assert.equal(m.vertices.length, 12 * 4 * 3);
  assert.equal(m.faces.length, 12 * 4 * 2);
  assert.ok(m.faces.every((f) => f.every((i) => i >= 0 && i < 48)));
  const r = Math.max(...Array.from({ length: 48 }, (_, i) => Math.hypot(m.vertices[3 * i], m.vertices[3 * i + 1])));
  assert.ok(Math.abs(r - 10) < 1e-9);
});

t('the toggles: Construction off hides all, a group hides its roles, a stage hides its members', () => {
  const all = C.buildConstructionParts(asm(members), null, C.DEFAULT_VIEW);
  assert.deepEqual(all.map((p) => p.key), ['stage0.carrier_plate_back', 'stage0.planet_pins#0', 'stage0.planet_pins#1', 'stage0.planet_pins#2', 'stage0.input_bearing', 'stage1.housing']);
  assert.deepEqual(C.buildConstructionParts(asm(members), null, { ...C.DEFAULT_VIEW, master: false }), []);
  const noBearings = C.buildConstructionParts(asm(members), null, { ...C.DEFAULT_VIEW, groups: new Set(['carriers', 'housing', 'shafts']) });
  assert.ok(!noBearings.some((p) => p.key.includes('bearing')));
  assert.ok(noBearings.some((p) => p.key.includes('pins')));
  const noStage1 = C.buildConstructionParts(asm(members), null, { ...C.DEFAULT_VIEW, hiddenStages: new Set([1]) });
  assert.ok(!noStage1.some((p) => p.key === 'stage1.housing'));
  assert.deepEqual(new Set(all.map((p) => p.family)), new Set(['carriers', 'bearings', 'housing']));
});

t('instances sit on their circle and the carrier carries them round with the input angle', () => {
  const pins = members[1];
  const c0 = C.instanceCentre(pins, 0, 0), c1 = C.instanceCentre(pins, 1, 0);
  assert.deepEqual(c0.map((x) => Math.round(x * 1e6) / 1e6), [20, 0, 5]);
  assert.ok(Math.abs(c1[0] - 20 * Math.cos((2 * Math.PI) / 3)) < 1e-9 && Math.abs(c1[1] - 20 * Math.sin((2 * Math.PI) / 3)) < 1e-9);
  const turned = C.instanceCentre(pins, 0, 360);                                          // carrier ratio 0.25: a quarter turn
  assert.ok(Math.abs(turned[0]) < 1e-9 && Math.abs(turned[1] - 20) < 1e-9);
  assert.deepEqual(C.instanceCentre(members[0], 0, 123), [0, 0, 5]);                      // a plain member does not move
  const mesh = C.buildConstructionParts(asm(members), null, C.DEFAULT_VIEW, 360).find((p) => p.key === 'stage0.planet_pins#0');
  const cx = mesh.vertices.filter((_, i) => i % 3 === 0), cy = mesh.vertices.filter((_, i) => i % 3 === 1);
  assert.ok(Math.abs(Math.min(...cx)) < 2.01 && Math.abs(Math.max(...cy) - 22) < 1e-9);
});

t('the part list, the tapped key, the envelope and the mass follow the view', () => {
  const a = asm(members);
  assert.deepEqual(C.partList(a, C.DEFAULT_VIEW).map((r) => [r.member.member_id, r.count]), [['stage0.carrier_plate_back', 1], ['stage0.planet_pins', 3], ['stage0.input_bearing', 1], ['stage1.housing', 1]]);
  assert.deepEqual(C.partList(a, { ...C.DEFAULT_VIEW, master: false }), []);
  assert.equal(C.memberOfKey(a, 'stage0.planet_pins#2').name, 'pins');
  assert.equal(C.memberOfKey(a, 'stage0.input_bearing').bearing_name, '618/8');
  assert.equal(C.memberOfKey(a, 'nope'), null);
  assert.equal(C.memberOfKey(a, null), null);
  assert.equal(C.dimsText(members[2]), '6 x 16 x 4');
  assert.equal(C.dimsText(members[1]), 'Ø4 x 14');
  const env = C.envelope(a, C.DEFAULT_VIEW);
  assert.equal(env.od_mm, 66);                                                              // the housing is the widest part
  assert.equal(env.length_mm, 19);                                                          // gear z 0..10, the pins reach 5 + 14 = 19
  const bare = C.envelope(a, { ...C.DEFAULT_VIEW, master: false });
  assert.equal(bare.od_mm, 10);
  assert.ok(Math.abs(C.totalMassKg(a, C.DEFAULT_VIEW) - (0.01 + 0.003 + 0.01 + 0.01)) < 1e-12);
  assert.equal(C.envelope(null, C.DEFAULT_VIEW), null);
});

t('a role the viewer does not know is grouped with the housing; an answer without construction draws nothing extra', () => {
  assert.equal(C.groupOf('planet_pin'), 'carriers');
  assert.equal(C.groupOf('output_shaft'), 'shafts');
  assert.equal(C.groupOf('something_new'), 'housing');
  assert.deepEqual(C.buildConstructionParts({ members: [], outlines: {}, overall_ratio: 1 }, null, C.DEFAULT_VIEW), []);
  assert.deepEqual(C.partList(null, C.DEFAULT_VIEW), []);
});
