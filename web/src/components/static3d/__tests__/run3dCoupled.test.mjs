import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { bearingRingRows, coupledBearingRings, coupledProgress, coupledResult, coupledResultRows, clean3dSettings, editablePlan, heatingMode, inheritedThermalFacts, problemText, requestSettings, COUPLED_LOSS_KEYS } from '../run3dModel.ts';

const read = (p) => JSON.parse(fs.readFileSync(new URL(p, import.meta.url), 'utf8'));
const EN = read('../../../locales/en/field3d.json');
const ZH = read('../../../locales/zh-CN/field3d.json');

test('bearing rings keep both ends and finite ring values without inventing optional temperatures', () => {
  const rows = bearingRingRows([{ end: 'A', card: 'Synthetic Bearing A', inner_ring_C: 90, outer_ring_C: 65, balls_C: 80 },
    { end: 'B', card: 'Synthetic Bearing B', inner_ring_C: 60, outer_ring_C: 80.1 }]);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0], { end: 'A', card: 'Synthetic Bearing A', inner_ring_C: 90, outer_ring_C: 65, balls_C: 80, holder_C: null, shaft_seat_C: null, difference_K: 25 });
  assert.equal(rows[1].difference_K, 20.1);
  assert.equal(rows[1].balls_C, null);
  assert.equal(bearingRingRows([{ end: 'A', inner_ring_C: 80.005, outer_ring_C: 60, difference_K: 20 }])[0].difference_K, 20);
  for (const raw of [null, undefined, {}, []]) assert.deepEqual(bearingRingRows(raw), []);
  assert.deepEqual(bearingRingRows([{ end: 'A', inner_ring_C: Infinity, outer_ring_C: 20 }, { end: 'B', inner_ring_C: 20, outer_ring_C: NaN }, { end: 'A', inner_ring_C: true, outer_ring_C: 20 }]), []);
  assert.deepEqual(bearingRingRows([{ end: 'A', inner_ring_C: 1e308, outer_ring_C: -1e308 }]), []);
});

test('coupled ring rows use the final summary and can read an older final map', () => {
  const row = { end: 'A', card: 'Synthetic Bearing A', inner_ring_C: 90, outer_ring_C: 65 };
  assert.equal(coupledBearingRings({ solve_type: 'coupled', thermal: { bearing_rings: [row] } })[0].difference_K, 25);
  const old = { solve_type: 'coupled', thermal: { field: { cooling: { bearing_node: { ends: [
    { end: 'B', card: 'Synthetic Bearing B', inner_ring_c: 80, outer_ring_c: 60, shaft_seat_mean_c: 75 },
  ] } } } } };
  assert.equal(coupledBearingRings(old)[0].difference_K, 20);
  assert.equal(coupledBearingRings(old)[0].shaft_seat_C, 75);
  assert.deepEqual(coupledBearingRings({ solve_type: 'coupled', thermal: {} }), []);
  assert.deepEqual(coupledBearingRings({ ...old, solve_type: 'period' }), []);
  assert.deepEqual(coupledBearingRings({ ...old, thermal: { ...old.thermal, bearing_rings: [] } }), []);
});

test('heating request preserves ordinary settings and takes thermal state only for coupled mode', () => {
  const normal = { solve_type: 'period', n_angles: 96, tol: 0.001, h_gap_mm: 0.2 };
  const thermal = { coolMode: 'air', airSpeed: '4', ambientT: '25', frame: 'open' };
  const coupled = requestSettings({ ...normal, heating: 'continuous' }, normal, thermal);
  assert.equal(coupled.solve_type, 'coupled');
  assert.equal(coupled.n_angles, 48);
  assert.deepEqual(coupled.coupled, { solve_to: 'continuous', thermal_settings: thermal });
  assert.equal(coupled.tol, normal.tol);
  assert.deepEqual(clean3dSettings({ ...normal, heating: 'continuous', coupled: { limits: { winding_continuous_c: 100 }, thermal_settings: thermal } }), normal);
  assert.deepEqual(requestSettings({ ...normal, heating: 'off' }, normal, thermal), normal);
  assert.equal(heatingMode('invalid'), 'off');
});

