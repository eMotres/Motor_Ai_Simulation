/** Shaft efficiency from one stored duty. `pMechW` is raw rotor T*omega.
 *  null = there is none: nothing is delivered, or the losses are not known. Never 0: a 0 % was stored and shown as a result (PR 916). */
export function dutyEfficiencyPct(s: any, pMechW: number): number | null {
  // shaft-side convention, motor at no load: the shaft delivers nothing (it supplies the core loss) - no efficiency
  if (s?.shaft_convention === 'fe_on_shaft_k3d_v1' && s?.op_mode !== 'generator' && !(Number(pMechW) > 0)) return null;
  const pm = Math.abs(Number(pMechW) || 0);
  const loss = Number(s?.P_loss_total_W);
  if (s?.P_loss_total_W == null || !Number.isFinite(loss) || loss < 0) return null;
  const brg = Number(s?.P_bearings_W);
  const wind = Number(s?.P_windage_W);
  const known = Number.isFinite(brg) || Number.isFinite(wind);
  const extra = (Number.isFinite(brg) ? brg : 0) + (Number.isFinite(wind) ? wind : 0);
  const gen = s?.op_mode === 'generator';
  const some = (eta: number): number | null => (Number.isFinite(eta) && eta > 0 ? eta * 100 : null);
  if (pm <= 0) return some(Number(s?.efficiency));
  const pElec = gen ? Math.max(0, pm - loss) : pm + loss;
  if (!known) return some(gen ? pElec / pm : pm / pElec);
  const pShaft = gen ? pm + extra : Math.max(0, pm - extra);
  return some(gen ? pElec / pShaft : pShaft / pElec);
}
