// Interface review 2026-12-26: no control outside Geometry empties the geometry, a page without a motor draws no parameter table,
// and a page without a geometry cannot save one.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');

test('the header has no reset, and the store has no function that empties the geometry', () => {
  assert.ok(!/resetToDefaults|resetDefaults/.test(src('App.tsx')));
  assert.ok(!/resetToDefaults/.test(src('stores/motorStore.ts')));
});

test('the reset of Geometry names the motor and asks before it loads', () => {
  const s = src('components/geometry/ResetToStored.tsx');
  assert.ok(s.includes('if (!motor) return null;'), 'no stored motor, no reset');
  assert.ok(/onClick=\{\(\) => setAsk\(/.test(s), 'the click only asks');
  assert.equal(s.match(/applyDutyEverywhere\(/g).length, 1);
  for (const l of ['en', 'zh-CN']) {
    const t = JSON.parse(src(`locales/${l}/geometry.json`));
    for (const k of ['reset', 'resetTitle', 'resetYes', 'resetNo', 'noMotor', 'openMotors', 'saveNoMotor']) assert.ok(t[k], `${l} ${k}`);
    for (const k of ['resetBody', 'resetTip']) assert.ok(t[k].includes('{name}'), `${l} ${k} names the motor`);
  }
});

test('without a geometry the parameter table is not drawn', () => {
  const s = src('components/sweep/ParameterVariationTable.tsx');
  assert.ok(s.includes('if (geometry && Object.keys(geometry).length) return <ParameterTable />;'));
});

test('an account without the server\'s machine sends no save when no motor is open', () => {
  const s = src('components/common/motorSettings.ts');
  assert.ok(s.includes('if (!geo && !canWriteServer()) return null;'));
  assert.ok(s.includes("if (!canWriteServer()) throw new Error(nsT('geometry')('saveNoMotor'));"));
});
