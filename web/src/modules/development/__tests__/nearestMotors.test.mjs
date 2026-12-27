import assert from 'node:assert/strict';
import test from 'node:test';
import { askedQuery, fieldError, fieldsOf, isMissing, missingText, offText, seconds, value } from '../nearestMotors.ts';

const t = (k, o) => (o ? `${k}(${Object.values(o).join('|')})` : k);
const motor = (missing) => ({ die: 'D', config: 'C', missing });

test('the fields open with the values of the specification and an empty one is not asked', () => {
  const f = fieldsOf({ torque_nm: 3.2, speed_rpm: 2500, voltage_v: 39, diameter_mm: null, cooling: 'underwater' });
  assert.deepEqual([f.torque_nm, f.speed_rpm, f.voltage_v, f.diameter_mm, f.mass_kg, f.cooling], ['3.2', '2500', '39', '', '', '']);
  assert.equal(askedQuery(f), 'own=1&torque_nm=3.2&speed_rpm=2500&voltage_v=39');
  assert.equal(askedQuery({ ...f, torque_nm: ' 3,5 ', cooling: 'air' }), 'own=1&torque_nm=3.5&speed_rpm=2500&voltage_v=39&cooling=air');
});

test('nothing is asked while a field cannot be read', () => {
  const f = fieldsOf({ torque_nm: 3.2, speed_rpm: 2500 });
  for (const bad of ['', '0', '-3', 'x', '1e999']) assert.equal(askedQuery({ ...f, torque_nm: bad }), null, bad);
  assert.equal(askedQuery({ ...f, mass_kg: 'x' }), null);
  assert.equal(fieldError('speed_rpm', ''), true);
  assert.equal(fieldError('mass_kg', ''), false);
});

test('what is missing is said in one line, a value nobody computed as such', () => {
  assert.equal(missingText(motor([{ what: 'voltage_v', off_pct: 16.2 }, { what: 'mass_kg', off_pct: 9 }]), t), 'nearest.what.voltage_v +16 %, nearest.what.mass_kg +9 %');
  assert.equal(missingText(motor([{ what: 'torque_nm', off_pct: -5.04 }]), t), 'nearest.what.torque_nm −5 %');
  assert.equal(missingText(motor([{ what: 'voltage_v', unknown: true }]), t), 'nearest.unknown(nearest.what.voltage_v)');
  assert.equal(missingText(motor([{ what: 'cooling', is: 'liquid' }]), t), 'nearest.what.cooling: nearest.cooling.liquid');
  assert.equal(missingText(motor([{ what: 'cooling', is: 'manual' }]), t), 'nearest.what.cooling: nearest.cooling.other');
  assert.equal(missingText(motor([{ what: 'short_time', seconds: 60 }]), t), 'nearest.onlyFor(nearest.seconds(60))');
  assert.equal(missingText(motor([{ what: 'short_time', unknown: true }]), t), 'nearest.lastsUnknown');
  assert.equal(isMissing(motor([{ what: 'mass_kg', unknown: true }]), 'mass_kg'), false);
});

test('numbers', () => {
  assert.deepEqual([offText(14.3), offText(-0.02), offText(2.25), offText(9.97), offText(0)], ['+14 %', '−<0.1 %', '+2.3 %', '+10 %', '+0 %']);
  assert.deepEqual([value(null), value(3.4), value(2400, 0), seconds(600, t)], ['–', '3.4', '2400', 'nearest.minutes(10)']);
});
