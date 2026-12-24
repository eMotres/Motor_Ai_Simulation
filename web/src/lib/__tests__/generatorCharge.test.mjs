// node --test: boost charging on the Configure page (lib/generatorCharge.ts).
// The shaft pays the iron and magnet loss on top of torque times speed; the pack gets the converted power less the
// copper loss.  Same numbers as tests/test_charge_power_balance.py (charge_analytic.py is the Python twin).
import test from 'node:test';
import assert from 'node:assert/strict';
import { chargeAt } from '../generatorCharge.ts';

const P = {
  role: 'generator',
  battery: { cells: 200, v_nom: 750, v_max: 860, n_parallel: 3, r_int_mohm: 0.37, capacity_ah: 45, i_charge_max_a: 810 },
  N0: 10, L0_mm: 170, wireH0_mm: 1, I0_A: 200, rpm0: 4000, nP0: 1,
  T0_Nm: 240, Vemf0_peak_V: 200, R0_ohm: 0.01, endWindFrac: 0.3, Pfe0_W: 800, Pmag0_W: 150, mass0_kg: 20,
  current: { I_A: [100, 200, 300], T_Nm: [120, 240, 355], demag_keep_pct: [100, 100, 100] },
  loss_grid: {
    I_A: [100, 300], rpm: [2000, 4000],
    Pfe_W: [[300, 800], [300, 800]], Pmag_W: [[40, 150], [40, 150]],
  },
};
const K = { N: 10, L_mm: 170, wireH_mm: 1, nP: 1, I_A: 200, rpm: 4000 };
const near = (a, b, tol = 1e-6) => assert.ok(Math.abs(a - b) <= tol * Math.max(1, Math.abs(b)), `${a} against ${b}`);

test('the pack gets the converted power less the copper loss', () => {
  const gap = (240 * 2 * Math.PI * 4000) / 60;
  const c = chargeAt(P, K, 28);
  near(c.P_charge_W, gap - 1200);
  near(c.P_mech_W, gap + 950);
  near(c.eta_charge, (gap - 1200) / (gap + 950));
  near(c.P_mech_W - c.P_loss_W, c.P_charge_W);
});

test('more iron loss costs shaft power, not charging power', () => {
  const hot = { ...P, loss_grid: { ...P.loss_grid, Pfe_W: [[600, 1600], [600, 1600]] } };
  const a = chargeAt(P, K, 28);
  const b = chargeAt(hot, K, 28);
  near(b.P_charge_W, a.P_charge_W);
  near(b.P_mech_W, a.P_mech_W + 800);
  assert.ok(b.eta_charge < a.eta_charge);
});
