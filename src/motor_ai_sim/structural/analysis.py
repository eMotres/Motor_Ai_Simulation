"""One run: the same set-up on two meshes, the numbers side by side, and the fields of the finer one for the page."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from motor_ai_sim.structural import arrays, fem, orders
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


MAX_MODES = orders.MAX_MODES


def grow(p, count: int, need: float | None):
    """The first ``count`` modes of a ``Problem``, and more of them (double the count, the same factorisation) while the highest is below ``need`` Hz.
    Returns (modes, the count that was used)."""
    while True:
        modes = p.modes(count)
        if not need or not modes or modes[-1]["hz"] >= need or count >= MAX_MODES or len(modes) < count:
            return modes, count
        count = min(2 * count, MAX_MODES)


def one(mesh, tri_seat, setup, geometry, *, keep=False, count=None, need=None):
    """All numbers of one mesh; with ``keep`` also the shapes and stress fields.  ``count`` (an engine or drive) = how many modes to start with,
    grown until the highest reaches ``need`` Hz; the count that was used is then in ``_count``.  Without it exactly ``setup["modes"]`` modes."""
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
        if count is None:
            modes = p.modes(setup["modes"])
        else:
            modes, used = grow(p, count, need)
        total, centre, J, _ = p.mass()
        out = {"cases": cases, "apart": p.apart(), "bonded": sorted(p.bonds), "modes": [{k: m[k] for k in ("hz", "share", "error")} for m in modes], "nodes": p.mesh.n, "elements": len(p.mesh.tets),
               "unknowns": p.red.nq, "worst_ratio": p.check["worst_ratio"], "solver": p.F.kind, "factor_gb": round(p.F.memory_gb, 2),
               "seconds": {k: round(v, 1) for k, v in p.time.items()}, "clear_mm": clear, "hot_mm3": hot,
               "mass": {"kg": total * 1000, "centre": [round(float(v), 4) for v in centre], "inertia_kgm2": (J * 1e-3).tolist(),
                        "bodies_kg": [float(v) * m.rho * 1e-9 for v, m in zip(p.check["volume"], p.mats)]}}
        if count is not None:
            out["_count"] = used
        return out, (p.mesh, fields, modes) if keep else None
    finally:
        p.free()


def soft_setup(setup: dict) -> dict | None:
    """The same set-up with the soft stiffness in place of the stiffness of every support that has one; None when no support has it."""
    if not any("k_soft" in s for s in setup["supports"]):
        return None
    rows = [{**{k: v for k, v in s.items() if k != "k_soft"}, "k": s["k_soft"]} if "k_soft" in s else s for s in setup["supports"]]
    return {**setup, "supports": rows, "loads": [], "cases": []}


def soft_modes(folder: Path, setup: dict, geometry: dict, exc: dict) -> tuple[list, list, int]:
    """The natural modes with the soft stiffness of the supports, on the fine and on the coarse mesh (the difference is the margin of the soft
    crossings), grown until the highest reaches what the orders need with that difference; no static case, no fields.
    Returns (fine modes, coarse modes, the count that was used)."""
    soft, seats = soft_setup(setup), _setup.seats(setup, geometry)
    meshes = {name: _load(folder / (name + ".npz")) for name in ("coarse", "fine")}
    p = Problem(*meshes["coarse"], soft, geometry, seats, clear=0.0)
    try:
        coarse, used = grow(p, setup["modes"], orders.needed_hz(exc))
    finally:
        p.free()
    p = Problem(*meshes["fine"], soft, geometry, seats, clear=0.0)
    try:
        fine, used = grow(p, used, orders.needed_hz(exc))
        # half as much again: the stiff support may differ more between the meshes than the soft one
        need = orders.needed_hz(exc, 1.5 * _differ(coarse, fine))
        fine, used = grow(p, used, need if math.isfinite(need) else None)
    finally:
        p.free()
    if len(coarse) != len(fine):
        coarse = modes_only(*meshes["coarse"], soft, geometry, used)
    return _numbers(fine), _numbers(coarse), used


def modes_only(mesh, tri_seat, setup: dict, geometry: dict, count: int) -> list:
    """Just ``count`` modes of a set-up on a mesh, with their shapes."""
    p = Problem(mesh, tri_seat, setup, geometry, _setup.seats(setup, geometry), clear=0.0)
    try:
        return p.modes(count)
    finally:
        p.free()


def _numbers(modes: list) -> list:
    return [{k: m[k] for k in ("hz", "share", "error")} for m in modes]


def _differ(coarse: list, fine: list) -> float:
    """The largest difference of a mode between the two meshes, as a fraction of the fine value."""
    return max((abs(a["hz"] / b["hz"] - 1) for a, b in zip(coarse, fine) if b["hz"] > 0), default=0.0)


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
    exc = setup.get("excitation")
    need = orders.needed_hz(exc) if exc else None
    soft = soft_coarse = count = None
    if exc:
        # the modes the orders need: with a soft stiffness the soft ones are the lowest, so their count is enough for both meshes; without it the
        # coarse mesh finds the count (10 % on top) and the fine mesh grows it when it is still short
        if soft_setup(setup):
            soft, soft_coarse, count = soft_modes(folder, setup, geometry, exc)
        else:
            count = setup["modes"]
    m, s = _load(folder / "coarse.npz")
    coarse, _ = one(m, s, setup, geometry, count=count, need=need * 1.1 if exc and soft is None else None)
    if exc and soft is None:
        count = coarse["_count"]
    m, s = _load(folder / "fine.npz")
    fine, kept = one(m, s, setup, geometry, keep=True, count=count, need=need)
    if exc:
        used = fine.pop("_count")
        if coarse.pop("_count") != used:
            coarse["modes"] = _numbers(modes_only(*_load(folder / "coarse.npz"), setup, geometry, used))
        # the need is known only now, with the largest difference of both supports: more modes until it is covered, all modes are there or the limit
        while True:
            pairs = [(coarse["modes"], fine["modes"])] + ([(soft_coarse, soft)] if soft is not None else [])
            need = orders.needed_hz(exc, max(_differ(a, b) for a, b in pairs))
            if used >= MAX_MODES or not math.isfinite(need) or any(len(b) < used for _a, b in pairs) or min(b[-1]["hz"] for _a, b in pairs) >= need:
                break
            used = min(2 * used, MAX_MODES)
            meshes = {name: _load(folder / (name + ".npz")) for name in ("coarse", "fine")}
            shapes = modes_only(*meshes["fine"], setup, geometry, used)
            kept, fine["modes"], coarse["modes"] = (*kept[:2], shapes), _numbers(shapes), _numbers(modes_only(*meshes["coarse"], setup, geometry, used))
            if soft is not None:
                soft, soft_coarse = (_numbers(modes_only(*meshes[name], soft_setup(setup), geometry, used)) for name in ("fine", "coarse"))
    write_fields(folder / "fields.bin", *kept)
    _modes_checked(coarse, fine)
    apart, bonded = fine.pop("apart"), fine.pop("bonded")
    mass = fine["mass"]
    worst = max((c["balance"] for c in fine["cases"]), default=0.0)
    out = {"schema": SCHEMA, "fine": fine, "coarse": {k: coarse[k] for k in ("cases", "modes", "nodes", "elements", "unknowns", "seconds")},
           "two_meshes": compare(coarse, fine), "same_mesh": alike(coarse, fine), "upper_bound": _setup.upper_bound(setup), "bonded": bonded,
           "apart": apart if len(apart) > 1 else [], "no_yield": [i for i, b in enumerate(setup["bodies"]) if not b["material"]["yield_mpa"]], "mass": mass, "balance": worst,
           "power_per_mass": setup["power_w"] / mass["kg"] if setup.get("power_w") and mass["kg"] > 0 else None}
    if setup.get("excitation"):                             # only a run with an engine or drive carries these keys
        if soft is not None:
            out["soft"] = {"modes": soft, "coarse": soft_coarse}
        out = _plain(out)
        out["orders"] = _plain(orders.from_result(out, setup["excitation"]))     # from the stored (rounded) modes, as a later change of the excitation
        return out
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
