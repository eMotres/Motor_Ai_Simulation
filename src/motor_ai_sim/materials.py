"""Materials library loader for electric motor EM simulation.

Loads material data from config/materials_library.yaml (every value traced
to a manufacturer data sheet, standard or handbook) and exposes typed dataclasses for use in the
simulation pipeline.

Usage
-----
>>> from motor_ai_sim.materials import get_material, list_materials
>>> steel = get_material('steel', 'JFE_10JNEX900')
>>> steel.sigma, steel.stacking_factor
(2000000.0, 0.9)
>>> steel.bh_curve   # list of [H, B] pairs
>>> magnet = get_material('magnet', 'N52UH')      # every magnet card: 20 °C
>>> magnet.Br, magnet.at_temperature(150.0).Br
(1.43, 1.2069)
"""

from __future__ import annotations

import logging
import math
import os
import re
import time
from dataclasses import dataclass, field, fields as dataclass_fields, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Literal

import yaml

_log = logging.getLogger(__name__)

#: Vacuum permeability — the same constant simulation/field_ops.py uses, spelled
#: the same way, so a curve converted here and read back there round-trips.
MU0 = 4e-7 * math.pi

# ---------------------------------------------------------------------------
# Path
# ---------------------------------------------------------------------------
_LIB_PATH = Path(__file__).parent.parent.parent / "config" / "materials_library.yaml"

#: The repo copy, and the value ``_LIB_PATH`` starts at.  Kept separately so
#: :func:`_lib_path` can tell "nobody moved it" from "a test pointed it
#: somewhere" — ``tests/test_bearings.py`` monkeypatches ``_LIB_PATH`` and must
#: keep winning outright.
_DEFAULT_LIB_PATH = _LIB_PATH


def _lib_path() -> Path:
    """Where the library is read from.

    Migration Stage 2: ``shared/`` owns the libraries — materials, bearings, the
    fusion map — because they are ONE machine-wide answer that every workspace
    quotes and no workspace may edit.  So a shared copy wins when there is one.
    Two deliberate exceptions keep today's installs and the suite intact:
    a ``_LIB_PATH`` somebody moved wins outright (that is a test pointing at a
    fixture), and with no shared copy on disk the repo file answers, which is
    what the pytest sandbox — a tmp dir holding only the machine file — gets.
    """
    if _LIB_PATH != _DEFAULT_LIB_PATH:
        return _LIB_PATH
    try:
        from motor_ai_sim.workspace import shared_root
        p = Path(str(shared_root())) / _DEFAULT_LIB_PATH.name
        if p.is_file():
            return p
    except Exception:                           # noqa: BLE001
        pass
    return _LIB_PATH


# ---------------------------------------------------------------------------
# Private overlay (supplier documents received privately)
# ---------------------------------------------------------------------------
#: Env var naming the checkout of the private data repo (motor-ai-sim-private).
#: Values derived from supplier documents that were NOT published by the
#: supplier (lot test reports, typical-value tables sent on request) live there
#: in ``config/materials_overrides.yaml`` and never in this public library.
PRIVATE_DATA_ENV = "MOTOR_AI_SIM_PRIVATE_DATA"
_OVERLAY_REL = Path("config") / "materials_overrides.yaml"


def _private_overlay_path() -> Optional[Path]:
    root = os.environ.get(PRIVATE_DATA_ENV, "").strip()
    if not root:
        return None
    p = Path(root) / _OVERLAY_REL
    return p if p.is_file() else None


def _merge_card(base: dict, over: dict) -> dict:
    """Field-level overlay of one material card.

    Scalars/curves in ``over`` replace the public value; ``sources`` lists are
    appended (the public citations stay visible) and ``prov`` dicts merged, so
    every overridden field keeps a provenance entry naming the private source.
    """
    out = dict(base)
    for k, v in over.items():
        if k == "sources" and isinstance(v, list):
            out[k] = list(base.get(k) or []) + list(v)
        elif k == "prov" and isinstance(v, dict):
            merged = dict(base.get(k) or {})
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    out["private_overlay"] = True
    return out


def _apply_private_overlay(lib: dict) -> dict:
    """Return ``lib`` with the private overrides applied (no-op without them)."""
    p = _private_overlay_path()
    if p is None or not isinstance(lib, dict):
        return lib
    try:
        with p.open("r", encoding="utf-8") as f:
            over = yaml.safe_load(f) or {}
    except Exception as e:                      # noqa: BLE001
        _log.warning("private materials overlay %s unreadable (%s) — ignored", p, e)
        return lib
    out = dict(lib)
    for section, cards in over.items():
        if not isinstance(cards, dict):
            continue
        sec = dict(out.get(section) or {})
        for name, card in cards.items():
            if not isinstance(card, dict):
                continue
            base = sec.get(name)
            sec[name] = _merge_card(base, card) if isinstance(base, dict)                 else dict(card, private_overlay=True)
        out[section] = sec
    return out


# Module-level cache
_library: Optional[dict] = None
_lib_mtime: float = 0.0      # mtime of the YAML the cached copy was parsed from
_lib_from: str = ""      # which FILE the cached copy came from
_lib_checked: float = 0.0    # monotonic clock of the last mtime probe
# The library used to be read exactly ONCE per process, so a material added or
# edited on disk stayed invisible — to the API *and* to the in-process solver —
# until a restart, which silently made a run use the wrong magnet.  The cache now
# follows the file.  The mtime is probed at most this often so the solver's
# per-element lookups don't turn into a syscall storm.
_MTIME_PROBE_S = 1.0


def _load() -> dict:
    """Load the materials library YAML, re-reading it when the file changes."""
    global _library, _lib_mtime, _lib_checked, _lib_from
    now = time.monotonic()
    if _library is not None and (now - _lib_checked) < _MTIME_PROBE_S:
        return _library
    _p = _lib_path()
    if not _p.exists():
        if _library is not None:
            return _library          # file vanished mid-session: keep serving it
        raise FileNotFoundError(f"Materials library not found: {_p}")
    _lib_checked = now
    mtime = _p.stat().st_mtime
    _ov = _private_overlay_path()
    if _ov is not None:
        # an edit of the private overlay must invalidate the cache as well
        mtime = max(mtime, _ov.stat().st_mtime)
    if _library is not None and mtime == _lib_mtime and _lib_from == str(_p):
        return _library
    try:
        with _p.open("r", encoding="utf-8") as f:
            parsed = yaml.safe_load(f)
    except Exception as e:                      # noqa: BLE001
        # Half-written or malformed edit: keep the last good copy rather than
        # taking the whole solver down mid-run.  The next probe retries.
        if _library is not None:
            _log.warning("materials_library.yaml unreadable (%s) — keeping the "
                         "previously loaded copy", e)
            return _library
        raise
    _library = _apply_private_overlay(parsed)
    _lib_mtime = mtime
    _lib_from = str(_p)
    _bertotti_fit_cache.clear()      # derived fits belong to the old file
    _clear_surface_cache()           # …and so do the interpolated P(B,f) surfaces
    return _library


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

BHPoint = Tuple[float, float]       # (H [A/m], B [T])
CoreLossCurve = List[Tuple[float, float]]  # (B [T], P [unit])


@dataclass
class SteelMaterial:
    """Electrical steel / SMC core material."""
    name: str
    description: str = ""
    form: str = "laminated"          # 'laminated' | 'solid'
    sigma: float = 0.0               # S/m
    density: float = 7650.0          # kg/m³
    thermal_conductivity: Optional[float] = None   # W/(m·K)
    specific_heat: Optional[float] = None          # J/(kg·K)
    stacking_factor: float = 0.97
    # Strip thickness [mm] as the datasheet states it.  Not used by the solve —
    # the classical eddy term rides on the fitted k_c, which already carries
    # d²σ/12 — but it is the spec that EXPLAINS k_f and k_c, and a record whose
    # loss curves cannot be traced back to a thickness is a record nobody can
    # check.  Optional: the older library entries do not carry it.
    thickness_mm: Optional[float] = None

    # The text of the record, a description only: every record with a usable measured table P(B, f) is billed from the table
    # and the others from the three coefficients, whatever stands here (core_loss_surface.wants_surface, owner 2026-12-24).
    # Kept as written: the text is part of the material fingerprints of stored states.
    core_loss_model: str = "bertotti"
    core_loss_kh: float = 0.0        # W/(m³·Hz·T²)
    core_loss_kc: float = 0.0        # W/(m³·Hz²·T²)
    core_loss_ke: float = 0.0        # W/(m³·Hz^1.5·T^1.5)
    # Unit for the measured core_loss_curves tabular data (NOT for kh/kc/ke).
    # kh/kc/ke always give W/m³ (see header comments in materials_library.yaml).
    core_loss_curve_unit: str = "w_per_kg"

    bh_curve: List[BHPoint] = field(default_factory=list)
    core_loss_curves: Dict[str, CoreLossCurve] = field(default_factory=dict)

    # ── MECHANICAL (added 2026-09-05 for the rotor centrifugal solve) ───────
    # Optional so an older record still parses; the structural solver raises a
    # 422 naming the missing key rather than inventing one.
    youngs_modulus_gpa: Optional[float] = None      # GPa
    poisson_ratio: Optional[float] = None           # -
    yield_strength_mpa: Optional[float] = None      # MPa (0.2 % proof, or TRS for SMC)

    @property
    def mu_r_initial(self) -> float:
        """Approximate initial relative permeability from first BH point."""
        mu0 = 4e-7 * 3.14159265
        if len(self.bh_curve) >= 2:
            h, b = self.bh_curve[1]
            if h > 0:
                return b / (mu0 * h)
        return 1000.0

    def core_loss_w_per_m3(self, f_hz: float, b_peak_t: float) -> float:
        """Bertotti core loss in **W/m³**.

        P = kh·f·B² + kc·f²·B² + ke·f^1.5·B^1.5

        Coefficients kh/kc/ke are in W/(m³·Hz·T²), W/(m³·Hz²·T²),
        W/(m³·Hz^1.5·T^1.5) respectively.
        """
        return (
            self.core_loss_kh * f_hz * b_peak_t ** 2
            + self.core_loss_kc * f_hz ** 2 * b_peak_t ** 2
            + self.core_loss_ke * f_hz ** 1.5 * b_peak_t ** 1.5
        )

    def core_loss_w_per_kg(self, f_hz: float, b_peak_t: float) -> float:
        """Bertotti core loss in **W/kg** (divides by density)."""
        if self.density <= 0:
            raise ValueError("Density must be > 0 to convert W/m³ → W/kg")
        return self.core_loss_w_per_m3(f_hz, b_peak_t) / self.density

    # Keep a convenience alias matching the old name
    def core_loss(self, f_hz: float, b_peak_t: float) -> float:
        """Alias for core_loss_w_per_m3 (backward compat)."""
        return self.core_loss_w_per_m3(f_hz, b_peak_t)


