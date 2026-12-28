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

t('an older version is for viewing; the newest and an unknown one are not older', () => {
  const versions = [{ version: 'v0003.sc' }, { version: 'v0002.sc' }, { version: 'v0001.sc' }];
  assert.equal(P.isOlder(versions, 'v0001.sc'), true);
  assert.equal(P.isOlder(versions, 'v0003.sc'), false);
  assert.equal(P.isOlder(versions, 'v0009.sc'), false);
  assert.equal(P.isOlder([], 'v0001.sc'), false);
  assert.equal(P.isOlder(versions, undefined), false);
});

t('the loading bar gives a percent, anything else gives none', () => {
  assert.deepEqual(['0', '45', '99.9', '100'].map(P.loadPercent), [0, 45, 99, 100]);
  assert.deepEqual([null, undefined, '', ' ', 'x', '-1', '101'].map(P.loadPercent), Array(7).fill(null));
});

t('the page begins with the model of the motor in work, unless another one was chosen while that motor was in work', () => {
  const list = [{ id: 'a', die: 'D1', config: 'L10' }, { id: 'b', die: 'D2', config: 'L10' }, { id: 'c', die: 'D2', config: 'L20', configs: { L20: {}, L30: {} } }];
  const at = (die, config, last = null) => P.firstModel(list, die ? { die, config } : null, last)?.id;
  assert.equal(at('D2', 'L10'), 'b'); assert.equal(at('D2', 'L30'), 'c'); assert.equal(at('D2', 'L99'), 'b', 'another configuration of the same die');
  assert.equal(at('D9', 'L1'), 'a'); assert.equal(at('D9', 'L1', { id: 'c', motor: '' }), 'c'); assert.equal(at(null, null, { id: 'b', motor: 'x' }), 'b');
  assert.equal(at('D2', 'L10', { id: 'a', motor: P.motorKey({ die: 'D2', config: 'L10' }) }), 'a', 'his own choice stays'); assert.equal(at('D2', 'L10', { id: 'a', motor: 'other' }), 'b');
  assert.equal(P.firstModel([], { die: 'D1', config: 'L10' }, null), undefined);
});

t('the editor takes the colours of the page', () => {
  assert.deepEqual(P.editorLook('light', '#f7f6f3'), { theme: 'light', viewport_background: [247, 246, 243] });
  assert.deepEqual(P.editorLook('dark', '#0F172A'), { theme: 'dark', viewport_background: [15, 23, 42] });
  assert.equal(P.editorLook('light', 'rgb(1,2,3)').viewport_background, null);
});
