// node --test - saved gearboxes: the 409 path, stale / flag chips, the archive toggle, unreadable files, open -> editor state.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const fx = (n) => JSON.parse(readFileSync(fileURLToPath(new URL(`./fixtures/${n}.json`, import.meta.url)), 'utf8'));
let S = null, A = null, P = null;
try { S = await import('../saved.ts'); A = await import('../api.ts'); P = await import('../plain.ts'); } catch (e) { if (process.features.typescript) throw e; /* old Node cannot read .ts */ }
const t = S ? test : test.skip;

const withFetch = async (impl, fn) => {
  const real = globalThis.fetch; const calls = [];
  globalThis.fetch = async (url, init) => { calls.push({ url: String(url), init }); return impl(String(url), init); };
  try { await fn(calls); } finally { globalThis.fetch = real; }
};
const json = (status, body) => ({ ok: status < 400, status, json: async () => body });

t('409 stale_version is recognised with the current version', () => {
  const e = A.parseErrorBody(409, { detail: { error: 'stale_version', message: 'The record changed since it was loaded', current_version: 5 } });
  assert.equal(S.isStaleVersion(e), true);
  assert.equal(e.currentVersion, 5);
  assert.equal(e.code, 'stale_version');
  assert.equal(S.isStaleVersion(A.parseErrorBody(404, { detail: { error: 'not_found', message: 'No such gearbox record' } })), false);
  assert.equal(S.isStaleVersion(new Error('x')), false);
  const v = A.parseErrorBody(422, fx('error_422'));
  assert.equal(v.errors.length, 1);
  assert.equal(S.isStaleVersion(v), false);
});

t('the client sends version and scope, and a stale PUT rejects as stale_version', async () => {
  await withFetch(() => json(409, { detail: { error: 'stale_version', message: 'm', current_version: 7 } }), async (calls) => {
    await assert.rejects(() => A.boxesApi.update('proj_1', 'gb_0123456789abcdef', { version: 3, name: 'n', request: fx('point_forward.request') }),
      (e) => S.isStaleVersion(e) && e.currentVersion === 7);
    assert.match(calls[0].url, /\/api\/gears\/boxes\/gb_0123456789abcdef\?project=proj_1$/);
    assert.equal(calls[0].init.method, 'PUT');
    assert.equal(JSON.parse(calls[0].init.body).version, 3);
  });
  await withFetch(() => json(409, { detail: { error: 'stale_version', message: 'm', current_version: 4 } }), async (calls) => {
    await assert.rejects(() => A.boxesApi.archive(null, 'gb_0123456789abcdef', 2), (e) => S.isStaleVersion(e));
    assert.match(calls[0].url, /\/boxes\/gb_0123456789abcdef\?version=2$/);
    assert.equal(calls[0].init.method, 'DELETE');
  });
  await withFetch(() => json(200, { id: 'gb_0123456789abcdef', version: 3 }), async (calls) => {
    await A.boxesApi.restore('p', 'gb_0123456789abcdef', 2);
    assert.match(calls[0].url, /\/boxes\/gb_0123456789abcdef\/restore\?project=p&version=2$/);
    assert.equal(calls[0].init.method, 'POST');
    await A.boxesApi.list(null, 'all');
    assert.match(calls[1].url, /\/api\/gears\/boxes\?state=all$/);
    await A.boxesApi.create(null, { name: 'n', request: fx('point_forward.request') });
    assert.match(calls[2].url, /\/api\/gears\/boxes$/);
  });
});

const box = (id, state, extra = {}) => ({ id, name: id, scope: '_workspace', state, version: 1, flags: [], response_stale: false, has_response: true, ...extra });