test('all heating modes preserve ordinary controls and discard stale thermal snapshots', () => {
  const normal = Object.freeze({ solve_type: 'static', n_angles: 1, h_gap_mm: 0.3 });
  for (const mode of ['steady', 'continuous']) {
    const raw = { ...normal, heating: mode, coupled: { limits: { magnet_c: 250 }, thermal_settings: { ambientT: '99' } } };
    const thermal = { ambientT: '0', airSpeed: '0', frame: 'open', coolMode: 'air' };
    const out = requestSettings(raw, normal, thermal);
    assert.deepEqual(out, { ...normal, solve_type: 'coupled', n_angles: 48, coupled: { solve_to: mode, thermal_settings: thermal } });
    assert.equal(raw.coupled.thermal_settings.ambientT, '99');
    thermal.ambientT = '20';
    assert.equal(out.coupled.thermal_settings.ambientT, '0', 'request owns its snapshot');
    assert.equal(requestSettings(raw, normal, thermal).coupled.thermal_settings.ambientT, '20');
    assert.deepEqual(requestSettings(raw, normal, null).coupled, { solve_to: mode }, 'null lets server resolve the same saved 2-D cooling');
    assert.deepEqual(requestSettings({ ...raw, heating: 'off' }, normal, thermal), normal);
  }
  assert.deepEqual(requestSettings(null, normal, null), normal);
});

test('resolved plans expose inherited facts without overwriting ordinary settings or remembering limits', () => {
  const quick = { solve_type: 'period', n_angles: 48, h_gap_mm: 0.3 }, final = { ...quick, n_angles: 96 };
  const coupled = { solve_to: 'steady', thermal_settings: { ambientT: '20' }, limits: { winding_peak_c: 180 } };
  const plan = { presets: { quick, final }, settings: { ...quick, solve_type: 'coupled', coupled } };
  const own = { ...final, solve_type: 'static', n_angles: 1 };
  for (const mode of ['steady', 'continuous']) {
    const shown = editablePlan(plan, 'final', own, mode);
    assert.deepEqual(shown.settings, own);
    assert.deepEqual(shown.coupledCooling, coupled.thermal_settings);
    assert.deepEqual(shown.coupledLimits, coupled.limits);
    assert.ok(!('coupled' in shown.settings));
    assert.deepEqual(editablePlan(plan, 'final', null, mode).settings, final);
  }
  assert.deepEqual(editablePlan({ ...plan, settings: own }, 'final', own, 'off').settings, own);
  assert.equal(plan.settings.solve_type, 'coupled', 'do not mutate the server response');
});

test('inherited cooling facts preserve zero and never manufacture limits or propeller speed', () => {
  const facts = (p) => Object.fromEntries(inheritedThermalFacts(p).map((r) => [r.key, r]));
  const p = { coupledCooling: { coolMode: 'air', frame: 'open', ambientT: '0', airSpeed: 0 }, coupledLimits: { winding_continuous_c: 0, winding_peak_c: Infinity, magnet_c: '150' } };
  const f = facts(p);
  assert.equal(f.airSpeed.value, 0); assert.equal(f.airSpeed.unit, 'm/s');
  assert.equal(f.ambient.value, 0); assert.equal(f.ambient.unit, '°C');
  assert.equal(f.windingLimit.value, 0); assert.equal(f.windingPeakLimit.value, null); assert.equal(f.magnetLimit.value, null);
  assert.equal(facts({ coupledCooling: { ambientT: '', airSpeed: 'n/a' } }).ambient.value, null);
  assert.equal(facts({ coupledCooling: { airSpeed: '99', airSpeedSource: 'propeller' } }).airSpeed.value, 'propeller');
  for (const row of Object.values(facts({}))) assert.equal(row.value, null);
});

