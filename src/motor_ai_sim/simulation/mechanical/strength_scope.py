"""What a rotor safety factor covers, and what nobody computed.

``sf_min`` is the smallest factor over the failure modes that WERE evaluated.
Three things used to be missing from the answer beside it:

* a mode whose strength the material card does not carry (a wound sleeve across
  its fibres, in shear, in fibre compression) was skipped without a word, so a
  sleeve in pure shear read the clamp value, 1000;
* the strengths are room-temperature card values, and a part hotter than the
  card's own service limit kept the same strength;
* everything here is one static load.  Fatigue under start-stop cycles and
  under the torque ripple needs an S-N curve, a mean-stress rule and a cycle
  count, and Coulomb friction under a repeated load needs its history.  Neither
  exists in this package.

The hub joint is the fourth: solved ``bonded`` the ring and the hub are one
piece, and at speed the joint then PULLS the ring inwards.  A press fit or a row
of keys cannot pull; ``keyed`` is the joint that knows it (``keyed_joint``).

``strength_scope`` and ``hub_joint`` only state facts about a finished solve.
They change no number.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

#: The temperature the library's strength values are quoted at, °C.
CARD_STRENGTH_TEMP_C = 20.0

#: Loads nobody computes in this package (owner's review, 2026-12-24).
NOT_COMPUTED = ("fatigue", "repeated_loading")

#: Tension across a bonded hub joint below this is round-off of the recovery.
HUB_TENSION_MIN_MPA = 0.05


def _modes(name: str, pm) -> List[Dict[str, Any]]:
    """The static failure modes of one part, checked or not."""
    def mode(kind: str, checked: bool, why: Optional[str] = None):
        d: Dict[str, Any] = {"part": name, "mode": kind, "checked": bool(checked)}
        if why:
            d["why"] = why
        return d

    no_card = "the material card carries no value"
    if name == "magnet":
        has = bool(pm.compressive_strength)
        return [mode("tension", True),
                mode("compression", has, None if has else no_card)]
    if name == "sleeve" and pm.strength_kind == "tensile":
        has = bool(pm.strength_transverse)
        return [mode("fibre_tension", True),
                mode("transverse_tension", has, None if has else no_card),
                mode("fibre_compression", False, no_card),
                mode("in_plane_shear", False, no_card)]
    return [mode("yield", True)]


def strength_scope(mech: Dict[str, Any],
                   part_temps_c: Optional[Dict[str, float]] = None
                   ) -> Dict[str, Any]:
    """The block ``strength_scope`` of a rotor-stress answer.

    ``mech`` maps part name -> ``PartMech``; ``part_temps_c`` maps the same
    names to the temperature each part was given, if any."""
    modes: List[Dict[str, Any]] = []
    hot: List[Dict[str, Any]] = []
    over: List[Dict[str, Any]] = []
    for name, pm in mech.items():
        modes += _modes(name, pm)
        t = (part_temps_c or {}).get(name)
        if t is None:
            continue
        t = float(t)
        limit = getattr(pm, "max_temp_c", None)
        if limit is not None and t > float(limit):
            over.append({"part": name, "temp_c": t, "limit_c": float(limit)})
        elif t > CARD_STRENGTH_TEMP_C + 1e-9:
            hot.append({"part": name, "temp_c": t})
    missing = [m for m in modes if not m["checked"]]
    return {
        "static_only": True,
        "not_computed": list(NOT_COMPUTED),
        "modes": modes,
        "missing": missing,
        "strength_temp_c": CARD_STRENGTH_TEMP_C,
        "hotter_than_card": hot,
        "over_temperature": over,
        # every static mode was evaluated, inside the cards' temperature limits
        "complete": not missing and not over,
    }


def hub_joint(cases: Dict[str, Any], case_rpm: Dict[str, float]
              ) -> Optional[Dict[str, Any]]:
    """How the ring sits on its hub in this answer; None without a hub.

    ``assumed_glued`` is the point: a bonded joint is what the solver uses for a
    hub it knows nothing about, and ``tension_*`` is the pull such a joint puts
    on the ring at the fastest solved speed — zero for any joint that can open."""
    rows = [(float(case_rpm.get(cn) or 0.0), (c.get("interfaces") or {}).get("shaft_rotor"))
            for cn, c in cases.items()]
    rows = [(n, i) for n, i in rows if i and i.get("n_facets")]
    if not rows:
        return None
    rpm, itf = max(rows, key=lambda r: r[0])
    glued = str(itf.get("type")) not in ("separation", "keyed")
    peak = max(-float(itf.get("pressure_min_mpa") or 0.0), 0.0) if glued else 0.0
    mean = max(-float(itf.get("pressure_mean_mpa") or 0.0), 0.0) if glued else 0.0
    if peak < HUB_TENSION_MIN_MPA:
        peak = mean = 0.0
    return {"type": str(itf.get("type")), "assumed_glued": glued, "rpm": rpm,
            "tension_max_mpa": peak, "tension_mean_mpa": mean,
            "open_fraction": itf.get("open_fraction"),
            # a keyed hub: the radial fit it was solved with, mm, + interference
            **{k: itf[k] for k in ("fit_given", "fit_cold_mm", "fit_effective_mm") if k in itf}}
