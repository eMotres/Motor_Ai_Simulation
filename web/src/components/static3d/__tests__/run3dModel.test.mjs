// The 3-D Simulation page without a browser: sections, menus, what a run shows, texts of both languages.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import {
  canShow, curvesOf, harmonicsOf, lossParts, countOf, DENSITIES, endFace, fieldsNeeded, placeOf, sectionsAt, fmt, fmtDiff, freeId, idle, linkedRow, modeOf, modesOf, newSection, NEW_KINDS, ofOtherPoint, partGroups, periodRows, pickRun, pictureSection, pointOf2d, problemText, QUANTITIES, quantityOf, readSections, span, startSections, typed, waitsFor, withMode, shown, keptSettings, settingsOf, meshSections, unflat, choiceOf, withChoice, isStandardMesh, withStandardMesh, presetIn, MESH_KEYS } from '../run3dModel.ts';
import { evenSteps, firstStep } from '../../../lib/fieldSteps.ts';

const REACH = { r: 20, z0: -6, z1: 6 };
const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8');
const EN = JSON.parse(read('../../../locales/en/field3d.json')), ZH = JSON.parse(read('../../../locales/zh-CN/field3d.json'));
const at = (o, key) => key.split('.').reduce((x, k) => x?.[k], o);

test('every kind of section can be added, is remembered as it is, and has a mode', () => {
  const list = NEW_KINDS.reduce((l, k) => [...l, newSection(k, freeId(l), REACH, 12)], []);
  assert.equal(new Set(list.map((s) => s.id)).size, NEW_KINDS.length);
  assert.deepEqual(readSections(JSON.parse(JSON.stringify(list))), list);
  for (const s of list) for (const m of modesOf(s)) assert.equal(modeOf(withMode(s, m)), m, `${s.kind} ${m}`);
  assert.deepEqual(startSections(REACH, 12).filter((s) => s.on).map((s) => s.kind), ['sector', 'cylinder']);
});
test('a remembered list with anything strange in it is not used', () => {
  const ok = { id: 's1', on: true, cut: false, kind: 'x', pos: 1 };
  assert.ok(readSections([ok]));
  for (const bad of [null, 'x', [{ ...ok, pos: 'a' }], [{ ...ok, pos: null }], [ok, ok], [{ ...ok, kind: 'cone' }], [{ ...ok, kind: 'free' }], [{ ...ok, kind: 'box', min: [0, 0], max: [1, 1, 1] }], [{ ...ok, on: 1 }], Array.from({ length: 9 }, (_, i) => ({ ...ok, id: `s${i}` }))]) assert.equal(readSections(bad), null);
});
test('only what a picture needs is fetched, and only what the run holds', () => {
  assert.deepEqual(fieldsNeeded('Bmag', ['B', 'H'], true, true), ['B']);
  assert.deepEqual(fieldsNeeded('Demag', ['B', 'br_left_pct'], true, false), ['br_left_pct', 'B']);
  assert.deepEqual(fieldsNeeded('Loss', ['B', 'loss', 'coil_p', 'p_iron'], false, false), ['loss', 'coil_p']);
  assert.deepEqual([fieldsNeeded('Jeddy', ['B', 'J'], true, false), fieldsNeeded('Jeddy', ['B', 'J'], true, true)], [['J'], ['J', 'B']]);
  assert.deepEqual(fieldsNeeded('Loss', ['B'], false, false), []);
  assert.deepEqual([canShow(quantityOf('Loss'), ['B', 'coil_p']), canShow(quantityOf('Loss'), ['B'])], [true, false]);
  assert.equal(quantityOf('B_t').id, 'Bmag', 'a remembered field that is gone');
});
test('the maps are those of the 2-D page, in its order, without the potential that 3-D does not have (owner 2026-12-26)', () => {
  const menu = read('../../simulation/fieldView.ts'), ids = [...menu.slice(menu.indexOf('export const EM_MENU')).matchAll(/\{ id: '([A-Za-z]+)',\s+menuLabel/g)].map((m) => m[1]);
  assert.equal(ids[0], 'Az');
  assert.deepEqual(QUANTITIES.map((q) => q.id), ids.slice(1));
});
test('demagnetisation: a value has one colour everywhere, undamaged pale, and an undamaged magnet shows its two top bands', () => {
  const d = quantityOf('Demag').steps; assert.equal(d.edges.length, d.colours.length + 1);
  assert.deepEqual([100, 99.6, 98, 96.2, 72, 12, -1].map((v) => d.edges[firstStep(d, v)]), [98, 98, 98, 95, 70, 0, 0]);
  const strength = d.colours.map((c) => Math.max(...c) - Math.min(...c)); assert.ok(strength.at(-1) < 15 && strength.slice(0, -1).every((s) => s > 50));
  assert.deepEqual(evenSteps(d, 0, 22).edges, [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22]);
});
test('Show: the place is that of the asked quantity, and the plane goes through it with nothing else cut away', () => {
  const r = { of: 'br_left_pct', min: 12, max: 100, minAt: [30, 5, 9.5], maxAt: [1, 2, 3], minReg: 4, maxReg: 5 };
  assert.deepEqual(placeOf(quantityOf('Demag'), r), { value: 12, p: [30, 5, 9.5], part: 4 });
  assert.equal(placeOf(quantityOf('Bmag'), r), null);
  assert.equal(placeOf(quantityOf('Bmag'), { ...r, of: 'B' }).value, 100);
  assert.equal(placeOf(quantityOf('J'), { ...r, of: 'coil_J', min: -200 }).value, -200);
  const reach = { r: 50, z0: -12, z1: 12 }, start = startSections(reach, 30), got = sectionsAt(start, [30, 5, 9.5], reach, 30), s = got.list.find((x) => x.id === got.id);
  assert.deepEqual([s.kind, s.pos, s.on, s.cut, !!s.flip], ['z', 9.5, true, true, false]);
  assert.deepEqual(got.list.filter((x) => x.on && x.cut).map((x) => x.id), [got.id]);
  const faced = sectionsAt(endFace(start, 'front', [-12, 12], 50), [30, 5, 9.5], reach, 30).list; assert.ok(!faced.some((x) => x.id === 'face')); assert.deepEqual(faced.filter((x) => x.on && x.kind !== 'cylinder').length, 1);
  let full = start; while (pictureSection(full.map((x) => (x.kind === 'z' ? { ...x, kind: 'x' } : x)), reach, 30)) full = [...full.map((x) => (x.kind === 'z' ? { ...x, kind: 'x' } : x)), newSection('x', freeId(full), reach, 30)];
  full = full.map((x) => (x.kind === 'z' ? { ...x, kind: 'x' } : x)); assert.equal(sectionsAt(full, [1, 2, 3], reach, 30).list.length, full.length);
});
test('numbers: three digits, a true minus for a difference, a dash for nothing', () => {
  assert.deepEqual([1.8437, 0.000911, 12, 0, -0.00000001, 123456, null, NaN].map((v) => fmt(v)), ['1.84', '9.11e-4', '12.0', '0', '-1.00e-8', '123456', '–', '–']);
  assert.deepEqual([fmtDiff(-6.71, '%'), fmtDiff(0.31, '%'), fmtDiff(null, '%'), fmtDiff(14.2, '%')], ['−6.7 %', '+0.3 %', '–', '+14 %']);
  assert.deepEqual([span(45), span(1081), span(9000)], [{ unit: 's', value: '45' }, { unit: 'min', value: '18' }, { unit: 'h', value: '2.5' }]);
  assert.deepEqual([typed('0,25'), typed(' 12 '), typed(''), typed('abc')], [0.25, 12, '', 'abc']);
});
test('a field the solver does not read is off, and says which of the two reasons it is', () => {
  const caps = { unused: { static: ['element_order'] } };
  assert.deepEqual([idle('n_angles', 'static', caps), idle('n_angles', 'period', caps), idle('element_order', 'static', caps), idle('coil_model', 'no_load', caps), idle('h_gap_mm', 'static', caps)], ['question', null, 'solver', 'question', null]);
});
test('a setting only another solver has is not on the page, one this solver reads for some question is', () => {
  const caps = { solve_types: ['no_load', 'static'], unused: { no_load: ['h_stack_mm', 'h_end_mm'], static: ['h_stack_mm', 'element_order', 'h_end_mm'] } };
  assert.deepEqual([shown('h_stack_mm', caps), shown('element_order', caps), shown('h_end_mm', caps), shown('layers_end', caps)], [false, true, true, true]);
  assert.equal(shown('layers_end', { solve_types: ['static'], unused: {} }), true);
});
test('the run on the screen: the wanted one, else the newest that still stands, else the newest', () => {
  const r = (run_id, changes = [], older = false) => ({ run_id, changes, older });
  assert.equal(pickRun([], 'a'), null);
  assert.equal(pickRun([r('a', [1]), r('b')], null), 'b');
  assert.equal(pickRun([r('a', [1]), r('b', [1])], 'gone'), 'a');
  assert.equal(pickRun([r('a', [1]), r('b')], 'a'), 'a');
});
test('the run of the point in work comes first, and a run of another point is not called outdated', () => {
  const r = (run_id, duty, keys = []) => ({ run_id, duty, older: false, changes: keys.map((key) => ({ key })) });
  const list = [r('a', 'cruise', ['rpm', 'current_A_rms']), r('b', 'continuous', ['geometry']), r('c', 'continuous'), r('d', null, ['rpm'])];
  assert.equal(pickRun(list, null, 'continuous'), 'c'); assert.equal(pickRun(list, null, 'cruise'), 'a'); assert.equal(pickRun(list, null, 'peak'), 'c'); assert.equal(pickRun(list, 'b', 'cruise'), 'b');
  assert.deepEqual(list.map((x) => ofOtherPoint(x, 'cruise')), [false, false, true, false]);
  assert.equal(ofOtherPoint(list[0], 'continuous'), true); assert.equal(ofOtherPoint(list[0], ''), false);
  for (const l of [EN, ZH]) for (const k of ['otherPoint', 'runPoint']) assert.ok(at(l, k), k);
});
test('the end face: one plane just in front of the stack, the rest off, and it moves instead of piling up', () => {
  const start = startSections(REACH, 12), a = endFace(start, 'front', [-6, 6], 20), b = endFace(a, 'rear', [-6, 6], 20);
  assert.deepEqual(a.filter((s) => s.on), [{ id: 'face', kind: 'z', on: true, cut: true, flip: false, pos: 6.4 }]); assert.equal(a.length, start.length + 1);
  assert.deepEqual(b.filter((s) => s.on), [{ id: 'face', kind: 'z', on: true, cut: true, flip: true, pos: -6.4 }]); assert.equal(b.length, a.length); assert.ok(readSections(b));
  for (const L of [EN, ZH]) for (const k of [...DENSITIES.map((d) => `toolbar.arrowsStep.${d}`), 'toolbar.density', 'toolbar.arrowsTip', 'section.endFace', 'section.endFaceTip', 'section.front', 'section.rear']) assert.ok(at(L, k), k);
});
test('a link made by an agent opens the same run for an administrator, and the other way round', () => {
  const rows = [{ run_id: 'r1@aa' }, { run_id: 'r2' }, { run_id: 'r3@aa' }, { run_id: 'r3@bb' }];
  assert.equal(linkedRow(rows, 'r1').run_id, 'r1@aa'); assert.equal(linkedRow(rows, 'r2@cc').run_id, 'r2'); assert.equal(linkedRow(rows, 'r3@bb').run_id, 'r3@bb');
  assert.equal(linkedRow(rows, 'r3'), null); assert.equal(linkedRow(rows, 'gone'), null);
});
test('a curve needs one value for every rotor angle', () => {
  const states = [{ theta_deg: 5, electrical_deg: 35 }, { theta_deg: 0, electrical_deg: 0 }];
  assert.deepEqual(periodRows({ states, series: { torque_Nm: [2, 1] } }, 'torque_Nm'), [{ angle: 0, value: 1 }, { angle: 35, value: 2 }]);
  assert.deepEqual(periodRows({ states, series: { torque_Nm: [2] } }, 'torque_Nm'), []);
  assert.deepEqual(periodRows({ states: [states[0]], series: { torque_Nm: [2] } }, 'torque_Nm'), []);
  assert.deepEqual(periodRows({ states, series: {} }, 'torque_Nm'), []);
});
test('parts of the mesh and of the winding fall into the groups of the tree, the air into none', () => {
  const g = partGroups([{ id: 0, name: 'air', kind: 'air' }, { id: 1, name: 'stator', kind: 'stator' }, { id: 2, name: 'magnet_0', kind: 'magnet' }, { id: 3, name: 'magnet_1', kind: 'magnet' }, { id: 4, name: 'odd', kind: 'glue' }, { id: 64, name: 'coil_A', kind: 'coil' }]);
  assert.deepEqual(g.map((x) => [x.kind, x.parts.length]), [['stator', 1], ['coil', 1], ['magnet', 2], ['other', 1]]);
});

test('a point of a six-phase winding keeps what it says about its two sets', () => {
  const body = { I_phase_rms: 10, gamma_deg: 5, rpm: 3000, coil_temp_c: 120, connection: '2S', star_delta: 'star', mode: 'motor', drive: 'current' };
  const p = pointOf2d({ ...body, six_phase_open_set: 2, set_current_scale: { 1: 1, 2: 0.5 } });
  assert.deepEqual([p.current_A_rms, p.six_phase_open_set, p.set_current_scale], [10, 2, { 1: 1, 2: 0.5 }]);
  assert.deepEqual(['six_phase_open_set', 'set_current_scale'].filter((k) => k in pointOf2d({ ...body, set_current_scale: null })), []);
});
test('a problem is said in the language of the page, the tolerance in percent; an unknown one in the words of the server', () => {
  const require = createRequire(import.meta.url), { default: i18next } = { default: require('i18next') }, ICU = require('i18next-icu');
  const inst = (i18next.default ?? i18next).createInstance(); inst.use(ICU.default ?? ICU);
  void inst.init({ lng: 'en', fallbackLng: false, resources: { en: { field3d: EN } }, defaultNS: 'field3d', ns: ['field3d'], initAsync: false });
  const t = inst.t.bind(inst);
  assert.equal(problemText(t, { field: 'h_gap_mm', code: 'outside', text: 'x', args: { value: 9, low: 0.01, high: 5 } }), 'Mesh, air gap: 9 is outside what the solver takes (0.01 to 5)');
  assert.equal(problemText(t, { field: 'tol', code: 'outside', text: 'x', args: { value: 0.5, low: 1e-6, high: 0.05 } }), 'Tolerance: 50 is outside what the solver takes (0.0001 to 5)');
  assert.equal(problemText(t, { field: 'current_A_rms', code: 'point_missing', text: 'x', args: {} }), 'current: the 2-D point has no value');
  assert.equal(problemText(t, { field: 'materials', code: 'no_material', text: 'x', args: { part: 'magnet' } }), 'No material is chosen for the magnets');
  assert.equal(problemText(t, { field: 'q', code: 'new_code', text: 'plain words', args: {} }), 'plain words');
  assert.equal(problemText(t, { field: 'q', text: 'plain words' }), 'plain words');
});

// ── the words for everything the server can send: read from its own source, so that a new key cannot appear without them ──
const py = (f) => read(`../../../../../src/motor_ai_sim/${f}`);
test('both languages have a word for every quantity, row, stage, problem and warning of the server', () => {
  const need = QUANTITIES.map((q) => `quantity.${q.id}`), compare = py('field3d/compare.py'), all = ['engine', 'settings', 'inputs', 'compare', 'run_format'].map((f) => py(`field3d/${f}.py`)).join('\n') + py('routes/field3d.py');
  need.push(...[...compare.matchAll(/^\s+\("([a-z][A-Za-z_]+)", "[^"]*", /gm)].map((m) => `row.${m[1]}`), ...[...compare.matchAll(/^\s*\(?"(loss_[a-z_]+W)"/gm)].map((m) => `row.${m[1]}`));
  need.push(...[...all.matchAll(/(?:problem|InputError)\([^,\n]+, "([a-z_]+)"/g)].map((m) => `problem.${m[1]}`), ...[...all.matchAll(/\.warning\("([a-z_]+)"\)/g)].map((m) => `warning.${m[1]}`));
  need.push(...[...(compare + py('field3d/card2d.py')).matchAll(/"missing": "([a-z_]+)"/g)].map((m) => `missing2d.${m[1]}`));
  need.push(...[...compare.matchAll(/notes\.append\("([a-z_]+)"\)/g)].map((m) => `note.${m[1]}`), ...[...compare.match(/^LEFT_OUT = \((.*)\)$/m)[1].matchAll(/"([a-z]+)"/g), [0, 'sleeve'], [0, 'title']].map((m) => `leftOut.${m[1]}`));
  need.push(...['daxis', 'mesh', 'coil', 'solve', 'demag', 'torque', 'losses', 'write', 'done'].map((s) => `stage.${s}`));
  for (const kind of ['row.torque', 'row.loss', 'problem.', 'warning.', 'missing2d.', 'note.', 'leftOut.housing']) assert.ok(need.some((k) => k.startsWith(kind)), `nothing found for ${kind}`);
  for (const k of new Set(need)) for (const [l, o] of [['en', EN], ['zh-CN', ZH]]) assert.equal(typeof at(o, k), 'string', `${l} ${k}`);
});

test('a count stands beside the stage, a sentence of the solver does not', () => {
  assert.equal(countOf('5 / 24'), ' 5 / 24'); assert.equal(countOf(''), '');
  assert.equal(countOf('step 28, misfit of the field 5.5e-03, wanted 3.0e-03'), '');
});

test('a run that waits says whether it waits for its turn or for the 3-D run in work', () => {
  for (const [after, key] of [[true, 'afterAnother'], [false, 'queued'], [undefined, 'queued']]) {
    assert.equal(waitsFor({ status: 'queued', after_another: after }), `progress.${key}`);
    for (const words of [EN, ZH]) assert.ok(words.progress[key]);
  }
});

test('losses as bars: the parts of the 2-D card, the largest first, nothing missing is a zero', () => {
  const r = (key, value, ref = null) => ({ key, unit: 'W', value, ref, diff: null, diff_unit: '%', notes: [] });
  const p = lossParts([r('loss_copper_dc_W', 80, 82), r('loss_copper_ac_W', 20, 10), r('loss_iron_stator_W', 90, 88), r('loss_iron_rotor_W', 30, 29), r('loss_magnet_W', 3), r('loss_shaft_W', null, 5)]);
  assert.deepEqual(p.map((x) => [x.key, x.w, x.beside]), [['iron', 120, 117], ['copper', 100, 92], ['magnets', 3, null], ['shaft', null, 5], ['bearings', null, null], ['windage', null, null]]);
  assert.equal(p[1].more, 20); assert.equal(p[0].more, undefined);
  const half = lossParts([r('loss_copper_dc_W', 80, 82), r('loss_copper_ac_W', null, 10)]); assert.deepEqual(half[0].open, ['loss_copper_ac_W']); assert.equal(half[0].w, 80);
  assert.deepEqual(lossParts([r('loss_copper_dc_W', null, 82)]), []);
});

test('curves of a run and their harmonics: only for points spread evenly over whole periods', () => {
  const N = 24, a = (i) => (2 * Math.PI * i) / N, states = Array.from({ length: N }, (_, i) => ({ theta_deg: i, electrical_deg: 15 * i, current_A: { A: 10 * Math.cos(a(i)), B: 0, C: 0 }, fields: [] }));
  const doc = { states, series: { theta_deg: states.map((s) => s.theta_deg), flux_linkage_A_Wb: states.map((_, i) => Math.cos(a(i))), torque_Nm: states.map((_, i) => 5 + 0.5 * Math.cos(6 * a(i))), short: [1, 2] } };
  const c = curvesOf(doc); assert.deepEqual(c.map((x) => x.id), ['torque_Nm', 'currents', 'flux_linkage_A_Wb']); assert.deepEqual(c[1].lines, ['I_A', 'I_B', 'I_C']);
  const h = harmonicsOf(c[0]); assert.ok(Math.abs(h.rows[5].amp - 0.5) < 1e-9 && Math.abs(h.mean - 5) < 1e-9 && Math.abs(h.swing - 1) < 1e-9);
  assert.equal(harmonicsOf({ ...c[0], rows: c[0].rows.slice(0, 20) }), null); assert.equal(harmonicsOf({ ...c[0], rows: c[0].rows.map((r, i) => ({ ...r, angle: r.angle + (i === 3 ? 4 : 0) })) }), null);
  assert.deepEqual(curvesOf({ states: [states[0]], series: { torque_Nm: [5] } }), []);
});
test('sizes that were typed stay with the motor they were typed for', () => {
  const k = keptSettings(JSON.parse(JSON.stringify({ of: 'D\nL1', s: { h_gap_mm: 0.2, symmetry: 'sector', nonlinear: true } })));
  assert.equal(settingsOf(k, 'D\nL1').h_gap_mm, 0.2); assert.equal(settingsOf(k, 'D\nL2'), null); assert.equal(settingsOf(null, 'D\nL1'), null);
  for (const bad of [null, 'x', {}, { of: 1, s: {} }, { of: 'a', s: [] }, { of: 'a', s: { h: null } }, { of: 'a', s: { h: { a: 1 } } }]) assert.equal(keptSettings(bad), null);
});
test('Mesh > 3D opens cut across the shaft, and a cylinder there is a surface in the machine', () => {
  const l = meshSections(REACH, 12); assert.deepEqual(l.filter((s) => s.on).map((s) => [s.kind, modeOf(s)]), [['z', 'cut']]); assert.deepEqual(readSections(JSON.parse(JSON.stringify(l))), l);
  assert.equal(modeOf(unflat([newSection('cylinder', 's1', REACH, 12)])[0]), 'show');
});
test('a size of the mesh is chosen in one place: Mesh > 3D; the calculation page has a line that leads there', () => {
  const run = read('../Run3DSettings.tsx'), mesh = read('../../mesh/Mesh3DPage.tsx');
  for (const k of ['symmetry', 'element_order', 'h_gap_mm', 'h_solid_mm', 'n_thin', 'h_end_mm', 'slabs', 'layers', 'air']) { const field = new RegExp(`(choice|box|several)\\('${k}'`); assert.match(mesh, field); assert.doesNotMatch(run, field); }
  for (const k of ['solve_type', 'n_angles', 'coil_model']) { const field = new RegExp(`(choice|box)\\('${k}'`); assert.match(run, field); assert.doesNotMatch(mesh, field); }
  assert.match(run, /run3d-to-mesh/);
});
test('Quick and Final differ in the angles; sizes that were typed stay, and Standard takes them back', () => {
  const quick = { solve_type: 'period', n_angles: 48, tol: 0.001, h_gap_mm: 0.5, h_solid_mm: 3 }, presets = { quick, final: { ...quick, n_angles: 96 } }, plan = (s) => ({ presets, settings: s });
  const typedOwn = { ...quick, h_solid_mm: 2 }; assert.equal(choiceOf(plan(typedOwn)), 'quick'); assert.equal(isStandardMesh(plan(typedOwn)), false);
  const fin = withChoice(plan(typedOwn), 'final'); assert.deepEqual(fin, { ...typedOwn, n_angles: 96 }); assert.equal(presetIn(plan(fin), fin), null);
  const back = withStandardMesh(plan(fin)); assert.deepEqual(back, presets.final); assert.equal(presetIn(plan(back), back), 'final'); assert.ok(isStandardMesh(plan(back)));
  assert.equal(choiceOf(plan({ ...quick, n_angles: 60 })), null); assert.ok(isStandardMesh(plan({ ...quick, n_angles: 60 })));
  const mesh = read('../../mesh/Mesh3DPage.tsx'); for (const k of MESH_KEYS) assert.ok(mesh.includes(`'${k}'`), k);
});
