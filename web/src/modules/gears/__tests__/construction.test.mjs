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

// ── the part table with its eyes (the tree panel is off for now) ──────────────────────────────────────────────────────────────────────────────
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const planetGear = (name, stage, k) => ({ ...gear, name, member_id: name, role: 'planet', stage_index: stage, outline: { ...gear.outline, z: 20, m_n_mm: 0.5 }, orbital_radius_mm: 10 + k });
const rich = {
  members: [{ ...gear, name: 'stage0_s.sun', stage_index: 0, outline: { ...gear.outline, z: 22, m_n_mm: 0.5 } }, planetGear('stage0_s.planet_0', 0, 0), planetGear('stage0_s.planet_1', 0, 1), planetGear('stage0_s.planet_2', 0, 2), { ...gear, name: 'stage1_t.sun', stage_index: 1 }],
  outlines: {}, overall_ratio: 3,
  construction: [member({ member_id: 'stage0.planet_bearing_0', name: 'planet bearing', role: 'planet_bearing', instances: 3, instance_orbit_mm: 10, dims_mm: { id: 4, od: 9, width: 4 }, bearing_name: '618/8', derived: true, derived_fields: ['x: rule'] }),
    member({ member_id: 'stage0.carrier_plate_back', name: 'plate' })],
};

t('the table has one row per part: the 3 planets are ONE row, a part with instances is ONE row, gears first', () => {
  const rows = C.tableRows(rich, C.DEFAULT_VIEW);
  assert.deepEqual(rows.map((r) => [r.id, r.count]), [['g:0|sun', 1], ['g:0|planet', 3], ['g:1|sun', 1], ['c:stage0.planet_bearing_0', 3], ['c:stage0.carrier_plate_back', 1]]);
  assert.equal(rows[1].dims, 'z20 m0.5 b10');
  assert.deepEqual(rows[1].keys, ['stage0_s.planet_0', 'stage0_s.planet_1', 'stage0_s.planet_2']);
  assert.deepEqual(rows[3].keys, ['stage0.planet_bearing_0#0', 'stage0.planet_bearing_0#1', 'stage0.planet_bearing_0#2']);
  assert.equal(rows[3].selectKey, 'stage0.planet_bearing_0#0');                                // a tap on the row highlights the part
  assert.equal(rows[3].derived, true); assert.deepEqual(rows[3].derived_fields, ['x: rule']);    // the derived mark stays in the row
  assert.equal(rows[0].mass_estimate, true); assert.equal(typeof rows[0].mass_kg, 'number'); assert.equal(rows[4].mass_kg, 0.01);   // a toothed row has an estimated mass, a construction row the server's
});

t('an eye hides every instance of the row, a second press shows them, Show all clears the lot', () => {
  const rows = C.tableRows(rich, C.DEFAULT_VIEW);
  let hidden = C.toggleRow(new Set(), 'c:stage0.planet_bearing_0');
  assert.deepEqual([...C.hiddenKeysOf(rows, hidden)].sort(), ['stage0.planet_bearing_0#0', 'stage0.planet_bearing_0#1', 'stage0.planet_bearing_0#2']);
  hidden = C.toggleRow(hidden, 'g:0|planet');
  assert.equal(C.hiddenKeysOf(rows, hidden).size, 6);                                          // 3 bearings + 3 planets
  assert.ok(rows.every((r) => hidden.has(r.id) === (r.id === 'c:stage0.planet_bearing_0' || r.id === 'g:0|planet')));      // hidden rows stay in the table
  hidden = C.toggleRow(hidden, 'c:stage0.planet_bearing_0');
  assert.deepEqual([...C.hiddenKeysOf(rows, hidden)].sort(), ['stage0_s.planet_0', 'stage0_s.planet_1', 'stage0_s.planet_2']);
  assert.equal(C.hiddenKeysOf(rows, new Set()).size, 0);                                       // Show all = an empty set
  const before = new Set(['x']); C.toggleRow(before, 'y'); assert.deepEqual([...before], ['x']);  // never mutates
});

t('the tables of an answer without parts or without construction', () => {
  assert.deepEqual(C.tableRows(null, C.DEFAULT_VIEW), []);
  const plain = { members: rich.members, outlines: {}, overall_ratio: 1 };
  assert.deepEqual(C.tableRows(plain, C.DEFAULT_VIEW).map((r) => r.kind), ['gear', 'gear', 'gear']);
  assert.deepEqual(C.tableRows(rich, { ...C.DEFAULT_VIEW, master: false }).map((r) => r.kind), ['gear', 'gear', 'gear']);
});

