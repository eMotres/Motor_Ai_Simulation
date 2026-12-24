// Apply of an optimiser design: the geometry first, and nothing after a refusal.
// Before: a locked sheet (423) or a refused value (422) was passed over, the page said "Applied", the operating point was written
// and /api/presets/from_applied filed the OLD sheet as a new motor with the optimiser point's torque, ripple and efficiency.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calls, events, loadStore, reset, sent, serve } from './motorStoreHarness.mjs';

const useMotorStore = await loadStore();

const point = { sampling_quality: 'standard', overrides: { tooth_width: 9.4 }, current_a: 55, gamma_deg: 12,
  torque: 31, ripple: 2.1, eff: 0.95, td: 9, mass: 3.4 };
const run = {
  running: false, run_id: 'r1', final_validation_status: 'certified', apply_eligible: true, mtpa_gamma_deg: 12,
  best: { x: { tooth_width: 9.4 }, F: 0.2,
          metrics: { current_a: 55, T_em_Nm: 31, T_ripple_pct: 2.1, efficiency: 0.95, torque_per_mass: 9, mass_total_kg: 3.4,
                     cogging_sampling_final_quality_sufficient: true } },
};
const start = (descentState = run) => {
  reset();
  useMotorStore.setState({ connectedToApi: true, descentState, appliedSave: null, pendingGeometryEdits: null, geometry: { tooth_width: 8 } });
};
const refusal = (status, reason) => ({ status, json: { detail: { hint: reason, invalid_parameters: [{ field: 'tooth_width', reason }] } } });
const said = (type) => events.filter((e) => e.type === type).length;
const nothingFollowed = () => {
  assert.equal(sent('PATCH', '/api/simulation/config').length, 0, 'the operating point of a refused design was written');
  assert.equal(sent('POST', '/api/presets/from_applied').length, 0, 'the old sheet was filed under the new numbers');
  assert.equal(said('sim-operating-point') + said('sim-design-applied'), 0, 'the Simulation page was told of a design that did not land');
};

for (const [name, apply] of [
  ['the best design', () => useMotorStore.getState().applyDescentBest()],
  ['a picked point', () => useMotorStore.getState().applyDescentPoint(point)],
]) {
  test(`${name}: a refused value stops the apply and names the reason`, async () => {
    start();
    serve((m, p) => (m === 'PUT' && p === '/api/geometry' ? refusal(422, 'the tooth is wider than the slot pitch')
      : p === '/api/family/context' ? { json: { active: false } } : { json: {} }));
    const r = await apply();
    nothingFollowed();
    assert.equal(r.ok, false);
    assert.match(r.error, /the tooth is wider than the slot pitch/);
  });

  test(`${name}: a locked die is released and the design lands as a draft`, async () => {
    start();
    let released = false;
    serve((m, p, body) => {
      if (p === '/api/family/context') return { json: { active: true, die: 'D', config: 'C', die_locked: true } };
      if (p === '/api/family/deactivate') { released = true; return { json: { ok: true } }; }
      if (m === 'PUT') return released ? { json: { ...body, geometry_validation: null } } : refusal(423, "locked by die 'D'");
      if (p === '/api/presets/from_applied') return { json: { id: 'm1', name: 'new motor' } };
      return { json: { running: false } };
    });
    const r = await apply();
    assert.deepEqual(r, { ok: true, draftFrom: 'D / C' });
    assert.equal(sent('PUT', '/api/geometry').length, 2);
    assert.deepEqual(sent('PATCH', '/api/simulation/config')[0].body, { max_current: 55, phase_offset_deg: 12 });
    assert.equal(sent('POST', '/api/presets/from_applied').length, 1);
    assert.equal(useMotorStore.getState().appliedSave.name, 'new motor');
  });

  test(`${name}: a running sweep keeps its machine, the locked die is not released`, async () => {
    start();
    serve((m, p) => (m === 'PUT' ? refusal(423, "locked by die 'D'")
      : p === '/api/family/context' ? { json: { active: true, die: 'D', config: 'C', die_locked: true } }
      : p === '/api/optimization/scan/progress' ? { json: { running: true } } : { json: {} }));
    const r = await apply();
    nothingFollowed();
    assert.equal(sent('POST', '/api/family/deactivate').length, 0);
    assert.match(r.error, /Stop the sweep/);
  });

  test(`${name}: accepted - geometry, then the operating point, then the archive`, async () => {
    start();
    serve((m, p, body) => (m === 'PUT' ? { json: { ...body, geometry_validation: null } }
      : p === '/api/presets/from_applied' ? { json: { id: 'm1', name: 'new motor' } } : { json: {} }));
    const r = await apply();
    assert.deepEqual(r, { ok: true });
    const order = calls.filter((c) => c.method !== 'GET').map((c) => `${c.method} ${c.path}`);
    assert.deepEqual(order, ['PUT /api/geometry', 'PATCH /api/simulation/config', 'POST /api/presets/from_applied']);
  });

  test(`${name}: while the server is away the design is queued and the archive waits`, async () => {
    start();
    serve((m, p) => (m === 'PUT' ? { status: 503, json: {} } : { json: { id: 'm1', name: 'the old sheet' } }));
    const r = await apply();
    assert.equal(sent('POST', '/api/presets/from_applied').length, 0, 'the server would file the geometry it still holds');
    assert.deepEqual(r, { ok: true });
    assert.deepEqual(useMotorStore.getState().pendingGeometryEdits, { tooth_width: 9.4 });
    assert.equal(useMotorStore.getState().appliedSave.ok, false);
  });
}

test('a point that is not validated is not called applied', async () => {
  start({ ...run, final_validation_status: 'preliminary', apply_eligible: false });
  serve(() => ({ json: {} }));
  assert.equal((await useMotorStore.getState().applyDescentBest()).ok, false);
  assert.equal((await useMotorStore.getState().applyDescentPoint({ ...point, sampling_quality: 'preliminary' })).ok, false);
  assert.equal(calls.length, 0);
});

test('both panels read the outcome before they say "applied", and a window shift does not start on a refused design', () => {
  for (const f of ['DescentPanel.tsx', 'AutoOptimizePanel.tsx']) {
    const src = readFileSync(new URL(`../../components/sweep/${f}`, import.meta.url), 'utf8');
    assert.doesNotMatch(src, /await applyDescent(Best|Point)\([^)]*\);\s*setApplied\(true\)/, `${f} says "applied" unchecked`);
    assert.doesNotMatch(src, /await applyDescentBest\(\);\s*await launch\(\)/, `${f} starts a run on a refused design`);
  }
});
