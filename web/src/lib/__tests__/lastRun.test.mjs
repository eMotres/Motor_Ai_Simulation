// node --test - "Fit to torque" starts from a run of the loaded machine only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadModule, reset } from '../../stores/__tests__/motorStoreHarness.mjs';

const M = await loadModule('../../lib/lastRun.ts', '../../components/common/geoSig.ts');

test('the last run counts when it carries the stamp of the machine on screen', () => {
  reset();
  M.setGeoSigGetter(() => 'num_slots:24|stator_diameter:200');
  const put = (_geoSig) => localStorage.setItem('sim.lastSummary', JSON.stringify({ T_em_avg_Nm: 20, I_phase_rms_A: 50, _geoSig }));
  assert.equal(M.lastRunOfThisMachine(), null);
  put('num_slots:24|stator_diameter:200.00000000001');
  assert.equal(M.lastRunOfThisMachine().I_phase_rms_A, 50);
  put('num_slots:12|stator_diameter:85');
  assert.equal(M.lastRunOfThisMachine(), null, 'another motor');
  put(undefined);
  assert.equal(M.lastRunOfThisMachine(), null, 'no stamp, no shortcut');
});

test('the fit reads nothing else, and a coil in delta carries the line current over root three', () => {
  const src = readFileSync(new URL('../../components/simulation/SimulationPanel.tsx', import.meta.url), 'utf8');
  assert.equal(src.match(/const ls = lastRunOfThisMachine\(\);/g).length, 2);
  assert.match(src, /const I_coil_rms {2}= current \/ \(starDelta === 'delta' \? Math\.sqrt\(3\) : 1\) \/ nParallel;/);
});