t('archive toggle: archived records only behind it; unreadable files are counted, not listed', () => {
  const list = { scope: '_workspace', items: [box('a', 'active'), box('b', 'archived'), box('c', 'active')], unreadable: [{ file: 'gb_x.json', error: 'bad' }] };
  const off = S.visibleBoxes(list, false);
  assert.deepEqual(off.items.map((b) => b.id), ['a', 'c']);
  assert.equal(off.archived, 1);
  assert.equal(off.unreadable, 1);
  assert.deepEqual(S.visibleBoxes(list, true).items.map((b) => b.id), ['a', 'b', 'c']);
  assert.deepEqual(S.visibleBoxes(null, true), { items: [], archived: 0, unreadable: 0 });
});

t('chips: response_stale first, the five core flags in a fixed order, unknown flags kept', () => {
  assert.deepEqual(S.boxChips(box('a', 'active')), []);
  assert.deepEqual(S.boxChips(box('a', 'active', { response_stale: true, flags: ['catalogue_changed', 'core_stale', 'future_flag'] })),
    ['response_stale', 'core_stale', 'catalogue_changed', 'future_flag']);
  assert.deepEqual(S.BOX_FLAGS.length, 5);
  for (const lng of ['en', 'zh-CN']) {
    const loc = JSON.parse(readFileSync(fileURLToPath(new URL(`../../../locales/${lng}/gears.json`, import.meta.url)), 'utf8'));
    for (const f of ['response_stale', ...S.BOX_FLAGS]) { assert.ok(loc.flag[f], `${lng} flag.${f}`); assert.ok(loc.flagTip[f], `${lng} flagTip.${f}`); }
  }
});

t('a stale or foreign response is not shown on Open', () => {
  const resp = fx('point_forward.response');
  assert.equal(S.responseToShow({ response: resp, response_stale: false }), resp);
  assert.equal(S.responseToShow({ response: resp, response_stale: true }), null);
  assert.equal(S.responseToShow({ response: null, response_stale: false }), null);
  assert.equal(S.responseToShow({ response: fx('assembly.response'), response_stale: false }), null);
});

t('open: a saved request becomes the editor state; saving it again gives the same plain body', () => {
  const ed = S.editorFromRequest(fx('point_forward.request'));
  const joint = P.humanoidJoint();
  assert.equal(ed.stages.length, 2);
  ed.stages.forEach((s, i) => {
    assert.equal(s.kind, 'planetary');
    assert.equal(s.name, joint.stages[i].name);
    assert.equal(s.n_planets, joint.stages[i].n_planets);
    for (const role of ['sun', 'planet', 'ring']) for (const f of ['z', 'm_n_mm', 'b_mm']) assert.equal(s.gears[role][f], joint.stages[i].gears[role][f]);
    assert.deepEqual(s.bearings, {});
  });
  assert.equal(ed.preset_name, 'humanoid_robot_joint');
  assert.ok(P.validateEditor(JSON.parse(JSON.stringify(ed))));
  const body = P.toPlainBody(ed, 'point');
  assert.deepEqual(body.stages.map((s) => s.stage_id), fx('point_forward.request').stages.map((s) => s.stage_id));
  const withBearings = S.editorFromRequest(fx('point_bearings.request'));
  assert.deepEqual(withBearings.stages[0].bearings, { input_bearing: '618/8-2Z', output_bearing: '618/8-2Z' });
  const sp = S.editorFromRequest(fx('spectrum.request'));
  assert.equal(sp.spectrum.bins.length, 2);
  assert.equal(sp.spectrum.peak_events, 1000);
});

t('open refuses what the editor cannot show, loudly and with the path', () => {
  const req = JSON.parse(JSON.stringify(fx('point_forward.request')));
  req.stages[1].kind = 'helical_pair';
  assert.throws(() => S.editorFromRequest(req), (e) => e instanceof S.EditorFromRequestError && e.path === '/stages/1/kind');
  req.stages = [];
  assert.throws(() => S.editorFromRequest(req), (e) => e.path === '/stages');
});