test('missing historical results never reuse input temperatures or continuous-rating proposals', () => {
  const run = { solve_type: 'coupled', inputs: { current_A_rms: 20, coil_temp_c: 70, magnet_temp_c: 60, bearing_temp_c: 50 }, thermal: { temperatures_C: { winding: 99 }, continuous_rating: { current_A_rms: 88 }, passes: 4 } };
  const c = coupledResult(run);
  assert.deepEqual([c.current_A, c.winding_C, c.magnet_C, c.bearing_C], [null, null, null, null]);
  assert.equal(c.passes, 4);
  assert.ok(coupledResultRows(run).every((r) => r.result === null));
  assert.equal(coupledResultRows(run)[0].unit, 'A rms');
  assert.ok(Object.values(c.losses_W).every((v) => v === null));
  assert.deepEqual(c.excluded_heat_W, { bearing: null, air: null });
  assert.deepEqual(coupledResultRows(null), []);
});

test('every result and requested numeric field rejects nonnumbers and preserves zero', () => {
  for (const v of [undefined, null, false, true, '', '12', NaN, Infinity, -Infinity, 0, -5, 120]) {
    const expected = typeof v === 'number' && Number.isFinite(v) ? v : null;
    const values = { current_A_rms: v, coil_temp_c: v, magnet_temp_c: v, bearing_temp_c: v };
    const run = { solve_type: 'coupled', inputs: values, solver: { settled: { ...values, passes: v } } };
    const c = coupledResult(run);
    assert.deepEqual([c.current_A, c.winding_C, c.magnet_C, c.bearing_C, c.passes], Array(5).fill(expected));
    assert.ok(coupledResultRows(run).every((r) => r.requested === expected && r.result === expected));
  }
});

test('all named loss and excluded-heat parts survive with missing values explicit', () => {
  const c = coupledResult({ solve_type: 'coupled', thermal: { losses_W: { copper_dc_end: 12, external_added_heat: 9, future_part: null, air: Infinity }, heat_balance: { heat_not_in_the_thermal_model_W: { bearing: 0, air: 3, future_part: 8, invalid: '4' } } } });
  assert.equal(c.losses_W.copper_dc_end, 12); assert.equal(c.losses_W.external_added_heat, 9);
  assert.equal(c.losses_W.future_part, null); assert.equal(c.losses_W.air, null);
  assert.deepEqual(c.excluded_heat_W, { bearing: 0, air: 3, future_part: 8, invalid: null });
});

test('progress can show temperatures without a pass, without substituting missing values', () => {
  assert.deepEqual(coupledProgress({ temperatures_C: { winding: 0, shaft: -10, rotor: '80', magnet: false } }), { pass: null, passes: null, temperatures: [['winding', 0], ['shaft', -10]] });
  assert.deepEqual(coupledProgress({ pass: NaN, passes: Infinity }), { pass: null, passes: null, temperatures: [] });
});

test('server refusal details retain their reason and numbers without incomplete interpolation', () => {
  const t = (key) => { throw Error(`unexpected translation ${key}`); };
  for (const p of [
    { field: 'coupled.limits', code: 'outside', text: 'Winding reached 191 C; limit is 180 C', args: { value: 191 } },
    { field: 'solve_type', code: 'not_delivered', text: 'the prepared source for coupled runs is not installed' },
    { field: 'n_angles', code: 'coupled_angles', text: '48 angles required; got 12' },
    { field: 'thermal', text: 'Heat residual 15 W exceeds 2 W' },
  ]) assert.equal(problemText(t, p), p.text);
});

