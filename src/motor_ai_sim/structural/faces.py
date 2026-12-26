"""Finding a picked face again: in the next revision of the STEP, and between the STEP and the mesh.

A pick is stored as the signature of the face (body name, type, area, centre, axis, radius, box), never as its number.  Every match is
one of three answers and the page shows it: ``same`` (nothing moved), ``changed`` (the only sensible candidate, but its size or place is
different: somebody confirms it) and ``lost`` (picked again by hand).  Nothing is matched silently.
"""
from __future__ import annotations

import math

KEYS = ("type", "area", "centre", "box", "normal", "axis", "point", "radius", "hole")


def signature(geometry: dict, face_id: int) -> dict:
    f = geometry["faces"][face_id]
    out = {k: f[k] for k in KEYS if k in f}
    out["body"] = geometry["bodies"][f["body"]]["name"]
    return out


def _dist(a, b):
    return math.dist(a, b)


def _same(sig, f, tol):
    return (sig["type"] == f["type"] and abs(sig["area"] - f["area"]) <= 1e-4 * max(sig["area"], 1e-9) + 1e-6 and _dist(sig["centre"], f["centre"]) <= tol
            and max(abs(a - b) for a, b in zip(sig["box"], f["box"])) <= 2 * tol + 2e-3)


def _score(sig, f, diag):
    """0 = identical; None = cannot be the same face."""
    if sig["type"] != f["type"] or ("hole" in sig and sig.get("hole") != f.get("hole")):
        return None
    s = _dist(sig["centre"], f["centre"]) / diag
    a, b = max(sig["area"], 1e-9), max(f["area"], 1e-9)
    s += 0.05 * abs(math.log(a / b))
    for k in ("normal", "axis"):
        if k in sig and k in f:
            c = sum(x * y for x, y in zip(sig[k], f[k]))
            c = c if k == "normal" else abs(c)
            if c < 0.94:                                    # turned by more than 20 degrees: another face
                return None
            s += 0.2 * (1 - c)
    if "radius" in sig and "radius" in f:
        q = abs(math.log(max(sig["radius"], 1e-9) / max(f["radius"], 1e-9)))
        if q > 0.7:
            return None
        s += 0.1 * q
    return s


def _limit(sig, f):
    """How far a face may be from its signature: a face of the same size and shape may have moved with a longer or shorter part."""
    size = lambda b: [b[k + 3] - b[k] for k in range(3)]
    alike = abs(sig["area"] - f["area"]) <= 0.01 * max(sig["area"], 1e-9) and max(abs(a - b) for a, b in zip(size(sig["box"]), size(f["box"]))) <= 0.01 * math.dist(sig["box"][:3], sig["box"][3:])
    return 0.35 if alike else 0.08


def match(signatures: list[dict], geometry: dict) -> list[dict]:
    """For each signature ``{"state": "same" | "changed" | "lost", "face": id or None, "moved_mm", "area_change"}``; one face is given
    to one signature only."""
    diag = max(float(geometry["diagonal"]), 1e-6)
    names = [b["name"] for b in geometry["bodies"]]
    faces = geometry["faces"]
    out: list = [None] * len(signatures)
    taken: set = set()
    # an unambiguous body name restricts the search; a renamed body is searched in the whole file
    def pool(sig):
        inside = [f for f in faces if names[f["body"]] == sig.get("body")]
        return inside or faces
    tol = max(1e-3, 2e-5 * diag)
    for i, sig in enumerate(signatures):
        for f in pool(sig):
            if f["id"] not in taken and _same(sig, f, tol):
                out[i] = {"state": "same", "face": f["id"], "moved_mm": 0.0, "area_change": 0.0}
                taken.add(f["id"])
                break
    pairs = []
    for i, sig in enumerate(signatures):
        if out[i] is not None:
            continue
        for f in pool(sig):
            if f["id"] in taken:
                continue
            s = _score(sig, f, diag)
            if s is not None:
                pairs.append((s, i, f["id"]))
    pairs.sort()
    for s, i, f in pairs:
        if out[i] is not None or f in taken or s >= _limit(signatures[i], faces[f]):
            continue
        if any(j == i and g != f and g not in taken and x < 1.3 * s + 1e-6 for x, j, g in pairs):
            continue                                        # another candidate is about as good: nobody can tell which one it is
        g = faces[f]
        out[i] = {"state": "changed", "face": f, "moved_mm": round(_dist(signatures[i]["centre"], g["centre"]), 3),
                  "area_change": round(g["area"] / max(signatures[i]["area"], 1e-9) - 1, 4)}
        taken.add(f)
    return [o or {"state": "lost", "face": None, "moved_mm": None, "area_change": None} for o in out]
