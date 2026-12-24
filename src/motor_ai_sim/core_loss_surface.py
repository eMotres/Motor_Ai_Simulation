"""Direct interpolation of a manufacturer's MEASURED core-loss surface P(B, f).

Why this module exists
----------------------
The three-coefficient Bertotti form

    P/V_steel = k_h·f·B² + k_c/(2π²)·⟨(dB/dt)²⟩ + k_e·f^1.5·B^1.5

carries a FIXED B² (and B^1.5) law.  Real non-oriented steel turns up above the
knee — the loss per cycle at 1.8 T is far more than (1.8/1.5)² times the loss at
1.5 T — and no choice of three constants can follow that and the low-induction
end at the same time.  Measured on B15AHV950M over the 150 mm 24s28p machine's
own flux distribution at 933 Hz, the fit integrates 53.6 W of per-cycle loss
where the manufacturer's measured surface integrates 62.3 W (−16.4 %), because
43 % of that machine's stator loss sits above 1.5 T.  The records now carry the
full multi-frequency tables (B15AHV950M 217 points over 15 curves, B10AHV900M
406 over 12, 20RSW175 505 over 23), so the surface can be asked directly instead
of being compressed into three numbers first.

The scheme
----------
Log-log, and C1 in both directions so the optimizer sees no fake gradients:

1. **In B, at each measured frequency** — PCHIP (Fritsch–Carlson monotone cubic
   Hermite) through (ln B, ln P).  It INTERPOLATES every measured point exactly,
   is C1, and cannot overshoot between points the way a natural cubic spline
   does.  Outside a curve's own measured B range it continues as a straight line
   in log-log, i.e. a power law P ∝ B^n with n the slope at the last point —
   which sends P → 0 as B → 0 and continues the observed saturation upturn
   upward.
2. **Across f** — PCHIP again, over (ln f_i, ln P_i(B)).  PCHIP slopes are
   LOCAL (node i uses only i−1, i, i+1), so the value on [f_i, f_{i+1}] needs
   only the four curves i−1 … i+2; evaluating just those is identical to the
   global PCHIP over all frequency nodes and keeps the cost independent of how
   many curves a record carries.  Beyond the first/last measured frequency the
   continuation is again a straight line in log-log with the end slope.

At every measured anchor (B_j, f_i) the surface therefore returns the
manufacturer's own number to floating-point precision, by construction.

The envelope, and what happens outside it
-----------------------------------------
The tables are a STAIRCASE, not a rectangle: a 0.15 mm steel is measured to
1.886 T at 50 Hz but only to 1.597 T at 1 kHz and 0.531 T at 10 kHz — the test
rig cannot push saturated flux through a thin lamination at 10 kHz; and the
20SW1200 table simply ends at 800 Hz.  So the measured envelope is
f_min ≤ f ≤ f_max and B ≤ B_env(f), with B_env interpolated (PCHIP, log-log)
through each curve's own highest measured induction.  Inside it the answer is
the measured surface exactly.

Outside it nothing is measured and the answer is an EXTRAPOLATION that starts
at the table's own value at the edge, never at the level of the fitted formula
(the three-coefficient fit reads 14-17 % BELOW the 20SW1200 table at 800 Hz and
1.5-1.6 T, so handing over to its level lost that much; owner 2026-12-24: the
larger loss is taken).  Two laws can carry the edge value on:

  * the table's own TREND: the straight line in log-log with the end slope;
  * the LAW of the fitted formula, P_table(edge)·P_fit(B, f)/P_fit(edge).

**In frequency** the larger of the two, reached over one octave::

    ln P = ln P_trend + s·max(0, ln P_law − ln P_trend),   s = 3u² − 2u³

so above the last measured frequency the answer never falls below the table's
own trend.  Checked on the steels whose tables go on, cut at 800 Hz: at 1 T and
above the trend alone reads 0.96 of the measurement at 1-2 kHz and 0.88 at
2-5 kHz (the eddy share keeps growing and steepens the curve), the larger of
the two 1.01 and 1.04; below 1 T it reads high, 1.10 and 1.20.  Below the FIRST
measured frequency the law alone carries the edge value: the loss tends to the
hysteresis share, proportional to f, and a trend measured at 50-100 Hz undercuts
it (tables cut at 100 Hz read 0.99-1.02 of the measurement at 50 Hz with the
law, 0.92-1.02 with the trend).

**In induction** the trend over-reads (the loss curve flattens towards
saturation: tables cut at 1.5 T and continued by it read 1.00-1.04 of the
measurement at 1.6 T, 1.01-1.10 at 1.7 T, 1.12-1.19 at 1.8 T and 1.17-1.29 at
1.9 T), so there the answer is
BLENDED from the trend to the law::

    ln P = (1 − s)·ln P_trend + s·ln P_law

with u the distance outside, 0 at the boundary and 1 at the far edge of the
blend band (a factor 1.35 in B).

``s`` and ``ds/du`` are both zero at u = 0, so the value and its first
derivative are continuous across the edge in B and the upper edge in f: no jump,
no kink, nothing for an optimizer to trip on (at the lower edge in f, which no
study crosses, only the value is).  How many of a solve's watts were read outside the
envelope is accounted (``excursion``) and stated in the result.

Below the lowest measured induction (0.1 T on every record here) the surface's
own power-law continuation is used WITHOUT blending: it is well-behaved, it goes
to zero at zero induction, and the formula has no better claim down there.  That
region is not reported as an excursion.

Activation
----------
Every record that carries a usable measured table (at least
``MIN_FREQ_CURVES`` curves of ``MIN_POINTS_PER_CURVE`` points) is billed from
it (owner 2026-12-24).  Until then the record's ``core_loss_model`` field
decided, and 20SW1200 — a complete table on its card — was billed by the
three-coefficient formula, 20-30 % below the sum over the harmonics that every
other current steel gets: a comparison of two steels in one motor was biased by
that.  The field stays on the record as a description; it cannot switch the
table off.  A steel without a table keeps the formula.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

log = logging.getLogger(__name__)

# The name of this model in a result (``P_fe_terms[half]["model"]``) and on the
# records that were first to use it.
SURFACE_MODEL = "measured_surface"

# Blend band.  B: the weight of the formula's law reaches 1 at 1.35·B_env(f).
# f: one octave beyond the table's edge.
#
# The width in B is set by MONOTONICITY, not by taste.  Handing over from a
# curve that reads high to one that reads low costs slope: the blended log-loss
# carries a term (ln P_bert − ln P_surf)·ds/dlnB, which is negative, and if the
# band is narrow enough that ds/dlnB is large it overwhelms the two curves' own
# positive slopes and the loss DIPS with rising induction.  Measured on
# 20RSW175 at 933 Hz (its table stops at 1.5 T, where the gap to the fit is
# 16 %): a 1.15 band dips between 1.62 and 1.68 T.  1.25 is already clean on
# all three records over 20 Hz-40 kHz and 0.02-2.6 T; 1.35 is that with margin.
# It is not a tuning knob — moving it over 1.15-1.45 changes the 150 mm core
# loss by 0.9 % total.
B_BLEND_FACTOR = 1.35
F_BLEND_OCTAVES = 1.0

# A record needs at least this much table to be interpolated as a surface.
MIN_FREQ_CURVES = 3
MIN_POINTS_PER_CURVE = 3

# Guard for log() inside ``outsideness`` only — the ABOVE-envelope test, where
# any B this small is inside by a margin of many decades, so it never decides
# a value.  (It used to double as an amplitude floor in ``w_per_m3``; that use
# was removed 2026-09-24.)
B_FLOOR_T = 1e-300


# ---------------------------------------------------------------------------
# PCHIP pieces, vectorised over the QUERY array rather than the node index
# ---------------------------------------------------------------------------
def _pchip_edge_slope(h0: float, h1: float, d0: np.ndarray, d1: np.ndarray
                      ) -> np.ndarray:
    """One-sided end derivative — the same three-point rule SciPy's PCHIP uses.

    ``d0``/``d1`` are the first two secants (arrays over the query points).
    Shape-preserving corrections: never point against the first secant, and
    never exceed three times it when the curve turns.
    """
    d = ((2.0 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
    d = np.where(np.sign(d) != np.sign(d0), 0.0, d)
    turn = (np.sign(d0) != np.sign(d1)) & (np.abs(d) > 3.0 * np.abs(d0))
    return np.where(turn, 3.0 * d0, d)


def _pchip_interior_slope(h_prev: float, h_next: float,
                          d_prev: np.ndarray, d_next: np.ndarray) -> np.ndarray:
    """Fritsch–Carlson weighted harmonic mean of the two neighbouring secants.

    Zero at a local extremum (secants of opposite sign), which is what makes
    PCHIP monotone and overshoot-free.
    """
    same = (d_prev * d_next) > 0.0
    w1 = 2.0 * h_next + h_prev
    w2 = h_next + 2.0 * h_prev
    safe_p = np.where(same, d_prev, 1.0)
    safe_n = np.where(same, d_next, 1.0)
    return np.where(same, (w1 + w2) / (w1 / safe_p + w2 / safe_n), 0.0)


def _hermite(t: float, h: float, y0: np.ndarray, y1: np.ndarray,
             d0: np.ndarray, d1: np.ndarray) -> np.ndarray:
    """Cubic Hermite on a unit-parametrised interval of width ``h``."""
    t2 = t * t
    t3 = t2 * t
    return ((2 * t3 - 3 * t2 + 1) * y0
            + (t3 - 2 * t2 + t) * h * d0
            + (-2 * t3 + 3 * t2) * y1
            + (t3 - t2) * h * d1)


def _loglog_curve(x: np.ndarray, y: np.ndarray):
    """PCHIP through (x, y) with LINEAR end-slope continuation outside.

    Returns a callable on arrays.  SciPy's own extrapolation continues the end
    CUBIC, which off a saturation knee runs away within a few percent of B; the
    straight line in log-log is a power law with the measured end exponent,
    which is the physically defensible continuation.
    """
    from scipy.interpolate import PchipInterpolator

    pch = PchipInterpolator(x, y, extrapolate=False)
    der = pch.derivative()
    x0, x1 = float(x[0]), float(x[-1])
    y0, y1 = float(y[0]), float(y[-1])
    s0, s1 = float(der(x0)), float(der(x1))

    def _f(xq: np.ndarray) -> np.ndarray:
        xq = np.asarray(xq, float)
        out = np.empty(xq.shape, float)
        lo = xq < x0
        hi = xq > x1
        mid = ~(lo | hi)
        if mid.any():
            out[mid] = pch(xq[mid])
        if lo.any():
            out[lo] = y0 + s0 * (xq[lo] - x0)
        if hi.any():
            out[hi] = y1 + s1 * (xq[hi] - x1)
        return out

    return _f


def _smoothstep(u: np.ndarray) -> np.ndarray:
    """3u² − 2u³ on [0, 1], clamped.  Value AND slope are 0 at u = 0 and 1."""
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


# ---------------------------------------------------------------------------
# The surface
# ---------------------------------------------------------------------------
class MeasuredLossSurface:
    """P(B, f) [W/m³ OF STEEL] interpolated from a record's measured curves.

    ``B`` is the induction IN THE STEEL and ``f`` a SINUSOIDAL excitation
    frequency — the conditions the Epstein / single-sheet measurement behind
    the table was made at.  Turning a machine's real, non-sinusoidal B(t) into
    a sum of such points is the caller's job (see ``simulation.losses``).
    """

    def __init__(self, name: str, freqs_hz: Sequence[float],
                 curves: Sequence[Sequence[Tuple[float, float]]],
                 density: float, unit: str,
                 bertotti: Tuple[float, float, float]):
        order = np.argsort(np.asarray(freqs_hz, float))
        self.name = str(name)
        self.f = np.asarray(freqs_hz, float)[order]
        self.lnf = np.log(self.f)
        self.kh, self.kc, self.ke = (float(bertotti[0]), float(bertotti[1]),
                                     float(bertotti[2]))
        # The tables are W/kg on every record shipped here; kh/kc/ke are W/m³.
        # One conversion, at ingest, so nothing downstream has to remember.
        scale = float(density) if str(unit) == "w_per_kg" else 1.0
        self._eval: List[Any] = []
        b_max: List[float] = []
        b_min: List[float] = []
        for i in order:
            pts = sorted((float(b), float(p)) for b, p in curves[i]
                         if float(b) > 0 and float(p) > 0)
            b = np.array([q[0] for q in pts])
            p = np.array([q[1] for q in pts]) * scale
            self._eval.append(_loglog_curve(np.log(b), np.log(p)))
            b_min.append(float(b[0]))
            b_max.append(float(b[-1]))
        self.b_max = np.asarray(b_max)
        self.b_min = np.asarray(b_min)
        self.n_points = int(sum(len(c) for c in curves))
        # The measured envelope in B, as a function of f.  PCHIP through each
        # curve's own top point — NOT a running minimum, so every measured
        # anchor sits ON or inside the boundary and is returned exactly.
        self._ln_benv = _loglog_curve(self.lnf, np.log(self.b_max))
        self._ln_b_blend = math.log(B_BLEND_FACTOR)
        self._ln_f_blend = F_BLEND_OCTAVES * math.log(2.0)

    # -- geometry of the measured region ----------------------------------
    def envelope_b(self, f_hz: float) -> float:
        """Highest MEASURED induction at this frequency [T]."""
        lnf = math.log(max(float(f_hz), 1e-9))
        lnf = min(max(lnf, self.lnf[0]), self.lnf[-1])   # clamp, do not run out
        return float(np.exp(self._ln_benv(np.array([lnf]))[0]))

    def outsideness(self, B: np.ndarray, f_hz: float) -> np.ndarray:
        """0 inside the measured envelope, 1 at the far edge of the blend band."""
        # 1e-12 of slack so a point sitting exactly ON the boundary (every
        # top-of-curve measured anchor does) reads as inside rather than as a
        # rounding-width excursion.
        u_b = np.maximum(0.0, (np.log(np.maximum(B, B_FLOOR_T))
                               - math.log(self.envelope_b(f_hz)) - 1e-12)
                         ) / self._ln_b_blend
        lnf = math.log(max(float(f_hz), 1e-9))
        u_f = max(0.0, max(lnf - self.lnf[-1], self.lnf[0] - lnf) - 1e-12
                  ) / self._ln_f_blend
        return np.minimum(1.0, np.hypot(u_b, u_f))

    # -- the interpolation ------------------------------------------------
    def _ln_surface(self, lnB: np.ndarray, f_hz: float) -> np.ndarray:
        """ln P from the measured curves alone — interpolated inside, the
        table's own trend outside — for a SCALAR f."""
        lnf = math.log(max(float(f_hz), 1e-9))
        n = self.f.size
        if n == 1:
            return self._eval[0](lnB)
        i = int(np.clip(np.searchsorted(self.lnf, lnf) - 1, 0, n - 2))
        lo = max(0, i - 1)
        hi = min(n - 1, i + 2)
        vals = {j: self._eval[j](lnB) for j in range(lo, hi + 1)}
        h = np.diff(self.lnf)
        sec = {j: (vals[j + 1] - vals[j]) / h[j] for j in range(lo, hi)}

        def _slope(j: int) -> np.ndarray:
            if 0 < j < n - 1:
                return _pchip_interior_slope(h[j - 1], h[j], sec[j - 1], sec[j])
            if j == 0:
                return _pchip_edge_slope(h[0], h[1], sec[0], sec[1]) if n > 2 \
                    else sec[0]
            return _pchip_edge_slope(h[n - 2], h[n - 3], sec[n - 2], sec[n - 3]) \
                if n > 2 else sec[0]

        d_i, d_j = _slope(i), _slope(i + 1)
        if lnf < self.lnf[0]:                       # power-law continuation
            return vals[0] + d_i * (lnf - self.lnf[0])
        if lnf > self.lnf[-1]:
            return vals[n - 1] + d_j * (lnf - self.lnf[-1])
        return _hermite((lnf - self.lnf[i]) / h[i], h[i],
                        vals[i], vals[i + 1], d_i, d_j)

    def _ln_formula(self, lnB: np.ndarray, f_hz: float) -> np.ndarray:
        """ln of the fitted formula; −inf where the record has no coefficients."""
        with np.errstate(divide="ignore"):
            return np.log(self.bertotti_w_per_m3(np.exp(lnB), f_hz))

    def _ln_beyond_f(self, lnB: np.ndarray, f_hz: float) -> np.ndarray:
        """ln P at a scalar f, carried on beyond the last measured frequency by
        the larger of the table's trend and the formula's law, and below the
        first one by the law."""
        out = self._ln_surface(lnB, f_hz)
        lnf = math.log(max(float(f_hz), 1e-9))
        k = -1 if lnf > self.lnf[-1] else 0 if lnf < self.lnf[0] else None
        if k is None:
            return out
        f_e = float(self.f[k])
        law = (self._ln_surface(lnB, f_e) + self._ln_formula(lnB, f_hz)
               - self._ln_formula(lnB, f_e))
        more = np.where(np.isfinite(law), law - out, 0.0)
        if k == 0:
            return out + more
        s = float(_smoothstep(np.asarray((lnf - self.lnf[k]) / self._ln_f_blend)))
        return out + s * np.maximum(more, 0.0)

    def _ln_loss(self, lnB: np.ndarray, f_hz: float) -> np.ndarray:
        """ln P everywhere: the measured surface inside the envelope, the
        extrapolation of the module docstring outside it.  Scalar f."""
        out = self._ln_beyond_f(lnB, f_hz)
        ln_e = math.log(self.envelope_b(f_hz))
        hi = lnB > ln_e + 1e-12
        if not np.any(hi):
            return out
        edge = np.array([ln_e])
        law = (self._ln_beyond_f(edge, f_hz)[0] + self._ln_formula(lnB[hi], f_hz)
               - self._ln_formula(edge, f_hz)[0])
        s = _smoothstep((lnB[hi] - ln_e) / self._ln_b_blend)
        out = out.copy()
        out[hi] = np.where(np.isfinite(law), (1.0 - s) * out[hi] + s * law, out[hi])
        return out

    def bertotti_w_per_m3(self, B: np.ndarray, f_hz: float) -> np.ndarray:
        """The three-coefficient form, at the SAME (B, f)."""
        f = float(f_hz)
        return (self.kh * f * B ** 2 + self.kc * f ** 2 * B ** 2
                + self.ke * f ** 1.5 * np.power(np.maximum(B, 0.0), 1.5))

    def w_per_m3(self, B: np.ndarray, f_hz: float,
                 excursion: Optional[dict] = None,
                 weight: Optional[np.ndarray] = None) -> np.ndarray:
        """Sinusoidal loss density [W/m³ of steel] at peak induction ``B``.

        ``excursion``, when a dict is passed, accumulates what left the measured
        envelope so ONE line can be logged per solve instead of one per element.
        It is accounted in WATTS, not in volume: ``w_out`` is the part of the
        answer read outside the table (``w_out_f`` beyond its frequencies, the
        rest above its induction), ``w_all`` the total.  Volume-weighting would
        report an alarming fraction for a machine whose 20 kHz harmonics are
        outside the table at 8 mT and contribute nothing.
        """
        B = np.asarray(B, float)
        out = np.zeros(B.shape, float)
        # Every nonzero induction is billed (no amplitude floor — owner
        # 2026-09-24); below the lowest measured point the curve continues as
        # the measured end power law, so a tiny B gives a tiny loss, and B = 0
        # is exactly zero loss (the limit), the only point excluded — its log
        # does not exist.
        live = B > 0.0
        if not live.any():
            return out
        Bl = B[live]
        out[live] = np.exp(self._ln_loss(np.log(Bl), f_hz))

        if excursion is not None:
            w = (np.ones(B.shape) if weight is None
                 else np.asarray(weight, float) * np.ones(B.shape))
            watts = out[live] * w[live]
            u = self.outsideness(Bl, f_hz)
            beyond = np.where(u > 0.0, watts, 0.0)
            f_out = not (self.f[0] * (1.0 - 1e-12) <= float(f_hz)
                         <= self.f[-1] * (1.0 + 1e-12))
            excursion["w_all"] = excursion.get("w_all", 0.0) + float(watts.sum())
            excursion["w_out"] = excursion.get("w_out", 0.0) + float(beyond.sum())
            excursion["w_out_f"] = (excursion.get("w_out_f", 0.0)
                                    + (float(watts.sum()) if f_out else 0.0))
            excursion.setdefault("f_lo", float(self.f[0]))
            excursion.setdefault("f_hi", float(self.f[-1]))
            if beyond.size and float(beyond.max()) > excursion.get("w_worst", 0.0):
                k = int(np.argmax(beyond))
                excursion.update({
                    "w_worst": float(beyond[k]), "u": float(u[k]),
                    "B": float(Bl[k]), "f": float(f_hz),
                    "B_env": self.envelope_b(f_hz)})
        return out


