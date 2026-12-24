// node --test - the 3-D correction of the tiles: the efficiency of a GENERATOR is (P_in - losses) / P_in, a motor's P / (P + losses);
// a sweep point is scaled by its OWN k.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { apply3dToSummary, loadedVoltageK } from '../apply3d.ts';
import { pointApply3dK, validK } from '../sweepApply3d.ts';

const base = { T_em_avg_Nm: 10, P_mech_W: 1000, P_loss_total_W: 100, efficiency: 0.9091, end3d: { k_flux: 0.9 } };

test('a motor keeps the motor formula P / (P + losses) on the scaled power', () => {
  const s = apply3dToSummary({ ...base, op_mode: 'motor' });
  assert.ok(Math.abs(s.efficiency - 900 / 1000) < 1e-12);
  assert.ok(Math.abs(apply3dToSummary(base).efficiency - 900 / 1000) < 1e-12);          // no op_mode = a motor, as before
});

test('a generator takes the shaft power IN: (P - losses) / P on the scaled power', () => {
  const s = apply3dToSummary({ ...base, op_mode: 'generator' });
  assert.ok(Math.abs(s.efficiency - (900 - 100) / 900) < 1e-12);
  assert.ok(s.efficiency < 1 && s.efficiency > 0.88);
  // the input does not cover the losses: 0, like the server
  assert.equal(apply3dToSummary({ ...base, op_mode: 'generator', P_mech_W: 50 }).efficiency, 0);
  // missing losses: the summary's own value stays
  assert.equal(apply3dToSummary({ ...base, op_mode: 'generator', P_loss_total_W: null }).efficiency, base.efficiency);
});

test('no factor: the summary is returned as it is', () => {
  const s = { ...base, end3d: null, op_mode: 'generator' };
  assert.equal(apply3dToSummary(s), s);
});

test('a sweep point is scaled by its OWN k, else the loaded machine\'s, and the switch turns it off for every point', () => {
  assert.equal(pointApply3dK({ end3d: { k_flux: 0.95 } }, 0.9, true), 0.95);
  assert.equal(pointApply3dK({}, 0.9, true), 0.9);
  assert.equal(pointApply3dK({ end3d: null }, 0.9, true), 0.9);
  assert.equal(pointApply3dK({ end3d: { k_flux: 1.3 } }, 0.9, true), 0.9);              // not a factor: the machine's
  assert.equal(pointApply3dK({ end3d: { k_flux: 0.95 } }, 0.9, false), null);
  assert.equal(pointApply3dK(undefined, null, true), null);
  assert.equal(validK('0.97'), 0.97); assert.equal(validK(null), null); assert.equal(validK(1.3), null);
  const src = readFileSync(new URL('../../components/sweep/SweepStudyPanel.tsx', import.meta.url), 'utf8');
  assert.ok(src.includes('pointApply3dK(p, machineK, readApply3dOn())'));
  assert.equal((src.match(/kOfPoint\(/g) || []).length, 3);                              // the three scaling sites
  assert.ok(!/scale3d\(k3dChart,/.test(src) && /const k3d = kOfPoint\(v, readApply3dK\(\)\)/.test(src));
});

// ── a loaded voltage loses the magnets' part only (2026-12-24) ──
// the same machine as tests/test_loaded_voltage_factor.py: 4700 rpm, 10 pole pairs, psi 0.0318, Ld 0.088, Lq 0.0621 mH, 12.2 mOhm
const loaded = (k = 1, { amps = 166, gamma = 8, sd = 'star' } = {}) => {
  const w = (2 * Math.PI * 4700) / 60 * 10, i = amps * Math.SQRT2, g = (gamma * Math.PI) / 180;
  const id = -i * Math.sin(g), iq = i * Math.cos(g), r3 = sd === 'delta' ? 1 : Math.sqrt(3);
  const v = r3 * Math.hypot(0.0122 * id - w * 0.0621e-3 * iq, 0.0122 * iq + w * (k * 0.0318 + 0.088e-3 * id));
  return { rpm: 4700, KV_noload_rpm_per_V_line: 4700 / (w * 0.0318 * r3), psi_pm_Wb: 0.0318, V1_LL_V: v, V_line_peak_V: v,
    KV_rpm_per_V_line: 4700 / v, I_winding_rms_A: amps, gamma_deg: gamma, R_phase_ohm: 0.0122, Lq_chord_mH: 0.0621, star_delta: sd };
};

test('a loaded voltage takes the factor of the machine with weaker magnets, the no-load constants the flux factor', () => {
  const k = 0.9534;
  for (const o of [{}, { sd: 'delta' }, { amps: 212, gamma: 12 }]) {
    const s = loaded(1, o), want = loaded(k, o).V1_LL_V / s.V1_LL_V;
    const out = apply3dToSummary({ ...s, end3d: { k_flux: k } });
    assert.ok(Math.abs(loadedVoltageK(s, k) - want) < 6e-4 && want > k && want < 1);
    assert.ok(Math.abs(out.V_line_peak_V / s.V_line_peak_V - want) < 6e-4);
    assert.ok(Math.abs(out.KV_rpm_per_V_line * out.V_line_peak_V - 4700) < 1e-6);
    assert.ok(Math.abs(out.KV_noload_rpm_per_V_line - s.KV_noload_rpm_per_V_line / k) < 1e-9 && out.psi_pm_Wb === s.psi_pm_Wb * k);
    assert.equal(out._apply3d_k, k);
  }
  assert.ok(Math.abs(loadedVoltageK(loaded(1, { amps: 0 }), k) - k) < 1e-12);
  assert.equal(loadedVoltageK({ ...loaded(), Lq_chord_mH: null }, k), k);          // a number is missing: the earlier rule
});
