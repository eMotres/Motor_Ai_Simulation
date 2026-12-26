// An invented motor with an invented PWM record, in the shape the server sends: round numbers, no real machine.
/** The scaled motor model (motorScaling.PassportScalingData). */
export const PASSPORT = {
  N0: 10, L0_mm: 20, wireH0_mm: 0.5, I0_A: 50, rpm0: 10000, nP0: 1, T0_Nm: 1, Vemf0_peak_V: 20, Vload0_peak_V: 21,
  R0_ohm: 0.01, endWindFrac: 0.3, Pfe0_W: 12, Pmag0_W: 4, mass0_kg: 0.2,
};
export const POLES = 10;

const RPM = [4000, 8000, 12000, 16000];
const CURRENT = [20, 40, 60, 80];

/** One (transistor, frequency) pair computed on the whole grid; the losses grow with current, speed and frequency. */
function variant(id, device, technology, carrier_hz, r, split = true) {
  const points = {};
  for (const rpm of RPM) {
    for (const I_A of CURRENT) {
      const parts = { iron: 2 + rpm / 8000, magnet: 1 + I_A / 80, copper_ac: 0.5 + I_A / 40, other: 0.25 };
      points[`${rpm}_${I_A}`] = {
        rpm, I_A, motor_pwm_loss_W: parts.iron + parts.magnet + parts.copper_ac + parts.other, ...(split ? { motor_pwm_loss_parts_W: parts } : {}),
        inverter_loss_W: { cond: r * I_A * I_A, sw: carrier_hz / 48000 * I_A / 10, dead: carrier_hz / 96000 }, board_copper_W: 0.001 * I_A * I_A,
        tj_C: 60 + I_A / 2, eta_drive_pct: 90, eta_shaft_pct: 88, p_cont_max_W: 2000,
      };
    }
  }
  return { id, device, technology, carrier_hz, points };
}

export const PWM_VARIANTS = [
  variant('v1', 'FET-A', 'Si', 24000, 0.003),
  variant('v2', 'FET-A', 'Si', 48000, 0.003),
  variant('v3', 'FET-B', 'GaN', 48000, 0.002),
  variant('v4', 'FET-B', 'GaN', 96000, 0.002),
  variant('v5', 'FET-C', 'SiC', 48000, 0.004, false),   // a record from before the split by part
];