t('remembered save state: valid kept, junk dropped', () => {
  assert.deepEqual(S.validateSavedRef({ ref: { id: 'gb_1', version: 2, project: '', name: 'n' }, project: 'p', name: 'x', showArchived: true }).showArchived, true);
  assert.equal(S.validateSavedRef(null), null);
  assert.equal(S.validateSavedRef({ ref: { id: 5 }, project: 3 }).ref, null);
});

// ── the gearbox picker (owner 2026-11-30): a selector over every scope, a table with search, the deep link ───────────────────────────────────────
const item = (id, scope, over = {}) => ({ id, name: `box ${id}`, scope, state: 'active', version: 1, created_at: '2026-11-01T10:00:00Z', updated_at: '2026-11-01T10:00:00Z', author: 'a', updated_by: 'a',
  core_version: 'c', request_hash: 'h', flags: [], response_stale: false, has_response: true, project_title: scope === '_workspace' ? null : `Title ${scope}`, ratio: 3,
  stages: [{ name: 's', kind: 'spur_pair', z: { gear1: 20, gear2: 60 }, module_mm: 1 }], ...over });
const index = () => ({
  items: [item('gb_00000000000000a1', 'alpha'), item('gb_00000000000000a2', 'alpha', { state: 'archived', updated_at: '2026-11-03T10:00:00Z' }), item('gb_00000000000000b1', 'beta', { name: 'Planetary drive', updated_at: '2026-11-02T10:00:00Z',
    stages: [{ name: 'p', kind: 'planetary', z: { sun: 20, planet: 15, ring: 50 }, module_mm: 1.5 }], ratio: null }), item('gb_00000000000000c1', '_workspace')],
  scopes: [{ scope: 'beta', project_title: 'Title beta', active: 1, archived: 0, updated_at: 'x' }, { scope: 'alpha', project_title: 'Title alpha', active: 1, archived: 1, updated_at: 'x' },
    { scope: '_workspace', project_title: null, active: 1, archived: 0, updated_at: 'x' }, { scope: 'empty', project_title: null, active: 0, archived: 0, updated_at: null }, { scope: 'onlyarch', project_title: 'Only archived', active: 0, archived: 2, updated_at: 'x' }],
  unreadable: [],
});

t('the selector offers All projects, Workspace, then every project that has gearboxes (counted), and a project picked through Other project', () => {
  const o = S.scopeOptions(index());
  assert.deepEqual(o.map((x) => [x.value, x.count]), [['*', 3], ['_workspace', 1], ['onlyarch', 0], ['alpha', 1], ['beta', 1]]);   // an empty scope is not offered; one with only archived boxes is
  assert.equal(S.ALL, '*');
  const withExtra = S.scopeOptions(index(), [{ id: 'newproj', title: 'New project' }, { id: 'alpha', title: 'dup' }]);
  assert.deepEqual(withExtra.map((x) => x.value), ['*', '_workspace', 'newproj', 'onlyarch', 'alpha', 'beta']);
  assert.equal(withExtra.find((x) => x.value === 'newproj').count, 0);
  assert.deepEqual(S.scopeOptions(null).map((x) => x.value), ['*', '_workspace']);
});

t('the table: the chosen scope or all, search by name / project / stages, archived behind the toggle, newest first', () => {
  const items = index().items;
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: '', showArchived: false }).map((b) => b.id), ['gb_00000000000000b1', 'gb_00000000000000a1', 'gb_00000000000000c1']);   // newest first; equal stamps keep the server's order
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: '', showArchived: true }).map((b) => b.id)[0], 'gb_00000000000000a2');
  assert.deepEqual(S.filterBoxes(items, { scope: 'alpha', search: '', showArchived: false }).map((b) => b.id), ['gb_00000000000000a1']);
  assert.deepEqual(S.filterBoxes(items, { scope: '_workspace', search: '', showArchived: true }).map((b) => b.id), ['gb_00000000000000c1']);
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: 'planetary', showArchived: false }).map((b) => b.id), ['gb_00000000000000b1']);
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: 'TITLE ALPHA', showArchived: false }).map((b) => b.id), ['gb_00000000000000a1']);
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: 'ring 50', showArchived: false }).map((b) => b.id), ['gb_00000000000000b1']);
  assert.deepEqual(S.filterBoxes(items, { scope: '*', search: 'nothing like it', showArchived: true }), []);
});

