"""2-D motor sub-domain definitions (radii, winding layout, magnet polarity).

Domain map
----------
  stator_core          — outer steel ring (back-iron + teeth), σ=0 (laminated)
  air_gap              — thin air ring between stator and rotor
  rotor_core           — rotor back-iron ring, σ=0 (laminated)
  shaft                — innermost cylinder (Al)
  slot_{i}             — 24 individual slot (conductor) sub-domains, σ=σ_cu
  magnet_{i}           — 28 individual permanent magnet sectors, σ=σ_mag
  full                 — full computational disk (for boundary conditions)

Material conductivities:
  σ_cu       = 5.8e7  S/m   (copper windings — skin + proximity effects)
  σ_fe_lam   = 0.0    S/m   (laminated steel — Bertotti model instead)
  σ_mag      = 6.25e5 S/m   (NdFeB F45SH — eddy current losses in magnets)

Winding layout (24 slots / 28 poles = 14 pole-pairs, 3-phase):
  Computed via star-of-slots method.  Each slot is assigned one phase
  (A/B/C) and direction (+1/−1).  Used by the solver to set J_z per slot.

All coordinates in metres (SI).  Config uses mm → divide by 1000.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

# ── Geometry primitives ───────────────────────────────────────────────────────
# The active scikit-fem solver builds polygons via cadquery/shapely and never
# samples PINN CSG; the NVIDIA Modulus CSG path has been removed.  The numpy
# domain samplers below provide everything the live code needs.
HAS_MODULUS = False  # NVIDIA Modulus path removed


# ── Material conductivities ───────────────────────────────────────────────────
SIGMA_CU    = 5.8e7    # copper [S/m]
SIGMA_FE_LAM = 0.0     # laminated steel [S/m]  — eddy via Bertotti
SIGMA_MAG   = 6.25e5   # NdFeB (F45SH) [S/m]
SIGMA_AIR   = 0.0


# ─────────────────────────────────────────────────────────────────────────────
# 1.  Parameter dataclass
# ─────────────────────────────────────────────────────────────────────────────
def _cfg_path() -> Path:
    """The motor config this module must read — ``MOTOR_AI_SIM_CONFIG`` included.

    2026-09-15.  This was a module-level constant pinned to the repo's own
    ``config/motor_config.yaml``, and `params_from_config` took it as a DEFAULT
    ARGUMENT — bound once, at import.  So every transient solved without an
    explicit ``geo_override`` built its `MotorDomainParams` from the file on
    that hardcoded path, whatever ``motor_ai_sim.config.DEFAULT_CONFIG_PATH``
    said.

    That is the one leak in a redirect the rest of the project honours
    everywhere, and it is the redirect whose whole stated purpose is that "a
    test must never be able to reach the machine the user has loaded"
    (config.py, after the 2026-08-06 incident).  It cost a 93-minute Ø200 run:
    the CAD, the mesh and the winding came from the redirected config (12 slots
    / 10 poles) while `p.num_poles` came from the user's live L13 (28), so
    `f_elec = rpm * p.num_poles // 2 / 60` was 2.8x the machine's real
    fundamental, every PWM settle window and period-mean DC anchor was sized on
    it, and the run died at the DC gate with -175 A left in phase A.

    Resolved per call now, so the env var is the complete lever it is documented
    to be.  With no env var set this is byte-identical to the old constant: the
    live API and every ordinary run read exactly the file they always did.

    Stage 1 of the multi-user migration routes it through
    ``config.config_path()`` rather than ``DEFAULT_CONFIG_PATH`` directly, so a
    per-request workspace moves it too.  With no workspace set: the same file.
    """
    try:
        from motor_ai_sim.config import config_path as _resolve_cfg_path
        return Path(str(_resolve_cfg_path()))
    except Exception:                       # noqa: BLE001 — never fail a solve
        return Path(__file__).parent.parent.parent.parent / "config" / "motor_config.yaml"


#: Kept as a NAME for readability; every reader goes through `_cfg_path()`.
_CFG_PATH = Path(__file__).parent.parent.parent.parent / "config" / "motor_config.yaml"


@dataclass
class MotorDomainParams:
    """Precomputed radii, angles, and material properties for all motor sub-domains."""

    # ── Radii [m] ─────────────────────────────────────────────────────────────
    r_stator_out: float = 0.075
    r_stator_in:  float = 0.057
    r_rotor_out:  float = 0.0565
    r_rotor_in:   float = 0.042
    r_shaft_in:   float = 0.039
    r_air_out:    float = 0.057
    r_air_in:     float = 0.0565

    # ── Topology ──────────────────────────────────────────────────────────────
    num_poles: int = 28
    num_slots: int = 24

    # ── Stack / fill ──────────────────────────────────────────────────────────
    stack_length:       float = 0.030
    magnet_fill_fraction: float = 0.9
    fill_factor:        float = 0.6   # conductor fill in slot

    # ── Slot / wire geometry [m] ──────────────────────────────────────────────
    slot_width_m:       float = 5.5e-3   # tangential slot width
    slot_height_m:      float = 14e-3    # radial slot height
    wire_width_m:       float = 5.0e-3   # wire bundle tangential width
    wire_height_m:      float = 0.6e-3   # single wire height
    num_wires_per_slot: int   = 14

    # ── Material electrical properties [S/m] ──────────────────────────────────
    sigma_cu:     float = SIGMA_CU
    sigma_fe_lam: float = SIGMA_FE_LAM
    sigma_mag:    float = SIGMA_MAG
    sigma_shaft:  float = 2.5e7    # Al6061 conductivity [S/m]


# ---------------------------------------------------------------------------
# THE SAME-MACHINE PRINT  (v2, 2026-09-19)
# ---------------------------------------------------------------------------
# `routes.simulation._geometry_fingerprint` (call it v1) is a CACHE KEY: it
# hashes the serialised live geometry object, which means a re-derived float
# (32.400000000000006 against 32.4), a key that appears or disappears between
# builds, or anything else the object happens to carry moves it.  That is
# right for "may I reuse this result?" and wrong for the question a client
# report asks — "were these two stored answers solved on the same MOTOR?" —
# because a machine that never changed can print twice.  Measured on the L13:
# every numeric geometry input of the 'rated' and 'peak' records is identical
# and their v1 prints are `ee6accdc227f05fb` and `f3b4728f381c5b31`.
#
# THE DECISION (2026-09-19): v1 is NOT redefined.  Every cache, every stored
# record and every staleness check already issued is keyed on it, and changing
# it would invalidate all of them at once.  v2 is a second, narrower print
# that answers only the same-machine question, and the report's consistency
# check prefers it wherever both records carry one.
#
# THE TOLERANCE RULE: a value is rounded to 9 significant digits before it is
# hashed, so re-derivation noise in the last bits cannot move the print, and a
# real edit (the smallest dimension this tool lets a user type is 0.01 mm)
# always can.  Keys that describe the DISCRETISATION rather than the machine —
# a mesh size, an element order, a triangle count, a solver seed — are not in
# it at all: two meshes of one geometry are one machine.

#: Substrings of a key name that mean "how it was discretised or solved", not
#: "what it is".  Excluded from the v2 print.
_FP2_EXCLUDE_TOKENS = ("mesh", "element_order", "n_tri", "triangle", "seed",
                       "refine", "solver", "tol", "n_steps", "timestamp",
                       "computed_at", "recorded_at", "fingerprint")

#: Significant digits kept before hashing — the tolerance rule above.
FP2_SIG_DIGITS = 9


def _fp2_clean(d) -> dict:
    """One mapping reduced to what it says about the MACHINE."""
    out = {}
    for k, v in (d or {}).items():
        key = str(k)
        if key.startswith("_"):
            continue
        low = key.lower()
        if any(t in low for t in _FP2_EXCLUDE_TOKENS):
            continue
        if v is None:
            continue
        if isinstance(v, bool):
            out[key] = bool(v)
        elif isinstance(v, (int, float)):
            out[key] = float("%.*g" % (FP2_SIG_DIGITS, float(v)))
        elif isinstance(v, str):
            out[key] = v
        elif isinstance(v, dict):
            sub = _fp2_clean(v)
            if sub:
                out[key] = sub
    return out


def geometry_fingerprint_v2(geo, materials=None, winding=None) -> str:
    """A 16-character print of the MACHINE: its geometry, and the materials and
    winding that make it that machine — never its mesh.

    Identical parameters give an identical print, whatever mesh they were
    discretised with and whatever float representation they arrived in (see
    the block comment above for why this exists beside v1 and why v1 stays).

    >>> a = {"rotor_outer_radius": 32.4, "mesh_size_mm": 1.5,
    ...      "n_triangles": 4815}
    >>> b = {"rotor_outer_radius": 32.400000000000006, "mesh_size_mm": 1.0,
    ...      "n_triangles": 4813}
    >>> geometry_fingerprint_v2(a) == geometry_fingerprint_v2(b)
    True
    """
    import hashlib as _hl
    import json as _jl
    payload = {"g": _fp2_clean(geo)}
    if materials:
        payload["m"] = _fp2_clean(materials)
    if winding:
        payload["w"] = _fp2_clean(winding)
    return _hl.md5(_jl.dumps(payload, sort_keys=True,
                             default=str).encode()).hexdigest()[:16]


def merge_geo_override(base: dict, override, *, whole=None, reset="auto") -> dict:
    """Merge a per-request geometry override into the base geometry so that the
    slot/pole COUNTS always describe the motor the CAD actually meshes.

    Invariant: the electrical topology (winding layout, pole pairs, sector BC
    sign) must equal the MESHED geometry's topology, so the counts here follow
    the exact resolution the CAD applies:

      • base (config) tier — MotorGeometryParams ALWAYS rebuilds num_slots /
        num_poles from the segment form (num_seg × *_per_segment), so that
        product is the truth for the config; explicit counts are only used
        when the segment form is absent (they can be STALE derived fields from
        a half-applied preset).
      • override tier — CadQueryMotor.set_parameters honours the override's
        explicit counts first, else the override's own segment form (e.g. the
        40 mm preset's 2×6 / 2×7 = 12 s / 14 p); the base counts survive only
        when the override says nothing about topology.

    A plain dict-update instead lets one motor's counts survive next to
    another motor's mesh geometry — a chimera whose winding layout and
    pole-pair drive are mis-phased against the meshed magnets, so the
    fundamental never couples (ψ ≈ 0, zero-mean torque on the full ring) and
    sector models pick the wrong (anti-)periodic BC sign (unbalanced phases).

    The counts are not the only DERIVED field with that problem.  The config
    also stores slot_width, the four radii and the four angles/pitches, and an
    override supplies PRIMARIES only — so every one of them survived the merge
    describing the base motor.  ``fem_transient_sliding_band`` read one of them
    (``slot_width``, to size its mesh: element = slot_width/2), which made a
    candidate evaluation's MESH a function of whatever design the user's shared
    config happened to hold — 1.25 mm while it held the 40 mm machine, 1.15 mm
    after it moved to the 30 mm one, for byte-identical requests.  So after the
    merge every derived field the dict CARRIES is recomputed from the merged
    primaries (``geometry.motor_geometry.derived_geometry``, the same derivation
    MotorGeometryParams and the CAD use).

    Only keys already present are refreshed: the merge's job is to make the dict
    describe one motor, not to grow fields its consumers never asked for (a bare
    fixture stays bare).

    Which OPTIONAL keys survive is decided by ``geometry.motor_geometry.merge_machine``
    (the one place; ``keep_none=True``: a None value in ``override`` replaces, as
    ``g.update`` always did).  ``whole``: None = infer (the notch flag keeps its
    six-field rule: a whole-lamination override silent on the OD notches IS notched);
    True = the caller KNOWS ``override`` is a whole stored machine (die + overrides, a
    stored preset): the base's optional keys the override is silent on are dropped
    too (``reset``); False = a partial edit (a sweep candidate), nothing is reset.
    ``reset``: the ``merge_machine`` reset mode; "auto" = 'load' when ``whole`` is
    True, else None (no registry key: what this merge has always done for an
    inferred override, so a ``geo=`` whole override over the live machine keeps
    today's output byte for byte).
    """
    from motor_ai_sim.geometry.motor_geometry import derived_geometry, merge_machine

    base = base or {}
    if reset == "auto":
        reset = "load" if whole is True else None
    g = merge_machine(base, override, whole=whole, keep_none=True, reset=reset) if override else dict(base)

    def _seg_product(d: dict, per_key: str):
        s = d.get("num_seg")
        k = d.get(per_key)
        if s and k:
            return int(round(float(s) * float(k)))
        return None

    P = _seg_product(base, "num_poles_per_segment") or base.get("num_poles")
    S = _seg_product(base, "num_slots_per_segment") or base.get("num_slots")
    if override:
        P = (override.get("num_poles")
             or _seg_product(override, "num_poles_per_segment") or P)
        S = (override.get("num_slots")
             or _seg_product(override, "num_slots_per_segment") or S)
    if P:
        g["num_poles"] = int(round(P))
    if S:
        g["num_slots"] = int(round(S))
    # Counts are resolved above, so the angles/pitches below land on THIS
    # motor's counts.  Refresh in place, present keys only.
    for k, v in derived_geometry(g).items():
        if k in g:
            g[k] = v
    return g


def params_from_config(cfg_path: Path = None, geo_override=None) -> MotorDomainParams:
    """Load MotorDomainParams from motor_config.yaml.

    geo_override (multi-user): a partial/full geometry dict that takes precedence
    over the file's geometry, so a request can derive params from a signed-in
    user's ACTIVE design without mutating the shared global config.
    """
    import yaml

    # `None` (the default) is resolved HERE, per call — not bound at import.
    # See `_cfg_path`.
    cfg_path = Path(cfg_path) if cfg_path is not None else _cfg_path()
    from motor_ai_sim import fscache as _fsc     # parsed once per version of the file
    cfg = _fsc.read_yaml(cfg_path)

    g   = merge_geo_override(cfg["geometry"], geo_override)
    mm  = 1e-3

    r_so = g["stator_diameter"] / 2 * mm
    r_si = r_so - g["core_thickness"] * mm - g["slot_height"] * mm
    r_ro = r_si - g["air_gap"] * mm
    r_ri = r_ro - g["magnet_height"] * mm - g["rotor_house_height"] * mm
    r_sh = r_ri - g["shaft_height"] * mm

    # Counts MUST be ints — the config can carry them as floats (the web UI
    # writes every number as a JS float, YAML round-trips, preset saves), and
    # range()/modulo on a float raises TypeError and 500s the whole solve.
    # num_poles/num_slots (the geometry's magnets/slots) are authoritative; the
    # segment product is a fallback only (stale num_seg must not override the count).
    num_slots = int(g.get("num_slots") or int(round(g["num_seg"])) * int(round(g["num_slots_per_segment"])))
    num_poles = int(g.get("num_poles") or int(round(g["num_seg"])) * int(round(g["num_poles_per_segment"])))

    # The wire COLUMN, not one strip: wire_split = N lays N strips of
    # wire_width side by side with 2·wire_spacing_x between them, and the slot
    # the CAD cuts grows with them (cadquery_geometry._strip_span).  Identical
    # to wire_width at N = 1.
    from motor_ai_sim.winding import winding_footprint_mm as _fp
    slot_width_m = (
        _fp(g) + 2 * g["wire_spacing_x"] + 2 * g["insulation_thickness"]
    ) * mm

    return MotorDomainParams(
        r_stator_out=r_so,
        r_stator_in=r_si,
        r_rotor_out=r_ro,
        r_rotor_in=r_ri,
        r_shaft_in=r_sh,
        r_air_out=r_si,
        r_air_in=r_ro,
        num_poles=num_poles,
        num_slots=num_slots,
        stack_length=g.get("motor_length", 30) * mm,
        magnet_fill_fraction=g.get("magnet_fill_down", 0.9),
        slot_width_m=slot_width_m,
        slot_height_m=g["slot_height"] * mm,
        wire_width_m=g["wire_width"] * mm,
        wire_height_m=g["wire_height"] * mm,
        num_wires_per_slot=int(round(g["num_wires_per_slot"])),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2.  Numpy-based domain samplers
# ─────────────────────────────────────────────────────────────────────────────

class _NumpyDomain:
    """Minimal numpy sampling interface for the motor sub-domains."""

    def sample_interior(self, n: int, **kw) -> Dict[str, np.ndarray]:
        raise NotImplementedError

    def sample_boundary(self, n: int, **kw) -> Dict[str, np.ndarray]:
        return {"x": np.zeros((n, 1)), "y": np.zeros((n, 1))}


class AnnulusDomain(_NumpyDomain):
    """Full annular ring [r_in, r_out].  Uniform area sampling."""

    def __init__(self, r_out: float, r_in: float):
        self.r_out = r_out
        self.r_in  = r_in

    def sample_interior(self, n: int, **kw) -> Dict[str, np.ndarray]:
        r   = np.sqrt(np.random.uniform(self.r_in**2, self.r_out**2, n))
        phi = np.random.uniform(0, 2 * math.pi, n)
        return {"x": (r * np.cos(phi)).reshape(-1, 1),
                "y": (r * np.sin(phi)).reshape(-1, 1)}


class AnnularSectorDomain(_NumpyDomain):
    """Annular sector [r_in, r_out] × [phi_start, phi_end].

    Used for individual magnet poles.
    phi values are in radians, measured counter-clockwise from +x axis.
    """

    def __init__(self, r_out: float, r_in: float,
                 phi_start: float, phi_end: float):
        self.r_out     = r_out
        self.r_in      = r_in
        self.phi_start = phi_start
        self.phi_end   = phi_end

    def sample_interior(self, n: int, **kw) -> Dict[str, np.ndarray]:
        r   = np.sqrt(np.random.uniform(self.r_in**2, self.r_out**2, n))
        phi = np.random.uniform(self.phi_start, self.phi_end, n)
        return {"x": (r * np.cos(phi)).reshape(-1, 1),
                "y": (r * np.sin(phi)).reshape(-1, 1)}


class SlotDomain(_NumpyDomain):
    """Rectangular slot sub-domain.

    The slot is oriented radially at angle phi_center.
    Local coordinate frame:
      e_r = radial   (toward stator outer)
      e_t = tangential (perpendicular)

    Sampling: uniform in (r_offset, u_tangential) → rotated to lab frame.

    Parameters
    ----------
    r_in, r_out   : radial extent of the slot [m]
    phi_center    : angular center of the slot [rad]
    width         : tangential width of the slot [m]
    """

    def __init__(self, r_in: float, r_out: float,
                 phi_center: float, width: float):
        self.r_in       = r_in
        self.r_out      = r_out
        self.phi_center = phi_center
        self.width      = width

    def sample_interior(self, n: int, **kw) -> Dict[str, np.ndarray]:
        r_local = np.random.uniform(self.r_in, self.r_out, n)
        u_local = np.random.uniform(-self.width / 2, self.width / 2, n)
        cos_phi = math.cos(self.phi_center)
        sin_phi = math.sin(self.phi_center)
        x = r_local * cos_phi - u_local * sin_phi
        y = r_local * sin_phi + u_local * cos_phi
        return {"x": x.reshape(-1, 1), "y": y.reshape(-1, 1)}


# ─────────────────────────────────────────────────────────────────────────────
# 3.  Winding layout — star-of-slots method (24 slots / 28 poles)
# ─────────────────────────────────────────────────────────────────────────────

def _slot_phase_sector(angle: float) -> Tuple[str, int]:
    """Star-of-slots 60° belt → (phase, sign) for an electrical angle [deg]."""
    sectors = [
        ('A', +1, 330, 30),    # wraps around 0°
        ('C', -1,  30, 90),
        ('B', +1,  90, 150),
        ('A', -1, 150, 210),
        ('C', +1, 210, 270),
        ('B', -1, 270, 330),
    ]
    a = angle % 360.0
    for ph, sgn, start, end in sectors:
        if start < end:
            if start <= a < end:
                return ph, sgn
        else:                  # wraps 330→30
            if a >= start or a < end:
                return ph, sgn
    return 'A', +1             # boundary fallback


def parse_winding_layout(layout_str: str) -> List[Tuple[str, int]]:
    """Parse an explicit per-slot layout string like 'A|a|c|C|B|b|…' (one token
    per slot, UPPER=+1, lower=−1) — lets you paste a winding straight from a
    winding tool (emetor etc.).  Separators: '|', ',' or whitespace."""
    out: List[Tuple[str, int]] = []
    for tok in str(layout_str).replace(',', '|').replace(' ', '|').split('|'):
        t = tok.strip()
        if not t:
            continue
        out.append((t.upper(), +1 if t.isupper() else -1))
    return out


# WHERE THE COILS ARE (2026-12-26).  The CAD winds every SECOND tooth and one of the wound teeth stands at +Y
# (cadquery_geometry's coils, iron_template, static3d.strip_coil.coil_angles_deg).  Every reader of a layout takes slots
# 2c and 2c + 1 as the two sides of coil c, so the slot NUMBERS have to begin at a side of a wound tooth.  They used to
# begin at +x on every machine: right where +Y is an odd number of slot pitches from +x (12, 20, 28, 36, 60 slots), one
# slot too far where it is an even number (8, 16, 24, 40, 48 ...): there each "coil" embraced the narrow tooth BETWEEN
# two coils and the solver excited a machine nobody can wind (24 slots / 28 poles, 200 mm: torque 2.2 % low).

def first_wound_tooth(num_slots: int) -> float:
    """The tooth of coil 0, in slot pitches counter-clockwise from +x: the first wound tooth past the +x axis."""
    return (int(num_slots) / 4.0) % 2.0 or 2.0


def slot_of_angle(angle_deg: float, num_slots: int) -> int:
    """The slot whose copper lies at ``angle_deg``: slots ``2c`` and ``2c + 1`` are the two sides of coil ``c``.

    Counted from the wound tooth the copper lies against, so the answer does not hang on where the slot's middle is
    (the wound and the narrow teeth differ in width).  An odd count has no "every second tooth": numbered from +x."""
    n = int(num_slots)
    if n % 2:
        return int(float(angle_deg) % 360.0 * n / 360.0) % n
    u = float(angle_deg) % 360.0 * n / 360.0 - first_wound_tooth(n)
    c = math.floor(u / 2.0 + 0.5)
    return (2 * c + (1 if u > 2 * c else 0)) % n


def slots_renumbered(num_slots: int) -> bool:
    """True where every number moved by one slot on 2026-12-26 (8, 16, 24, 32, 40, 48 ... slots)."""
    return int(num_slots) > 0 and int(num_slots) % 8 == 0


#: Identity of the coil placement in every key of a stored result, only on the machines where it changed.
COILS_TAG = "coils-on-wound-teeth"


def coils_tag(num_slots) -> Optional[str]:
    """``COILS_TAG`` where a result from before 2026-12-26 is another machine's, else None (its keys stay as they were).

    Those are the counts whose numbers moved, and 18, 30, 42 ... slots, where the two sides of a coil lay ON the old
    border between two numbers and could both get the same one."""
    try:
        n = int(num_slots)
    except (TypeError, ValueError):
        return None
    return COILS_TAG if n > 0 and n % 2 == 0 and n % 8 != 4 else None


def slots_of(geo) -> int:
    """The slot count of a geometry dict (``num_slots``, or segments times slots per segment); 0 when it names none."""
    g = geo if isinstance(geo, dict) else {}
    try:
        return int(g.get("num_slots") or round(float(g.get("num_seg") or 0) * float(g.get("num_slots_per_segment") or 0)))
    except (TypeError, ValueError):
        return 0


def older_coils(num_slots, placement) -> bool:
    """A stored result (its ``coil_placement``) solved with the coils where they stood before 2026-12-26: another machine's."""
    tag = coils_tag(num_slots)
    return bool(tag) and placement != tag


#: Said wherever such a result is shown.
OLDER_COILS_NOTE = ("solved before 26 December 2026 with the coils on the teeth between the wound ones; "
                    "solve it again before comparing")


def daxis_of_layout(num_slots: int, num_poles: int, layout) -> Optional[float]:
    """The d axis [electrical deg] the symmetry of the machine gives for this layout; None without a phase A or with an odd
    slot count (its numbers begin at +x, not at a wound tooth).

    A magnet of the CAD's rotor stands one pole pitch from +x, and a rotor field links most of phase A a quarter turn behind
    the middle of phase A's copper, so ``DAXIS = 180 - arg(sum of direction * exp(j p angle))`` over the slots of phase A.
    Measured: 60 for 12/14 and 36/42, 120 for 12/10, 330 for 24/20, 210 for 24/28 and 48/56, over 1000 cross-sections."""
    n, pp = int(num_slots), int(num_poles) // 2
    if n % 2:
        return None
    t0, z = first_wound_tooth(n), 0j
    for k, (phase, direction) in enumerate(layout):
        if str(phase) == "A" and direction:
            a = math.radians((t0 - 0.5 + k) * 360.0 / n * pp)
            z += direction * complex(math.cos(a), math.sin(a))
    return None if abs(z) < 1e-9 else round(180.0 - math.degrees(math.atan2(z.imag, z.real)), 6) % 360.0


def _far(a: float, b: float) -> float:
    """The angle between two directions [deg]."""
    return abs((float(a) - float(b) + 180.0) % 360.0 - 180.0)


#: A given d axis further than this from the one of the layout is another machine's number.  Measured axes keep within 1 deg
#: of it, one unsymmetric cross-section stands 15 deg off; two topologies differ by 60 deg and more.
DAXIS_FOREIGN_DEG = 30.0


def daxis_in_these_slots(daxis_deg: float, num_slots: int, num_poles: int, layout) -> Tuple[float, bool]:
    """``(angle, moved)``: a GIVEN d axis in today's slot numbers.

    It may have been measured with the numbers of before 2026-12-26 (60 deg on every 24/28 machine).  The coils moved by one
    slot against the iron, so the same rotor position is now ``p * pitch`` further back; an angle near the old axis is
    turned by exactly that and gamma keeps its meaning.  The two axes are 180 deg * poles / slots apart, 210 for 24/28 and
    more than 70 for any concentrated winding, so no angle is near both and one that was turned is not turned again.  One near
    neither is left alone, for :func:`foreign_daxis` to refuse."""
    g = float(daxis_deg) % 360.0
    now = daxis_of_layout(num_slots, num_poles, layout) if slots_renumbered(num_slots) else None
    if now is None:
        return g, False
    turn = (int(num_poles) // 2) * 360.0 / int(num_slots)
    if _far(g, now + turn) <= DAXIS_FOREIGN_DEG < _far(g, now):
        return (g - turn) % 360.0, True
    return g, False


def foreign_daxis(daxis_deg: float, num_slots: int, num_poles: int, layout) -> Optional[float]:
    """The d axis of the layout when a given one is another machine's (``DAXIS_FOREIGN_DEG``), else None.  Needs no measurement."""
    now = daxis_of_layout(num_slots, num_poles, layout)
    return now if now is not None and _far(daxis_deg, now) > DAXIS_FOREIGN_DEG else None


def _on_wound_teeth(layout: List[Tuple[str, int]]) -> List[Tuple[str, int]]:
    """A typed single-layer layout with its coils at slots (2c, 2c + 1).

    A winding tool may begin its text in the middle of a coil (``a|c|C| ... |A``): the coils then stand at slots
    (2c + 1, 2c + 2), around teeth that carry none.  Such a text is turned by one slot; any other is left as typed."""
    n = len(layout)

    def coils_at(first: int) -> bool:
        return all(layout[(k + first) % n][0] == layout[(k + first + 1) % n][0]
                   and layout[(k + first) % n][1] == -layout[(k + first + 1) % n][1] for k in range(0, n, 2))
    if n % 2 or coils_at(0) or not coils_at(1):
        return layout
    return layout[1:] + layout[:1]


def build_winding_layout(num_slots: int, num_pole_pairs: int,
                         single_layer: bool = True,
                         layout_str: str = None) -> List[Tuple[str, int]]:
    """Return [(phase, direction), ...] for each slot.

    layout_str : if given AND it has exactly num_slots tokens, it is used as typed
        (paste-from-winding-tool path; a single-layer text that begins in the middle
        of a coil is turned by one slot, ``_on_wound_teeth``).  Otherwise the layout is generated:

      single_layer=True  → SINGLE-LAYER concentrated winding: one coil per TWO
        slots (coils on alternate teeth).  A coil's two sides sit in adjacent
        slots as (phase,+1),(phase,−1); the phase of coil j comes from the
        slot-2j star-of-slots phasor.  Phases come in pairs (A A C C B B …) and
        each coil's sides alternate sign — matches the single-layer winding
        tools (verified vs emetor for 24s/28p: A a c C B b a A C c b B …).

      single_layer=False → one star-of-slots phasor per slot (++ −− sign groups);
        no field is solved with it (``refuse_two_layers``).
    """
    if layout_str:
        parsed = parse_winding_layout(layout_str)
        if len(parsed) == num_slots:
            return _on_wound_teeth(parsed) if single_layer else parsed
        # wrong length → ignore and auto-generate

    alpha_e = num_pole_pairs * 360.0 / num_slots   # electrical angle step [deg]

    if single_layer:
        layout: List[Tuple[str, int]] = [('A', 1)] * num_slots
        for j in range(num_slots // 2):
            ph, sgn = _slot_phase_sector((2 * j) * alpha_e)
            layout[2 * j]     = (ph, +sgn)
            layout[2 * j + 1] = (ph, -sgn)
        if num_slots % 2:                                  # odd leftover slot
            layout[-1] = _slot_phase_sector((num_slots - 1) * alpha_e)
        return layout

    # double-layer (one phasor per slot)
    return [_slot_phase_sector((k * alpha_e) % 360.0) for k in range(num_slots)]


def refuse_two_layers(layers, layout_str, num_slots) -> None:
    """ValueError for a two-layer winding whose layout nobody typed.  The stator of the CAD carries one coil on every second
    tooth, and the automatic rule for two layers gives ONE phase per slot, not two coil sides: which teeth it would wind
    follows from the slot numbers alone.  A layout typed slot by slot is taken as typed."""
    if int(float(layers or 1)) == 1 or (layout_str and len(parse_winding_layout(layout_str)) == int(num_slots)):
        return
    raise ValueError(
        "A two-layer winding has no automatic layout: this stator carries one coil on every second tooth, which is a "
        "single-layer winding. Set the winding to one layer, or type the layout slot by slot (%d entries)." % int(num_slots))


def validate_sector_symmetry(num_slots, num_poles, n_sectors, winding_layout,
                             *, paired_stator=False):
    """Validate a scalar periodic/antiperiodic sector and its phase terminals.

    ``paired_stator`` names the current CAD/template family's two-slot repeat;
    it is a builder constraint, not a theorem about arbitrary stator geometry.
    Check the resolved phase basis even at zero current: sector-scaled phase
    flux linkages and subsequent terminal probes still require this symmetry.
    Winding layer labels are irrelevant once the actual layout is resolved.
    """
    slots, poles, sectors = int(num_slots), int(num_poles), int(n_sectors)
    if sectors <= 1:
        return
    if slots % sectors or poles % sectors:
        raise ValueError(
            f"n_sectors={sectors} is not a symmetry of this machine: "
            f"{slots} slots / {poles} poles must both be divisible by it. "
            "Use 1 for the full ring or a compatible sector.")
    shift = slots // sectors
    if paired_stator and shift % 2:
        raise ValueError(
            f"n_sectors={sectors} gives {shift} slots per sector; the current "
            "paired-stator CAD/template family requires whole two-slot units. "
            "Use 1 for the full ring or a sector containing whole slot pairs.")
    if len(winding_layout) != slots:
        raise ValueError("Resolved winding layout must contain one entry per slot.")
    sign = -1 if (poles // sectors) % 2 else 1
    for slot, (phase, direction) in enumerate(winding_layout):
        other = (slot + shift) % slots
        actual_phase, actual_direction = winding_layout[other]
        if actual_phase != phase or actual_direction != sign * direction:
            raise ValueError(
                f"n_sectors={sectors} is incompatible with the resolved winding: "
                f"slot {slot + 1} ({phase},{direction:+d}) maps to slot "
                f"{other + 1} ({actual_phase},{actual_direction:+d}), but the "
                f"sector boundary requires the same phase with sign {sign:+d}. "
                "Use 1 for the full ring or a winding-compatible sector.")


# Cached layout for 24s/28p (14 pole-pairs) — single-layer
_WINDING_24S_28P: List[Tuple[str, int]] = build_winding_layout(24, 14)


# ─────────────────────────────────────────────────────────────────────────────
# 4.  Main domain builder
# ─────────────────────────────────────────────────────────────────────────────

class MotorDomains2D:
    """All 2-D PINN sub-domains for a motor cross-section.

    After construction:
      self.domains        — dict[name → domain object]
      self.winding_layout — list[(phase, direction)] for slot_0 .. slot_{N-1}
      self.magnet_polarity — list[+1|−1] for magnet_0 .. magnet_{M-1}
      self.material_props — dict[domain_name → {sigma, mu_r, ...}]

    Domain names
    ------------
      stator_core, air_gap, rotor_core, shaft, full
      slot_0 .. slot_{num_slots-1}        (conductor sub-domains)
      magnet_0 .. magnet_{num_poles-1}    (PM sub-domains)
    """

    def __init__(self, p: MotorDomainParams):
        self.p = p
        self.domains:        Dict[str, object]           = {}
        self.winding_layout: List[Tuple[str, int]]       = []
        self.magnet_polarity: List[int]                  = []
        self.material_props: Dict[str, Dict]             = {}
        self._build()

    @classmethod
    def from_config(cls, cfg_path: Path = None) -> "MotorDomains2D":
        return cls(params_from_config(cfg_path))

    # ── build ─────────────────────────────────────────────────────────────────
    def _build(self) -> None:
        p = self.p

        def annulus(r_out: float, r_in: float) -> object:
            return AnnulusDomain(r_out, r_in)

        # ── Bulk domains ──────────────────────────────────────────────────────
        self.domains["stator_core"] = annulus(p.r_stator_out, p.r_stator_in)
        self.domains["air_gap"]     = annulus(p.r_air_out,    p.r_air_in)
        self.domains["rotor_core"]  = annulus(p.r_rotor_in,   p.r_shaft_in)
        self.domains["shaft"]       = AnnulusDomain(p.r_shaft_in, 0.0)
        self.domains["full"]        = AnnulusDomain(p.r_stator_out, 0.0)

        self._set_props("stator_core", sigma=p.sigma_fe_lam, mu_r=5000.0)
        self._set_props("air_gap",     sigma=SIGMA_AIR,      mu_r=1.0)
        self._set_props("rotor_core",  sigma=p.sigma_fe_lam, mu_r=5000.0)
        self._set_props("shaft",       sigma=SIGMA_AIR,      mu_r=1.0)

        # ── Individual slot (conductor) sub-domains ───────────────────────────
        # Winding layout from config: layers=1 → single-layer (default), and an
        # optional explicit `layout` string (paste from a winding tool) wins.
        try:
            from motor_ai_sim.config import get_config as _gc
            _wcfg = (_gc().get("winding", {}) or {})
        except Exception:
            _wcfg = {}
        refuse_two_layers(_wcfg.get("layers", 1), _wcfg.get("layout"), p.num_slots)
        self.winding_layout = build_winding_layout(
            p.num_slots, p.num_poles // 2,
            single_layer=(int(_wcfg.get("layers", 1)) == 1),
            layout_str=(_wcfg.get("layout") or None))
        slot_pitch = 2 * math.pi / p.num_slots
        # Slot radial extent: from stator inner outward by slot_height
        r_slot_in  = p.r_stator_in
        r_slot_out = p.r_stator_in + p.slot_height_m

        for i in range(p.num_slots):
            phi_center = i * slot_pitch
            name = f"slot_{i}"
            self.domains[name] = SlotDomain(
                r_in=r_slot_in,
                r_out=r_slot_out,
                phi_center=phi_center,
                width=p.slot_width_m,
            )
            phase, direction = self.winding_layout[i]
            self._set_props(name,
                            sigma=p.sigma_cu,
                            mu_r=1.0,
                            phase=phase,
                            direction=direction)

        # ── Individual magnet sub-domains ─────────────────────────────────────
        pole_pitch   = 2 * math.pi / p.num_poles
        magnet_arc   = pole_pitch * p.magnet_fill_fraction
        half_gap     = (pole_pitch - magnet_arc) / 2

        self.magnet_polarity = []
        for i in range(p.num_poles):
            phi_start = i * pole_pitch + half_gap
            phi_end   = phi_start + magnet_arc
            polarity  = +1 if i % 2 == 0 else -1
            name = f"magnet_{i}"
            self.domains[name] = AnnularSectorDomain(
                r_out=p.r_rotor_out,
                r_in=p.r_rotor_in,
                phi_start=phi_start,
                phi_end=phi_end,
            )
            self.magnet_polarity.append(polarity)
            self._set_props(name,
                            sigma=p.sigma_mag,
                            mu_r=1.05,      # NdFeB recoil permeability
                            polarity=polarity)

        # ── Legacy "slot" / "magnet" keys (backward compat) ──────────────────
        self.domains["slot"]   = self.domains["slot_0"]
        self.domains["magnet"] = self.domains["magnet_0"]

    # ── helpers ───────────────────────────────────────────────────────────────
    def _set_props(self, name: str, **kw) -> None:
        self.material_props[name] = kw

    def __getitem__(self, key: str) -> object:
        return self.domains[key]

    def keys(self) -> List[str]:
        return list(self.domains.keys())

    def slot_domains(self) -> List[Tuple[str, object, Tuple[str, int]]]:
        """Return [(name, domain, (phase, direction)), ...] for all slots."""
        return [
            (f"slot_{i}", self.domains[f"slot_{i}"], self.winding_layout[i])
            for i in range(self.p.num_slots)
        ]

    def magnet_domains(self) -> List[Tuple[str, object, int]]:
        """Return [(name, domain, polarity), ...] for all magnets."""
        return [
            (f"magnet_{i}", self.domains[f"magnet_{i}"], self.magnet_polarity[i])
            for i in range(self.p.num_poles)
        ]

    def summary(self) -> str:
        p = self.p
        # Winding phase counts
        phase_counts: Dict[str, int] = {}
        for ph, sgn in self.winding_layout:
            key = f"+{ph}" if sgn > 0 else f"-{ph}"
            phase_counts[key] = phase_counts.get(key, 0) + 1

        lines = [
            "Motor 2D Domains",
            f"  Stator outer radius : {p.r_stator_out*1e3:.2f} mm",
            f"  Stator inner radius : {p.r_stator_in*1e3:.2f} mm",
            f"  Air-gap thickness   : {(p.r_air_out - p.r_air_in)*1e3:.2f} mm",
            f"  Rotor outer radius  : {p.r_rotor_out*1e3:.2f} mm",
            f"  Rotor inner radius  : {p.r_rotor_in*1e3:.2f} mm",
            f"  Shaft radius        : {p.r_shaft_in*1e3:.2f} mm",
            f"  Num poles           : {p.num_poles}",
            f"  Num slots           : {p.num_slots}",
            f"  Stack length        : {p.stack_length*1e3:.1f} mm",
            "",
            f"  Slot geometry       : {p.slot_width_m*1e3:.2f} mm wide × "
            f"{p.slot_height_m*1e3:.1f} mm deep, "
            f"{p.num_wires_per_slot} wires/slot",
            "",
            "  Material sigma [S/m]:",
            f"    copper (slots)    : {p.sigma_cu:.2e}",
            f"    steel  (lam.)     : {p.sigma_fe_lam:.2e}  (Bertotti model)",
            f"    NdFeB  (magnets)  : {p.sigma_mag:.2e}",
            "",
            "  Winding layout (24s/28p star-of-slots):",
        ]
        for k, v in sorted(phase_counts.items()):
            lines.append(f"    {k}: {v} slots")

        lines += [
            "",
            f"  Total domains: {len(self.domains)}",
            "  " + ", ".join(list(self.domains.keys())[:8]) + " ...",
        ]
        return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# 5.  Current-density helper — REMOVED
# ─────────────────────────────────────────────────────────────────────────────
# `winding_current_density(I, N, slot_area_m2, fill_factor=0.6)` lived here with
# no callers.  It is the exact formula that made the solver excite every machine
# at k·N·I: a nominal slot rectangle times a fill factor nothing sets, used as
# the divisor for a source applied over the REAL copper.  The winding source is
# normalised by the meshed copper area of the slot now
# (fem_solver_2d.coil_copper_areas); leaving the old formula here as a helper
# invites it back.


# ─────────────────────────────────────────────────────────────────────────────
# 6.  Quick sanity check
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    domains = MotorDomains2D.from_config()
    print(domains.summary())
    print()
    print("Winding layout (slot → phase·dir):")
    for i, (ph, sgn) in enumerate(domains.winding_layout):
        sign_str = "+" if sgn > 0 else "−"
        print(f"  slot {i:2d}: {sign_str}{ph}", end="   ")
        if (i + 1) % 6 == 0:
            print()
    print()
    print("Magnet polarity (first 6):")
    for i in range(6):
        print(f"  magnet {i}: {'N (+)' if domains.magnet_polarity[i] > 0 else 'S (−)'}")