t('the Gears 3-D view shows no part tree panel: no tree goes to the viewer, the eyes are in the table', () => {
  const src = readFileSync(fileURLToPath(new URL('../components/AssemblyView.tsx', import.meta.url)), 'utf8');
  assert.ok(!/\btree=\{/.test(src), 'no tree prop');
  assert.ok(/hiddenNames=\{hiddenNames\}/.test(src));
  assert.ok(/data-testid="gears-part-eye"/.test(src) && /data-testid="gears-show-all"/.test(src));
});

// ── a row lights every instance; a view click selects its row; the toothed rows have size and mass ─────────────────────────────────────────────
t('a row click lights EVERY instance, a second click on it clears, a view click names the row', () => {
  const rows = C.tableRows(rich, C.DEFAULT_VIEW);
  const pins = rows.find((r) => r.id === 'c:stage0.planet_bearing_0');
  let picked = C.pickRow(null, pins.id);
  assert.equal(picked, pins.id);
  assert.deepEqual([...C.highlightKeys(rows, picked)].sort(), pins.keys.slice().sort());              // all 3, not the first
  const planets = rows.find((r) => r.id === 'g:0|planet');
  assert.equal(C.highlightKeys(rows, C.pickRow(picked, planets.id)).size, 3);                       // another row replaces it
  assert.equal(C.pickRow(picked, pins.id), null);                                                   // the same row again: cleared
  assert.equal(C.highlightKeys(rows, null).size, 0);                                                // (Esc sets null)
  assert.equal(C.rowOfKey(rows, 'stage0.planet_bearing_0#2').id, pins.id);                          // a click on ANY instance in the view selects the one row
  assert.equal(C.rowOfKey(rows, 'stage0_s.planet_1').id, 'g:0|planet');                             // toothed rows too
  assert.equal(C.rowOfKey(rows, 'stage0_s.sun').id, 'g:0|sun');
  assert.equal(C.rowOfKey(rows, null), null);
  assert.equal(C.rowOfKey(rows, 'unknown'), null);
});

t('the viewer lights what the host names and reports a click by its scene name; the table passes both', () => {
  const v = readFileSync(fileURLToPath(new URL('../../viewer3d/internal/UnifiedViewer.tsx', import.meta.url)), 'utf8');
  assert.ok(/highlightNames\?: ReadonlySet<string> \| null/.test(v) && /p\.highlightNames && p\.highlightNames\.size > 0/.test(v));
  assert.ok(/p\.onSceneSelect\?\.\(name\)/.test(v));
  const a = readFileSync(fileURLToPath(new URL('../components/AssemblyView.tsx', import.meta.url)), 'utf8');
  assert.ok(/highlightNames=\{lit\} onSceneSelect=\{onViewPick\}/.test(a));
  assert.ok(/e\.key === 'Escape'/.test(a));                                                         // Esc clears
  assert.ok(/scrollIntoView/.test(a));                                                              // a view click brings the row into sight
});

t('the toothed rows have a size and a mass (an estimate, said), also when the outlines are shared', () => {
  const o = { z: 22, is_internal: false, outer_diameter_mm: null, outline_mm: [[5, 0], [0, 5], [-5, 0], [0, -5], [5, 0]], b_mm: 4, m_n_mm: 0.5, d_a_mm: 12, d_f_mm: 9.75 };
  const sun = { ...gear, name: 'stage0_s.sun', stage_index: 0, outline: null, outline_id: 'o1', face_width_mm: 4, bore_mm: null };
  const a = { members: [sun], outlines: { o1: o }, overall_ratio: 1 };
  const [row] = C.tableRows(a, C.DEFAULT_VIEW);
  assert.equal(row.dims, 'z22 m0.5 b4');
  assert.equal(row.mass_estimate, true);
  const mean = (12 + 9.75) / 2;
  assert.ok(Math.abs(row.mass_kg - (Math.PI / 4) * mean * mean * 4 * 7850e-9) < 1e-12);
  const bored = C.tableRows({ ...a, members: [{ ...sun, bore_mm: 7 }] }, C.DEFAULT_VIEW)[0];
  assert.ok(bored.mass_kg < row.mass_kg);                                                           // the bore takes material out
  const ring = C.tableRows({ ...a, outlines: { o1: { ...o, is_internal: true, outer_diameter_mm: 80, d_a_mm: 66, d_f_mm: 70 } } }, C.DEFAULT_VIEW)[0];
  assert.ok(Math.abs(ring.mass_kg - (Math.PI / 4) * (80 ** 2 - 68 ** 2) * 4 * 7850e-9) < 1e-12);   // a ring: between the mean tooth circle and its blank
  const three = C.tableRows({ members: [sun, { ...sun, name: 'p1' }, { ...sun, name: 'p2' }], outlines: { o1: o }, overall_ratio: 1 }, C.DEFAULT_VIEW)[0];
  assert.ok(Math.abs(three.mass_kg - 3 * row.mass_kg) < 1e-12);                                     // a row of three weighs three
});

t('three eyes pressed in one tick leave three rows hidden (the update is functional, not read from a stale state)', () => {
  const pressed = ['a', 'b', 'c'].map((id) => (h) => C.toggleRow(h, id));                          // what setHiddenRows((h) => toggleRow(h, id)) queues
  assert.deepEqual([...pressed.reduce((h, f) => f(h), new Set())].sort(), ['a', 'b', 'c']);
  const a = readFileSync(fileURLToPath(new URL('../components/AssemblyView.tsx', import.meta.url)), 'utf8');
  assert.ok(/setHiddenRows\(\(h\) => toggleRow\(h, r\.id\)\)/.test(a), 'the eye uses the functional update');
  assert.ok(!/setHiddenRows\(toggleRow\(hiddenRows/.test(a));
});

t('a flag of a ring stands in the row of its own stage', () => {
  const ring = (stage, flags) => ({ ...gear, name: `r${stage}`, member_id: `r${stage}`, role: 'ring', stage_index: stage, flags });
  const rows = C.tableRows({ ...asm([]), members: [ring(0, undefined), ring(1, ['ring_tip_below_planet_involute'])] }, C.DEFAULT_VIEW);
  assert.deepEqual(rows.map((r) => [r.stage, r.flags]), [[0, []], [1, ['ring_tip_below_planet_involute']]]);
});