class MagnetTemperatureError(ValueError):
    """A magnet temperature was asked for that the card cannot answer.

    Raised where the REQUEST is made, not where a property is read: a card with
    no reference temperature or no temperature coefficients cannot be moved off
    its quoted point, and quietly returning the unscaled card would answer a
    different question than the one asked — the same silent-fallback failure
    ``UnknownMaterialError`` exists to prevent (F6).
    """


@dataclass
class MagnetMaterial:
    """Permanent magnet material.

    Every library card is the grade quoted at 20 °C (``temperature_c``, owner
    2026-10-30) and ``at_temperature`` derives it at any other temperature: Br
    and Hcj walk on the two reversible coefficients below and the curve is
    regenerated by ``demag_model`` (or, on a card without one, carried by the
    intrinsic stretch).  A derived copy keeps ITS temperature in
    ``temperature_c`` and coefficients re-referenced to it.  See the magnet
    section header of ``config/materials_library.yaml``.
    """
    name: str
    description: str = ""
    Br: float = 0.0        # Remanence [T]
    Hc: float = 0.0        # Coercivity [A/m]
    mu_rec: float = 1.0    # Recoil permeability (dimensionless)
    sigma: float = 0.0     # S/m (for eddy-current loss)
    density: float = 7500.0  # kg/m³
    thermal_conductivity: Optional[float] = None   # W/(m·K)  (NdFeB ≈ 8)
    specific_heat: Optional[float] = None           # J/(kg·K) (NdFeB ≈ 460)

    bh_curve: List[BHPoint] = field(default_factory=list)

    # ── TEMPERATURE (added 2026-09-08, phase 1 of the EM-thermal coupling) ──
    # ``temperature_c`` is the card's REFERENCE temperature T_ref (it used to be
    # pure metadata — the solver did not correct magnets at all).  The two
    # coefficients are %/K, referenced to T_ref, and are what ``at_temperature``
    # needs; a card carrying none can still be used AS QUOTED, it just cannot be
    # asked for another temperature.
    temperature_c: Optional[float] = None      # °C, T_ref of this card
    alpha_br_pct_per_k: Optional[float] = None  # %/K, dBr/dT   (negative: NdFeB)
    beta_hcj_pct_per_k: Optional[float] = None  # %/K, dHcj/dT  (negative: NdFeB,
                                                #      POSITIVE for Fe16N2)

    # ── THE GRADE'S MAXIMUM WORKING TEMPERATURE (added 2026-09-15) ──────────
    # NOT ``temperature_c``, which is the temperature this card was MEASURED
    # at: F52SH_120C is a 150 °C-class magnet whose card happens to be quoted
    # at 120 °C.  This is the temperature above which the manufacturer does not
    # warrant the magnet — the number the report's magnet-temperature rule is
    # judged against.  ``None`` on a card whose grade does not state one (the
    # Fe16N2 research records), and the report then falls back to the
    # coercivity class it reads off the name and says that it assumed.
    max_working_temp_c: Optional[float] = None  # °C

    # ── MECHANICAL (added 2026-09-05 for the rotor centrifugal solve) ───────
    # A sintered magnet is brittle: it is checked in TENSION, not against a
    # yield, and it is ~12x stronger in compression.
    youngs_modulus_gpa: Optional[float] = None       # GPa
    poisson_ratio: Optional[float] = None            # -
    tensile_strength_mpa: Optional[float] = None     # MPa
    compressive_strength_mpa: Optional[float] = None  # MPa

    # ── ONE 20 °C CARD PER GRADE (owner 2026-10-30) ─────────────────────────
    # How the 2nd-quadrant curve is GENERATED at any temperature from the
    # grade's 20 °C data (see ``_derive_curve``).  ``None`` on a card whose curve
    # is a fixed table (the Fe16N2 research records): those still move by the
    # intrinsic scaling below.  The parser adds ``ref`` — the card's own
    # temperature, Br and coefficients — and every derived copy keeps it, so a
    # copy at 150 °C asked for 90 °C is derived from 20 °C, never from itself.
    demag_model: Optional[Dict] = None
    # The 20 °C library card a former per-temperature name resolved to
    # ('N52UH' for 'N52UH_150C'); ``None`` on a library card.
    grade_card: Optional[str] = None

    @property
    def energy_product_kj_m3(self) -> float:
        """Maximum energy product BHmax ≈ Br·Hc/4  [kJ/m³]."""
        return self.Br * self.Hc / 4 / 1000

    @property
    def h_knee(self) -> Optional[float]:
        """The demagnetisation knee field [A/m] the SOLVER reads off this card.

        Exactly ``fem_solver_2d``'s and ``simulation/demag.py``'s rule — one
        definition, so a test and the solve cannot each pick a
        different point of the same curve.  ``None`` when the card has no
        2nd-quadrant curve (the linear-model magnets).

        NOT for showing: on most cards it is the intrinsic coercivity, where the
        magnet is gone.  What a reader is shown is :attr:`knee`.
        """
        bh = self.bh_curve
        if not bh or len(bh) < 2:
            return None
        return float(bh[1][0] if bh[0][1] <= 0 else bh[0][0])

    @property
    def knee(self) -> Optional[Tuple[float, float]]:
        """``(H [A/m], B [T])`` from which 2 % of Br does not come back: THE knee
        every page and report shows (``demag_limit.knee_point``)."""
        from motor_ai_sim.demag_limit import knee_point
        return knee_point(self.bh_curve)

    # ------------------------------------------------------------------
    # Temperature
    # ------------------------------------------------------------------
    def at_temperature(self, temp_c: Optional[float]) -> "MagnetMaterial":
        """This card's properties at ``temp_c`` — a SCALED COPY, never in place.

        The model (documented in full in the YAML's magnet section header):

            dT        = temp_c - temperature_c
            Br(T)     = Br     * (1 + alpha*dT)
            H_knee(T) = H_knee * (1 + beta *dT)

        and the 2nd-quadrant curve is carried across through the INTRINSIC
        curve, because that is the one the two coefficients actually describe:
        for each point J = B - mu0*H, then J -> J*(1 + alpha*dT),
        H -> H*(1 + beta*dT), B' = J' + mu0*H'.  Scaling B directly instead
        would slide the knee and the remanence by the same factor, which is the
        one thing every datasheet says does not happen.

        ``mu_rec`` is NOT scaled — the recoil permeability of sintered NdFeB is
        temperature-independent to within a percent over any service range.
        ``Hc`` follows the card's own identity Hc = Br/(mu0*mu_rec) where the
        card obeys it (every NdFeB card here does, to 0.03 %); a card that does
        not — the Fe16N2 records, whose Hc is read off the curve's B = 0
        crossing — has its Hc scaled with Br instead, so the number keeps
        meaning what it meant.

        ``temp_c=None`` returns an identical copy (the no-temperature-requested
        path: today's numbers, bit for bit).  dT = 0 does too — short-circuited
        rather than run through the algebra, so a round-trip through
        J = B - mu0*H cannot move the last bit of a curve point.

        Raises ``MagnetTemperatureError`` when a temperature is asked for and
        the card cannot answer it.
        """
        if temp_c is None:
            return replace(self)
        t = float(temp_c)
        if not math.isfinite(t):
            raise MagnetTemperatureError(
                f"magnet {self.name!r}: magnet_temp_c must be a finite "
                f"temperature in °C; got {temp_c!r}")
        if self.temperature_c is None:
            raise MagnetTemperatureError(
                f"magnet {self.name!r} carries no `temperature_c`, so there is "
                f"no reference temperature to correct from — it cannot be "
                f"evaluated at {t:g} °C. Add `temperature_c` (the temperature "
                f"the card's Br and B-H curve were measured at) to the card.")
        dT = t - float(self.temperature_c)
        if dT == 0.0:
            return replace(self)
        if _model_kind(self.demag_model):
            return self._derived_at(t)
        if self.alpha_br_pct_per_k is None or self.beta_hcj_pct_per_k is None:
            raise MagnetTemperatureError(
                f"magnet {self.name!r} is quoted at "
                f"{float(self.temperature_c):g} °C and was asked for {t:g} °C, "
                f"but it carries no temperature coefficients "
                f"(`alpha_br_pct_per_k`, `beta_hcj_pct_per_k`). Add them to "
                f"the card, or run this magnet at its own temperature.")
        a_fac = 1.0 + float(self.alpha_br_pct_per_k) / 100.0 * dT
        b_fac = 1.0 + float(self.beta_hcj_pct_per_k) / 100.0 * dT
        if a_fac <= 0.0 or b_fac <= 0.0:
            raise MagnetTemperatureError(
                f"magnet {self.name!r}: {t:g} °C is {dT:+.0f} K from the card's "
                f"{float(self.temperature_c):g} °C reference, which the linear "
                f"model takes past Br = 0 or Hcj = 0 (Br x{a_fac:.3f}, "
                f"Hcj x{b_fac:.3f}). The material is above its Curie / total-"
                f"loss point in this model — refuse rather than return a "
                f"negative magnet.")

        Br_new = float(self.Br) * a_fac
        # Hc: keep whatever the card's own number MEANS.  The NdFeB cards define
        # it as Br/(mu0*mu_rec) — the linear model's normal coercivity, which is
        # what the FEM magnet source is built from — and the identity has to
        # survive the temperature change.  The Fe16N2 cards do NOT: their Hc is
        # read off the curve's B = 0 crossing and is a third of that, so
        # recomputing it from the identity would triple a number that means
        # something else.  Deciding by what the card ACTUALLY holds (rather than
        # by its mu_rec band) also keeps the mapping continuous at dT -> 0.
        mu_rec = float(self.mu_rec) if float(self.mu_rec) > 0 else 1.0
        Hc_ident = float(self.Br) / (MU0 * mu_rec)
        if self.Hc and abs(Hc_ident - float(self.Hc)) <= 0.01 * abs(float(self.Hc)):
            Hc_new = Br_new / (MU0 * mu_rec)          # the linear model's identity
        else:
            Hc_new = float(self.Hc) * a_fac           # …else it scales with Br

        return replace(
            self,
            Br=Br_new,
            Hc=Hc_new,
            bh_curve=_scale_demag_curve(self.bh_curve, a_fac, b_fac),
            temperature_c=t,
            # The coefficients are referenced to T_ref, so the copy's own pair
            # must be re-referenced to ITS temperature or a second call would
            # apply the wrong slope.  (Same algebra as the YAML header's
            # coeff(T_ref) = coeff(20)/(1 + coeff(20)*(T_ref - 20)).)
            alpha_br_pct_per_k=float(self.alpha_br_pct_per_k) / a_fac,
            beta_hcj_pct_per_k=float(self.beta_hcj_pct_per_k) / b_fac,
        )

    def _derived_at(self, t: float) -> "MagnetMaterial":
        """The card at ``t`` °C GENERATED from its 20 °C reference (``demag_model``).

        Br(T) and Hcj(T) walk linearly from the reference on its own alpha/beta
        (the datasheet's, quoted at 20 °C), and the curve is drawn afresh at T
        by the model's generator — the same construction that produced the
        per-temperature cards the library held until 2026-10-30, so a former
        ``N52UH_150C`` comes back bit for bit.  Quantised to the precision the
        library stores (Br 0.1 mT, H 1 A/m, B 0.1 mT; Hc from the unrounded
        Br), which is what makes that comparison exact rather than close.
        """
        model = self.demag_model or {}
        ref = model.get("ref") or {}
        t_ref = float(ref["t_c"])
        dT = t - t_ref
        alpha, beta = float(ref["alpha"]), float(ref["beta"])
        a_fac = 1.0 + alpha / 100.0 * dT
        b_fac = 1.0 + beta / 100.0 * dT
        if a_fac <= 0.0 or b_fac <= 0.0:
            raise MagnetTemperatureError(
                f"magnet {self.name!r}: {t:g} °C is {dT:+.0f} K from the card's "
                f"{t_ref:g} °C reference, which the linear model takes past "
                f"Br = 0 or Hcj = 0 (Br x{a_fac:.3f}, Hcj x{b_fac:.3f}). The "
                f"material is above its Curie / total-loss point in this model "
                f"— refuse rather than return a negative magnet.")
        mu_rec = float(self.mu_rec) if float(self.mu_rec) > 0 else 1.0
        br_x = float(ref["Br"]) * a_fac
        hcj = float(model["hcj_a_m"]) * b_fac
        return replace(
            self,
            Br=round(br_x, 4),
            Hc=float(round(br_x / (MU0 * mu_rec))),
            bh_curve=_derive_curve(model, br_x, hcj, mu_rec),
            temperature_c=t,
            alpha_br_pct_per_k=round(alpha / a_fac, 4),
            beta_hcj_pct_per_k=round(beta / b_fac, 4),
        )

    def hcj_at(self, temp_c: Optional[float] = None) -> Optional[float]:
        """Intrinsic coercivity Hcj [A/m, positive] at ``temp_c`` (the card's
        own temperature when ``None``) — ``None`` on a card with no model."""
        model = self.demag_model or {}
        if not _model_kind(model):
            return None
        ref = model.get("ref") or {}
        t = float(self.temperature_c if temp_c is None else temp_c)
        return float(model["hcj_a_m"]) * (
            1.0 + float(ref["beta"]) / 100.0 * (t - float(ref["t_c"])))


