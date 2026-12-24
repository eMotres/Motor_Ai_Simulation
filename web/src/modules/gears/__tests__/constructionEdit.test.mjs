// node --test: the editor's Construction block (constructionEdit.ts): adding / removing a part, the joint choice (key / spline / integral), the through bore round trip, a bored sun mesh.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

let E = null, S = null, P = null, M = null;
try { E = await import('../constructionEdit.ts'); S = await import('../saved.ts'); P = await import('../plain.ts'); M = await import('../mesh.ts'); } catch { /* old Node */ }
const t = E ? test : test.skip;
const fx = (n) => JSON.parse(readFileSync(fileURLToPath(new URL(`./fixtures/${n}.json`, import.meta.url)), 'utf8'));

const stage = () => ({ uid: 's', kind: 'planetary', name: 's1', n_planets: 3, fixed_member: 'ring',
  gears: { sun: { z: 22, m_n_mm: 0.5, b_mm: 4 }, planet: { z: 44, m_n_mm: 0.5, b_mm: 4 }, ring: { z: 110, m_n_mm: 0.5, b_mm: 4 } }, bearings: {} });

t('adding a part gives it values from the stage, removing it makes it derived again; the other extras stay', () => {
  let s = { ...stage(), extra: { n_bearings_per_planet: 2 } };
  s = E.setPart(s, 'planet_pin', E.defaultPart('planet_pin', s));
  assert.equal(E.getPart(s, 'planet_pin').span_mm, 6);                                     // the planet's face + 2
  assert.equal(E.getPart(s, 'planet_pin').mounting, 'straddle');
  s = E.setField(s, 'planet_pin', 'diameter_mm', 8);
  const car = E.defaultPart('carrier', s);
  assert.equal(car.pin_diameter_mm, 8); assert.equal(car.n_posts, 3); assert.equal(car.n_plates, 2);
  const fix = E.defaultPart('ring_rim_fixation', s);
  assert.equal(fix.b_ring_mm, 4); assert.equal(fix.m_n_mm, 0.5); assert.equal(fix.d_f_ring_mm, 56.25);   // 0.5 x (110 + 2.5)
  const ring = { ...stage().gears.ring, x: 0.5, extra: { hf_star: 1.4 } };                      // the server's root circle: m (z + 2 (1.4 - 0.5))
  assert.equal(E.defaultPart('ring_rim_fixation', { ...stage(), gears: { ...stage().gears, ring } }).d_f_ring_mm, 55.9);
  s = E.setPart(s, 'planet_pin', null);
  assert.equal(E.getPart(s, 'planet_pin'), null);
  assert.equal(s.extra.n_bearings_per_planet, 2);                                          // untouched
  assert.equal(E.setPart(stage(), 'planet_pin', null).extra, undefined);                   // nothing left: no extras at all
});

t('the joint is ONE choice: integral excludes a key or spline and the other way round; none removes both', () => {
  let s = stage();
  assert.equal(E.jointChoice(s, 'in'), '');
  s = E.setJoint(s, 'in', 'spline', 6);
  assert.equal(E.jointChoice(s, 'in'), 'spline');
  assert.deepEqual([E.getPart(s, 'key_or_spline_in').kind, E.getPart(s, 'key_or_spline_in').pitch_or_shaft_diameter_mm, E.getPart(s, 'key_or_spline_in').tooth_contact_height_mm], ['spline', 6, 0.5]);
  s = E.setJoint(s, 'in', 'key');
  assert.equal(E.getPart(s, 'key_or_spline_in').kind, 'key'); assert.equal(E.getPart(s, 'key_or_spline_in').n_keys, 1);
  assert.equal(E.getPart(s, 'key_or_spline_in').pitch_or_shaft_diameter_mm, 6);            // the shaft diameter survives the change of kind
  s = E.setJoint(s, 'in', 'integral');
  assert.equal(E.jointChoice(s, 'in'), 'integral'); assert.equal(s.extra.input_joint, 'integral'); assert.equal(E.getPart(s, 'key_or_spline_in'), null);
  s = E.setJoint(s, 'out', 'key');
  assert.equal(E.jointChoice(s, 'out'), 'key'); assert.equal(E.jointChoice(s, 'in'), 'integral');
  s = E.setJoint(E.setJoint(s, 'in', ''), 'out', '');
  assert.equal(s.extra, undefined);
});

t('what the Construction block builds goes into the request body, with the through bore at the top', () => {
  const state = { name: 'g', preset_name: 'standard', lubricant: 'L', input_speed_rpm: 1, torque_Nm: 1, torque_at: 'input', power_direction: 'forward', temp_C: 70,
    stages: [E.setJoint(E.setPart(stage(), 'carrier', { pin_diameter_mm: 8, plate_thickness_mm: 1.5, n_plates: 2 }), 'out', 'integral')], extra: { through_bore_mm: 7 },
    spectrum: { bins: [], peak_torque_out_Nm: 0, peak_events: 1, peak_speed_out_rpm: 0 } };
  const body = P.toPlainBody(state, 'assembly');
  assert.equal(body.through_bore_mm, 7);
  assert.equal(body.stages[0].carrier.plate_thickness_mm, 1.5);
  assert.equal(body.stages[0].output_joint, 'integral');
});

t('the through bore of an opened record is kept, and a record without one gets none', () => {
  const rich = fx('rich_request');
  assert.equal(S.editorFromRequest({ ...rich, through_bore_mm: 7 }).extra.through_bore_mm, 7);
  assert.equal(P.toPlainBody(S.editorFromRequest({ ...rich, through_bore_mm: 7 }), 'point').through_bore_mm, 7);
  assert.ok(!('through_bore_mm' in P.toPlainBody(S.editorFromRequest(rich), 'point')));
});

t('a bored sun is a ring between its tooth outline and the bore circle', () => {
  const outline = [[5, 0], [0, 5], [-5, 0], [0, -5], [5, 0]];
  const solid = M.extrudeSolid(outline, 0, 4), bored = M.extrudeBored(outline, 4, 0, 4);
  assert.equal(solid.vertices.length, (4 * 2 + 2) * 3);
  assert.equal(bored.vertices.length, 4 * 4 * 3);
  const radii = [];
  for (let i = 8; i < 16; i++) radii.push(Math.hypot(bored.vertices[3 * i], bored.vertices[3 * i + 1]));
  assert.ok(radii.every((r) => Math.abs(r - 2) < 1e-9));                                    // the inner circle of radius 2 (a 4 mm bore)
  assert.equal(bored.faces.length, 4 * 8);
  const asm = { members: [{ name: 'sun', member_id: 'sun', role: 'sun', stage_index: 0, outline_id: '', outline: { z: 4, is_internal: false, outer_diameter_mm: null, outline_mm: outline, b_mm: 4 },
    center_mm: [0, 0, 0], face_width_mm: 4, reference_angle_deg: 0, speed_ratio_to_input: 1, carrier_speed_ratio_to_input: 0, carrier_center_mm: [0, 0, 0], orbital_radius_mm: 0, orbital_angle_ref_deg: 0, bore_mm: 4 }], outlines: {}, overall_ratio: 1 };
  assert.equal(M.buildParts(asm, null)[0].vertices.length, bored.vertices.length);
  asm.members[0].bore_mm = null;
  assert.equal(M.buildParts(asm, null)[0].vertices.length, solid.vertices.length);        // no bore: as before
});
