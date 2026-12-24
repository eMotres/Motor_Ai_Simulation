// node --test - another point of the SAME motor is loaded and it has a summary but no stored waveforms: the charts of the point before
// leave the screen with their run; the run of the point itself stays.  The real load against a small server.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { loadModule, reset, serve } from '../../stores/__tests__/motorStoreHarness.mjs';

const M = await loadModule('../../lib/dutyApply.ts', '../../lib/dutyRuns.ts', '../../lib/dutySettings.ts');
const GEO = { stator_diameter: 80, num_slots: 24, tooth_width: 4 };
const load = async (duty, runOf) => {
  reset();
  globalThis.__storeWriter = false;
  globalThis.__geoCopy = JSON.stringify(GEO);
  serve((m, p) => {
    if (p === '/api/family/payload/D/C') {
      return { json: { die: 'D', config: 'C', geometry: GEO, winding: {}, materials: {}, sim: { current_a: 40, rpm: 1000 },
        duty: { summary: { T_em_avg_Nm: 40, rpm: 1000 } } } };
    }
    if (p === '/api/config') return { json: { geometry: GEO } };
    return { json: {} };
  });
  M.setActiveDuty({ die: 'D', config: 'C', duty: 'rated' });
  localStorage.setItem('sim.lastTransient', JSON.stringify({ time_s: [0, 1], T_avg_Nm: 20 }));
  M.markLastTransientOf(M.dutyKey('D', 'C', runOf));
  await M.applyDutyEverywhere('D', 'C', duty, false, {});
  return localStorage.getItem('sim.lastTransient');
};

test('the waveforms of the point before do not stay under the new one', async () => {
  assert.equal(await load('peak', 'rated'), null);
});

test('the run of the point itself stays', async () => {
  assert.ok(await load('rated', 'rated'));
});

test('the bearing losses on the card: only the newest answer counts', () => {
  const src = readFileSync(new URL('../../components/simulation/SummaryTable.tsx', import.meta.url), 'utf8');
  assert.match(src, /if \(!ac\.signal\.aborted && mine === asked\) setMech\(r\);/);
  assert.doesNotMatch(src, /\.then\(setMech\);/);
});
