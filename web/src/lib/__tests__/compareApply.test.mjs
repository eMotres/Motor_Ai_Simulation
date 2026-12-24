// node --test - loading a Compare row back as the machine on screen (lib/compareApply, ComparePanel).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ASSIGNABLE_PARTS, loadCompareRow, machineOfRow } from '../compareApply.ts';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

// A row as "Add to Compare" stores it: the machine, the operating point, the mesh, every entry of the config's materials.
const ROW = {
  mat_stator_core: 'Steel A', mat_slot: 'copper', mat_air_gap: 'air', mat_in_band: 'air', mat_out_band: 'air',
  mat_rotor_core: 'Steel A', mat_magnet: 'Magnet B', mat_shaft: 'Alu', mat_slot_insulation: 'Paper', mat_wire_insulation: 'Enamel',
  geo_sig: 'air_gap:0.8|stator_diameter:85|stator_outer_notches:0', geo_sig_solved: '',
  I_phase_rms: 120, gamma_deg: 12, rpm: 4000, frequency_hz: 666, coil_temp_c: 110, end_winding_factor: 1.4,
  connection: '2S-2P', star_delta: 'delta', steps_per_period: 96, n_sectors: 2, mesh_size_mm: 1, min_size_mm: 0.3,
  stator_diameter: 85, air_gap: 0.8, wire_width: 3, pocket_width: 7.1, mech_rpm: 9000, therm_ambient_c: 40,
};
// The same machine as the one-click optimiser files it (routes/optimization.py `_auto_compare_point`): its record rides as src_*.
const OPT_ROW = { ...ROW, src: 'auto_optimizer', src_n_evals: 640, src_F_above_baseline: 0.4, src_ripple_max_pct: 5,
  src_baseline_T_em_Nm: 31, src_rejected: 12, src_beats_current_only: true, steps_per_period_requested: 48 };

function deps(over = {}) {
  const log = [];
  const sim = {};
  return {
    log, sim,
    canWrite: true,
    release: async () => { log.push(['release']); },
    writeGeometry: async (g, w) => { log.push(['geometry', g, w]); return { ok: true, refused: [] }; },
    patch: async (path, body) => { log.push(['patch', path, body]); return null; },
    localMaterials: (m) => { log.push(['local', m]); },
    setSim: (k, v) => { sim[k] = v; },
    announce: (event, detail) => { log.push(['event', event, detail]); },
    ...over,
  };
}
const kinds = (log) => log.map((x) => x[0]);
const event = (d, name) => d.log.find((x) => x[0] === 'event' && x[1] === name)?.[2];

test('only dimensions are sent as geometry, for a row of the optimiser too', () => {
  for (const row of [ROW, OPT_ROW]) {
    assert.deepEqual(machineOfRow(row).geometry,
      { stator_diameter: 85, air_gap: 0.8, wire_width: 3, stator_outer_notches: false });
  }
});

test('smooth outer diameter: the flag comes back from the stamp, a notched machine names nothing', () => {
  assert.equal(machineOfRow(ROW).geometry.stator_outer_notches, false);
  assert.ok(!('stator_outer_notches' in machineOfRow({ ...ROW, geo_sig: 'air_gap:0.8|stator_diameter:85' }).geometry));
});

test('materials: only the parts the server assigns, the list is the one of the server', () => {
  assert.deepEqual(Object.keys(machineOfRow(ROW).materials).sort(),
    ['magnet', 'rotor_core', 'shaft', 'slot', 'slot_insulation', 'stator_core', 'wire_insulation']);
  const py = read('../../../../src/motor_ai_sim/api.py');
  const block = py.slice(py.indexOf('_ASSIGNABLE_PARTS = {'), py.indexOf("'sleeve'}") + 10);
  assert.deepEqual([...block.matchAll(/'([a-z_]+)'/g)].map((m) => m[1]).sort(), [...ASSIGNABLE_PARTS].sort());
});

