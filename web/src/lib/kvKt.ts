/** THE one definition of Kv and Kt on the site (owner 2026-11-05); Python mirror: `motor_ai_sim/kv_kt.py`.
 *
 *  - Kv = rpm per volt of the line-line PEAK of the FUNDAMENTAL back-EMF at no load.
 *  - Kt = N·m per A rms of PHASE current, sine current.  At no load Kt = (3/√2)·30 / (√3·π·Kv) = KT_TIMES_KV / Kv
 *    (about 11.695 / Kv), so the two always agree.
 *  - T / I at a load point is a different quantity ("Kt at load"), never "Kt".
 *  - The waveform peak of a voltage is a voltage, never Kv. */

/** Kt · Kv, (N·m/A rms)·(rpm/V line-line peak). */
export const KT_TIMES_KV = (3 / Math.SQRT2) * 30 / (Math.sqrt(3) * Math.PI);

/** Kt per A rms of phase (winding) current from Kv; in delta the winding carries 1/√3 of the line current, so the
 *  per-winding Kt is √3 larger.  null when Kv is missing or not positive. */
export function ktFromKv(kv: number | null | undefined, delta = false): number | null {
  if (typeof kv !== 'number' || !Number.isFinite(kv) || kv <= 0) return null;
  return (KT_TIMES_KV / kv) * (delta ? Math.sqrt(3) : 1);
}

/** Kt per A rms of LINE current: the star formula in both connections. */
export function ktPerLineAmp(kv: number | null | undefined): number | null {
  return ktFromKv(kv, false);
}

/** The inverse. */
export function kvFromKt(kt: number | null | undefined, delta = false): number | null {
  if (typeof kt !== 'number' || !Number.isFinite(kt) || kt <= 0) return null;
  return (KT_TIMES_KV / kt) * (delta ? Math.sqrt(3) : 1);
}

const amps = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : null);

/** "Kt at load": the torque of a solved run per A rms of PHASE (winding) current - the ampere of the Kt shown beside it, and the one the
 *  server's `Kt_Nm_per_Arms` uses.  `I_phase_rms_A` of a run summary is the TERMINAL current in both connections, so in delta the winding
 *  carries it / √3.  null without a torque or without current. */
export function ktAtLoad(s: {
  T_em_avg_Nm?: number | null; I_phase_rms_A?: number | null; I_winding_rms_A?: number | null; star_delta?: string | null;
}): number | null {
  const T = s.T_em_avg_Nm;
  const terminal = amps(s.I_phase_rms_A);
  const delta = String(s.star_delta ?? 'star').toLowerCase().startsWith('d');
  const I = delta ? amps(s.I_winding_rms_A) ?? (terminal != null ? terminal / Math.sqrt(3) : null) : terminal;
  return typeof T === 'number' && Number.isFinite(T) && I != null ? T / I : null;
}
