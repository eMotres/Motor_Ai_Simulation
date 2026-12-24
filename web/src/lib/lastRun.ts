/**
 * The last run on this page (`sim.lastSummary`), only when it was solved on the machine that is loaded now.
 *
 * "Fit to torque" takes its torque per ampere from it: with another motor's run, whose torque happened to lie within 2 % of the target,
 * the probes were left out and that motor's current was set as "linear Kt step".  A run without a stamp is not proof either.
 */
import { geoSigsDiffer, liveGeoSig } from '../components/common/geoSig';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function lastRunOfThisMachine(): any | null {
  try {
    const s = JSON.parse(localStorage.getItem('sim.lastSummary') || 'null');
    const live = liveGeoSig();
    return s?._geoSig && live && !geoSigsDiffer(s._geoSig, live) ? s : null;
  } catch { return null; }
}
