// node --test: which limits of the safety factor the Mechanical tab prints.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { savedContacts, scopeLines } from '../strengthScope.ts';

const scope = (o = {}) => ({ static_only: true, not_computed: ['fatigue', 'repeated_loading'],
  modes: [], missing: [], strength_temp_c: 20, hotter_than_card: [], over_temperature: [],
  complete: true, ...o });

test('a stored bonded hub nobody picked is the old default and is dropped', () => {
  const mag = { type: 'separation', mu: 0.2 };
  assert.deepEqual(savedContacts({ magnet_rotor: mag, shaft_rotor: { type: 'bonded', mu: 0 } }), { magnet_rotor: mag });
  const picked = { shaft_rotor: { type: 'bonded', mu: 0, chosen: true } };
  assert.deepEqual(savedContacts(picked), picked);
  assert.deepEqual(savedContacts({ shaft_rotor: { type: 'separation', mu: 0 } }), { shaft_rotor: { type: 'separation', mu: 0 } });
  assert.deepEqual(savedContacts(null), {});
});

test('no result, no line; an old result says only that the load is static', () => {
  assert.deepEqual(scopeLines(null), []);
  assert.deepEqual(scopeLines({}).map((l) => l.key), ['static']);
});

test('an answer solved without friction says so; one with friction says nothing', () => {
  const cases = (note) => ({ a: { contact: { friction_note: null } }, b: { contact: { friction_note: note } } });
  assert.deepEqual(scopeLines({ cases: cases('the frictional contact never settled') }).map((l) => [l.key, l.tone]), [['noFriction', 'warn'], ['static', 'note']]);
  assert.deepEqual(scopeLines({ cases: cases(null) }).map((l) => l.key), ['static']);
  assert.deepEqual(scopeLines({ cases: { old: {} } }).map((l) => l.key), ['static']);
  assert.deepEqual(scopeLines({ limit_speed: { n_solves: 5, without_friction_rpm: [9000, 9500] } })[0], { key: 'limitNoFriction', tone: 'warn', n: 2, total: 6 });
  assert.deepEqual(scopeLines({ limit_speed: { n_solves: 5 } }).map((l) => l.key), ['static']);
  for (const lng of ['en', 'zh-CN']) {
    const { scope: words } = JSON.parse(readFileSync(new URL(`../../../locales/${lng}/mechanical.json`, import.meta.url), 'utf8'));
    assert.ok(words.noFriction && words.noFrictionTip && words.limitNoFriction && words.limitNoFrictionTip);
  }
  // the torque path is graded on friction: no "held" beside such an answer
  const panel = readFileSync(new URL('../MechanicalPanel.tsx', import.meta.url), 'utf8');
  assert.match(panel, /noFriction \|\| tp\.held === null \? 'no verdict'/);
});

test('modes without a card value are named per part', () => {
  const l = scopeLines({ strength_scope: scope({ missing: [
    { part: 'sleeve', mode: 'transverse_tension', checked: false },
    { part: 'sleeve', mode: 'in_plane_shear', checked: false }] }) });
  assert.deepEqual(l[0], { key: 'missing', tone: 'warn', part: 'sleeve',
    modes: ['transverse_tension', 'in_plane_shear'] });
});

test('a part above its material limit comes first and is bad news', () => {
  const l = scopeLines({ strength_scope: scope({
    over_temperature: [{ part: 'sleeve', temp_c: 200, limit_c: 180 }] }) });
  assert.equal(l[0].key, 'overTemp');
  assert.equal(l[0].tone, 'bad');
});

test('a glued hub joint is named with the pull it puts on the ring', () => {
  const hub = { type: 'bonded', assumed_glued: true, rpm: 5640, tension_max_mpa: 9, tension_mean_mpa: 3.2 };
  assert.deepEqual(scopeLines({ hub_joint: hub })[0], { key: 'hubGlued', tone: 'warn', mpa: 3.2, rpm: 5640 });
  assert.equal(scopeLines({ hub_joint: { ...hub, tension_mean_mpa: 0 } })[0].key, 'hubGluedIdle');
  assert.deepEqual(scopeLines({ hub_joint: { ...hub, assumed_glued: false } }).map((l) => l.key), ['static']);
  assert.deepEqual(scopeLines({ hub_joint: { ...hub, type: 'keyed', assumed_glued: false, fit_effective_mm: 0.078 } })[0],
    { key: 'hubKeyed', tone: 'note', fitMm: 0.078 });
  assert.equal(scopeLines({ hub_joint: { ...hub, type: 'keyed', assumed_glued: false, fit_given: false } })[0].key, 'hubKeyedNoFit');
});

test('every line and every mode has its words in both languages', () => {
  for (const lng of ['en', 'zh-CN']) {
    const d = JSON.parse(readFileSync(new URL(`../../../locales/${lng}/mechanical.json`, import.meta.url), 'utf8'));
    for (const k of ['static', 'missing', 'overTemp', 'hubGlued', 'hubGluedIdle', 'hubKeyed', 'hubKeyedNoFit']) {
      assert.ok(d.scope[k] && d.scope[`${k}Tip`], `${lng} scope.${k}`);
    }
    for (const m of ['tension', 'compression', 'fibre_tension', 'transverse_tension',
      'fibre_compression', 'in_plane_shear', 'yield']) assert.ok(d.scope.mode[m], `${lng} ${m}`);
    for (const p of ['rotor', 'magnet', 'sleeve', 'shaft']) assert.ok(d.scope.part[p], `${lng} ${p}`);
  }
});
