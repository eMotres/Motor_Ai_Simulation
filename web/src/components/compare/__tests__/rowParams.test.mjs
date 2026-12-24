// node --test - what "+ Compare" writes as the parameters of a row (components/compare/rowParams.ts, addToCompare.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { assignmentOf, rowParams } from '../rowParams.ts';
import { machineOfRow } from '../../../lib/compareApply.ts';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
// the tabs were changed after the run: another winding, another speed, a coarser resolution, another temperature
const SIM = { max_current: 90, phase_offset_deg: 0, rpm: 2000, frequency: 333, coil_temp_c: 60, end_winding_factor: 1.2,
  connection: '4S', star_delta: 'star', steps_per_period: 48 };
const RUN = { I_phase_rms_A: 120, gamma_deg: 12, rpm: 4000, coil_temp_C: 110, end_winding_factor: 1.4, connection: '2S-2P',
  star_delta: 'delta', n_steps_per_period: 96, _geoSig: 'air_gap:0.8', _matSig: 'magnet=Magnet hot|rotor_core=Steel A|sleeve=undefined' };
const SRC = {
  summary: RUN, sim: SIM, mesh: { n_sectors: 2, mesh_size_mm: 1, min_size_mm: 0.3 },
  config: { geometry: { stator_diameter: 85, air_gap: 0.8, num_poles: 20, stator_outer_notches: false, note: 'x' },
    materials: { magnet: 'Magnet cold', rotor_core: 'Steel B', shaft: 'Alu', air_gap: 'air' } },
  materialsNow: 'magnet=Magnet warm|shaft=Steel C', geoSig: 'air_gap:0.8|stator_outer_notches:0',
};

test('the row states the winding, the resolution and the speed that were solved, not the ones of the tabs now', () => {
  const p = rowParams(SRC);
  assert.equal(p.connection, '2S-2P');
  assert.equal(p.star_delta, 'delta');
  assert.equal(p.steps_per_period, 96);
  assert.equal(p.rpm, 4000);
  assert.equal(p.frequency_hz, 666.667, 'rpm and poles of the row itself');
  assert.equal(p.I_phase_rms, 120);
  assert.equal(p.coil_temp_c, 110);
});

test('materials: the run, then what a solve would use now, then the machine', () => {
  const p = rowParams(SRC);
  assert.equal(p.mat_magnet, 'Magnet hot');
  assert.equal(p.mat_rotor_core, 'Steel A');
  assert.equal(p.mat_shaft, 'Steel C');
  assert.equal(p.mat_air_gap, 'air');
  assert.ok(!('mat_sleeve' in p), 'an unset part is not a material');
  assert.equal(rowParams({ ...SRC, summary: { ...RUN, _matSig: undefined } }).mat_magnet, 'Magnet warm');
  assert.deepEqual(assignmentOf('a=b=c|d=|=e|f=g'), { a: 'b=c', f: 'g' });
});

test('the smooth outer diameter is stored, notches (the default) are not', () => {
  assert.equal(rowParams(SRC).stator_outer_notches, false);
  const on = rowParams({ ...SRC, config: { geometry: { stator_diameter: 85, stator_outer_notches: true } } });
  assert.ok(!('stator_outer_notches' in on));
});

test('no run of this machine: the tabs; an empty field of a run is not a zero', () => {
  const p = rowParams({ ...SRC, summary: {} });
  assert.deepEqual([p.connection, p.star_delta, p.steps_per_period, p.rpm, p.I_phase_rms], ['4S', 'star', 48, 2000, 90]);
  assert.equal(p.geo_sig_solved, '');
  const q = rowParams({ ...SRC, summary: { ...RUN, coil_temp_C: null, n_steps_per_period: 0 } });
  assert.equal(q.coil_temp_c, 60);
  assert.equal(q.steps_per_period, 48);
});

test('a row loads back as the machine that was solved', () => {
  const m = machineOfRow(rowParams(SRC), RUN);
  assert.deepEqual(m.geometry, { stator_diameter: 85, air_gap: 0.8, num_poles: 20, stator_outer_notches: false });
  assert.equal(m.materials.magnet, 'Magnet hot');
  assert.deepEqual([m.winding.connection, m.starDelta, m.rpm, m.coilTemp, m.current, m.gamma], ['2S-2P', 'delta', 4000, 110, 120, 12]);
});

test('the button asks for the machine of this browser and compares stamps by value', () => {
  const src = read('../addToCompare.ts');
  assert.match(src, /\/api\/config\$\{geo \? `\?geo=/);
  assert.doesNotMatch(src, /solved !== live/, 'stamps are never compared as strings (geoSig.ts)');
  assert.equal((src.match(/geoSigsDiffer\(solved, live\)/g) ?? []).length, 2);
});
