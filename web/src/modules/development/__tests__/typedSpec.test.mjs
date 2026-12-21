import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { addRow, answerText, blank, inches, moveRow, outOfRange, printHtml, removeRow, shown, withValue } from '../typedSpec.ts';

const schema = JSON.parse(readFileSync(new URL('../../../../../src/motor_ai_sim/development/propeller_schema.json', import.meta.url), 'utf8'));
const field = (id) => schema.sections.flatMap((s) => s.fields).find((f) => f.id === id);

test('a conditional field shows only with its answer: duct size with a duct, coaxial spacing with a coaxial pair, tip speed for water', () => {
  assert.equal(shown(field('duct_inner_diameter_mm'), {}), false);
  assert.equal(shown(field('duct_inner_diameter_mm'), { ducted: true }), true);
  assert.equal(shown(field('coaxial_spacing_mm'), { configuration: 'coaxial' }), true);
  assert.equal(shown(field('tip_speed_max_ms'), { fluid: 'air' }), false);
  assert.equal(shown(field('tip_speed_max_ms'), { fluid: 'sea_water' }), true);
  assert.equal(shown(field('tip_mach_max'), {}), true);
  assert.equal(shown(field('tip_mach_max'), { fluid: 'fresh_water' }), false);
  assert.equal(shown(field('application'), {}), true);
});

test('an empty answer is removed, "no" stays an answer', () => {
  assert.deepEqual(withValue({ a: 1 }, 'a', ''), {});
  assert.deepEqual(withValue({}, 'ducted', false), { ducted: false });
  assert.deepEqual(withValue({}, 'r', { min: null, max: null }), {});
  assert.equal(blank([]), true);
  assert.equal(blank(0), false);
});

test('table rows are added, removed and reordered, and a move past the ends does nothing', () => {
  const cols = field('design_points').columns;
  let rows = addRow([], cols);
  assert.equal(rows.length, 1);
  assert.deepEqual(Object.keys(rows[0]), cols.map((c) => c.id));
  rows = [{ name: 'hover' }, { name: 'cruise' }, { name: 'climb' }];
  assert.deepEqual(moveRow(rows, 2, -1).map((r) => r.name), ['hover', 'climb', 'cruise']);
  assert.deepEqual(moveRow(rows, 0, -1), rows);
  assert.deepEqual(removeRow(rows, 1).map((r) => r.name), ['hover', 'climb']);
});

test('inches beside mm, the hard limits of the schema, and the answer as text', () => {
  assert.equal(inches(381), '15.0 in');
  assert.equal(inches(null), '');
  assert.deepEqual(outOfRange(field('diameter_max_mm'), 30), { key: 'atLeast', limit: 50 });
  assert.deepEqual(outOfRange(field('rotor_count'), 2.5), { key: 'whole' });
  assert.equal(outOfRange(field('diameter_max_mm'), 381), null);
  assert.equal(answerText(field('diameter_max_mm'), 381, 'en', ['Yes', 'No']), '381 mm (15.0 in)');
  assert.equal(answerText(field('application'), 'drone', 'zh-CN', ['是', '否']), '无人机（多旋翼）');
  assert.equal(answerText(field('ducted'), false, 'en', ['Yes', 'No']), 'No');
});

test('the printed sheet lists the answered fields with tables and escapes every value', () => {
  const html = printHtml({ schema, fields: { application: 'drone', notes: '<script>x</script>', design_points: [{ name: 'hover', thrust_N: 5.9 }] }, revision: 3, updated_at: null }, 'P <1>', 'en', ['Yes', 'No'], 'Revision 3');
  assert.match(html, /<h2>1\. Application<\/h2>/);
  assert.match(html, /Drone \(multirotor\)/);
  assert.match(html, /<td>Hover<\/td>/);
  assert.ok(!html.includes('<script>x'));
  assert.match(html, /&lt;script&gt;/);
  assert.match(html, /<title>P &lt;1&gt;<\/title>/);
  assert.ok(!html.includes('2. Geometry limits'));                 // a step with no answer is left out
});

test('a recorded change reads as before -> after, and a table change names the added row and the edited cells', async () => {
  const { changeLines } = await import('../typedSpec.ts');
  const other = JSON.parse(readFileSync(new URL('../../../../../src/motor_ai_sim/development/other_schema.json', import.meta.url), 'utf8'));
  const req = other.sections.flatMap((s) => s.fields).find((f) => f.id === 'requirements');
  const before = [{ no: 'R1', parameter: 'Thrust range', value: '0 … 245', priority: 'must' }];
  const after = [{ no: 'R1', parameter: 'Thrust range', value: '0 … 300', priority: 'must' }, { no: 'R2', parameter: 'Torque range', value: '0 … 20' }];
  assert.deepEqual(changeLines({ field: 'requirements', before, after }, req, 'en', ['Yes', 'No']), ['R1 · Value or range: 0 … 245 → 0 … 300', '+ R2: R2 · Torque range · 0 … 20']);
  assert.deepEqual(changeLines({ field: 'ducted', before: null, after: true }, field('ducted'), 'en', ['Yes', 'No']), ['— → Yes']);
});
