// Rules of the page "Flow and heat (CFD)" (flowModel.ts): what is opened, what is compared, which rows a table has.  All numbers are made up.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

let M = null;
try { M = await import('../flowModel.ts'); } catch { /* old Node */ }
const t = M ? test : test.skip;
const today = (o = {}) => ({ rpm: 3000, current_a: 20, torque_nm: 1, loss_w: 60, air_speed_ms: 10, air_temp_c: 25,
  losses: [{ part: 'copper', watts: 40, source: 'em' }, { part: 'sheet', watts: 15, source: 'em' }, { part: 'magnets', watts: 3, source: 'em' }, { part: 'air_friction', watts: 1, source: 'formula' }, { part: 'bearings', watts: 1, source: 'formula' }],
  temperatures: [{ part: 'magnet', max_c: 90, mean_c: null }, { part: 'winding', max_c: 130, mean_c: 120 }], ...o });
const row = (id, verdict, duty) => ({ id, verdict, duty });

t('opened: the one asked for, else the newest that passed at this duty, else the newest that passed, else the newest', () => {
  const rows = [row('a', 'failed', 'peak'), row('b', 'passed', 'cruise'), row('c', 'passed', 'peak')];
  assert.equal(M.pick(rows, 'a', 'peak'), 'a'); assert.equal(M.pick(rows, 'gone', 'peak'), 'c'); assert.equal(M.pick(rows, null, 'other'), 'b');
  assert.equal(M.pick([rows[0]], null, 'peak'), 'a'); assert.equal(M.pick([], 'a', 'peak'), null);
});

t('opened: a preview and a motor nobody compared stand behind a result, and before a run without one', () => {
  const rows = [row('p', 'preview', 'peak'), row('u', 'unproved', 'peak'), row('g', 'passed', 'peak'), row('x', 'failed', 'cruise'), row('q', 'preview', 'cruise'), row('h', 'passed', 'other')];
  assert.equal(M.pick(rows, null, 'peak'), 'g'); assert.equal(M.pick(rows.slice(0, 2), null, 'peak'), 'u'); assert.equal(M.pick(rows, null, 'cruise'), 'q');
  assert.equal(M.pick(rows, null, 'none'), 'g'); assert.equal(M.pick([rows[3], rows[0]], null, 'none'), 'p');
});

t('the curve of the run itself: lines of one unit, nothing when the solver wrote none or the server withheld it', () => {
  const line = (label, unit = 'W/K') => ({ label, unit, x: [0, 1], y: [2, 3] }), x = { label: 'Turns of the rotor', unit: '' };
  const s = M.settling({ run: { history: { x, lines: [line('heat from the surfaces'), line('torque', 'N m')] } } });
  assert.deepEqual([s.y.unit, s.x, s.lines.map((l) => l.label)], ['W/K', x, ['heat from the surfaces']]);
  for (const run of [null, undefined, {}, { history: null }, { history: { x, lines: [] } }]) assert.equal(M.settling({ run }), null);
});

t('only settings that differ from the duty travel to the server', () => {
  const base = { case: 'gap', air_speed_ms: 10, air_temp_c: 25, rpm: 3000, fineness: 'medium', coupled: true };
  assert.deepEqual(M.changed({ ...base }, base), {});
  assert.deepEqual(M.changed({ ...base, rpm: 3500, coupled: false }, base), { rpm: 3500, coupled: false });
});

t('a result of an earlier point is recognised by its settings, or by its inputs when it does not carry them', () => {
  assert.deepEqual(M.pointChanges({ settings: { rpm: 3000, air_temp_c: 25, air_speed_ms: 10 }, inputs: [] }, today()), []);
  assert.deepEqual(M.pointChanges({ settings: null, inputs: [{ name: 'Speed', value: 2800, basis: 'given' }, { name: 'Air coming in', value: 25.2, basis: 'given' }] }, today()), [{ key: 'rpm', then: 2800, now: 3000 }]);
  assert.deepEqual(M.pointChanges({ settings: { air_speed_ms: 18 }, inputs: [] }, today()).map((c) => c.key), ['air_speed_ms']);
  assert.deepEqual(M.pointChanges({ settings: { rpm: 1 }, inputs: [] }, null), []);
});