# ---------------------------------------------------------------------------
# The 2nd-quadrant curve, GENERATED at any temperature (owner 2026-10-30)
# ---------------------------------------------------------------------------
# Two generators, one per family the library holds; both are the exact
# constructions behind the former per-temperature cards (tests/
# test_magnet_cards_20c.py compares them point for point).  Points run most
# negative H first, like every curve in the library.

#: knee_quadratic — the manufacturer-sheet cards (N52UH, F52SH, F45SH):
#: linear recoil (mu_rec) from Br to the knee at ``knee_frac``·Hcj, a quadratic
#: collapse of the intrinsic polarisation to J = 0 at Hcj, and one point past it
#: at 1.03·Hcj with J = -Br/2.  point[1] is Hcj itself — the solver's knee.
_RECOIL_FRACS = (0.95, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0)


def _curve_knee_quadratic(br: float, hcj: float, mu_rec: float,
                          knee_frac: float) -> List[Tuple[float, float]]:
    hk = float(knee_frac) * hcj
    jk = br - MU0 * (mu_rec - 1.0) * hk
    pts = [(-1.03 * hcj, -br / 2.0), (-hcj, 0.0)]
    for s in (0.75, 0.5, 0.25):
        pts.append((-(hk + s * (hcj - hk)), jk * (1.0 - s * s)))
    pts.append((-hk, jk))
    for f in _RECOIL_FRACS:
        h = -hk * f
        pts.append((h, br + MU0 * (mu_rec - 1.0) * h))
    return [(h, j + MU0 * h) for h, j in pts]


def _curve_tanh_knee(br: float, hcj: float, mu_rec: float, x0: float, w: float,
                     x_end: float = 1.02) -> List[Tuple[float, float]]:
    """tanh_knee — the N45EH card (no manufacturer sheet; shape fitted to the
    two hand-made cards it replaces): J = J_recoil(H)·½(1 - tanh((|H|/Hcj - x0)/w)).

    Truncated at its B = 0 crossing like the cards it replaces: point[0] lies
    below B = 0 at ``x_end``·Hcj, point[1] IS the crossing (the solver's knee),
    then the curve up to Br — every 0.035·Hcj on the recoil line and every
    0.01·Hcj through the knee.
    """
    def b_of(h: float) -> float:
        x = -h / hcj
        j = (br + MU0 * (mu_rec - 1.0) * h) * 0.5 * (1.0 - math.tanh((x - x0) / w))
        return j + MU0 * h

    xs: List[float] = []
    x = 0.0
    while x <= x0 - 4.0 * w + 1e-12:
        xs.append(x)
        x = round(x + 0.035, 6)
    x = math.ceil((xs[-1] + 1e-9) / 0.01) * 0.01
    while x < x_end:
        xs.append(round(x, 6))
        x += 0.01
    # The B = 0 crossing on the analytic curve (bisection, not interpolation).
    lo, hi = None, None
    for xa, xb in zip(xs, xs[1:]):
        if b_of(-xa * hcj) > 0.0 >= b_of(-xb * hcj):
            lo, hi = xa, xb
            break
    if lo is None:              # no crossing before x_end: keep the whole curve
        pts = [(-xx * hcj, b_of(-xx * hcj)) for xx in xs]
        return list(reversed(pts))
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if b_of(-mid * hcj) > 0.0:
            lo = mid
        else:
            hi = mid
    x_cross = 0.5 * (lo + hi)
    pts = [(-x_end * hcj, b_of(-x_end * hcj)), (-x_cross * hcj, 0.0)]
    pts += [(-xx * hcj, b_of(-xx * hcj)) for xx in reversed(xs) if xx < x_cross]
    return pts


