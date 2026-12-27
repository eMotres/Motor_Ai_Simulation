"""What a run may contain: the set-up as the page sends it, checked and brought to one form before anything is computed.

    bodies    [{"material": {name, E (MPa), nu, rho (kg/m3), yield_mpa, alpha (1/K)}}]        one per body of the geometry
    supports  [{"kind": "fixed" | "roller" | "slide" | "bolts", "faces": [ids], ...}]
                  roller  held across the face only, free along it
                  slide   free along "free" [x,y,z], held in the other directions
                  bolts   "faces" = holes; "hold" = "seat" | "wall" | "both"; "seat_d" mm; "end" = 0 | 1 | "both" (which end of the hole)
                  fixed and bolts take "k" [kx,ky,kz] N/mm: the stiffness of what stands behind the whole support; absent = rigid
                and "k_soft" [kx,ky,kz] N/mm, the lowest it may be (no component above "k"): only with an excitation, the modes are then
                computed a second time with it (``orders.py``)
    joints    [{"a": body, "b": body, "k": [kx,ky,kz] N/mm for the whole joint}]     absent = touching bodies are one piece; k 0,0,0 = open
    loads     [{"kind": "force" | "torque" | "pressure" | "g" | "temperature", "case": "" (= every case) or a name, ...}]
                  force   "faces", "vector" N;   torque "faces", "vector" N·m;   pressure "faces", "mpa";   g "vector" in g (the direction
                  the weight pulls);   temperature "dT" K, "bodies" [ids] or absent
    masses    [{"faces", "kg", "centre" [mm], "inertia" [Ixx,Iyy,Izz] kg·m², "link": "rigid" | "spread"}]
    mesh      {"size": mm of the fine mesh}
    modes     number of natural modes, 0-20
    power_w   optional: the power the assembly gives, for the power per mass
    excitation  optional: {name, orders, rpm_min, rpm_max, working, margin_pct}, see ``orders.py``; absent = nothing of it is in the set-up
"""
from __future__ import annotations

import math
import re

MAX_ITEMS = 60
MAX_CASES = 12
MAX_MODES = 20
SUPPORTS = ("fixed", "roller", "slide", "bolts")
LOADS = ("force", "torque", "pressure", "g", "temperature")


class SetupError(ValueError):
    """The text is ours and may be shown."""