t('temperatures: the highest and the mean of a part are two rows; the difference is against the formulas at the same losses, never against what the application stored another day', () => {
  const run = [{ part: 'winding', mean_c: 110, max_c: 118 }, { part: 'magnet', mean_c: 70, max_c: null }, { part: 'housing', mean_c: null, max_c: 55 }], bare = { less: null, more: null }, none = { formulas: null, diff: null };
  assert.deepEqual(M.temperatureRows(run, { winding: 126, magnet: 95 }, today()), [
    { part: 'winding', is: 'max', flow: 118, ...bare, ...none, stored: 130 }, { part: 'winding', is: 'mean', flow: 110, ...bare, formulas: 126, diff: -16, stored: 120 },      // the formulas give a mean: the hottest place gets no difference
    { part: 'magnet', is: 'max', flow: null, ...bare, ...none, stored: 90 }, { part: 'magnet', is: 'mean', flow: 70, ...bare, formulas: 95, diff: -25, stored: null },      // the run has a mean, the application only the highest
    { part: 'housing', is: 'max', flow: 55, ...bare, ...none, stored: null }]);
  assert.ok(M.temperatureRows(run, {}, today()).every((r) => r.diff === null && r.formulas === null));      // the stored values alone give no difference
  const own = M.temperatureRows([{ part: 'winding', mean_c: 110, max_c: 118, formulas_mean_c: 127, formulas_max_c: 133 }], { winding: 126 }, today()).filter((r) => r.part === 'winding');
  assert.deepEqual(own.map((r) => [r.is, r.formulas, r.diff]), [['max', 133, -15], ['mean', 127, -17]]);      // a result that names them for every part: its own numbers count, highest beside highest
  assert.deepEqual(M.temperatureRows([], { winding: 126 }, today()).map((r) => [r.part, r.is, r.formulas, r.stored]), [['winding', 'max', null, 130], ['magnet', 'max', null, 90]]);      // nothing calculated: one row a part
  assert.deepEqual(M.temperatureRows([], {}, null), []);
});

t('the comparison is told once: its temperatures in their table, the rest in its own card', () => {
  const line = (name, unit, calculated, app_estimate) => ({ name, unit, calculated, app_estimate }), c = { title: '', rows: [line('Winding, mean', 'C', 110, 126), line('Magnets, mean', 'C', 70, 95), line('Heat taken by the air', 'W', 20, 8)] };
  assert.deepEqual(M.byFormulas(c).at, { winding: 126, magnet: 95 });
  assert.deepEqual(M.byFormulas(c).rest.map((x) => x.name), ['Heat taken by the air']);
  assert.deepEqual(M.byFormulas({ title: '', rows: [line('Winding, mean', 'C', 110, null)] }), { at: {}, rest: [line('Winding, mean', 'C', 110, null)] });      // without a number of the formulas the line stays where it was
  assert.deepEqual(M.byFormulas(null), { at: {}, rest: [] });
});

t('the day of a stored value stands in the head of its column, with the year only when it is another one', () => {
  const now = new Date('2026-12-27T10:00:00');
  assert.equal(M.day('2026-11-24T22:44:00', 'en', now), 'Nov 24');
  assert.equal(M.day('2025-11-24T22:44:00', 'en', now), 'Nov 24, 2025');
  assert.equal(M.day('2026-11-24T22:44:00', 'zh-CN', now), '11月24日');
  for (const bad of [null, undefined, '', 'some day']) assert.equal(M.day(bad, 'en', now), null);
});

t('a range belongs to the number it was calculated for: the hottest place does not borrow that of the mean', () => {
  const run = { part: 'winding', mean_c: 110, max_c: 118, low_c: 106, high_c: 117 }, show = (o) => M.temperatureRows([{ ...run, ...o }], {}, today()).filter((w) => w.flow !== null).map((w) => [w.flow, w.is, w.less, w.more]);
  assert.deepEqual(show({}), [[118, 'max', null, null], [110, 'mean', 4, 7]]);
  assert.deepEqual(show({ max_low_c: 115, max_high_c: 127 }), [[118, 'max', 3, 9], [110, 'mean', 4, 7]]);
  assert.deepEqual(show({ max_c: null }), [[110, 'mean', 4, 7]]);
});

t('between two meshes: what the answer moves by, and nothing more', () => {
  const study = (...levels) => ({ quantity: '', unit: 'W', unc_pct: 6, levels: levels.map(([cells, value]) => ({ cells, value })) });
  assert.equal(M.meshStep(study([3000, 12.5], [1000, 12.25])), 2); assert.equal(M.meshStep(study([1000, 10], [3000, 12], [9000, 12.5])), 4);
  assert.equal(M.meshStep(study([1000, 10])), null); assert.equal(M.meshStep(null), null);
});