t('a row says its stages and its ratio', () => {
  assert.equal(S.stageText({ name: 's', kind: 'spur_pair', z: { gear1: 20, gear2: 60 }, module_mm: 1 }), 'spur_pair 20/60 m1');
  assert.equal(S.stageText({ name: 'p', kind: 'planetary', z: { sun: 20, planet: 15, ring: 50 }, module_mm: 1.5 }), 'planetary sun 20 planet 15 ring 50 m1.5');
  assert.equal(S.stageText({ name: null, kind: null, z: {}, module_mm: null }), '');
  assert.equal(S.ratioText(3), '3:1');
  assert.equal(S.ratioText(2.33333333), '2.333:1');
  assert.equal(S.ratioText(null), '');
});

t('Save goes to the project chosen in the selector; with All projects to the open record\'s scope; else the workspace', () => {
  assert.equal(S.saveScope('alpha', { project: 'beta' }), 'alpha');
  assert.equal(S.saveScope('_workspace', { project: 'beta' }), '');
  assert.equal(S.saveScope('*', { project: 'beta' }), 'beta');
  assert.equal(S.saveScope('*', null), '');
  assert.equal(S.apiScope('_workspace'), null);
  assert.equal(S.apiScope(''), null);
  assert.equal(S.apiScope('alpha'), 'alpha');
});

t('the deep link /gears?box=&project= is built and read back; a malformed one is ignored', () => {
  assert.equal(S.deepLink('gb_e5151c0d3c6842f4', 'robomotor'), '/gears?box=gb_e5151c0d3c6842f4&project=robomotor');
  assert.equal(S.deepLink('gb_e5151c0d3c6842f4', '_workspace'), '/gears?box=gb_e5151c0d3c6842f4');
  assert.deepEqual(S.parseDeepLink('?box=gb_e5151c0d3c6842f4&project=robomotor'), { id: 'gb_e5151c0d3c6842f4', project: 'robomotor' });
  assert.deepEqual(S.parseDeepLink('?box=gb_e5151c0d3c6842f4'), { id: 'gb_e5151c0d3c6842f4', project: '' });
  assert.deepEqual(S.parseDeepLink('?project=x&box=gb_e5151c0d3c6842f4&tab=gears'), { id: 'gb_e5151c0d3c6842f4', project: 'x' });
  for (const bad of ['', '?box=nope', '?box=gb_zz', '?box=gb_e5151c0d3c6842f4&project=../x', '?box=gb_e5151c0d3c6842f4&project=a%2Fb', '?box=gb_e5151c0d3c6842f4%20&project=x']) assert.equal(S.parseDeepLink(bad), null, bad);
});

t('an older memory has no selector: a typed project becomes the selection, the blank workspace becomes All projects', () => {
  assert.equal(S.validateSavedRef({ ref: null, project: 'robomotor', name: '', showArchived: false }).sel, 'robomotor');
  assert.equal(S.validateSavedRef({ ref: null, project: '', name: '', showArchived: false }).sel, '*');
  assert.equal(S.validateSavedRef({ ref: null, project: '', sel: '_workspace' }).sel, '_workspace');
  assert.equal(S.validateSavedRef({ ref: null, project: '', sel: '../x' }).sel, '*');
});

t('the index call asks /boxes/index with the state', async () => {
  await withFetch(async () => json(200, index()), async (calls) => {
    const out = await A.boxesApi.index('all');
    assert.equal(out.items.length, 4);
    assert.match(calls[0].url, /\/api\/gears\/boxes\/index\?state=all$/);
    assert.equal(calls[0].init?.method ?? 'GET', 'GET');
  });
});

