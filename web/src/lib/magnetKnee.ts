/**
 * The knee of a magnet's demagnetisation curve, as every page shows it: the
 * point from which 2 % of the remanence does not come back.
 *
 * The same rule as the server's `demag_limit.knee_point`; both are held to one
 * set of numbers (tests/fixtures/magnet_knee_cases.json).  Here because a
 * material of the user's own travels with the request and is not in the
 * library.  Dependency-free so node imports the shipped file.
 */

/** Br that may be lost for good [%], as demag_limit.BR_LOSS_LIMIT_PCT. */
export const KNEE_LOST_PCT = 2;

export interface KneePoint { H: number; B: number }

/** `curve`: the card's `bh_curve`, pairs [H in A/m, B in T] of the 2nd quadrant. */
export function kneePoint(curve: unknown, lostPct: number = KNEE_LOST_PCT): KneePoint | null {
  if (!Array.isArray(curve) || curve.length < 2) return null;
  const raw = curve.map((p) => (Array.isArray(p) ? [Number(p[0]), Number(p[1])] : [NaN, NaN]));
  if (raw.some((p) => !Number.isFinite(p[0]) || !Number.isFinite(p[1]))) return null;
  // the curve point the solver reads: it only says where the reversible branch ends
  const read = raw[0][1] <= 0 ? raw[1][0] : raw[0][0];
  const pts = [...raw].sort((a, b) => a[0] - b[0]);
  const n = pts.length;
  const br = pts[n - 1][1];
  if (br <= 0 || pts[n - 1][0] <= pts[0][0]) return null;
  // the slope of the recoil line: the curve's own over its reversible branch
  const line = pts.filter((p) => p[0] >= 0.6 * read);
  let slope: number;
  if (line.length >= 3) {
    const mh = line.reduce((s, p) => s + p[0], 0) / line.length;
    const mb = line.reduce((s, p) => s + p[1], 0) / line.length;
    slope = line.reduce((s, p) => s + (p[0] - mh) * (p[1] - mb), 0)
      / line.reduce((s, p) => s + (p[0] - mh) ** 2, 0);
  } else {
    slope = (pts[n - 1][1] - pts[n - 2][1]) / Math.max(pts[n - 1][0] - pts[n - 2][0], 1e-9);
  }
  const back = pts.map((p) => (p[1] - slope * p[0]) / br);
  const kept = 1 - lostPct / 100;
  for (let i = n - 2; i >= 0; i--) {
    if (back[i] < kept) {
      const part = (back[i + 1] - kept) / (back[i + 1] - back[i]);
      return { H: pts[i + 1][0] + part * (pts[i][0] - pts[i + 1][0]),
        B: pts[i + 1][1] + part * (pts[i][1] - pts[i + 1][1]) };
    }
  }
  return { H: pts[0][0], B: pts[0][1] };
}