_CURVE_GENERATORS = {
    "knee_quadratic": lambda m, br, hcj, mu: _curve_knee_quadratic(
        br, hcj, mu, float(m.get("knee_frac", 0.97))),
    "tanh_knee": lambda m, br, hcj, mu: _curve_tanh_knee(
        br, hcj, mu, float(m["x0"]), float(m["w"]), float(m.get("x_end", 1.02))),
}


def _model_kind(model: Optional[Dict]) -> Optional[str]:
    """The generator a card's ``demag_model`` names, or None (no usable model)."""
    if not isinstance(model, dict):
        return None
    kind = str(model.get("kind") or "")
    if kind not in _CURVE_GENERATORS or model.get("hcj_a_m") is None:
        return None
    if not isinstance(model.get("ref"), dict):
        return None
    return kind


def _derive_curve(model: Dict, br: float, hcj: float,
                  mu_rec: float) -> List[BHPoint]:
    pts = _CURVE_GENERATORS[str(model["kind"])](model, br, hcj, mu_rec)
    # The library's stored precision; -0.0 normalised so a point compares equal.
    return [(float(round(h)) + 0.0, round(b, 4) + 0.0) for h, b in pts]


#: How close to zero a curve's point[1] must sit for the card to count as
#: following the "point[0] below zero, point[1] IS the B = 0 crossing"
#: convention.  The cards that follow it write 0.0000 exactly (N45EH, F45SH,
#: F52SH); the ones that do not are nowhere near (N52UH's point[1] is at
#: B = -0.62 T, Fe16N2's at +1.0 T), so the classification is never a close call.
_B_ZERO_TOL = 0.02      # T


def _scale_demag_curve(bh_curve, a_fac: float, b_fac: float) -> List[BHPoint]:
    """The 2nd-quadrant curve at another temperature.

    Each point goes across through the INTRINSIC curve — J = B - mu0*H, J
    scaled by the Br factor, H by the Hcj factor, B' = J' + mu0*H' — which is
    the transform the two datasheet coefficients actually describe.

    The point ORDER is untouched (most negative H first).  What does need care
    is the convention some cards follow: point[0] below B = 0 and point[1]
    exactly AT the B = 0 crossing, which is the point ``fem_solver_2d`` and
    ``simulation/demag.py`` both read as the demagnetisation knee
    (``bh_curve[1][0]``).  The transform does not preserve that crossing — J and
    H move by different factors, so a point that sat at B = 0 does not stay
    there — so for a card that followed the convention the crossing is
    RE-DERIVED by interpolation on the scaled curve and re-inserted at index 1,
    and any scaled point that ends up on the far (still-negative) side of it is
    dropped.  Inserting the crossing is lossless for the demag rule: the
    interpolated point lies exactly on the piecewise-linear intrinsic curve
    (J = B - mu0*H is affine in both B and H), so the load-line construction
    sees the same curve it saw before, only with the knee readable again.

    A card that never followed the convention (N52UH, Fe16N2) is left as the
    plain scaled curve, and its knee scales by exactly ``b_fac`` — which is what
    makes the library's own N52UH 100/150 pair reproduce each other exactly.
    """
    pts = [(float(h), float(b)) for (h, b) in (bh_curve or [])]
    if len(pts) < 2:
        return list(pts)
    out: List[BHPoint] = []
    for h, b in pts:
        j = b - MU0 * h
        h2 = h * b_fac
        out.append((h2, j * a_fac + MU0 * h2))

    follows = pts[0][1] <= 0.0 and abs(pts[1][1]) <= _B_ZERO_TOL
    if not follows:
        return out

    h_x = None
    for i in range(len(out) - 1):
        b0, b1 = out[i][1], out[i + 1][1]
        if b0 <= 0.0 < b1:
            h0, h1 = out[i][0], out[i + 1][0]
            h_x = h0 + (0.0 - b0) / (b1 - b0) * (h1 - h0)
            break
    if h_x is None:
        # No sign change left on the scaled curve (an extrapolation far enough
        # that the whole 2nd quadrant sits on one side of B = 0).  Nothing to
        # re-derive; hand back the scaled points rather than invent a knee.
        return out
    kept = [p for p in out[1:] if p[0] > h_x]
    return [out[0], (h_x, 0.0)] + kept


@dataclass
class ConductorMaterial:
    """Winding conductor (copper / aluminium)."""
    name: str
    description: str = ""
    sigma: float = 58e6     # S/m
    density: float = 8960.0  # kg/m³
    thermal_conductivity: Optional[float] = None  # W/(m·K)
    specific_heat: Optional[float] = None         # J/(kg·K)
    thermal_alpha: Optional[float] = None         # 1/K  (temperature coeff of resistance)
    wire_width_mm: Optional[float] = None         # for rectangular wire
    wire_height_mm: Optional[float] = None

    # ── MECHANICAL (added 2026-09-05) — a shaft tube is a conductor here ────
    youngs_modulus_gpa: Optional[float] = None    # GPa
    poisson_ratio: Optional[float] = None         # -
    yield_strength_mpa: Optional[float] = None    # MPa (0.2 % proof)

    @property
    def resistivity(self) -> float:
        """Electrical resistivity [Ω·m]."""
        return 1.0 / self.sigma if self.sigma > 0 else float("inf")


RHO_CU_20 = 1.724e-8
ALPHA_CU = 0.00393


def is_copper_conductor(card: Any) -> bool:
    """Copper identity by leading material token, never incidental prose.  Copper-clad aluminium is not copper."""
    name = str(getattr(card, "name", "")).strip().lower()
    if "clad" in name or "alumin" in name:
        return False
    return name == "cu" or name == "copper" or name.startswith((
        "copper_", "copper-", "copper ", "copper("))


def conductor_resistivity_coefficients(card: Any) -> Tuple[float, float]:
    """Return (rho20, alpha) for a winding conductor card."""
    if card is None:
        return RHO_CU_20, ALPHA_CU
    if (getattr(card, "sigma", None) is None
            or not math.isfinite(float(card.sigma)) or float(card.sigma) <= 0.0):
        raise ValueError("winding conductor card must define a positive sigma")
    if is_copper_conductor(card):
        # Preserve the historical copper constants exactly.
        return RHO_CU_20, ALPHA_CU
    alpha = getattr(card, "thermal_alpha", None)
    if alpha is None:
        raise ValueError("winding conductor card must define thermal_alpha")
    if not math.isfinite(float(alpha)):
        raise ValueError("winding conductor card must define finite thermal_alpha")
    return 1.0 / float(card.sigma), float(alpha)


def resolve_winding_conductor():
    """Resolve the assigned slot card, including a request's material override."""
    from motor_ai_sim.config import get_material_assignments
    assignment = dict(get_material_assignments() or {})
    try:
        from motor_ai_sim.material_context import get_request_materials
        context = get_request_materials() or {}
    except ImportError:
        context = {}
    assignment.update({k: v for k, v in (context.get("assignment") or {}).items() if v})
    name = assignment.get("slot")
    if not name:
        return None
    props = (context.get("materials") or {}).get(name)
    card = (material_from_dict("conductor", name, props) if props is not None
            else get_material("conductor", name))
    conductor_resistivity_coefficients(card)
    return card


def winding_resistivity_stamp(card: Any) -> dict:
    """Versioned identity for non-copper stored results and cache keys."""
    if card is None or is_copper_conductor(card):
        return {}
    import hashlib
    import json
    rho20, alpha = conductor_resistivity_coefficients(card)
    fields = (str(card.name), float(card.sigma), rho20, alpha)
    digest = hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()[:16]
    return {"winding_material": str(card.name),
            "winding_resistivity_model": "winding-resistivity-card-v1",
            "winding_resistivity_fingerprint": digest,
            "winding_sigma_s_per_m": float(card.sigma),
            "winding_rho20_ohm_m": rho20,
            "winding_alpha_per_k": alpha}


def winding_conductor_from_summary(summary: Any, fallback_name: Any = None):
    """Use a saved non-copper card snapshot before consulting today's library."""
    saved = summary if isinstance(summary, dict) else {}
    name = saved.get("winding_material") or fallback_name
    rho20 = saved.get("winding_rho20_ohm_m")
    alpha = saved.get("winding_alpha_per_k")
    sigma = saved.get("winding_sigma_s_per_m")
    if rho20 is not None or alpha is not None or sigma is not None:
        if not name or rho20 is None or alpha is None or sigma is None:
            raise ValueError("incomplete winding conductor snapshot")
        rho20 = float(rho20)
        if not math.isfinite(rho20) or rho20 <= 0.0:
            raise ValueError("winding conductor snapshot must have positive rho20")
        card = ConductorMaterial(name=str(name), sigma=float(sigma),
                                 thermal_alpha=float(alpha))
        actual_rho20, _ = conductor_resistivity_coefficients(card)
        if actual_rho20 != rho20:
            raise ValueError("inconsistent winding conductor snapshot")
        return card
    return get_conductor(str(name)) if name else None