t('losses: a run of the flow alone stands beside the list of the application, a coupled run brings the whole list, none counted twice', () => {
  const own = { id: 'gap_air', label: 'Air friction', part: 'air', watts: 2, basis: 'calculated', source: '', where: 'air', counted: false }, sum = (rows) => rows.reduce((n, r) => n + (r.counted ? r.watts : 0), 0);
  const alone = M.lossRows([own], today());
  assert.deepEqual(alone.map((r) => [r.part, r.watts, r.source, r.counted]), [['copper', 40, 'em', true], ['sheet', 15, 'em', true], ['magnets', 3, 'em', true], ['air_friction', 1, 'formula', true], ['bearings', 1, 'formula', true], ['air', 2, 'flow', false]]);
  assert.equal(sum(alone), 60);
  const line = (id, part, watts, source) => ({ id, label: id, part, watts, basis: 'app_estimate', source, where: 'solid', counted: true });
  const both = M.lossRows([line('copper_dc', 'winding', 42, 'em'), line('iron', 'stator', 14, 'em'), line('gap', 'air', 1.5, 'app'), own, { ...line('extra', 'stator', 5, 'bench'), basis: 'measured' }], today());
  assert.deepEqual(both.map((r) => [r.part, r.source, r.counted]), [['winding', 'em', true], ['stator', 'em', true], ['air', 'formula', true], ['stator', 'measured', true], ['air', 'flow', false]]);
  assert.equal(sum(both), 62.5);               // and not the 60 W of the application on top
  assert.equal(M.lossRows([{ id: 'x', label: 'x', part: 'sheet', watts: null, basis: 'assumed' }], null)[0].source, 'assumed');
});

t('rounds: known columns in their order, unknown ones behind, empty ones left out', () => {
  assert.deepEqual(M.passColumns([{ n: 1, winding_c: 100, extra: 3, loss_w: 50, magnet_c: null }, { n: 2, winding_c: 104, loss_w: 52, change_k: 4 }]), ['n', 'loss_w', 'winding_c', 'change_k', 'extra']);
});

t('cuts: planes, travel and what the memory may hold', () => {
  const s = { id: 's1', kind: 'free', pos: 3, turn: 90, tilt: 0, on: true, away: false }, p = M.planeOf(s);
  assert.ok(Math.abs(p.n[0]) < 1e-12 && Math.abs(p.n[1] - 1) < 1e-12); assert.equal(p.d, 3);
  assert.deepEqual(M.travel('z', { r: 20, z0: 0, z1: 12 }), [0, 12]); assert.deepEqual(M.travel('x', { r: 20, z0: 0, z1: 12 }), [-20, 20]);
  assert.deepEqual(M.readSections([s]), [s]); assert.equal(M.readSections([{ ...s, pos: 'x' }]), null); assert.equal(M.readSections('x'), null);
});

t('numbers for people', () => {
  assert.deepEqual([M.fmt(15.8005), M.fmt(13196), M.fmt(0), M.fmt(null), M.fmt(0.02977), M.fmt(-4.55), M.fmt(1.4e-14), M.fmt(1.9e-5)], ['15.8', '13196', '0', '–', '0.0298', '-4.55', '0', '1.9e-5']);
  assert.deepEqual([M.unitText('W/m2'), M.unitText('W/(m2 K)'), M.unitText('C')], ['W/m²', 'W/(m²·K)', '°C']);
  assert.deepEqual([M.span(40), M.span(600), M.span(7200)], [{ unit: 's', value: '40' }, { unit: 'min', value: '10' }, { unit: 'h', value: '2.0' }]);
  assert.equal(M.typed(' 12,5 '), 12.5); assert.equal(M.typed('fast'), 'fast');
});

t('colours: a quantity with a sign keeps its middle, one name with two meanings carries both', () => {
  assert.deepEqual(M.colourRange([2, 19], { scale: 'sequential' }), [2, 19]);
  assert.deepEqual(M.colourRange([-3, 12], { scale: 'diverging' }), [-12, 12]);
  assert.deepEqual(M.colourRange([20, 90], { scale: 'diverging', mid: 40 }), [-10, 90]);
  assert.deepEqual(M.colourRange([0, 0], { scale: 'diverging' }), [-1, 1]);
  const f = (key, label, min, max) => ({ key, label, unit: 'C', scale: 'sequential', min, max }), v = (...fields) => ({ id: 'x', title: '', fields, files: [] });
  assert.deepEqual(M.fieldsOf([v(f('temperature', 'Air', 20, 90)), v(f('temperature', 'Part', 25, 120)), v(f('temperature', 'Air', 10, 50))]).map((x) => [x.label, x.min, x.max]), [['Air / Part', 10, 120]]);
});

