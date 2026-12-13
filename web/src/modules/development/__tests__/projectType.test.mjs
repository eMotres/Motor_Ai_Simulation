import { test } from 'node:test';
import assert from 'node:assert/strict';
import { projectTypeOf, projectTypePayload, PROJECT_TYPES } from '../projectType.ts';

test('a project without the key is a motor project; only "controller" makes a controller', () => {
  assert.equal(projectTypeOf({}), 'motor');
  assert.equal(projectTypeOf(null), 'motor');
  assert.equal(projectTypeOf({ project_type: 'controller' }), 'controller');
  assert.equal(projectTypeOf({ project_type: 'Controller' }), 'motor');
  assert.equal(projectTypeOf({ project_type: 'propeller' }), 'propeller');
  assert.equal(projectTypeOf({ project_type: 'other' }), 'other');
  assert.equal(projectTypeOf({ project_type: 'pump' }), 'motor');
  assert.deepEqual([...PROJECT_TYPES], ['motor', 'controller', 'propeller', 'other']);
});

test('the payload carries the type only for a controller chosen by staff', () => {
  assert.deepEqual(projectTypePayload(true, 'controller'), { project_type: 'controller' });
  assert.deepEqual(projectTypePayload(true, 'motor'), {});
  assert.deepEqual(projectTypePayload(false, 'controller'), {});
  assert.deepEqual(projectTypePayload(true, 'propeller'), { project_type: 'propeller' });
  assert.deepEqual(projectTypePayload(true, 'other'), { project_type: 'other' });
  assert.deepEqual(projectTypePayload(false, 'other'), {});
});

test('the list groups Motors then Controllers, keeps the order inside a group and leaves an empty group out', async () => {
  const { groupByType } = await import('../projectType.ts');
  const rows = [{ id: 'c1', project_type: 'controller' }, { id: 'm1' }, { id: 'm2', project_type: 'motor' }, { id: 'c2', project_type: 'controller' }];
  assert.deepEqual(groupByType(rows).map((g) => [g.type, g.projects.map((p) => p.id)]), [['motor', ['m1', 'm2']], ['controller', ['c1', 'c2']]]);
  assert.deepEqual(groupByType([{ id: 'm' }]).map((g) => g.type), ['motor']);
  assert.deepEqual(groupByType([]), []);
});

test('four groups in the fixed order, and the type filter shows one type or all', async () => {
  const { groupByType, filterByType, TYPE_FILTERS } = await import('../projectType.ts');
  const rows = [{ id: 'o1', project_type: 'other' }, { id: 'p1', project_type: 'propeller' }, { id: 'm1' }, { id: 'c1', project_type: 'controller' }];
  assert.deepEqual(groupByType(rows).map((g) => g.type), ['motor', 'controller', 'propeller', 'other']);
  assert.deepEqual([...TYPE_FILTERS], ['all', 'motor', 'controller', 'propeller', 'other']);
  assert.deepEqual(filterByType(rows, 'all').map((p) => p.id), ['o1', 'p1', 'm1', 'c1']);
  assert.deepEqual(filterByType(rows, 'propeller').map((p) => p.id), ['p1']);
  assert.deepEqual(filterByType(rows, 'motor').map((p) => p.id), ['m1']);
});

test('every type has its label, its group heading and (but the motor and the controller) its placeholder in EN and zh-CN', async () => {
  const { readFileSync } = await import('node:fs');
  for (const lang of ['en', 'zh-CN']) {
    const d = JSON.parse(readFileSync(new URL(`../../../locales/${lang}/controllerProject.json`, import.meta.url), 'utf8'));
    for (const t of PROJECT_TYPES) { assert.ok(d.type[t], `${lang} type.${t}`); assert.ok(d.group[t], `${lang} group.${t}`); }
    for (const t of ['propeller', 'other']) assert.ok(d.specFollows[t], `${lang} specFollows.${t}`);
    assert.ok(d.filter.all);
  }
});