def winding_resistivity(card: Any, temp_c: float) -> float:
    """Resistivity of the winding conductor at ``temp_c`` [ohm m]."""
    rho20, alpha = conductor_resistivity_coefficients(card)
    factor = 1.0 + alpha * (float(temp_c) - 20.0)
    if not math.isfinite(factor) or factor <= 0.0:
        raise ValueError("winding resistivity must be positive and finite")
    return rho20 * factor


def conductivity_at(card: Any, temp_c: Optional[float]) -> Tuple[float, str]:
    """``(sigma [S/m], basis)`` of a material card at ``temp_c`` °C.

    A card quotes its conductivity at 20 °C.  With a temperature coefficient of
    resistance on the card (``thermal_alpha``, 1/K at 20 °C — the conductor
    cards carry it) it is ``sigma / (1 + alpha (T - 20))``, the rule the winding
    copper has always been taken to its temperature by.  A card without one (the
    steels), or a run without a temperature, keeps the 20 °C value and the basis
    says so: no coefficient is guessed.
    """
    s20 = float(getattr(card, "sigma", 0.0) or 0.0)
    if s20 <= 0.0:
        return 0.0, "the card has no conductivity"
    if temp_c is None:
        return s20, "card value at 20 C (no temperature given)"
    alpha = getattr(card, "thermal_alpha", None)
    if not alpha:
        return s20, ("card value at 20 C (the card has no temperature "
                     "coefficient of resistance)")
    k = 1.0 + float(alpha) * (float(temp_c) - 20.0)
    if not (math.isfinite(k) and k > 0.0):
        raise ValueError("conductivity of %s at %r C: 1 + alpha (T - 20) = %r"
                         % (getattr(card, "name", "?"), temp_c, k))
    return s20 / k, "card value at 20 C taken to %.4g C" % float(temp_c)


@dataclass
class InsulatorMaterial:
    """Electrical insulator / dielectric / non-magnetic STRUCTURAL part.

    EM-inert in the sense that matters (mu_r ≈ 1 → acts like air in the magnetic
    solve); matters for the thermal model (heat path copper→iron) and for
    mass/cost.  ``sigma`` is usually 0 (a insulation) but is NOT assumed to be:
    a carbon-fibre retaining sleeve conducts a little, and that little is a
    solved eddy loss the machine has to dissipate.

    The last three fields are MECHANICAL and exist for the rotor sleeve's burst
    check (hoop stress at speed against the material's strength).  They are
    optional: a insulation has no reason to carry them and a card that has none
    simply shows no stress row.
    """
    name: str
    description: str = ""
    sigma: float = 0.0                              # S/m  (≈0, dielectric)
    density: float = 1400.0                         # kg/m³
    thermal_conductivity: Optional[float] = None    # W/(m·K)  through-thickness
    thermal_conductivity_axial: Optional[float] = None  # W/(m·K)  in-plane
    specific_heat: Optional[float] = None           # J/(kg·K)
    mu_r: float = 1.0                               # relative permeability (~1)
    tensile_strength_mpa: Optional[float] = None    # MPa, along the fibres
    youngs_modulus_gpa: Optional[float] = None      # GPa, along the fibres
    max_service_temp_c: Optional[float] = None      # °C, matrix limit
    # ── ORTHOTROPY (added 2026-09-05 for the rotor centrifugal solve) ───────
    # A hoop-wound UD sleeve is stiff ALONG the fibres (youngs_modulus_gpa = E1,
    # the hoop direction) and an order of magnitude softer across them.  Without
    # these two the solve would treat the sleeve as isotropic at E1 and
    # under-read both the rotor's radial growth and the magnet clamp.
    youngs_modulus_transverse_gpa: Optional[float] = None  # GPa, E2 (radial)
    shear_modulus_gpa: Optional[float] = None       # GPa, G12
    poisson_ratio: Optional[float] = None           # -, nu12


@dataclass
class CoolantMaterial:
    """Cooling working fluid (liquid coolant or air) for the thermal model.

    EM-inert (sigma≈0, mu_r≈1).  Carries the thermophysical properties consumed
    by the cooling boundary condition in the thermal solver: the convection
    coefficient h(v) (air cross-flow) and the coolant energy balance
    T_out = T_in + P/(ṁ·cp) (liquid).  This is the single source of truth — the
    cooling model reads rho/cp/k/nu/Pr from here, no hard-coded fluid tables.
    """
    name: str
    description: str = ""
    phase: str = "liquid"                           # 'liquid' | 'gas'
    density: float = 1000.0                         # rho  kg/m³
    specific_heat: float = 4186.0                   # cp   J/(kg·K)
    thermal_conductivity: float = 0.60              # k    W/(m·K)
    kinematic_viscosity: float = 1.0e-6             # nu   m²/s
    prandtl: float = 7.0                            # Pr   (dimensionless)
    sigma: float = 0.0                              # S/m  (EM-inert)
    mu_r: float = 1.0                               # relative permeability (~1)

    @property
    def props_tuple(self) -> Tuple[float, float, float, float, float]:
        """(rho, cp, k, nu, Pr) — the tuple consumed by the cooling BC."""
        return (self.density, self.specific_heat, self.thermal_conductivity,
                self.kinematic_viscosity, self.prandtl)


# ---------------------------------------------------------------------------
# Internal parsers
# ---------------------------------------------------------------------------

def _parse_steel(name: str, raw: dict) -> SteelMaterial:
    bh = [tuple(p) for p in raw.get("bh_curve", [])]
    # Sort frequencies numerically ("50Hz" → 50, "1000Hz" → 1000, …)
    # so JSON response preserves ascending order for the frontend.
    raw_curves = raw.get("core_loss_curves", {})
    sorted_freq_keys = sorted(raw_curves.keys(), key=lambda k: int(k.replace("Hz", "")))
    cls_curves = {k: [tuple(p) for p in raw_curves[k]] for k in sorted_freq_keys}

    return SteelMaterial(
        name=name,
        description=raw.get("description", ""),
        form=raw.get("form", "laminated"),
        sigma=float(raw.get("sigma") or 0),
        density=float(raw.get("density") or 7650),
        thermal_conductivity=raw.get("thermal_conductivity"),
        specific_heat=raw.get("specific_heat"),
        stacking_factor=float(raw.get("stacking_factor", 0.97)),
        thickness_mm=(float(raw["thickness_mm"])
                      if raw.get("thickness_mm") is not None else None),
        core_loss_model=raw.get("core_loss_model", "bertotti"),
        core_loss_kh=float(raw.get("core_loss_kh") or 0),
        core_loss_kc=float(raw.get("core_loss_kc") or 0),
        core_loss_ke=float(raw.get("core_loss_ke") or 0),
        core_loss_curve_unit=raw.get("core_loss_curve_unit", "w_per_kg"),
        bh_curve=bh,
        core_loss_curves=cls_curves,
        youngs_modulus_gpa=raw.get("youngs_modulus_gpa"),
        poisson_ratio=raw.get("poisson_ratio"),
        yield_strength_mpa=raw.get("yield_strength_mpa"),
    )


#: Maximum working temperature by NdFeB coercivity class, °C — the industry's
#: class definitions (M 100, H 120, SH 150, UH 180, EH 200, AH 220).  The
#: LOADER's default, used only where a card does not state its own
#: ``max_working_temp_c``, so that a library entry added tomorrow carries the
#: right limit without anyone remembering to type it.
_MAGNET_CLASS_MAX_C: Dict[str, float] = {
    "M": 100.0, "H": 120.0, "SH": 150.0, "UH": 180.0, "EH": 200.0, "AH": 220.0,
}

#: Grade names whose letters are not a coercivity class — no class limit is
#: invented for them (the Fe16N2 research records).
_MAGNET_GRADE_RE = re.compile(r"^[A-Za-z]{1,2}\d{2,3}([A-Za-z]{0,2})")


def magnet_class_max_temp_c(name: str) -> Optional[float]:
    """The class limit read off a magnet grade name — ``None`` when the name
    carries no coercivity class ('N52' is plain N, 'Fe16N2_lab_best' is not a
    graded magnet at all)."""
    m = _MAGNET_GRADE_RE.match(str(name or "").strip())
    if not m:
        return None
    return _MAGNET_CLASS_MAX_C.get((m.group(1) or "").upper())


def _with_model_ref(raw: dict) -> Optional[Dict]:
    """The card's ``demag_model`` with ``ref`` — its OWN temperature, Br and
    coefficients — attached, so a derived copy always walks from the card as
    written.  ``None`` when the card has no model; a model it cannot complete
    (no temperature or coefficients) is kept as written and simply not used."""
    model = raw.get("demag_model")
    if not isinstance(model, dict):
        return None
    out = dict(model)
    if not isinstance(out.get("ref"), dict) and None not in (
            raw.get("temperature_c"), raw.get("Br"),
            raw.get("alpha_br_pct_per_k"), raw.get("beta_hcj_pct_per_k")):
        out["ref"] = {"t_c": float(raw["temperature_c"]), "Br": float(raw["Br"]),
                      "alpha": float(raw["alpha_br_pct_per_k"]),
                      "beta": float(raw["beta_hcj_pct_per_k"])}
    return out