t('a line of the solver: the words are looked up, the numbers stay', () => {
  assert.deepEqual(M.spoken('Mesh 1 of 2: 0.34 of 2.40 turns'), { key: 'mesh_n_of_n_n_of_n_turns', numbers: ['1', '2', '0.34', '2.40'] });
  assert.equal(M.spoken('8560 / 26032 / 71000 cells').numbers[0], '8560 / 26032 / 71000');
  for (const lang of ['en', 'zh-CN']) {
    const line = JSON.parse(readFileSync(new URL(`../../../locales/${lang}/flow.json`, import.meta.url), 'utf8')).line;
    for (const [text, n] of [['Waiting for a free place on the server', 0], ['Mesh 1 of 3: building the mesh', 2], ['Mesh 2 of 3: 0.34 of 2.40 turns, longer because the heat still moved', 4], ['Losses and temperatures from the cold motor, round 3: winding 138.1 C', 2],
      ['8560 / 26032 cells; first cell centre at y+ 0.69 on the faces at the gap, 2.06 on the sides of slots and recesses, 4.8 at most', 4], ['last 0.23 of 0.45 turns', 2], ['last 0.23 of 0.45 turns, over time', 2], ['Settings of this run', 0],
      ['largest Courant number 8; friction crossed the thinnest cell (0.0141 mm) 0.6 times in the longest step', 3], ['The solver was renewed after this order was given: order it again.', 0],
      ['not the result of this order: it was calculated with another version of the solver', 0], ['not the result of this order: its slots, poles or length are not those of the motor', 0],
      ['The programs on the server were renewed while this order was calculated: order it again.', 0], ['The flow became unstable and gave no numbers.', 0],
      ['The flow became unstable and gave no numbers: a motor of this shape cannot be calculated yet.', 0], ['winding and magnets, the larger one; worst of all starts', 0], ['a mesh was built from other lines', 0], ['the order of this run cannot be read, it has 17 MB and at most 16 are read', 2], ['the order of this run cannot be read, its file is damaged or gone', 0],
      ['the order of this run cannot be read, it has 17 MB and at most 16 are read; the result that came back is kept and not taken over', 2], ['the order of this run cannot be read, its file is damaged or gone; the result that came back is kept and not taken over', 0],
      ['counted again from its parts, the file says otherwise', 0], ['left out; so much if every surface were black', 0], ['The rotor has to turn: 50 rpm is not calculated, the checked cases begin at 100 rpm.', 2]]) {
      const { key, numbers } = M.spoken(text);
      assert.equal(numbers.length, n); assert.ok(line[key], `${lang}: ${key}`);
      for (const [i, x] of ['{a}', '{b}', '{c}', '{d}'].entries()) assert.equal(line[key].includes(x), i < n, `${lang}: ${key} ${x}`);
    }
  }
});

