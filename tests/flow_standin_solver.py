"""A stand-in for the flow solver in the tests: made-up ring, made-up numbers, no flow.  ``python flow_standin_solver.py <run folder>``

``settings.air_temp_c`` chooses what it does: 11 = fails, 12 = delivers a file that is not a result, 13 = one check fails, 14 = works until it is stopped,
15 = says it belongs to another motor, 16 = leaves a check out that its result needs, 17 = brings what was calculated for another order, 18 = was replaced by another version
in between; everything else = a good result after three rounds.
"""
import hashlib
import json
import math
import os
import struct
import sys
import time
from pathlib import Path


VERSION = "stand-in-1"


def print_of(spec):
    """The rule of the page written a second time, as the solver has it: SHA-256 of the order without its own fingerprint, keys sorted, no spaces."""
    return hashlib.sha256(json.dumps({k: v for k, v in spec.items() if k != "fingerprint"}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def ring(z, n=24, r0=10.0, r1=12.0):
    pos, idx, val = [], [], []
    for k in range(n):
        a = 2 * math.pi * k / n
        for r in (r0, r1):
            pos += [r * math.cos(a), r * math.sin(a), z]
            val.append(r - r0 + z / 10)
    for k in range(n):
        a, b, c, d = 2 * k, 2 * k + 1, (2 * k + 2) % (2 * n), (2 * k + 3) % (2 * n)
        idx += [a, b, c, b, d, c]
    return pos, idx, val


def glb(path, parts, field="speed"):
    """The smallest binary glTF with one value at every point."""
    blob, views, accs, meshes, nodes = b"", [], [], [], []
    for name, (pos, idx, val) in parts:
        for data, typ, comp, n in ((struct.pack("<%df" % len(pos), *pos), "VEC3", 5126, len(pos) // 3), (struct.pack("<%df" % len(val), *val), "SCALAR", 5126, len(val)), (struct.pack("<%dI" % len(idx), *idx), "SCALAR", 5125, len(idx))):
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
            acc = {"bufferView": len(views) - 1, "componentType": comp, "count": n, "type": typ}
            if typ == "VEC3":
                acc.update(min=[min(pos[i::3]) for i in range(3)], max=[max(pos[i::3]) for i in range(3)])
            accs.append(acc)
            blob += data
        k = len(accs) - 3
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": k, "_" + field.upper(): k + 1}, "indices": k + 2, "mode": 4}]})
        nodes.append({"name": name, "mesh": len(meshes) - 1})
    js = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes, "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}).encode()
    js += b" " * (-len(js) % 4)
    Path(path).write_bytes(struct.pack("<IIIII", 0x46546C67, 2, 28 + len(js) + len(blob), len(js), 0x4E4F534A) + js + struct.pack("<II", len(blob), 0x004E4942) + blob)
    allv = [v for _n, (_p, _i, val) in parts for v in val]
    return {"file": Path(path).name, "bytes": Path(path).stat().st_size, "points": sum(len(p) // 3 for _n, (p, _i, _v) in parts), "triangles": sum(len(i) // 3 for _n, (_p, i, _v) in parts), "parts": [n for n, _x in parts],
            "fields": {field: {"min": min(allv), "max": max(allv)}}}


def check(cid, name, value, unit="%", limit=None, ok=True):
    return {"id": cid, "name": name, "value": value, "unit": unit, "limit": limit, "ok": ok, "note": ""}


def checks(coupled=True, ok=True, closed=False):
    """All checks the page asks of a gap, and one that is for information only."""
    return [check("heat_balance", "Heat balance", 0.4 if ok else 7.5, limit=2.0, ok=ok), check("y_plus", "Wall distance", 0.8, "", 1.0), check("y_plus_sides", "Wall distance, sides", 1.1, "", 4.0), check("mesh", "Mesh", 2.4, limit=10.0),
            check("settled_heat", "Halves of the mean", 0.3, limit=3.0), check("complete", "Share of the planned time", 100.0), check("watts", "Watts", 0.01, "W", 0.1), check("viscous_number", "Longest step", 1.2, "", 2.0),
            check("records", "Left out", 0.0, limit=2.0)] + (
           [check("torque_balance", "Torque", 0.2, limit=3.0), check("top_speed", "Fastest air", 1.05, "", 1.15)] if closed else [check("mass_balance", "Air balance", 0.1, limit=0.5)]) + (
           [check("loop_balance", "Losses against heat", 0.2, limit=2.0), check("loop_table", "Map against table", 0.1, limit=1.0), check("loop_change", "Last change", 0.2, "K", 0.3), check("loop_in_out", "In against out", 0.2, "K", 0.3)] if coupled else []) + [
           check("", "For information", 1.0, "", None, None)]


def mesh(cells, value, role="mesh", closed=False, **change):
    """The numbers of one case behind the answer."""
    return {"name": "half" if role == "half_head" else "m%d" % cells, "role": role, "cells": cells, "layers": 1, "value": value, "unit": "W/K" if closed else "W", "reached_pct": 100.0, "heat_balance_pct": 0.4, "mass_balance_pct": None if closed else 0.1, "heat_halves_pct": 0.3,
            "torque_pct": 0.2 if closed else None, "top_speed": 1.05 if closed else None, "cross_flow_pct": None, "viscous_number": 1.2, "unrecorded_pct": 0.0, **change}


def arrows(closed=False):
    """Heat paths that belong to the answer: 12.5 W together with open ends; 0.2 W/K across a closed gap between surfaces 8 to 26 K apart."""
    at, watts = ({"rotor": 120.0, "magnet": 126.0, "stator": 100.0, "winding": 112.0}, {"rotor": 1.5, "magnet": 2.5, "stator": -3.2, "winding": -0.8}) if closed else (
        {"rotor": 60.0, "magnet": 62.0, "stator": 90.0, "winding": 110.0}, {"rotor": 1.5, "magnet": 2.0, "stator": 3.0, "winding": 6.0})
    into = sum(max(w, 0.0) for w in watts.values())
    nodes = [{"id": k, "label": k, "kind": "solid", "temperature_c": {"mean": v, "max": None}, "loss_w": None} for k, v in at.items()] + [{"id": "air", "label": "air", "kind": "air", "temperature_c": {"mean": 50.0, "max": None}, "loss_w": 0.1}]
    return {"nodes": nodes, "links": [{"from": k, "to": "air", "watts": w, "how": "film", "basis": "calculated", "app_watts": None} for k, w in watts.items()], "balance": {"in_w": into, "out_w": into, "open_pct": 0.0}}


def document(folder, belongs, coupled=True, ok=True, rid="made-up", closed=False, settings=None, order=None, version=VERSION):
    """A whole made-up result in ``folder``; ``order`` = the fingerprint of the order it was calculated for."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = [glb(folder / ("cut_%d.glb" % k), [("cut %d" % k, ring(z))]) for k, z in enumerate((1.0, 5.0, 9.0))]
    walls = glb(folder / "walls.glb", [("ring", ring(5.0, r0=9.0, r1=10.0))], "heat_flux")
    passes = [{"n": 1, "loss_w": 100.0, "winding_c": 120.0, "magnet_c": 80.0, "change_k": None}, {"n": 2, "loss_w": 98.0, "winding_c": 116.0, "magnet_c": 77.0, "change_k": -4.0}, {"n": 3, "loss_w": 97.9, "winding_c": 115.8, "magnet_c": 76.9, "change_k": -0.2}]
    value, coarse, unit = (0.2, 0.199, "W/K") if closed else (12.5, 12.4, "W")
    meshes = [mesh(1000, coarse, closed=closed), mesh(3000, value, closed=closed)] + ([] if closed else [mesh(1000, 9.6, "half_head")])
    doc = {"format": "flow-result", "version": 1, "id": rid, "kind": "gap", "variant": "closed" if closed else "open", "title": "Made-up ring", "subtitle": "stand-in, not a calculation", "belongs_to": belongs, "private": False,
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "state": "finished", "solver": {"name": "stand-in", "version": "1", "cpus": 1, "hours": 0.05}, "run": {"stage": "finished", "progress": 1.0, "history": {"x": {"label": "Round", "unit": ""}, "lines": []}},
           "inputs": [{"name": "Speed", "value": 1000, "unit": "rpm", "basis": "given", "source": "duty", "unc": None}], "method": {"equations": "none", "left_out": ["everything"]},
           "headline": [{"name": "Heat into the air", "value": value, "unit": unit, "unc": 0.08 * value, "low": 0.72 * value, "high": 1.08 * value, "note": ""}],
           "checks": checks(coupled, ok, closed), "meshes": meshes, "fingerprint": {"order": order or "0" * 64, "solver": version, "cases": {m["name"]: hashlib.sha256(m["name"].encode()).hexdigest() for m in meshes}},
           "mesh_study": {"quantity": "Heat", "unit": unit, "levels": [{"cells": 1000, "value": coarse}, {"cells": 3000, "value": value}], "order": None, "extrapolated": None, "unc_pct": 2.4},
           "tables": [], "series": [], "heat_paths": arrows(closed), "limits": [], "statements": ["Made-up sentence with 12.5 W."], "sources": [], "compare": None,
           "losses": [{"id": "gap_air", "label": "Air friction", "part": "air", "watts": 0.5, "basis": "calculated", "source": "", "where": "air", "counted": True, "note": ""}],
           "coupling": {"held": "losses of the duty", "start": "today", "passes": passes, "settled": True, "limit_k": 0.3} if coupled else None,
           "views": [{"id": "cuts", "title": "Cuts", "note": "", "default_field": "speed", "files": [{**f, "layer": "cut %d" % k, "on": True} for k, f in enumerate(files)], "fields": [{"key": "speed", "label": "Air speed", "unit": "m/s", "scale": "linear", "min": 0.0, "max": 3.0, "digits": 1}]},
                     {"id": "walls", "title": "Surfaces", "note": "", "default_field": "heat_flux", "files": [{**walls, "layer": "ring", "on": True}], "fields": [{"key": "heat_flux", "label": "Heat flux", "unit": "W/m2", "scale": "linear", "min": 0.0, "max": 2.0, "digits": 1}]}]}
    if settings is not None:
        doc["settings"] = settings
    (folder / "result.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def main(run):
    run = Path(run)
    spec = json.loads((run / "spec.json").read_text(encoding="utf-8"))
    what = spec["settings"]["air_temp_c"]
    step = float(os.environ.get("MOTRES_FLOW_STANDIN_STEP_S", "0.05"))

    def say(stage, fraction, passes=()):
        tmp = run / "progress.tmp"
        tmp.write_text(json.dumps({"stage": stage, "fraction": fraction, "text": "stand-in", "passes": list(passes)}), encoding="utf-8")
        os.replace(tmp, run / "progress.json")

    rounds = [{"n": 1, "loss_w": 100.0, "winding_c": 120.0, "magnet_c": 80.0, "change_k": None}, {"n": 2, "loss_w": 98.0, "winding_c": 116.0, "magnet_c": 77.0, "change_k": -4.0}, {"n": 3, "loss_w": 97.9, "winding_c": 115.8, "magnet_c": 76.9, "change_k": -0.2}]
    say("mesh", 0.05)
    time.sleep(step)
    if what == 11:
        print("made-up reason")
        sys.exit(3)
    for k in range(3):
        for j in range(4):
            say("flow" if j < 2 else "heat", 0.1 + 0.28 * k + 0.07 * j, rounds[:k])
            time.sleep(step)
    while what == 14:
        say("flow", 0.5, rounds[:1])
        time.sleep(0.05)
    belongs = {"die": "SOMEBODY ELSE", "configuration": "X", "duty": "y"} if what == 15 else spec["belongs_to"]
    order = {**spec, "machine": "another one"} if what == 17 else spec
    document(run / "result", belongs, coupled=spec["settings"]["coupled"], ok=what != 13, rid=spec["id"], closed=not spec["settings"]["air_speed_ms"], settings=spec["settings"], order=print_of(order), version="stand-in-2" if what == 18 else VERSION)
    if what == 16:
        f = run / "result" / "result.json"
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["checks"] = [c for c in doc["checks"] if c["id"] != "mesh"]
        f.write_text(json.dumps(doc), encoding="utf-8")
    if what == 12:
        (run / "result" / "result.json").write_text("[1, 2]", encoding="utf-8")
    say("finished", 1.0, rounds)


if __name__ == "__main__":
    main(sys.argv[1])