def _parse_magnet(name: str, raw: dict) -> MagnetMaterial:
    bh = [tuple(p) for p in raw.get("bh_curve", [])]
    _mw = raw.get("max_working_temp_c")
    return MagnetMaterial(
        name=name,
        description=raw.get("description", ""),
        Br=float(raw.get("Br") or 0),
        Hc=float(raw.get("Hc") or 0),
        mu_rec=float(raw.get("mu_rec") or 1),
        sigma=float(raw.get("sigma") or 0),
        density=float(raw.get("density") or 7500),
        thermal_conductivity=raw.get("thermal_conductivity"),
        specific_heat=raw.get("specific_heat"),
        bh_curve=bh,
        temperature_c=(float(raw["temperature_c"])
                       if raw.get("temperature_c") is not None else None),
        alpha_br_pct_per_k=(float(raw["alpha_br_pct_per_k"])
                            if raw.get("alpha_br_pct_per_k") is not None else None),
        beta_hcj_pct_per_k=(float(raw["beta_hcj_pct_per_k"])
                            if raw.get("beta_hcj_pct_per_k") is not None else None),
        max_working_temp_c=(float(_mw) if _mw is not None
                            else magnet_class_max_temp_c(name)),
        youngs_modulus_gpa=raw.get("youngs_modulus_gpa"),
        poisson_ratio=raw.get("poisson_ratio"),
        tensile_strength_mpa=raw.get("tensile_strength_mpa"),
        compressive_strength_mpa=raw.get("compressive_strength_mpa"),
        demag_model=_with_model_ref(raw),
    )


def _parse_conductor(name: str, raw: dict) -> ConductorMaterial:
    if "sigma" not in raw or raw["sigma"] is None:
        raise ValueError("conductor material %s must define sigma" % name)
    return ConductorMaterial(
        name=name,
        description=raw.get("description", ""),
        sigma=float(raw["sigma"]),
        density=float(raw.get("density") or 8960),
        thermal_conductivity=raw.get("thermal_conductivity"),
        specific_heat=raw.get("specific_heat"),
        thermal_alpha=raw.get("thermal_alpha"),
        wire_width_mm=raw.get("wire_width_mm"),
        wire_height_mm=raw.get("wire_height_mm"),
        youngs_modulus_gpa=raw.get("youngs_modulus_gpa"),
        poisson_ratio=raw.get("poisson_ratio"),
        yield_strength_mpa=raw.get("yield_strength_mpa"),
    )


def _parse_insulator(name: str, raw: dict) -> InsulatorMaterial:
    return InsulatorMaterial(
        name=name,
        description=raw.get("description", ""),
        sigma=float(raw.get("sigma") or 0.0),
        density=float(raw.get("density") or 1400),
        thermal_conductivity=raw.get("thermal_conductivity"),
        thermal_conductivity_axial=raw.get("thermal_conductivity_axial"),
        specific_heat=raw.get("specific_heat"),
        mu_r=float(raw.get("permeability", 1.0) or 1.0),
        tensile_strength_mpa=raw.get("tensile_strength_mpa"),
        youngs_modulus_gpa=raw.get("youngs_modulus_gpa"),
        max_service_temp_c=raw.get("max_service_temp_c"),
        youngs_modulus_transverse_gpa=raw.get("youngs_modulus_transverse_gpa"),
        shear_modulus_gpa=raw.get("shear_modulus_gpa"),
        poisson_ratio=raw.get("poisson_ratio"),
    )


def _parse_coolant(name: str, raw: dict) -> CoolantMaterial:
    return CoolantMaterial(
        name=name,
        description=raw.get("description", ""),
        phase=raw.get("phase", "liquid"),
        density=float(raw.get("density") or 1000.0),
        specific_heat=float(raw.get("specific_heat") or 4186.0),
        thermal_conductivity=float(raw.get("thermal_conductivity") or 0.60),
        kinematic_viscosity=float(raw.get("kinematic_viscosity") or 1.0e-6),
        prandtl=float(raw.get("prandtl") or 7.0),
        sigma=float(raw.get("sigma") or 0.0),
        mu_r=float(raw.get("permeability", 1.0) or 1.0),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

Category = Literal["steel", "magnet", "conductor", "insulator", "coolant"]

_PARSERS = {
    "steel": _parse_steel,
    "magnet": _parse_magnet,
    "conductor": _parse_conductor,
    "insulator": _parse_insulator,
    "coolant": _parse_coolant,
}

_TYPE_MAP = {
    "steel": SteelMaterial,
    "magnet": MagnetMaterial,
    "conductor": ConductorMaterial,
    "insulator": InsulatorMaterial,
    "coolant": CoolantMaterial,
}


def list_materials(category: Optional[Category] = None) -> Dict[str, List[str]]:
    """Return available material names.

    Parameters
    ----------
    category:
        If given, returns only that category.  Otherwise returns all.

    Returns
    -------
    dict mapping category → list of material names.

    Example
    -------
    >>> list_materials('steel')
    {'steel': ['Somaloy_700HR_5P', 'VACODUR_49_0p20mm_390MPa', ...]}
    """
    lib = _load()
    if category:
        return {category: list(lib.get(category, {}).keys())}
    return {cat: list(lib.get(cat, {}).keys())
            for cat in ("steel", "magnet", "conductor", "insulator", "coolant")}


_DATACLASS_BY_CAT = {
    "steel": SteelMaterial, "magnet": MagnetMaterial, "conductor": ConductorMaterial,
    "insulator": InsulatorMaterial, "coolant": CoolantMaterial,
}


def material_from_dict(category: Category, name: str, d: dict):
    """Build a material dataclass from a GET-library-format dict (the shape served
    by /api/materials/library — i.e. the admin-managed GLOBAL layer). Robust to
    extra/missing keys; pure properties (resistivity, energy_product, mu_r_initial)
    are not fields and are ignored.

    ``core_loss_curves`` is CARRIED, not dropped. It used to be skipped as
    "display-only, the solver uses kh/kc/ke" — which stopped being true when
    ``effective_bertotti`` started preferring a fit over the measured curves. A
    steel served from the global layer arrived with no curves, the fit returned
    None, and the run silently fell back to the stored kh/kc/ke: on B15AHV950M
    those were the hand-set values, +11 % on the iron loss at the 933 Hz
    operating point versus the fit, with nothing in the output saying which set
    was used. Same record, two answers, depending on which layer served it."""
    cls = _DATACLASS_BY_CAT[category]
    if category == "conductor" and ("sigma" not in (d or {}) or not d.get("sigma")):
        raise ValueError("conductor material %s must define a positive sigma" % name)
    names = {f.name for f in dataclass_fields(cls)}
    kwargs: dict = {}
    for k, v in (d or {}).items():
        if k == "name" or k not in names:
            continue
        if k == "bh_curve" and isinstance(v, list):
            kwargs[k] = [(float(p[0]), float(p[1])) for p in v
                         if isinstance(p, (list, tuple)) and len(p) >= 2]
        elif k == "core_loss_curves" and isinstance(v, dict):
            kwargs[k] = {str(fk): [(float(p[0]), float(p[1])) for p in curve
                                   if isinstance(p, (list, tuple)) and len(p) >= 2]
                         for fk, curve in v.items() if isinstance(curve, list)}
        else:
            kwargs[k] = v
    if category == "magnet" and "demag_model" in kwargs:
        kwargs["demag_model"] = _with_model_ref(d)
    return cls(name=name, **kwargs)


#: Library keys that were RENAMED — old spelling → current key.  Every lookup
#: goes through ``get_material`` (so ``resolve_assigned`` / ``validate_assignment``
#: too), and it accepts the old name: an assignment stored before the rename —
#: a duty's materials map in a browser, a saved run's ``?mat=`` payload, a
#: snapshot key — keeps resolving to the same card instead of failing as an
#: unknown material.  2026-09-08: the user asked for ONE naming rule for magnets
#: (``<grade>_<T>C``, no maker prefix), so the Arnold cards lost theirs.
MATERIAL_ALIASES: Dict[str, str] = {
    "Arnold_N52UH_150C": "N52UH_150C",
    "Arnold_N52UH_100C": "N52UH_100C",
}


def canonical_material_name(name: str) -> str:
    """The current library key for ``name`` — itself when it was never renamed."""
    return MATERIAL_ALIASES.get(str(name), str(name))


#: The per-temperature magnet cards the library held until 2026-10-30, each
#: now ONE 20 °C card per grade plus the magnet temperature it was quoted at
#: (owner 2026-10-30: «в каталоге магниты все с одинаковой температурой 20 °C,
#: а в моделировании просто вводить нужную температуру»).  The old name keeps
#: resolving — to the grade's card DERIVED at that temperature, which equals the
#: old card (tests/test_magnet_cards_20c.py) — so a stored assignment, a saved
#: run's ``?mat=`` payload or a report of an old run still answers as before.
#: ``scripts/migrate_magnet_cards_20c.py`` rewrites stored inputs to the new
#: form (grade + the duty's ``sim.magnetTempC``).
LEGACY_MAGNET_CARDS: Dict[str, Tuple[str, float]] = {
    "N52UH_20C": ("N52UH", 20.0),
    "N52UH_100C": ("N52UH", 100.0),
    "N52UH_150C": ("N52UH", 150.0),
    "N45EH_150C": ("N45EH", 150.0),
    "N45EH_180C": ("N45EH", 180.0),
    "F45SH_120C": ("F45SH", 120.0),
    "F45SH_150C": ("F45SH", 150.0),
    "F52SH_30C": ("F52SH", 30.0),
    "F52SH_80C": ("F52SH", 80.0),
    "F52SH_120C": ("F52SH", 120.0),
    "F52SH_150C": ("F52SH", 150.0),
}


def legacy_magnet(name: Optional[str]) -> Optional[Tuple[str, float]]:
    """``(grade card, temperature °C)`` for a former per-temperature magnet name
    (aliases included: 'Arnold_N52UH_150C' -> ('N52UH', 150.0)), else None.
    The display spelling with a space ('F45SH 120C') is accepted too."""
    if not name:
        return None
    key = canonical_material_name(str(name).strip())
    hit = LEGACY_MAGNET_CARDS.get(key)
    if hit is None and " " in key:
        hit = LEGACY_MAGNET_CARDS.get(canonical_material_name(key.replace(" ", "_")))
    return hit


class MagnetTemperatureLimitError(MagnetTemperatureError):
    """A typed magnet temperature above the grade's maximum working temperature."""


def magnet_temp_limit_error(card: "MagnetMaterial",
                            temp_c: Optional[float]) -> Optional[str]:
    """One short reason why ``temp_c`` may not be typed for ``card``, or None.

    The rule for an INPUT (the Simulation tab's field): a finite number no
    higher than the grade's ``max_working_temp_c``.  A temperature the coupled
    loop COMPUTES is never refused — ``magnet_over_limit`` flags it instead.
    """
    if temp_c is None:
        return None
    try:
        t = float(temp_c)
    except (TypeError, ValueError):
        return "not a number"
    if not math.isfinite(t):
        return "not a number"
    lim = getattr(card, "max_working_temp_c", None)
    if lim is not None and t > float(lim) + 1e-9:
        grade = getattr(card, "grade_card", None) or getattr(card, "name", "")
        return f"above the {grade} limit of {float(lim):g} °C"
    return None


def with_magnet_knee(summary: object) -> object:
    """A run summary with ``magnet_knee_kA_m``, the knee a reader is shown (:attr:`MagnetMaterial.knee`), ADDED ON A COPY.

    Runs stored before that field state only ``magnet_knee_used_kA_m``, the curve point the solver reads.  The knee is read
    off the card the run names, at the run's own magnet temperature, and only when that card still gives the Br and the
    curve point the run recorded; a card that changed since, or one that is not in the library, adds nothing: the pages
    then show a dash.  Nothing is written back, nothing is computed again."""
    if not isinstance(summary, dict) or "magnet_knee_kA_m" in summary:
        return summary
    name, temp = summary.get("magnet_card"), summary.get("magnet_temp_used_c")
    br, read = summary.get("magnet_Br_used_T"), summary.get("magnet_knee_used_kA_m")
    if not name or temp is None or br is None or read is None:
        return summary
    try:
        card = get_magnet(str(name))
        if card.temperature_c is None or abs(float(temp) - float(card.temperature_c)) > 1e-9:
            card = card.at_temperature(float(temp))
        knee = card.knee
        # the temperature is recorded to 0.1 K, the Br to 0.1 mT, the field to 1 kA/m
        if (knee is None or card.h_knee is None or abs(card.Br - float(br)) > 5e-4
                or abs(card.h_knee / 1e3 - float(read)) > 1.5):
            return summary
    except Exception:   # noqa: BLE001 - a line of a tooltip never breaks a load
        return summary
    return {**summary, "magnet_knee_kA_m": round(knee[0] / 1e3, 0)}


def magnet_over_limit(card: "MagnetMaterial",
                      temp_c: Optional[float]) -> Optional[Dict[str, object]]:
    """``{temp_c, limit_c, card}`` when ``temp_c`` is past the grade's maximum
    working temperature (a computed temperature — flagged, never clamped)."""
    lim = getattr(card, "max_working_temp_c", None)
    if temp_c is None or lim is None:
        return None
    try:
        t = float(temp_c)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(t) and t > float(lim) + 1e-9):
        return None
    return {"temp_c": round(t, 1), "limit_c": float(lim),
            "card": str(getattr(card, "grade_card", None) or card.name)}


