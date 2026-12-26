// The specification beside the computed values (owner 2026-12-26): order, words and wiring.  The verdicts are the server's.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { awaited, bestFirst, cellTip, checkedMotors, deltaText, figure, motorSize, requiredText, verdict } from '../requirementCheck.ts';

const src = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const t = (key, o) => (o ? `${key} ${JSON.stringify(o)}` : key);
const motor = (config, met, not_met, not_computed, mass_kg = null, more = {}) => ({ die: 'D', config, requirements: { cells: {}, met, not_met, not_computed, mass_kg }, ...more });

test('the best motor first: most met, then fewest not met, then the lightest; a motor nobody computed or checked comes last', () => {
  const list = [motor('b', 6, 3, 0, 0.4), { die: 'D', config: 'x' }, motor('unknown', 0, 0, 9, 0.1), motor('heavy', 8, 0, 1, 0.58), motor('light', 8, 0, 1, 0.5), motor('nomass', 8, 0, 1), motor('h', 9, 0, 0, 0.1, { kind: 'history' })];
  assert.deepEqual(checkedMotors(list).map((m) => m.config), ['light', 'heavy', 'nomass', 'b', 'unknown', 'x']);
  assert.deepEqual(bestFirst([motor('1', 5, 0, 0), motor('2', 5, 0, 0)]).map((m) => m.config), ['1', '2']);
});

test('"all met" is said only when nothing is missing', () => {
  assert.equal(verdict(motor('a', 9, 0, 0).requirements, false, t).tone, 'good');
  assert.deepEqual(verdict(motor('a', 8, 0, 1).requirements, false, t), { tone: 'open', text: 'requirements.metOf {"met":8,"total":9}, requirements.missing {"count":1}' });
  assert.match(verdict(motor('a', 8, 0, 1).requirements, true, t).text, /requirements\.running/);
  assert.deepEqual(verdict(motor('a', 5, 4, 0).requirements, false, t), { tone: 'bad', text: 'requirements.notMet {"count":4}' });
  assert.equal(verdict(null, false, t).text, 'requirements.notChecked');
});

test('figures and differences', () => {
  assert.deepEqual([3.2, 0.58, 90, 4000, 36.24, 120.4, 0].map(figure), ['3.2', '0.58', '90', '4000', '36.2', '120.4', '0']);
  assert.equal(deltaText({ state: 'met', delta: 6.25, delta_unit: '%' }), '+6.3 %');
  assert.equal(deltaText({ state: 'not_met', delta: -15.6, delta_unit: '%' }), '−16 %');
  assert.equal(deltaText({ state: 'not_met', delta: -1.1, delta_unit: 'abs' }), '−1.1');
  assert.equal(deltaText({ state: 'met', delta: 0, delta_unit: '%' }), '');
  assert.equal(deltaText({ state: 'not_met', delta: 0.01, delta_unit: '%' }), '+<0.1 %');            // a miss is never shown as no difference
  assert.equal(requiredText({ op: 'le', required: 39, unit: 'V' }, t), '≤ 39 V');
  assert.equal(requiredText({ op: 'le', required: null, unit: '%' }, t), 'requirements.notGiven');
  assert.equal(motorSize({ requirements: { diameter_mm: 80, stack_mm: 15, mass_kg: 0.58 } }, (k, o) => `${o.mm} mm long`), '80 mm · 15 mm long · 0.58 kg');
  assert.match(cellTip({ state: 'met', duty: 'rated', note: 'active_part' }, t), /rated.*note\.active_part/);
});

test('a value being computed says when; nothing running says nothing', () => {
  const m = { die: 'D', config: 'A' };
  const clock = { time: () => '19:00', day: () => 'd', dayTime: () => 'x' };
  assert.equal(awaited([], m, 0, clock), null);
  assert.equal(awaited([{ die: 'd', config: 'a', state: 'running', eta: null }], m, 0, clock), '');
  assert.equal(awaited([{ die: 'd', config: 'a', state: 'running', eta: { expected_finish: '2026-12-26T19:00:00Z' } }], m, 0, clock), '~19:00');
});

test('every word of the table is present in both languages, and every key is used', () => {
  const page = src('../components/RequirementTable.tsx') + src('../requirementCheck.ts') + src('../components/DevelopmentPage.tsx');
  const py = src('../../../../../src/motor_ai_sim/development/requirement_check.py');
  const flat = (o, at = '') => Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? flat(v, `${at}${k}.`) : [`${at}${k}`]));
  const en = JSON.parse(src('../../../locales/en/development.json')).requirements, zh = JSON.parse(src('../../../locales/zh-CN/development.json')).requirements;
  assert.deepEqual(flat(en), flat(zh));
  for (const key of flat(en)) {
    const [head, tail] = key.split('.');
    if (tail) assert.ok(head === 'group' || py.includes(`"${tail}"`) || (tail.startsWith('ambient_') && py.includes('"ambient_"')), key);
    else assert.ok(page.includes(`requirements.${head}'`), key);
  }
});

test('staff only: the page shows the table where the server sent the rows, and a customer keeps the old view', () => {
  const page = src('../components/DevelopmentPage.tsx');
  assert.match(page, /const checked = requirements \? checkedMotors\(motors\) : \[\];/);
  assert.match(page, /\{picked && requirements && <>/);
  assert.match(page, /: showAllVersions \? orderByGroup\(versions\) : latestAndRecommended\(versions\);/);
  assert.match(src('../../../../../src/motor_ai_sim/development/motors.py'), /def _requirements_for_staff[\s\S]{0,300}if not access\.is_staff\(user\):\s+return None/);
});