test('the whole row reaches the server and the Simulation tab', async () => {
  const d = deps();
  const r = await loadCompareRow('p', machineOfRow(ROW), d);
  assert.deepEqual(r, { ok: true, incomplete: [], notStored: [] });
  assert.deepEqual(kinds(d.log).slice(0, 2), ['release', 'geometry'], 'the die is released before the geometry is written');
  assert.deepEqual(d.log[1][2], { connection: '2S-2P', phases: 3 });
  const parts = d.log.filter((x) => x[0] === 'patch' && x[1] === '/api/materials').map((x) => x[2].part);
  assert.equal(parts.length, 7);
  assert.ok(parts.includes('magnet') && parts.includes('rotor_core'));
  const cfg = d.log.find((x) => x[1] === '/api/simulation/config')[2];
  assert.deepEqual(cfg, { max_current: 120, phase_offset_deg: 12, rpm: 4000, coil_temp_c: 110,
    connection: '2S-2P', star_delta: 'delta', daxis_deg: '' });
  assert.deepEqual(event(d, 'sim-operating-point'),
    { current: 120, gamma: 12, rpm: 4000, coilTemp: 110, connection: '2S-2P', star_delta: 'delta' });
  assert.deepEqual(d.sim, { current: 120, gamma: 12, rpm: 4000, coilTemp: 110, connection: '2S-2P', starDelta: 'delta',
    daxisDeg: '', magnetTempC: '' });
});

test('a refused geometry: nothing follows it, and the text does not claim a load', async () => {
  const d = deps({ writeGeometry: async () => ({ ok: false, refused: [{ field: 'air_gap', reason: 'out of range' }] }) });
  const r = await loadCompareRow('p', machineOfRow(ROW), d);
  assert.equal(r.ok, false);
  assert.match(r.error, /air_gap: out of range/);
  assert.match(r.error, /not loaded/);
  assert.deepEqual(kinds(d.log), ['release']);
  assert.deepEqual(d.sim, {});
});

test('a refused material: the other parts and the operating point are still written, the refusal is named', async () => {
  const d = deps();
  const patch = d.patch;
  d.patch = async (path, body) => (body.part === 'magnet' ? 'HTTP 400: unknown material' : patch(path, body));
  const r = await loadCompareRow('p', machineOfRow(ROW), d);
  assert.equal(r.ok, true);
  assert.equal(r.incomplete.length, 1);
  assert.match(r.incomplete[0], /magnet = Magnet B .*unknown material/);
  assert.equal(d.log.filter((x) => x[1] === '/api/materials').length, 6);
  assert.ok(d.log.some((x) => x[1] === '/api/simulation/config'));
});

test('a person who may not write the shared machine: his own copy, no request that must be refused', async () => {
  const d = deps({ canWrite: false });
  const r = await loadCompareRow('p', machineOfRow(ROW), d);
  assert.deepEqual(r, { ok: true, incomplete: [], notStored: [] });
  assert.ok(!kinds(d.log).includes('patch'));
  assert.equal(d.log.find((x) => x[0] === 'local')[1].magnet, 'Magnet B');
  assert.equal(event(d, 'sim-operating-point').connection, '2S-2P');
});

test('what an old row never stored is named, not taken over in silence', async () => {
  const d = deps();
  const r = await loadCompareRow('p', machineOfRow({ stator_diameter: 85, I_phase_rms: 100 }), d);
  assert.deepEqual(r.notStored, ['materials', 'winding connection', 'star / delta', 'speed']);
  assert.equal(d.log[1][2], null, 'no connection is invented');
});

test('the run of the row fills what its parameters do not name', () => {
  const m = machineOfRow({ stator_diameter: 85 }, { connection: '4P', star_delta: 'delta', op_mode_requested: 'generator',
    six_phase: { set1_paths: [1, 2], neutrals: 'common' } });
  assert.deepEqual(m.winding, { connection: '4P', phases: 6, set1_paths: '1,2', set_neutrals: 'common' });
  assert.equal(m.starDelta, 'delta');
  assert.equal(m.mode, 'generator');
});

test('the Compare page loads through this rule and does not say "nothing was changed" after a half load', () => {
  const src = read('../../components/compare/ComparePanel.tsx');
  assert.match(src, /loadCompareRow\(s\.name, machineOfRow\(s\.params, s\.results\)/);
  assert.doesNotMatch(src, /nothing was changed/);
  const panel = read('../../components/simulation/SimulationPanel.tsx');
  for (const key of ['sim-operating-point', 'sim-settings-restored']) assert.ok(panel.includes(key), key);
  assert.ok(src.includes("'sim-settings-restored'"), 'the always mounted Simulation tab re-reads its fields');
});