def get_material(
    category: Category,
    name: str,
) -> SteelMaterial | MagnetMaterial | ConductorMaterial | InsulatorMaterial:
    """Retrieve a material by category and name.

    Parameters
    ----------
    category : 'steel' | 'magnet' | 'conductor' | 'insulator'
    name : material key as it appears in materials_library.yaml

    Raises
    ------
    KeyError if the material is not found.

    Example
    -------
    >>> m = get_material('steel', 'JFE_10JNEX900')
    >>> m.stacking_factor
    0.9
    """
    lib = _load()
    name = canonical_material_name(name)
    cat_data = lib.get(category)
    if cat_data is None:
        raise KeyError(f"Unknown category '{category}'. Valid: steel, magnet, conductor")
    # Admin-managed GLOBAL layer (Firestore) overrides / extends the built-in YAML,
    # so an edited built-in or a newly-added shared material resolves everywhere the
    # solver looks up materials. Best-effort: any problem (no SDK, malformed doc)
    # falls through to the built-in library and never breaks resolution.
    try:
        from motor_ai_sim import materials_store
        gdoc = materials_store.global_material(category, name)
        if gdoc is not None:
            return material_from_dict(category, name, gdoc)
    except Exception:  # noqa: BLE001
        pass
    raw = cat_data.get(name)
    if raw is None and category == "magnet":
        _old = legacy_magnet(name)
        if _old is not None and _old[0] in cat_data:
            return _legacy_card(name, *_old)
    if raw is None:
        available = list(cat_data.keys())
        raise KeyError(f"Material '{name}' not found in '{category}'. Available: {available}")
    return _PARSERS[category](name, raw)


def _legacy_card(name: str, grade: str, temp_c: float) -> MagnetMaterial:
    """A former per-temperature name: the grade's 20 °C card at ``temp_c``,
    under the old name (what every stored record of it calls the magnet)."""
    card = get_material("magnet", grade).at_temperature(temp_c)  # type: ignore[union-attr]
    return replace(card, name=str(name), grade_card=str(grade),
                   description=f"{grade} at {temp_c:g} °C (former card name, "
                               f"derived from the {grade} 20 °C card)")


class UnknownMaterialError(ValueError):
    """An assigned material name that resolves to nothing usable.

    Raised where the ASSIGNMENT is read, not where a property is wanted, so a
    typo'd or stale name fails the request instead of quietly changing the
    physics.  Measured cost of the silent path it replaces: a config holding
    ``magnet: N42SH`` (not in the library) logged one WARNING, fell back to the
    analytic magnet — no BH curve and, crucially, no demag knee — and returned
    an EMPTY demag map with the shaft eddy loss at 63.9 W instead of 7.0 W, a
    factor 9 (docs/SOLVER_TRIALS_2026-07-30.md F6).  Every number in that run
    looked plausible.
    """


# Which library categories a motor part's material may legitimately come from.
# A part not listed here is checked against every category (the name just has to
# exist somewhere).
PART_CATEGORIES: Dict[str, tuple] = {
    "stator_core":     ("steel",),
    "rotor_core":      ("steel",),
    "magnet":          ("magnet",),
    "slot":            ("conductor",),
    # The shaft is aluminium on this machine and solid steel on others.
    "shaft":           ("conductor", "steel"),
    "slot_insulation": ("insulator",),
    "wire_insulation": ("insulator",),
    # Carbon-fibre retaining ring on the rotor OD.  `insulator` is this
    # library's category for the non-magnetic structural parts (mu_r 1, mass +
    # heat + a small solved eddy loss) — see InsulatorMaterial.
    "sleeve":          ("insulator",),
    "air_gap":         ("coolant",),
    "in_band":         ("coolant",),
    "out_band":        ("coolant",),
}

_ALL_CATEGORIES = ("steel", "magnet", "conductor", "insulator", "coolant")

#: Parts whose material has a default IN CODE.
#:
#: Every machine in the field was saved before the sleeve existed, so no
#: ``materials:`` block names one — and a part with no assignment falls back to
#: a bare density constant, which is exactly the "a number appeared from
#: nowhere" failure this project refuses.  The default names a real library
#: entry instead, so the density, the conductivity that produces the sleeve's
#: eddy loss and the tensile strength the burst check quotes all come from one
#: record the user can open and edit.
#:
#: It is applied ONLY where a sleeve actually exists (thickness > 0): a machine
#: without one must keep the byte-identical assignment map it has always had,
#: or every fingerprint that hashes the materials would move and mark stored
#: duty results as computed on an older build.
DEFAULT_PART_MATERIAL: Dict[str, str] = {"sleeve": "T800_UD_60"}


