import test from 'node:test';
import assert from 'node:assert/strict';

let P = null;
try { P = await import('../parameterLogic.ts'); } catch { /* old Node */ }
const t = P ? test : test.skip;

t('normalizes finite scaled application values and tolerance differences', () => {
  const rows = P.parameterRows([
    { key: 'length', name: 'Length', value: 25, unit: 'mm', scale: 10, reason: null },
    { key: 'bad', name: 'Bad', value: Infinity, unit: '', scale: 1, reason: null },
  ], [{ name: 'Length', value: 2.500000001 }, { name: 'Bad', value: 3 }], { edges: [['Feature:Pad', 'Length']] });
  assert.equal(rows[0].target, 2.5);
  assert.equal(rows[0].model, 2.500000001);
  assert.equal(rows[0].differs, false);
  assert.equal(rows[1].target, null);
  assert.equal(rows[1].disabledReason, 'invalidTarget');
  const changed = P.parameterRows([{ key: 'x', name: 'X', value: 30, unit: 'mm', scale: 10, reason: null }],
    [{ name: 'X', value: 2 }], { edges: [['Feature:Pad', 'X']] });
  assert.equal(changed[0].differs, true);
});

t('reports missing, read-only, model errors, and no-geometry reasons', () => {
  const app = ['Missing', 'ReadOnly', 'Error', 'Unused'].map((name) => ({ key: name, name, value: 1, unit: '', scale: 1, reason: null }));
  const rows = P.parameterRows(app, [
    { name: 'ReadOnly', value: 1, read_only: true },
    { name: 'Error', value: 1, error: 'rejected' },
    { name: 'Unused', value: 1 },
  ], { edges: [] });
  assert.deepEqual(rows.map((r) => r.disabledReason), ['missing', 'readOnly', 'modelError', 'noGeometry']);
});

t('maps application reasons and invalid model values', () => {
  const rows = P.parameterRows([
    { key: 'a', name: 'A', value: 1, unit: '', scale: 1, reason: 'unavailable in application geometry' },
    { key: 'b', name: 'B', value: 1, unit: '', scale: 1, reason: 'excluded by parameter mapping' },
    { key: 'c', name: 'C', value: 1, unit: '', scale: 1, reason: 'constant parameter mapping' },
    { key: 'd', name: 'D', value: 1, unit: '', scale: 1, reason: null },
  ], [{ name: 'D', value: NaN }], { edges: [] });
  assert.deepEqual(rows.map((r) => r.disabledReason), ['unavailable', 'excluded', 'constant', 'invalidModel']);
  const invalidScale = P.parameterRows([
    { key: 'zero', name: 'Zero', value: 4, unit: 'mm', scale: 0, reason: null },
    { key: 'nan', name: 'NaN', value: null, unit: 'mm', scale: 1, reason: null },
  ], [], { edges: [] });
  assert.deepEqual(invalidScale.map((r) => r.disabledReason), ['invalidTarget', 'invalidTarget']);
});

t('follows transitive graph edges and terminates cycles', () => {
  const graph = { edges: [['Feature:Pad', 'Sketch'], ['Sketch', 'Length'], ['Length', 'Cycle'], ['Cycle', 'Length']] };
  assert.equal(P.drivesGeometry('Length', graph), true);
  assert.equal(P.drivesGeometry('Unknown', graph), false);
  assert.equal(P.drivesGeometry('Cycle', { edges: [['Cycle', 'Other'], ['Other', 'Cycle']] }), false);
  assert.equal(P.expression(2.5, 'mm'), '2.5 mm');
  assert.equal(P.expression(2.5, 'deg'), '2.5');
  assert.throws(() => P.expression(Infinity, 'mm'), /finite/);
});
