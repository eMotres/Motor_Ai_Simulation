// node --test: the holder-strength line is asked for the motor's OWN torque.  Until 2026-12-24 the page sent 1 N·m (the 40 mm
// prototype) for every motor, so a 200 mm motor at 160 N·m read a safety factor of 273 instead of 1.7.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const PAGE = readFileSync('src/components/mechanical/BearingFitSection.tsx', 'utf8');

test('the page has no torque of its own: the field starts empty and nothing is put in its place', () => {
  assert.match(PAGE, /\[torqueNm, setTorqueNm\] = useState<string>\(''\)/);
  assert.doesNotMatch(PAGE, /Number\(torqueNm\)\s*\|\|/);
  assert.match(PAGE, /torque_nm: holderTorqueParam\(torqueNm\)/);
});

test('another duty of the same motor is asked again (same die and configuration, another torque)', () => {
  const deps = PAGE.slice(PAGE.indexOf('const loadCalculations'), PAGE.indexOf('const fit = fitData'));
  assert.match(deps, /\}, \[[^\]]*machineCtx\.seq/);
});

test('an empty or unreadable field names no torque, a typed one is used, zero included', async () => {
  const { holderTorqueParam } = await import('../holderTorque.ts');
  assert.equal(holderTorqueParam(''), undefined);
  assert.equal(holderTorqueParam('  '), undefined);
  assert.equal(holderTorqueParam('abc'), undefined);
  assert.equal(holderTorqueParam('-3'), undefined);
  assert.equal(holderTorqueParam('2.5'), 2.5);
  assert.equal(holderTorqueParam('0'), 0);
});

test('a motor without a torque gives the reason of the server, any other refusal none', async () => {
  const { noTorqueReason } = await import('../holderTorque.ts');
  const body = { detail: { error: 'no torque', invalid_parameters: [{ field: 'torque_nm', kind: 'missing', message: 'why' }] } };
  assert.equal(noTorqueReason(body), 'why');
  assert.equal(noTorqueReason({ detail: 'other' }), null);
  assert.equal(noTorqueReason({ detail: { invalid_parameters: [{ field: 'rpm', message: 'x' }] } }), null);
  assert.equal(noTorqueReason(null), null);
});