def resolve_assigned(part: str, name: str):
    """The material assigned to ``part``, or raise ``UnknownMaterialError``.

    Searches the categories the part may legitimately use (``PART_CATEGORIES``),
    falling back to every category for an unknown part key.
    """
    cats = PART_CATEGORIES.get(part) or _ALL_CATEGORIES
    for cat in cats:
        try:
            return get_material(cat, name)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 - wrong category / missing entry
            continue
    # Not where it belongs. Say whether it exists at all, because "typo" and
    # "assigned to the wrong part" need different fixes.
    elsewhere = [c for c in _ALL_CATEGORIES
                 if c not in cats and name in list_materials(c).get(c, [])]
    if elsewhere:
        raise UnknownMaterialError(
            f"material {name!r} is assigned to {part!r}, which takes a "
            f"{'/'.join(cats)} material, but {name!r} exists only in "
            f"{'/'.join(elsewhere)}")
    avail = sorted({n for c in cats for n in list_materials(c).get(c, [])})
    raise UnknownMaterialError(
        f"unknown material {name!r} assigned to {part!r}. "
        f"Available {'/'.join(cats)}: {avail}")


def validate_assignment(assignments: Optional[dict],
                        known_extra: Optional[Iterable[str]] = None) -> None:
    """Raise ``UnknownMaterialError`` naming EVERY assignment that resolves to
    nothing.  ``known_extra`` are names supplied verbatim by a per-request
    material override, which are real by definition (their props travel with
    the request and never go through the library)."""
    extra = {str(n) for n in (known_extra or ())}
    bad: List[str] = []
    for part, name in (assignments or {}).items():
        if not name or not isinstance(name, str) or name in extra:
            continue
        try:
            resolve_assigned(str(part), name)
        except UnknownMaterialError as exc:
            bad.append(str(exc))
    if bad:
        raise UnknownMaterialError("; ".join(bad))


def get_steel(name: str) -> SteelMaterial:
    """Shorthand for ``get_material('steel', name)``."""
    return get_material("steel", name)  # type: ignore[return-value]


def get_magnet(name: str) -> MagnetMaterial:
    """Shorthand for ``get_material('magnet', name)``."""
    return get_material("magnet", name)  # type: ignore[return-value]


def magnet_at(name: str, temp_c: Optional[float]) -> MagnetMaterial:
    """The magnet card ``name`` evaluated at ``temp_c`` °C.

    ``temp_c=None`` is the card exactly as the library states it — the path
    every existing caller is on, and the one that must stay bit-identical.
    """
    return get_magnet(name).at_temperature(temp_c)


def get_conductor(name: str) -> ConductorMaterial:
    """Shorthand for ``get_material('conductor', name)``."""
    return get_material("conductor", name)  # type: ignore[return-value]


def get_insulator(name: str) -> InsulatorMaterial:
    """Shorthand for ``get_material('insulator', name)``."""
    return get_material("insulator", name)  # type: ignore[return-value]


def get_coolant(name: str) -> CoolantMaterial:
    """Shorthand for ``get_material('coolant', name)``."""
    return get_material("coolant", name)  # type: ignore[return-value]


def all_steels() -> Dict[str, SteelMaterial]:
    """Return all steel materials as a dict {name: SteelMaterial}."""
    lib = _load()
    return {n: _parse_steel(n, raw) for n, raw in lib.get("steel", {}).items()}


def all_magnets() -> Dict[str, MagnetMaterial]:
    """Return all magnet materials as a dict {name: MagnetMaterial}."""
    lib = _load()
    return {n: _parse_magnet(n, raw) for n, raw in lib.get("magnet", {}).items()}


def all_conductors() -> Dict[str, ConductorMaterial]:
    """Return all conductor materials as a dict {name: ConductorMaterial}."""
    lib = _load()
    return {n: _parse_conductor(n, raw) for n, raw in lib.get("conductor", {}).items()}


def all_insulators() -> Dict[str, InsulatorMaterial]:
    """Return all insulator materials as a dict {name: InsulatorMaterial}."""
    lib = _load()
    return {n: _parse_insulator(n, raw) for n, raw in lib.get("insulator", {}).items()}


def all_coolants() -> Dict[str, CoolantMaterial]:
    """Return all coolant fluids (liquids + air) as a dict {name: CoolantMaterial}."""
    lib = _load()
    return {n: _parse_coolant(n, raw) for n, raw in lib.get("coolant", {}).items()}


def reload() -> None:
    """Force reload of the library from disk, bypassing the mtime probe."""
    global _library, _lib_mtime, _lib_checked
    _library = None
    _lib_mtime = 0.0
    _lib_checked = 0.0
    _load()
    _bertotti_fit_cache.clear()
    _clear_surface_cache()


def _clear_surface_cache() -> None:
    """Drop the interpolated P(B, f) surfaces built from the OLD file.

    Imported inside the function: ``core_loss_surface`` is pure math with no
    library dependency, and keeping the import one-way means the solver can
    take the surface without dragging the YAML loader in with it.
    """
    try:
        from motor_ai_sim.core_loss_surface import clear_cache
        clear_cache()
    except Exception:                             # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Maxwell-style Bertotti coefficient fit from the MEASURED loss curves
# ---------------------------------------------------------------------------
# commercial FEM takes the manufacturer's P(B) curves at several frequencies and
# least-squares fits the three Bertotti coefficients; the transient solver then
# applies them in the time domain.  We do the same: a non-negative LS fit of
#     P [W/m³] = kh·f·B² + kc·f²·B² + ke·f^1.5·B^1.5
# over EVERY measured (f, B, P) point, weighted by 1/P so the relative error is
# minimised across the whole (f, B) range (an unweighted fit would only care
# about the highest-loss corner).  Verified on 20SW1200 (10 curves, 30–800 Hz):
# mean relative error 6.4 %, p90 15.6 % — versus the hand-set YAML coefficients
# which carry no excess term at all (ke = 0).

_bertotti_fit_cache: Dict[str, tuple] = {}


def fit_bertotti_from_curves(steel: "SteelMaterial"):
    """Fit (kh, kc, ke) [W/m³ units] from ``steel.core_loss_curves``.

    Returns ``(kh, kc, ke, report)`` or ``None`` when the material has no
    usable measured curves.  ``report`` = {n_points, rel_err_mean, rel_err_p90}.
    Cached per material name.
    """
    if steel is None or not steel.core_loss_curves:
        return None
    hit = _bertotti_fit_cache.get(steel.name)
    if hit is not None:
        return hit
    import numpy as np
    from scipy.optimize import nnls

    dens = steel.density if steel.core_loss_curve_unit == "w_per_kg" else 1.0
    rows: list = []
    pv: list = []
    for fk, curve in steel.core_loss_curves.items():
        try:
            f = float(str(fk).replace("Hz", ""))
        except ValueError:
            continue
        for b, p in curve:
            if b < 0.05 or p <= 0:
                continue
            rows.append([f * b ** 2, f ** 2 * b ** 2, f ** 1.5 * b ** 1.5])
            pv.append(p * dens)
    if len(pv) < 6:
        return None
    A = np.asarray(rows, float)
    P = np.asarray(pv, float)
    w = 1.0 / P                                   # relative-error weighting
    coef, _ = nnls(A * w[:, None], P * w)
    pred = A @ coef
    rel = np.abs(pred - P) / P
    report = {
        "n_points": int(P.size),
        "rel_err_mean": float(rel.mean()),
        "rel_err_p90": float(np.percentile(rel, 90)),
    }
    out = (float(coef[0]), float(coef[1]), float(coef[2]), report)
    _bertotti_fit_cache[steel.name] = out
    return out


def effective_bertotti(steel: Optional["SteelMaterial"]) -> Tuple[float, float, float]:
    """(kh, kc, ke) to USE for this steel: fitted from its measured loss curves
    when available (Maxwell-style), else the YAML coefficients, else zeros."""
    if steel is None:
        return 0.0, 0.0, 0.0
    fit = fit_bertotti_from_curves(steel)
    if fit is not None:
        return fit[0], fit[1], fit[2]
    return steel.core_loss_kh, steel.core_loss_kc, steel.core_loss_ke


def effective_loss_surface(steel: Optional["SteelMaterial"]):
    """The record's MEASURED P(B, f) surface, or ``None`` for the Bertotti path.

    One place where "does this steel go through the surface?" is answered, so a
    test, the solver and a report cannot each decide differently: every record
    with a usable measured table does (owner 2026-12-24). The surface carries
    ``effective_bertotti``'s coefficients with it — their frequency law carries
    it beyond the last measured curve.
    """
    from motor_ai_sim.core_loss_surface import get_surface
    return get_surface(steel, effective_bertotti(steel))


# ---------------------------------------------------------------------------
# CLI quick-check
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("=== Materials Library ===\n")
    for cat, names in list_materials().items():
        print(f"[{cat}]")
        for n in names:
            m = get_material(cat, n)  # type: ignore[arg-type]
            if isinstance(m, SteelMaterial):
                print(f"  {n}: sigma={m.sigma:.3g} S/m, kf={m.stacking_factor}, "
                      f"kh={m.core_loss_kh:.4g}, BH pts={len(m.bh_curve)}")
            elif isinstance(m, MagnetMaterial):
                print(f"  {n}: Br={m.Br:.3f} T, Hc={m.Hc:.0f} A/m, "
                      f"mu_rec={m.mu_rec:.3f}, BH pts={len(m.bh_curve)}")
            elif isinstance(m, ConductorMaterial):
                print(f"  {n}: sigma={m.sigma:.3g} S/m, rho={m.density} kg/m3")
        print()