t('a note of several pieces and names of parts: put together, never half a translation', () => {
  const words = (lang) => {
    const { line, name } = JSON.parse(readFileSync(new URL(`../../../locales/${lang}/flow.json`, import.meta.url), 'utf8'));
    return { line: (key, numbers) => line[key]?.replace(/\{([a-f])\}/g, (_, x) => numbers['abcdef'.indexOf(x)]), name: (text) => name[M.slug(text)] };
  };
  const en = words('en'), zh = words('zh-CN');
  assert.equal(M.sentence('at the temperatures of the parts; with one group of parts warm alone the largest difference is -25.9 % (Rotor); worst of 2 meshes', en),
    'At the temperatures of the parts. With one group of parts warm alone the largest difference is \u221225.9 % (Rotor). The worst of 2 meshes counts.');
  assert.equal(M.sentence('Front holder: 2.1 % of its heat is missing in the balance; Rotor: the heat swung by 9 % in the averaging of the flow', en),
    'Front holder: 2.1 % of its heat is missing in the balance. Rotor: the heat swung by 9 % in the averaging of the flow.');
  assert.equal(M.sentence('Rotor: something that nobody has words for; worst of 2 meshes', en), undefined);
  assert.equal(M.sentence('worst of 2 meshes; something that nobody has words for', zh), undefined);
  assert.equal(M.sentence('Nobody: 2.1 % of its heat is missing in the balance', en), undefined);
  assert.equal(M.sentence('Across, back end turns (z -37.5 mm)', en), 'Across, back end turns (z \u221237.5 mm)');
  const parts = ['Winding', 'Stator iron', 'Front holder', 'Back holder', 'Circuit board', 'Rotor', 'Ring in the air gap'];
  for (const [lang, w] of [['en', en], ['zh-CN', zh]]) {
    for (const text of ['only 62 % of the planned steps were calculated', 'the temperatures were not solved to the end on the finished flow', 'the heat still moves by 0.5 % a round', ...parts.map((p) => `${p}: 2.1 % of its heat is missing in the balance`),
      ...parts.map((p) => `${p}: the heat swung by 9 % in the averaging of the flow`), ...parts.map((p) => `with one group of parts warm alone the largest difference is -25.9 % (${p})`),
      'at least 90 %; the rest is calculated with the wall law, mean y+ there 7; worst of 2 meshes', 'inside 159 mm radius; the whole disc: +3.4 %; worst of 2 meshes', 'worst of its meshes; the heat goes with the stream to the power 0.6',
      'one mesh only: nobody can say what it is worth', 'three times the change between the two meshes; 15 % of the heat goes this way', 'from three meshes, observed order 1.8; they take 15 % of the heat',
      'three times the change between the meshes (no clean order); 15 % of the heat goes this way', 'whole motor, at these temperatures of its parts, which are inputs', 'losses and temperatures in one loop, 4 rounds; range: from the plus-minus of the flow, losses held',
      'losses and temperatures in one loop, 4 rounds; a quick look with 48 time steps a period, not a final point; range: from the plus-minus of the flow, losses held',
      'as much as a head of 89 Pa (13.8 m/s) pushes through; it enters 40 K warmer than it came to the motor']) {
      const s = M.sentence(text, w);
      assert.ok(s, `${lang}: ${text}`);
      assert.ok(!/undefined|\{/.test(s), `${lang}: ${s}`);
      if (lang === 'zh-CN') assert.match(s, /[\u4e00-\u9fff]/);
      for (const n of text.match(/\d+(?:\.\d+)?/g) ?? []) assert.ok(s.includes(n), `${lang}: ${n} is lost in ${s}`);
    }
  }
});

t('since when an order waits: the hour of today, the date of another day', () => {
  const now = new Date(2026, 11, 27, 12, 0), at = (...x) => new Date(2026, 11, ...x).getTime() / 1000;
  assert.equal(M.hour(at(27, 9, 5), 'en', now), '09:05');
  assert.equal(M.hour(at(27, 21, 5), 'zh-CN', new Date(2026, 11, 27, 22, 0)), '21:05');
  assert.match(M.hour(at(26, 23, 5), 'en', now), /Dec 26/);
  assert.equal(M.hour(null, 'en', now), '\u2013');
});

t('a moment is read from a text and from the clock of the server in seconds', () => {
  assert.equal(M.when(Date.UTC(2026, 11, 26, 17, 8) / 1000, 'en'), M.when('2026-12-26T17:08:00Z', 'en'));
  assert.match(M.when(Date.UTC(2026, 11, 26, 12, 0) / 1000, 'en'), /Dec 26/);
  assert.equal(M.when(null, 'en'), '\u2013');
});

t("what turns in the application's motor stays out of the picture of a gap: the calculated rotor stands there", () => {
  const keys = ['stator_core', 'rotor_core', 'magnet_0', 'magnet_13', 'coil_0', 'shaft', 'sleeve', 'slot_insulation'];
  assert.deepEqual(keys.filter((k) => !M.turning(k)), ['stator_core', 'coil_0', 'slot_insulation']);
});

t('radii and heights of points, stored flat or one by one', () => {
  assert.deepEqual(M.extentOf([[[3, 4, 1], [0, 10, 7]]]), { r0: 5, r1: 10, z0: 1, z1: 7 });
  assert.deepEqual(M.extentOf([Float32Array.from([3, 4, 1, 0, 10, 7]), [6, 8, -2]]), { r0: 5, r1: 10, z0: -2, z1: 7 });
  assert.equal(M.extentOf([]), null);
});