def _num(v, what, lo=-math.inf, hi=math.inf, strict=False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise SetupError("%s: a number is missing" % what)
    if not math.isfinite(x) or x < lo or x > hi or (strict and x <= lo):
        raise SetupError("%s: %g is outside of what can be computed" % (what, x))
    return x


def _vec(v, what, *, zero_ok=False, unit=False) -> list:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise SetupError("%s: three numbers are needed" % what)
    x = [_num(a, what, -1e12, 1e12) for a in v]
    n = math.sqrt(sum(a * a for a in x))
    if n == 0 and not zero_ok:
        raise SetupError("%s: the direction or the value is zero" % what)
    return [a / n for a in x] if unit else x


def _stiffness(k, what) -> list | None:
    if k in (None, ""):
        return None
    k = [_num(v, what + ", stiffness", 0, 1e12) for v in (k if isinstance(k, (list, tuple)) else [k, k, k])]
    if len(k) != 3:
        raise SetupError("%s: three stiffnesses are needed" % what)
    return k


def _index(v, n, what) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < n:
        raise SetupError(what)
    return v


def _faces(row, geometry, what, kinds=None) -> list:
    ids = row.get("faces")
    if not isinstance(ids, list) or not ids:
        raise SetupError("%s: no face is picked" % what)
    out = []
    for i in ids:
        _index(i, len(geometry["faces"]), "%s: a picked face is not in this part" % what)
        if kinds and geometry["faces"][i]["type"] not in kinds:
            raise SetupError("%s: pick the walls of the holes" % what)
        if i not in out:
            out.append(i)
    return out


def _name(v, fallback) -> str:
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()[:80]
    return t or fallback


def material(row, what) -> dict:
    row = row if isinstance(row, dict) else {}
    out = {"name": _name(row.get("name"), "Material"), "E": _num(row.get("E"), what + ", modulus", 0, 2e6, True),
           "nu": _num(row.get("nu"), what + ", Poisson ratio", -0.99, 0.49), "rho": _num(row.get("rho"), what + ", density", 0, 1e5)}
    for k, label, hi in (("yield_mpa", "yield strength", 1e5), ("alpha", "thermal expansion", 1e-2)):
        out[k] = None if row.get(k) in (None, "") else _num(row[k], "%s, %s" % (what, label), 0, hi)
    if out["yield_mpa"] == 0:
        out["yield_mpa"] = None
    return out


def clean(raw: dict, geometry: dict) -> dict:
    """The checked set-up; ``SetupError`` names the first thing that is wrong."""
    if not isinstance(raw, dict):
        raise SetupError("The set-up is empty")
    names = [b["name"] for b in geometry["bodies"]]
    from motor_ai_sim.structural import orders as _orders
    excitation = _orders.clean(raw.get("excitation"))
    rows = raw.get("bodies")
    if not isinstance(rows, list) or len(rows) != len(names):
        raise SetupError("Every body needs a material")
    bodies = [{"material": material(r.get("material") if isinstance(r, dict) else None, names[i])} for i, r in enumerate(rows)]

    def items(key):
        v = raw.get(key) or []
        if not isinstance(v, list) or len(v) > MAX_ITEMS or not all(isinstance(x, dict) for x in v):
            raise SetupError("Too many or damaged entries: %s" % key)
        return v

    supports = []
    for n, s in enumerate(items("supports"), 1):
        kind = s.get("kind")
        if kind not in SUPPORTS:
            raise SetupError("Support %d: unknown kind" % n)
        what = _name(s.get("name"), "Support %d" % n)
        out = {"kind": kind, "name": what, "faces": _faces(s, geometry, what, ("cylinder",) if kind == "bolts" else None)}
        if kind == "slide":
            out["free"] = _vec(s.get("free"), what, unit=True)
        if kind in ("fixed", "bolts"):
            k = _stiffness(s.get("k"), what)
            if k is not None:
                if not any(k):
                    raise SetupError("%s: a support without stiffness holds nothing" % what)
                out["k"] = k
            soft = _stiffness(s.get("k_soft"), what + ", soft")
            if soft is not None:
                if excitation is None:
                    raise SetupError("%s: the soft stiffness is used with an engine or drive, add one first" % what)
                if not any(soft):
                    raise SetupError("%s: a support without stiffness holds nothing" % what)
                if k is not None and any(a > b for a, b in zip(soft, k)):
                    raise SetupError("%s: the soft stiffness must not be above the stiffness" % what)
                if k is not None and all(a == b for a, b in zip(soft, k)):
                    raise SetupError("%s: the soft stiffness is the same as the stiffness, it must be lower in at least one direction" % what)
                out["k_soft"] = soft
        if kind == "bolts":
            out["hold"] = s.get("hold") if s.get("hold") in ("seat", "wall", "both") else "seat"
            out["end"] = s.get("end") if s.get("end") in (0, 1, "both") and not isinstance(s.get("end"), bool) else "both"
            if out["hold"] != "wall":
                out["seat_d"] = _num(s.get("seat_d"), what + ", seat diameter", 0, 1e4, True)
                for i in out["faces"]:
                    f = geometry["faces"][i]
                    if out["seat_d"] <= 2 * f["radius"]:
                        raise SetupError("%s: the seat must be larger than the hole (%.1f mm)" % (what, 2 * f["radius"]))
                if not seats({"supports": [out]}, geometry):
                    raise SetupError("%s: there is no flat face at this end of the holes. Take the other end or hold the wall" % what)
        supports.append(out)
    if not supports:
        raise SetupError("Nothing holds the part: add a support")

    joints = []
    for n, j in enumerate(items("joints"), 1):
        what = _name(j.get("name"), "Joint %d" % n)
        a, b = (_index(j.get(k), len(names), "%s: choose two bodies" % what) for k in ("a", "b"))
        if a == b or any({a, b} == {q["a"], q["b"]} for q in joints):
            raise SetupError("%s: choose two different bodies, each pair once" % what)
        joints.append({"name": what, "a": a, "b": b, "k": _stiffness(j.get("k"), what) or [0.0, 0.0, 0.0]})

    loads, cases = [], []
    for n, l in enumerate(items("loads"), 1):
        kind = l.get("kind")
        if kind not in LOADS:
            raise SetupError("Load %d: unknown kind" % n)
        what = _name(l.get("name"), "Load %d" % n)
        out = {"kind": kind, "name": what, "case": _name(l.get("case"), "")}
        if out["case"] and out["case"] not in cases:
            cases.append(out["case"])
        if kind in ("force", "torque", "pressure"):
            out["faces"] = _faces(l, geometry, what)
        if kind in ("force", "torque", "g"):
            out["vector"] = _vec(l.get("vector"), what)
        elif kind == "pressure":
            out["mpa"] = _num(l.get("mpa"), what, -1e5, 1e5)
        elif kind == "temperature":
            out["dT"] = _num(l.get("dT"), what, -1000, 2000)
            if l.get("bodies"):
                if not isinstance(l["bodies"], list):
                    raise SetupError("%s: a body is not in this part" % what)
                out["bodies"] = sorted({_index(b, len(names), "%s: a body is not in this part" % what) for b in l["bodies"]})
            for b in out.get("bodies", range(len(names))):
                if bodies[b]["material"]["alpha"] is None:
                    raise SetupError("%s: the material of %s has no thermal expansion" % (what, names[b]))
        loads.append(out)
    if len(cases) > MAX_CASES:
        raise SetupError("At most %d load cases in one run" % MAX_CASES)

    masses = []
    for n, m in enumerate(items("masses"), 1):
        what = _name(m.get("name"), "Mass %d" % n)
        J = [_num(v, what + ", inertia", 0, 1e9) for v in (m.get("inertia") or [0, 0, 0])]
        if len(J) != 3:
            raise SetupError("%s: three inertias are needed" % what)
        masses.append({"name": what, "faces": _faces(m, geometry, what), "kg": _num(m.get("kg"), what, 0, 1e7), "inertia": J,
                       "centre": _vec(m.get("centre"), what + ", centre", zero_ok=True), "link": "spread" if m.get("link") == "spread" else "rigid"})
    modes = raw.get("modes", 6)
    if isinstance(modes, bool) or not isinstance(modes, int) or not 0 <= modes <= MAX_MODES:
        raise SetupError("Modes: a number from 0 to %d" % MAX_MODES)
    if not loads and not modes:
        raise SetupError("Nothing to compute: add a load or ask for modes")
    if (modes or any(l["kind"] == "g" for l in loads)) and not any(b["material"]["rho"] for b in bodies) and not any(m["kg"] for m in masses):
        raise SetupError("The part has no mass: check the density of the materials")
    d = float(geometry["diagonal"])
    size = _num((raw.get("mesh") or {}).get("size", geometry["size"]), "Mesh size", d / 2000, d / 2)
    power = raw.get("power_w")
    out = {"schema": "structural-setup-1", "bodies": bodies, "supports": supports, "joints": joints, "loads": loads, "masses": masses,
           "cases": cases, "modes": modes, "mesh": {"size": size}, "power_w": None if power in (None, "") else _num(power, "Power", 0, 1e12)}
    if excitation is not None:
        if not modes:
            raise SetupError("Engine orders need natural modes: ask for at least one mode")
        out["excitation"] = excitation
    return out


def holes(support: dict, geometry: dict) -> list[list[int]]:
    """The picked walls as holes: many programs write one hole as two half cylinders, and both belong to one bolt."""
    out: list = []
    for i in support["faces"]:
        f = geometry["faces"][i]
        for group in out:
            g = geometry["faces"][group[0]]
            if f["body"] == g["body"] and abs(f["radius"] - g["radius"]) < 1e-3 and _one_line(f, g) and _overlap(f, g):
                group.append(i)
                break
        else:
            out.append([i])
    return out


def _one_line(f: dict, g: dict) -> bool:
    d = [a - b for a, b in zip(f["point"], g["point"])]
    along = sum(a * b for a, b in zip(d, g["axis"]))
    return abs(sum(a * b for a, b in zip(f["axis"], g["axis"]))) > 1 - 1e-8 and math.sqrt(max(sum(a * a for a in d) - along * along, 0.0)) < 1e-2


def _overlap(f: dict, g: dict) -> bool:
    if not f.get("ends") or not g.get("ends"):
        return True
    span = [sorted(sum(a * b for a, b in zip(e["centre"], g["axis"])) for e in q["ends"]) for q in (f, g)]
    return min(span[0][1], span[1][1]) - max(span[0][0], span[1][0]) > 1e-3


def seats(setup: dict, geometry: dict) -> list:
    """The rings under the bolt heads (or on the mating flange) that are cut into the flat faces before meshing: one per hole and end."""
    out = []
    for n, s in enumerate(setup["supports"]):
        if s["kind"] != "bolts" or s["hold"] == "wall":
            continue
        for group in holes(s, geometry):
            found = [e for i in group for e in geometry["faces"][i].get("ends") or [] if e["plane"] is not None]
            for k, e in enumerate(geometry["faces"][group[0]].get("ends") or []):
                e = e if e["plane"] is not None else next((q for q in found if math.dist(q["centre"], e["centre"]) < 1e-2), e)
                if e["plane"] is not None and s["end"] in (k, "both"):
                    out.append({"support": n, "hole": group[0], "face": e["plane"], "centre": _on_plane(e["centre"], geometry["faces"][e["plane"]]), "axis": e["normal"],
                                "radius": s["seat_d"] / 2})
    return out


def _on_plane(centre, plane: dict):
    """The middle of a hole's edge moved into the flat face it ends in.  Some programs write the edge a hundred-thousandth of a millimetre off the
    face; a ring drawn there does not cut the face, and the seat is lost.  Nearer than 1e-6 mm it stays exactly as it was read, and an edge
    more than 1e-3 mm away does not lie in the face at all: it stays where it is and the run says that the seat was not found."""
    c, n = plane.get("centre"), plane.get("normal")
    if not c or not n:
        return centre
    off = sum((a - b) * q for a, b, q in zip(centre, c, n)) / (sum(q * q for q in n) or 1.0)
    return centre if not 1e-6 <= abs(off) <= 1e-3 else [a - off * q for a, q in zip(centre, n)]


def upper_bound(setup: dict) -> list[str]:
    """Why the natural frequencies are upper bounds: everything that is taken as rigid.  Empty = nothing is."""
    out = [s["name"] for s in setup["supports"] if "k" not in s]
    out += [m["name"] for m in setup["masses"] if m["link"] == "rigid"]
    return out
