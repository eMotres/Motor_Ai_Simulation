"""One run: the same set-up on two meshes, the numbers side by side, and the fields of the finer one for the page."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from motor_ai_sim.structural import arrays, fem
from motor_ai_sim.structural import setup as _setup
from motor_ai_sim.structural.solve import Problem, tri_body

SCHEMA = "structural-result-2"          # 2: the stress beside rollers and in small radii is in the averaged stress and the safety factor (26 December 2026)
#: a change between the two meshes above this is marked on the page
MESH_LIMIT = {"hz": 0.03, "u": 0.03, "stress": 0.10}
#: two meshes nearer to each other than this (points of the fine one over the coarse one) check nothing
MESH_STEP = 1.3


def _load(path: Path):
    d = np.load(path)
    return fem.TetMesh(d["nodes"], d["tets"], d["body"], d["tris"], d["tri_face"]), d["tri_seat"]


def one(mesh, tri_seat, setup, geometry, *, keep=False):
    """All numbers of one mesh; with ``keep`` also the shapes and stress fields."""
    ref = float(setup["mesh"]["size"])
    clear, hot = 0.5 * ref, (ref / 4) ** 3
    p = Problem(mesh, tri_seat, setup, geometry, _setup.seats(setup, geometry), clear=clear)
    try:
        cases, fields = [], []
        for r in p.static():
            s = p.stresses(r["u"], r["dT"], hot)
            U = r["u"].reshape(-1, 3)
            size = np.linalg.norm(U, axis=1)
            i = int(np.argmax(size))
            worst = [b for b in s["bodies"] if b["safety"] is not None]
            top = max((b for b in s["bodies"] if b["stress"] is not None), key=lambda b: b["stress"], default=None)
            cases.append({"case": r["case"], "u": float(size[i]), "u_at": [round(float(v), 3) for v in p.mesh.nodes[i]],
                          "stress": top["stress"] if top else None, "nodal": max(b["nodal"] for b in s["bodies"]), "peak": max(b["peak"] for b in s["bodies"]),
                          "safety": min((b["safety"] for b in worst), default=None), "safety_body": min(worst, key=lambda b: b["safety"])["body"] if worst else None,
                          "edge": bool(top and (top["edge"] or worst and min(worst, key=lambda b: b["safety"])["edge"])), "at": top["at"] if top else None,
                          "pulls": p.pulls(s, r["u"], r["dT"]),
                          "masses": [{"name": m["name"], "move": [float(v) for v in r["q"][p.red.link_dofs(k)]]} for k, _m, _c, m in p.rigid],
                          "bodies": s["bodies"], "reactions": r["reactions"], "joints": r["joints"], "applied": r["applied"], "balance": r["balance"],
                          "residual": r["residual"]})
            if keep:
                fields.append((r, s))
        modes = p.modes(setup["modes"])
        total, centre, J, _ = p.mass()
        out = {"cases": cases, "apart": p.apart(), "bonded": sorted(p.bonds), "modes": [{k: m[k] for k in ("hz", "share", "error")} for m in modes], "nodes": p.mesh.n, "elements": len(p.mesh.tets),
               "unknowns": p.red.nq, "worst_ratio": p.check["worst_ratio"], "solver": p.F.kind, "factor_gb": round(p.F.memory_gb, 2),
               "seconds": {k: round(v, 1) for k, v in p.time.items()}, "clear_mm": clear, "hot_mm3": hot,
               "mass": {"kg": total * 1000, "centre": [round(float(v), 4) for v in centre], "inertia_kgm2": (J * 1e-3).tolist(),
                        "bodies_kg": [float(v) * m.rho * 1e-9 for v, m in zip(p.check["volume"], p.mats)]}}
        return out, (p.mesh, fields, modes) if keep else None
    finally:
        p.free()


def compare(coarse: dict, fine: dict) -> list:
    """The rows of the two-mesh table; ``mark`` = the number still depends on the mesh, or nobody can tell: the two meshes are about the same, or
    the stress stands at a sharp inner edge (``edge``), where it has no end value whatever the change is."""
    rows, same = [], alike(coarse, fine)

    def row(what, a, b, limit, **kw):
        if a is None or b is None:
            return
        ch = b / a - 1 if a else 0.0
        rows.append({"what": what, "coarse": a, "fine": b, "change": ch, "mark": bool(abs(ch) > limit or same or kw.get("edge")), **kw})
    if fine["modes"] and coarse["modes"]:
        row("hz", coarse["modes"][0]["hz"], fine["modes"][0]["hz"], MESH_LIMIT["hz"])
    for a, b in zip(coarse["cases"], fine["cases"]):
        row("u", a["u"], b["u"], MESH_LIMIT["u"], case=b["case"])
        row("stress", a["stress"], b["stress"], MESH_LIMIT["stress"], case=b["case"], **({"edge": True} if b.get("edge") else {}))
        row("peak", a["peak"], b["peak"], MESH_LIMIT["stress"], case=b["case"])
    return rows


def alike(coarse: dict, fine: dict) -> bool:
    return fine["nodes"] < MESH_STEP * coarse["nodes"]


def _modes_checked(coarse: dict, fine: dict) -> None:
    """Every mode with its change between the two meshes: a higher mode needs a finer mesh than the first one."""
    same = alike(coarse, fine)
    for i, m in enumerate(fine["modes"]):
        a = coarse["modes"][i]["hz"] if i < len(coarse["modes"]) else None
        m["change"] = m["hz"] / a - 1 if a else None
        m["mark"] = bool(same or a is None or (a and abs(m["change"]) > MESH_LIMIT["hz"]))


def run(folder: Path, geometry: dict, setup: dict) -> dict:
    folder = Path(folder)
    m, s = _load(folder / "coarse.npz")
    coarse, _ = one(m, s, setup, geometry)
    m, s = _load(folder / "fine.npz")
    fine, kept = one(m, s, setup, geometry, keep=True)
    write_fields(folder / "fields.bin", *kept)
    _modes_checked(coarse, fine)
    apart, bonded = fine.pop("apart"), fine.pop("bonded")
    mass = fine["mass"]
    worst = max((c["balance"] for c in fine["cases"]), default=0.0)
    out = {"schema": SCHEMA, "fine": fine, "coarse": {k: coarse[k] for k in ("cases", "modes", "nodes", "elements", "unknowns", "seconds")},
           "two_meshes": compare(coarse, fine), "same_mesh": alike(coarse, fine), "upper_bound": _setup.upper_bound(setup), "bonded": bonded,
           "apart": apart if len(apart) > 1 else [], "no_yield": [i for i, b in enumerate(setup["bodies"]) if not b["material"]["yield_mpa"]], "mass": mass, "balance": worst,
           "power_per_mass": setup["power_w"] / mass["kg"] if setup.get("power_w") and mass["kg"] > 0 else None}
    return _plain(out)


def _plain(v):
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return float("%.7g" % v) if math.isfinite(v) else None
    return v


def write_fields(path: Path, mesh, fields, modes) -> None:
    """The surface with everything drawn on it (``arrays.py``): pos (n,3); tri (k,3), every curved triangle as four flat ones; face and body
    per triangle; per case ``u`` (n,3) and ``vm`` (n); per mode ``mode`` (n,3), largest movement 1.  A point on two bodies stands twice, so
    no stress is averaged across two materials."""
    owner = tri_body(mesh)
    B = int(mesh.body.max()) + 1
    uniq, inv = np.unique(mesh.tris.astype(np.int64) * B + owner[:, None], return_inverse=True)
    node, body = uniq // B, uniq % B
    q = inv.reshape(-1, 6)
    tri = np.stack([q[:, [0, 3, 5]], q[:, [3, 1, 4]], q[:, [5, 4, 2]], q[:, [3, 4, 5]]], axis=1).reshape(-1, 3)
    out = [("pos", mesh.nodes[node], "<f4"), ("tri", tri, "<u4"), ("face", np.repeat(mesh.tri_face, 4), "<u4"), ("tri_body", np.repeat(owner, 4), "<u4")]
    corners, mids = q[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), q[:, [3, 4, 5]].reshape(-1)
    want = body * mesh.n + node
    for i, (r, s) in enumerate(fields):
        out.append(("u%d" % i, r["u"].reshape(-1, 3)[node], "<f4"))
        k = s["body"].astype(np.int64) * mesh.n + s["node"]
        o = np.argsort(k)
        at = np.clip(np.searchsorted(k[o], want), 0, len(o) - 1)
        vm = np.where(k[o][at] == want, s["vm"][o][at], 0.0)            # corners; the mid points take the mean of their edge
        vm[mids] = vm[corners].mean(axis=1)
        out.append(("vm%d" % i, vm, "<f4"))
    for i, m in enumerate(modes):
        out.append(("mode%d" % i, m["shape"].reshape(-1, 3)[node], "<f4"))
    arrays.write(path, out)
