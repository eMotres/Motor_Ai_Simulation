// node --test: added heat is a physical mismatch, while source labels are UI
// metadata and must not make an otherwise identical solve stale.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ADDED_HEAT_PLACES, coolingMismatch, holderHeatNames, normalizeAddedHeatRows } from '../thermalMotorCooling.ts';

const localesRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'locales');

test('added heat rows normalize valid strings and reject malformed rows', () => {
  assert.deepEqual(normalizeAddedHeatRows(
    '[{"name":"heater","W":"2.5","into":"housing"}]'), {
    rows: [{ name: 'heater', W: 2.5, into: 'housing' }], invalid: false,
  });
  for (const bad of [
    '[', '{}', '[{"name":"","W":2,"into":"shaft"}]',
    '[{"name":"heater","W":"Infinity","into":"shaft"}]',
    '[{"name":"heater","W":2,"into":"unknown"}]',
  ]) assert.equal(normalizeAddedHeatRows(bad).invalid, true);
});

test('cooling mismatch ignores names but notices watts, destinations, and arm changes', () => {
  const result = {
    ambient_temp: 25,
    added_heat: [{ name: 'old label', W: 2, into: 'housing' }],
    cooling: { outer: { mode: 'air' }, frame: 'housed',
      heat_path: { arm_g_w_per_k: 0.5, arm_temp_c: 30 } },
  };
  const current = { coolMode: 'air', airSpeedSource: 'manual', frame: 'housed',
    ambientTempC: '25', addedHeat: '[{"name":"renamed","W":2,"into":"housing"}]',
    armGWPerK: '0.5', armTempC: '30' };
  assert.equal(coolingMismatch(result, current), null);
  assert.deepEqual(coolingMismatch(result, { ...current,
    addedHeat: '[{"name":"renamed","W":2.0001,"into":"housing"}]' }),
  { solved: 'addedHeatInputMismatch', now: 'currentAddedHeat' });
  assert.deepEqual(coolingMismatch(result, { ...current,
    addedHeat: '[{"name":"renamed","W":2,"into":"shaft"}]' }),
  { solved: 'addedHeatInputMismatch', now: 'currentAddedHeat' });
  assert.deepEqual(coolingMismatch(result, { ...current, armGWPerK: '0.5001' }),
  { solved: 'armInputMismatch', now: 'currentArmSink' });
});

test('added-heat mismatch labels are present and nonempty in English and Chinese', () => {
  for (const locale of ['en', 'zh-CN']) {
    const data = JSON.parse(readFileSync(join(localesRoot, locale, 'thermal.json'), 'utf8'));
    for (const key of ['addedHeatInputMismatch', 'currentAddedHeat',
      'armInputMismatch', 'currentArmSink']) {
      assert.equal(typeof data[key], 'string', `${locale}.${key} is missing`);
      assert.ok(data[key].trim(), `${locale}.${key} is empty`);
    }
  }
});

test('every place is read back, and heat in a holder is named by seat and by rim', () => {
  const rows = ADDED_HEAT_PLACES.map((into, i) => ({ name: `part ${i}`, W: 1 + i, into }));
  assert.deepEqual(normalizeAddedHeatRows(JSON.stringify(rows)), { rows, invalid: false });
  assert.equal(holderHeatNames(rows), 'part 2, part 3, part 4, part 5');
  assert.equal(holderHeatNames([{ name: 'idle', W: 0, into: 'holder_rim_front' }]), '');
});

test('the holder rim texts are present and nonempty in English and Chinese', () => {
  for (const locale of ['en', 'zh-CN']) {
    const data = JSON.parse(readFileSync(join(localesRoot, locale, 'thermal.json'), 'utf8'));
    for (const key of ['heatIntoFrontRim', 'heatIntoRearRim', 'holderRimTip',
      'holderHeatSteadyOnly', 'addedHeatRimNeedsJacket']) assert.ok(data[key]?.trim(), `${locale}.${key}`);
  }
});
