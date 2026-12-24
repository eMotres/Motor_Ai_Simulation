// node --test - "Recalculate" of the parameter table: a refusal keeps the typed values and is not called saved.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { recalculateOutcome } from '../recalculateOutcome.ts';
import { geometryApplyOutcome } from '../geometryApplyOutcome.ts';

const say = (outcome, more = {}) => recalculateOutcome({ outcome, queued: false, writesServer: true, ...more });

test('a refused value stays in its field, the line names the reason', () => {
  const r = say(geometryApplyOutcome(422, ['tooth_width'], [{ field: 'tooth_width', reason: 'wider than the slot pitch' }]));
  assert.equal(r.keepTyped, true);
  assert.equal(r.error, true);
  assert.match(r.message, /^Not applied - tooth_width: wider than the slot pitch/);
  assert.equal(say(geometryApplyOutcome(403, ['tooth_width'], null, 'sign in again')).keepTyped, true);
});

test('saved, in the own copy, or waiting for the server: three different lines', () => {
  const ok = geometryApplyOutcome(200, ['tooth_width'], null);
  assert.match(say(ok).message, /saved to config/);
  assert.match(say(ok, { writesServer: false }).message, /your copy/);
  assert.match(say(geometryApplyOutcome(0, ['tooth_width'], null), { queued: true }).message, /does not answer/);
  assert.match(say(null).message, /does not answer/);
  assert.equal(say(ok).keepTyped, false);
});

test('the table reads the outcome before it drops the edits', () => {
  const src = readFileSync(new URL('../../components/sweep/ParameterVariationTable.tsx', import.meta.url), 'utf8');
  assert.match(src, /outcome = await updateGeometryViaApi\(body\)/);
  assert.ok(src.indexOf('if (said.keepTyped) return;') < src.indexOf('setDirtyKeys(new Set());'));
  assert.doesNotMatch(src, /message="Geometry changes applied/);
});