# ---------------------------------------------------------------------------
# Per-record activation + cache
# ---------------------------------------------------------------------------
_cache: Dict[tuple, Optional[MeasuredLossSurface]] = {}


def clear_cache() -> None:
    """Drop every built surface — the library file changed underneath us."""
    _cache.clear()


def usable_curves(steel: Any) -> Tuple[List[float], List[List[Tuple[float, float]]]]:
    """The measured curves of a record a surface can be built from:
    ``(frequencies [Hz], point lists)``."""
    freqs: List[float] = []
    data: List[List[Tuple[float, float]]] = []
    for fk, curve in dict(getattr(steel, "core_loss_curves", {}) or {}).items():
        try:
            f = float(str(fk).lower().replace("hz", ""))
            pts = [(float(b), float(p)) for b, p in curve
                   if float(b) > 0.0 and float(p) > 0.0]
        except (TypeError, ValueError):
            continue
        if f > 0 and len(pts) >= MIN_POINTS_PER_CURVE:
            freqs.append(f)
            data.append(pts)
    return freqs, data


def wants_surface(steel: Any) -> bool:
    """Is this record billed from its measured table?  Yes for every steel that
    carries a usable one (owner 2026-12-24), whatever its ``core_loss_model``
    field says."""
    return steel is not None and len(usable_curves(steel)[0]) >= MIN_FREQ_CURVES


