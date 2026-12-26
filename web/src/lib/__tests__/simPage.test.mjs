import test from 'node:test'; import assert from 'node:assert/strict'; import { readFileSync } from 'node:fs';
import { GROUP_KEYS, HEAD_IDS, groupOf, lossBars, rippleNotFinal, roughTime, runPreset, runTime, splitTiles } from '../simPage.ts';
const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');
const tile = (id, value = 1) => ({ id, unit: 'W', d: 0, value });

test('eight figures first, every other one in exactly one group, none lost', () => {
  const ids = [...new Set([...read('lib/emResultTiles.ts').matchAll(/tile\(\{ id: '(\w+)'/g)].map((m) => m[1])), 'part0', 'part1', 'somethingNew'];
  assert.ok(ids.length > 40);
  const { heads, groups } = splitTiles([ids.map((i) => tile(i))]);
  assert.deepEqual(heads.map((h) => h.id), [...HEAD_IDS]);
  const rest = groups.flatMap((g) => g.tiles.map((t) => t.id));
  assert.deepEqual([...HEAD_IDS, ...rest].sort(), [...ids].sort());
  assert.deepEqual(groups.find((g) => g.key === 'other').tiles.map((t) => t.id), ['somethingNew'], 'a new figure needs a group in lib/simPage.ts');
  assert.equal(groupOf('part7'), 'masses');
});

test('a figure the run lacks leaves no empty head and no empty group', () => {
  const { heads, groups } = splitTiles([[tile('torque'), tile('ironLoss')]]);
  assert.deepEqual([heads.map((h) => h.id), groups.map((g) => g.key)], [['torque'], ['losses']]);
});

test('the preset of a run is named by its steps and gap rows; below 96 steps the ripple is not final', () => {
  assert.equal(runPreset(48, 1), 'optimization'); assert.equal(runPreset(96, 2), 'simulation'); assert.equal(runPreset(108, 2), 'simulation');
  assert.equal(runPreset(96, 1), 'custom'); assert.equal(runPreset(48, 2), 'custom'); assert.equal(runPreset(48, null), null); assert.equal(runPreset(undefined, 1), null);
  assert.deepEqual([48, 95, 96, null, undefined].map(rippleNotFinal), [true, true, false, false, false]);
});

test('time before a run: seconds, minutes, hours; nothing invented without a measured rate', () => {
  assert.equal(roughTime(0), null); assert.equal(roughTime(NaN), null);
  assert.deepEqual([roughTime(40), roughTime(600), roughTime(9000)], [{ n: 40, unit: 's' }, { n: 10, unit: 'min' }, { n: 2.5, unit: 'h' }]);
});

test('loss bars: the largest first, unknown and zero terms left out', () => {
  assert.deepEqual(lossBars([tile('ironLoss', 4), tile('copperLoss', 27), tile('shaftLoss', 0), tile('bearings', null), tile('statorHeat', 31)]).map((b) => [b.key, b.w]), [['copper', 27], ['iron', 4]]);
});

test('the hour for a run of today, the date for an older one', () => {
  const now = new Date(2026, 4, 3, 20, 0), at = (...a) => new Date(...a).toISOString();
  assert.equal(runTime(at(2026, 4, 3, 18, 24), 'en-GB', (t) => `today ${t}`, now), 'today 18:24');
  assert.match(runTime(at(2026, 3, 30, 9, 5), 'en-GB', (t) => t, now), /30 Apr 09:05/); assert.equal(runTime('?', 'en', (t) => t, now), '');
});

test('both languages hold every text of the page, and the page asks for nothing else', () => {
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? flat(v, `${p}${k}.`) : [`${p}${k}`]));
  const [en, zh] = ['en', 'zh-CN'].map((l) => JSON.parse(read(`locales/${l}/simulation.json`)).page);
  assert.deepEqual(flat(en).sort(), flat(zh).sort());
  for (const g of GROUP_KEYS) assert.ok(en.groups[g], g);
  for (const h of HEAD_IDS) assert.ok(en.heads[h], h);
  const src = ['SimulationPanel', 'PresetSwitch', 'PhysicsDashboard', 'SummaryTable', 'TransientCharts', 'PlotCard', 'ResultGroups', 'FemFieldChart', '../common/HistoryPopover'].map((f) => read(`components/simulation/${f}.tsx`)).join('\n');
  const used = new Set([...src.matchAll(/'page\.([\w.]+)'/g)].map((m) => m[1])), known = new Set(flat(en));
  assert.deepEqual([...used].filter((k) => !known.has(k)), []);
  assert.deepEqual([...known].filter((k) => !used.has(k) && !/^(groups|heads|loss|preset|about)\./.test(k)), []);
});

test('the page keeps every warning of the old one', () => {
  assert.match(read('components/simulation/SimulationPanel.tsx'), /<PresetSwitch [^\n]*\/>\s*\{fieldJobs > 0 && \(/);   // the estimate is too short while field solves run beside it
  const st = read('components/simulation/SummaryTable.tsx'), tc = read('components/simulation/TransientCharts.tsx');
  const head = st.slice(st.indexOf('if (page) {'), st.indexOf('<Paper', st.indexOf('if (page) {')));
  for (const piece of ['{k3d != null && threeD}', '{meshNotes}', '{rippleMarks}', '{warnings}', '{coupledRows}', '{charging}']) assert.ok(head.includes(piece), piece);
  const page = tc.slice(tc.indexOf('if (page) return ('));
  for (const piece of ['{staleMark}', '{runNotes}', '{errorLine}']) assert.ok(page.indexOf(piece) > 0, piece);
  assert.ok(page.includes('createPortal(lossPlot, lossSlot)'), 'the loss curve stands in the Losses card');
  for (const c of ['torqueHarm', 'currents', 'phaseV', 'phaseVHarm', 'lineVHarm', 'excitation', 'carrier', 'dcLink', 'dcVolt']) assert.ok(page.includes(`{charts.${c}}`), c);
});

test('what must stay usable stays usable', () => {
  const st = read('components/simulation/SummaryTable.tsx'), pd = read('components/simulation/PhysicsDashboard.tsx'), ff = read('components/simulation/FemFieldChart.tsx');
  assert.ok(st.includes('<Box data-keep ref={historyRef}'), 'History works while the figures of another machine are dimmed');
  assert.ok(pd.includes('off={summaryStale}') && !pd.includes("display: 'contents'"));
  const stored = ff.slice(ff.indexOf('{showStored && !hideRefresh'), ff.indexOf('{!showStored && <FieldViewer'));
  assert.ok(stored.includes('{extraAction}'), 'the turning rotor opens beside a stored map too');
  assert.match(ff, /diagTip = \[\.\.\.diag\.map\(d => .*d\.tip/);
});

test('the title of the field names the quantity and its unit, not the tool', () => {
  const ff = read('components/simulation/FemFieldChart.tsx');
  assert.ok(!/scikit/i.test(ff) && ff.includes("tx('field.az')"));
  assert.ok(read('modules/viewer3d/internal/FieldMapViewer.tsx').includes('{out?.unit ? `, ${out.unit}` : \'\'}'));
  for (const g of ['field', 'compareAdd', 'frames']) {
    const [en, zh] = ['en', 'zh-CN'].map((l) => JSON.parse(read(`locales/${l}/simulation.json`))[g]);
    assert.deepEqual(Object.keys(en), Object.keys(zh)); assert.ok(Object.entries(en).every(([k, v]) => v !== zh[k]), g);
  }
});