// ── the round trip (owner 2026-11-30): Open -> Build / Save sends back every request field the editor does not edit ───────────────────────────
const rich = fx('rich_request');
const richPlain = fx('rich_plain');                                   // what the page sent for it, checked against the template route in tests/test_gears_construction.py

t('open -> send keeps every stage, gear and top-level field the editor does not edit (stripped of schema bookkeeping only)', () => {
  const state = S.editorFromRequest(rich);
  const body = P.toPlainBody(state, rich.operation);
  assert.deepEqual(body, richPlain);
  const s1 = body.stages[0];
  for (const k of ['planet_pin', 'carrier', 'ring_rim_fixation', 'input_shaft_section', 'output_shaft_section', 'n_bearings_per_planet', 'planet_bearing_spacing_mm', 'input_external_radial_N', 'carrier_mass_kg']) assert.ok(k in s1, k);
  assert.equal(s1.carrier.plate_thickness_mm, 1.5);
  assert.equal(s1.planet_pin.diameter_mm, 8);
  assert.equal(s1.gears.sun.hand, 'left');                             // a gear field the editor has no input for
  assert.equal(body.input_shaft_mm, 11); assert.equal(body.output_shaft_mm, 22); assert.equal(body.housing_area_m2, 0.02); assert.equal(body.h_conv_W_m2K, 17);
  assert.equal(body.request_id, 'from_somewhere_else');                // the hash covers the request id
  const text = JSON.stringify(body);
  assert.ok(!/schema_version|schema_type|metric_availability/.test(text), 'no schema bookkeeping goes back');
});

t('a bearing that is not a catalogue card goes back as saved while its name is unchanged; a changed name goes by name', () => {
  const state = S.editorFromRequest(rich);
  const st = state.stages[0];
  assert.equal(st.rawBearings.input_bearing.as, 'inline one');
  assert.equal(P.toPlainBody(state, 'point').stages[0].input_bearing.D_mm, 15);          // the full object
  assert.ok(!('input_bearing' in P.toPlainBody(state, 'point').stages[0].bearings));
  assert.equal(P.toPlainBody(state, 'point').stages[0].bearings.planet_bearing, '618/8-2Z');    // a library card goes by name, as before
  const changed = { ...state, stages: [{ ...st, bearings: { ...st.bearings, input_bearing: '618/8-2Z' } }, ...state.stages.slice(1)] };
  const b = P.toPlainBody(changed, 'point').stages[0];
  assert.equal(b.bearings.input_bearing, '618/8-2Z'); assert.ok(!('input_bearing' in b));
});

t('editing one gear field changes that field only', () => {
  const state = S.editorFromRequest(rich);
  const edited = { ...state, stages: [{ ...state.stages[0], gears: { ...state.stages[0].gears, sun: { ...state.stages[0].gears.sun, z: 24 } } }, ...state.stages.slice(1)] };
  const a = P.toPlainBody(state, 'point').stages[0].gears.sun, b = P.toPlainBody(edited, 'point').stages[0].gears.sun;
  assert.equal(b.z, 24);
  assert.deepEqual({ ...b, z: 22 }, a);
});

t('a state remembered before the round trip (no extras) still sends what it always sent', () => {
  const old = { name: 'n', preset_name: 'standard', lubricant: 'L', input_speed_rpm: 1, torque_Nm: 1, torque_at: 'input', power_direction: 'forward', temp_C: 70,
    stages: [{ uid: 's', kind: 'pair', name: 'p', gears: { gear1: { z: 20, m_n_mm: 1, b_mm: 10 }, gear2: { z: 40, m_n_mm: 1, b_mm: 10 } }, bearings: {} }], spectrum: { bins: [], peak_torque_out_Nm: 0, peak_events: 1, peak_speed_out_rpm: 0 } };
  const body = P.toPlainBody(old, 'point');
  assert.equal(body.request_id, 'gears_page');
  assert.deepEqual(Object.keys(body.stages[0]).sort(), ['bearings', 'gears', 'kind', 'name', 'stage_id']);
});