def get_surface(steel: Any, bertotti: Tuple[float, float, float]
                ) -> Optional[MeasuredLossSurface]:
    """The record's measured surface, or ``None`` when it carries no usable
    table (the three-coefficient formula is then all there is).

    ``bertotti`` is the (k_h, k_c, k_e) the caller would otherwise use — the
    surface carries it for the law of the extrapolation, so the two models can
    never disagree about what the formula is.
    """
    if steel is None:
        return None
    curves = dict(getattr(steel, "core_loss_curves", {}) or {})
    if not curves:
        return None
    key = (str(getattr(steel, "name", "?")), len(curves),
           sum(len(c) for c in curves.values()),
           round(float(getattr(steel, "density", 0.0)), 6),
           round(bertotti[0], 9), round(bertotti[1], 12), round(bertotti[2], 9))
    if key in _cache:
        return _cache[key]

    freqs, data = usable_curves(steel)
    if len(freqs) < MIN_FREQ_CURVES:
        log.warning(
            "core loss | %s carries only %d usable frequency curve(s) (need %d) "
            "— falling back to the three-coefficient Bertotti fit",
            getattr(steel, "name", "?"), len(freqs), MIN_FREQ_CURVES)
        _cache[key] = None
        return None
    surf = MeasuredLossSurface(
        getattr(steel, "name", "?"), freqs, data,
        float(getattr(steel, "density", 7650.0)),
        str(getattr(steel, "core_loss_curve_unit", "w_per_kg")), bertotti)
    _cache[key] = surf
    return surf
