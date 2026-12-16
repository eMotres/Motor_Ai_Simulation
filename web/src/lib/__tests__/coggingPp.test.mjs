import test from 'node:test';
import assert from 'node:assert/strict';
const hooks = await import('node:module');
if (typeof hooks.registerHooks === 'function') {
  hooks.registerHooks({
    resolve(specifier, context, nextResolve) {
      try { return nextResolve(specifier, context); } catch (err) {
        if (/^\.{1,2}\//.test(specifier) && !/\.[cm]?[jt]sx?$/.test(specifier)) return nextResolve(`${specifier}.ts`, context);
        throw err;
      }
    },
  });
}
const { coggingOf, coggingText, coggingSettingsKey, coggingMetrics, coggingTip } = await import('../coggingPp.ts');

const pt = (o = {}) => ({ cogging_pp_Nm: 0.3, cogging_final: false, cogging_steps_per_period: 48, cogging_magnet_temp_c: 20,
  cogging_basis: 'no_load_full_strength', cogging_demag_at_load: true, ...o });
const tr = (k) => k;

test('a sub-final value is labelled ranking only, a missing one is a dash with its reason', () => {
  assert.equal(coggingText(coggingOf(pt()), 'ranking only'), '0.3000');   // owner 2026-11-29: no label in the cell
  assert.equal(coggingText(coggingOf(pt({ cogging_final: true })), 'x'), '0.3000');
  const m = coggingOf(pt({ cogging_pp_Nm: null, cogging_error: 'why' }));
  assert.equal(coggingText(m, 'x'), '-');
  assert.equal(coggingTip(m, tr), 'why');
});

test('the basis is never silent when the loaded points have demag on', () => {
  assert.match(coggingTip(coggingOf(pt({ cogging_final: true })), tr), /coggingPpBasis/);
  assert.equal(coggingTip(coggingOf(pt({ cogging_final: true, cogging_demag_at_load: false })), tr), undefined);
});

test('values with a different basis or settings never share a comparison key', () => {
  const a = coggingSettingsKey(coggingOf(pt()));
  assert.notEqual(a, coggingSettingsKey(coggingOf(pt({ cogging_demag_at_load: false }))));
  assert.notEqual(a, coggingSettingsKey(coggingOf(pt({ cogging_basis: 'other' }))));
  assert.notEqual(a, coggingSettingsKey(coggingOf(pt({ cogging_steps_per_period: 96 }))));
  assert.equal(a, coggingSettingsKey(coggingOf(pt())));
});

test('the applied metrics carry the basis', () => {
  const m = coggingMetrics(coggingOf(pt()));
  assert.equal(m.cogging_basis_code, 1);
  assert.equal(m.cogging_demag_at_load, 1);
});

test('two UNKNOWN signatures never match, and null is not a number', async () => {
  const { coggingComparable, storedNumber } = await import('../coggingPp.ts');
  assert.equal(coggingComparable([5, 5]), true);
  assert.equal(coggingComparable([5, 6]), false);
  assert.equal(coggingComparable([null, null]), false);
  assert.equal(coggingComparable([undefined, 5]), false);
  assert.equal(coggingComparable([5]), true);
  assert.ok(Number.isNaN(storedNumber(null)) && Number.isNaN(storedNumber('')) && Number.isNaN(storedNumber(undefined)));
  assert.equal(storedNumber('0.25'), 0.25);
});

test('percent of the point torque and the export value', async () => {
  const { coggingPctOfTorque, coggingExportValue } = await import('../coggingPp.ts');
  const c = coggingOf(pt({ cogging_pp_Nm: 0.3 }));
  assert.equal(coggingPctOfTorque(c, 6), 5);
  assert.equal(coggingPctOfTorque(c, -6), 5);
  assert.equal(coggingPctOfTorque(c, 0), undefined);
  assert.equal(coggingPctOfTorque(coggingOf(pt({ cogging_pp_Nm: null })), 6), undefined);
  assert.equal(coggingExportValue(0.3), 0.3);
  assert.equal(coggingExportValue(undefined), null);
  assert.equal(coggingExportValue(1e9), null);   // the on-screen sort sentinel never reaches the CSV
});