test('English and Chinese have identical leaf keys and coupled interpolation fields', () => {
  const leaves = (o, prefix = '') => Object.entries(o).flatMap(([k, v]) => typeof v === 'string' ? [[prefix + k, v]] : leaves(v, prefix + k + '.'));
  const en = Object.fromEntries(leaves(EN)), zh = Object.fromEntries(leaves(ZH));
  assert.deepEqual(Object.keys(en).sort(), Object.keys(zh).sort());
  const args = (s) => [...s.matchAll(/\{([A-Za-z_][A-Za-z_0-9]*)[},]/g)].map((m) => m[1]).sort();
  for (const [k, v] of Object.entries(en).filter(([k]) => k.startsWith('coupled.') || k.startsWith('choice.heating'))) {
    assert.ok(v && zh[k], k); assert.deepEqual(args(v), args(zh[k]), k);
  }
});

test('coupled results use frozen requested inputs and only finite settled results', () => {
  const run = { solve_type: 'coupled', inputs: { current_A_rms: 10, coil_temp_c: 50, magnet_temp_c: 45 }, solver: { settled: { current_A_rms: 12, coil_temp_c: 90, magnet_temp_c: NaN, bearing_temp_c: 0, passes: 3 } }, thermal: { losses_W: { copper_dc_slot: 0, strange_new_loss: 5 }, heat_balance: { heat_not_in_the_thermal_model_W: { bearing: 2, air: 0 } } } };
  const c = coupledResult(run);
  assert.equal(c.current_A, 12); assert.equal(c.magnet_C, null); assert.equal(c.bearing_C, 0);
  assert.equal(c.losses_W.copper_dc_slot, 0); assert.equal(c.losses_W.strange_new_loss, 5);
  for (const key of COUPLED_LOSS_KEYS) assert.ok(key in c.losses_W);
  assert.equal(c.losses_W.copper_ac_slot, null);
  assert.deepEqual(c.excluded_heat_W, { bearing: 2, air: 0 });
  assert.deepEqual(coupledResultRows(run).map((r) => [r.key, r.requested, r.result]), [['current', 10, 12], ['winding', 50, 90], ['magnet', 45, null], ['bearing', null, 0]]);
  assert.equal(coupledResult({ ...run, solve_type: 'period' }), null);
  assert.equal(coupledResult({ solve_type: 'coupled', solver: {} }).current_A, null);
});

test('progress keeps finite values and both languages carry the coupled labels', () => {
  assert.deepEqual(coupledProgress({ pass: 2, passes: 8, temperatures_C: { winding: 81, magnet: null, bearing: Infinity } }), { pass: 2, passes: 8, temperatures: [['winding', 81]] });
  for (const loc of [EN, ZH]) {
    assert.deepEqual(Object.keys(loc.choice.heating).sort(), ['continuous', 'off', 'steady']);
    assert.ok(loc.short.coupled && loc.coupled.requested && loc.coupled.result && loc.coupled.temperature.winding);
    assert.ok(loc.stage.pass && loc.stage.thermal);
    for (const key of COUPLED_LOSS_KEYS) assert.ok(loc.coupled.loss[key], key);
  }
});

test('page wiring keeps the 2-D cooling reader, coupled start and original card locations', () => {
  const source = (name) => fs.readFileSync(new URL(name, import.meta.url), 'utf8');
  const api = source('../run3dApi.ts'), page = source('../Run3DPage.tsx'), hook = source('../useRun3DPlan.ts');
  assert.match(api, /import \{ thermalSettings \} from '\.\.\/simulation\/coupledApi'/);
  assert.match(api, /point: pointOf2d\(p\)/);
  assert.match(page, /useRun3DPlan\(true\)/);
  assert.match(page, /startRun\(preset, settings, heating\)/);
  assert.match(hook, /useRun3DPlan\(includeHeating = false\)/, 'Mesh stays ordinary');
  assert.match(page, /gridTemplateAreas: '"field chart" "cuts cuts" "loss spectrum"'/);
  assert.match(page, /<LossCard rows=\{doc.tables.losses\} run=\{doc\}/);
  assert.match(page, /t\(`short\.\$\{r.solve_type\}`/);
});
