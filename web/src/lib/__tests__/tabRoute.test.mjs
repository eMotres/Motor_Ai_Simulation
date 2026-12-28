// node --test - /?tab=<page> opens that calculation page, whatever page was open last.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let R = null;
try { R = await import('../tabRoute.ts'); } catch { /* old Node */ }
const t = R ? test : test.skip;

t('the two new pages and the others', () => {
  assert.equal(R.tabRoute('/', '?tab=flow'), 'flow');
  assert.equal(R.tabRoute('/', '?tab=static3d&x=1'), 'static3d');
  assert.equal(R.tabRoute('/', '?tab=Comparepoints'), 'comparePoints');
  assert.equal(R.tabRoute('/', '?tab=cad_editor'), 'cadEditor');
  assert.equal(R.tabRoute('/', '?tab=CAD_EDITOR'), 'cadEditor');
});
t('pages with a reader of their own, other addresses and nonsense are left alone', () => {
  for (const s of ['?tab=admin&section=users', '?tab=schemas', '?tab=gears', '?tab=flight', '?tab=configure&design=d-1', '?tab=mechanical&strength=hull/str-0123456789ab', '?tab=production', '?tab=nowhere', '?tab=', '', '?a=flow', `?tab=flow&x=${'a'.repeat(700)}`])
    assert.equal(R.tabRoute('/', s), null, s);
  assert.equal(R.tabRoute('/projects/hull/overview', '?tab=flow'), null);
});
t('the address is used up, the rest of it stays', () => {
  assert.equal(R.withoutTab('?tab=flow'), '/');
  assert.equal(R.withoutTab('?tab=flow&a=1'), '/?a=1');
  assert.equal(R.withoutTab('?tab=static3d&die=D&config=C&duty=rated&run=r&a=1'), '/?a=1');
});
t('a page link may name the motor and a 3-D run; half a name or a bad one is said, never opened on another motor', () => {
  const s = '?tab=static3d&die=DEMO%2010%20100_20&config=L20%202S';
  assert.equal(R.tabRoute('/', s), 'static3d');
  assert.deepEqual(R.tabMotor('/', s), { die: 'DEMO 10 100_20', config: 'L20 2S', duty: null, run: null });
  assert.deepEqual(R.tabMotor('/', s + '&duty=continuous&run=r3d-20261228T100000-abcd%400123456789abcdef'),
    { die: 'DEMO 10 100_20', config: 'L20 2S', duty: 'continuous', run: 'r3d-20261228T100000-abcd@0123456789abcdef' });
  assert.equal(R.tabMotor('/', '?tab=mesh&die=100%20mm%20%C2%B7%2024s-28p&config=L5').die, '100 mm \u00b7 24s-28p');      // a stored name with a sign of its own
  for (const none of ['?tab=flow', '?die=D&config=C', '?tab=configure', '?tab=admin&die=D&config=C']) assert.equal(R.tabMotor('/', none), null, none);
  for (const bad of ['?tab=flow&die=D', '?tab=flow&config=C', '?tab=flow&die=..&config=C', '?tab=flow&die=a/b&config=C', '?tab=flow&die=&config=C', '?tab=flow&die=D&config=C&duty=',
    '?tab=static3d&die=D&config=C&run=../x', `?tab=flow&die=${'x'.repeat(130)}&config=C`]) assert.equal(R.tabMotor('/', bad), 'bad', bad);
  assert.equal(R.tabMotor('/projects/hull', s), null);
});
t('Configure opens by a link only together with a motor; a draft keeps its own reader', () => {
  assert.equal(R.tabRoute('/', '?tab=configure&die=D&config=C'), 'compare');
  assert.equal(R.tabRoute('/', '?tab=configure'), null);
  assert.equal(R.tabRoute('/', '?tab=configure&design=d-1&die=D&config=C'), null);
});
t('App loads the linked motor only after the boot has put the account\'s own machine in place', () => {
  const app = readFileSync(new URL('../../App.tsx', import.meta.url), 'utf8');
  assert.match(app, /await fetchGeometryFromApi\(\);\s*\}\)\(\)\.finally\(\(\) => \{[\s\S]{0,400}openLinkedMotor\(motor, /);
  assert.match(app, /if \(motorLink\.current === null\) setActiveTab\(to as never\)/);        // no page before its motor
});
t('every linked page exists in App, and every page of App is linked or has a reader of its own', () => {
  const app = readFileSync(new URL('../../App.tsx', import.meta.url), 'utf8');
  const ids = [...app.matchAll(/^ {4}\{ id: '([A-Za-z0-9]+)', label:/gm)].map((m) => m[1]);
  for (const id of R.LINKED_TABS) assert.ok(ids.includes(id), id);
  const own = ['schemas', 'gears', 'flight', 'compare', 'model3d', 'production', 'development', 'designer', 'admin'];
  assert.deepEqual(ids.filter((id) => !R.LINKED_TABS.includes(id) && !own.includes(id)), []);
});
