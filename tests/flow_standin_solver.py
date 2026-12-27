"""A stand-in for the flow solver in the tests: made-up ring, made-up numbers, no flow.  ``python flow_standin_solver.py <run folder>``

``settings.air_temp_c`` chooses what it does: 11 = fails, 12 = delivers a file that is not a result, 13 = one check fails, 14 = works until it is stopped,
15 = says it belongs to another motor, 16 = leaves a check out that its result needs, 17 = brings what was calculated for another order, 18 = was replaced by another version
in between, 19 = read other poles out of the motor; everything else = a good result after three rounds.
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
            check("records", "Left out", 0.0, limit=2.0), check("both_sides", "Ends of the window", 0, "", 0), check("one_shape", "Same air space", 0.0, limit=0.5)] + (
           [check("torque_balance", "Torque", 0.2, limit=3.0), check("top_speed", "Fastest air", 1.05, "", 1.15)] if closed else [check("mass_balance", "Air balance", 0.1, limit=0.5)]) + (
           [check("loop_balance", "Losses against heat", 0.2, limit=2.0), check("loop_table", "Map against table", 0.1, limit=1.0), check("loop_change", "Last change", 0.2, "K", 0.3), check("loop_in_out", "In against out", 0.2, "K", 0.3)] if coupled else []) + [
           check("", "For information", 1.0, "", None, None)]


def mesh(cells, value, role="mesh", closed=False, **change):
    """The numbers of one case behind the answer."""
    into = 4.0 if closed else value
    return {"name": "half" if role == "half_head" else "m%d" % cells, "role": role, "cells": cells, "layers": 1, "value": value, "unit": "W/K" if closed else "W", "reached_pct": 100.0, "heat_in_w": into, "heat_out_w": 0.996 * into, "heat_balance_pct": 0.4,
            "mass_balance_pct": None if closed else 0.1, "heat_halves_pct": 0.3, "torque_pct": 0.2 if closed else None, "top_speed": 1.05 if closed else None, "cross_flow_pct": None, "viscous_number": 1.2, "unrecorded_pct": 0.0, "window_turns": [0.5, 1.5],
            "recorded_turns": [0.01, 1.52], "y_plus": 0.8, "y_plus_sides": 1.1, "y_plus_max": 2.9, "shape": "lines-1", "air_mm2": 50.0, "poles": 14 if closed else 12, "programs": "flow-1", **change}


def scope(closed=False, **change):
    """What the calculation was made for, in clearances: a motor of a shape that was compared before."""
    return {"gap_mm": 0.25, "stack_mm": 15.0, "stack": 60.0, "opening": 11.0, "mouth": [5.0, 8.0], "recess": 0.4, "slots": 12, "poles": 14, "poles_in_flow": 14 if closed else 12, "outside": [], **change}


def conditions(coupled=True, closed=False, steps=96):
    words = lambda i, value=None, unit="": {"id": i, "text": "made-up: " + i, "value": value, "unit": unit}  # noqa: E731
    return [words("not_measured"), *([words("steps" if steps >= 96 else "preview", steps), words("losses_held"), words("other_paths")] if coupled else [words("given_surfaces")]), words("air_at", 50.0, "C"), words("no_radiation", 0.7, "W"), words("no_transition"),
            *([] if closed else [words("wash", 10.0, "m/s"), words("fresh_air"), words("pole_pattern", 12)])]


def start(name="today", **change):
    """One start of the rounds of losses and temperatures: it ends with the numbers of ``ROUNDS``."""
    return {"start": name, "settled": True, "rounds": 3, "steps": 96, "winding_c": 115.8, "magnet_c": 76.9, "bearing_c": None, "loss_w": 97.9, "in_w": 97.9, "out_w": 97.7, "balance_pct": 0.2, "table_pct": 0.1, "change_k": -0.2, "in_out_k": 0.2, "bearing_k": None,
            "bearing_limit_k": None, "bearings": False, "losses_w": {"copper_dc": 97.4, "gap_air": 0.5}, "paths_w": {"End turns to the air": 60.0, "Stream in the gap": 37.7}, **change}


ROUNDS = [{"n": 1, "loss_w": 100.0, "winding_c": 120.0, "magnet_c": 80.0, "change_k": None}, {"n": 2, "loss_w": 98.0, "winding_c": 116.0, "magnet_c": 77.0, "change_k": -4.0}, {"n": 3, "loss_w": 97.9, "winding_c": 115.8, "magnet_c": 76.9, "change_k": -0.2}]


def arrows(closed=False):
    """Heat paths that belong to the answer: 12.5 W together with open ends; 0.2 W/K across a closed gap between surfaces 8 to 26 K apart."""
    at, watts = ({"rotor": 120.0, "magnet": 126.0, "stator": 100.0, "winding": 112.0}, {"rotor": 1.5, "magnet": 2.5, "stator": -3.2, "winding": -0.8}) if closed else (
        {"rotor": 60.0, "magnet": 62.0, "stator": 90.0, "winding": 110.0}, {"rotor": 1.5, "magnet": 2.0, "stator": 3.0, "winding": 6.0})
    into = sum(max(w, 0.0) for w in watts.values())
    nodes = [{"id": k, "label": k, "kind": "solid", "temperature_c": {"mean": v, "max": None}, "loss_w": None} for k, v in at.items()] + [{"id": "air", "label": "air", "kind": "air", "temperature_c": {"mean": 50.0, "max": None}, "loss_w": 0.1}]
    links = [{"from": k, "to": "air", "watts": w, "how": "film", "basis": "calculated", "app_watts": None} for k, w in watts.items()]
    if not closed:
        nodes.append({"id": "out", "label": "air behind", "kind": "outside", "temperature_c": {"mean": 70.0, "max": None}, "loss_w": None})
        links.append({"from": "air", "to": "out", "watts": 12.45, "how": "air stream", "basis": "calculated", "app_watts": None})
    return {"nodes": nodes, "links": links, "balance": {"in_w": into, "out_w": into, "open_pct": 0.0}}


def document(folder, belongs, coupled=True, ok=True, rid="made-up", closed=False, settings=None, order=None, version=VERSION, steps=96, made_for=None):
    """A whole made-up result in ``folder``; ``order`` = the fingerprint of the order it was calculated for, ``made_for`` = its ``scope``."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = [glb(folder / ("cut_%d.glb" % k), [("cut %d" % k, ring(z))]) for k, z in enumerate((1.0, 5.0, 9.0))]
    walls = glb(folder / "walls.glb", [("ring", ring(5.0, r0=9.0, r1=10.0))], "heat_flux")
    value, coarse, unit = (0.2, 0.199, "W/K") if closed else (12.5, 12.4, "W")
    meshes = [mesh(1000, coarse, closed=closed), mesh(3000, value, closed=closed)] + ([] if closed else [mesh(1000, 9.6, "half_head")])
    doc = {"format": "flow-result", "version": 1, "id": rid, "kind": "gap", "variant": "closed" if closed else "open", "title": "Made-up ring", "subtitle": "stand-in, not a calculation", "belongs_to": belongs, "private": False,
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "state": "finished", "solver": {"name": "stand-in", "version": "1", "cpus": 1, "hours": 0.05}, "run": {"stage": "finished", "progress": 1.0, "history": {"x": {"label": "Round", "unit": ""}, "lines": []}},
           "inputs": [{"name": "Speed", "value": 1000, "unit": "rpm", "basis": "given", "source": "duty", "unc": None}], "method": {"equations": "none", "left_out": ["everything"]},
           "headline": [{"name": "Heat into the air", "value": value, "unit": unit, "unc": 0.08 * value, "low": 0.72 * value, "high": 1.08 * value, "note": ""}],
           "checks": checks(coupled, ok, closed), "meshes": meshes, "fingerprint": {"order": order or "0" * 64, "solver": version, "cases": {m["name"]: hashlib.sha256(m["name"].encode()).hexdigest() for m in meshes}, "parts": {"flow": "a", "application": "b", "presets": "c"},
                                                                                "programs": {"app": "app-1", "cfd": "flow-1"}, "library": {} if coupled else None},
           "scope": made_for or scope(closed), "conditions": conditions(coupled, closed, steps),
           "mesh_study": {"quantity": "Heat", "unit": unit, "levels": [{"cells": 1000, "value": coarse}, {"cells": 3000, "value": value}], "order": None, "extrapolated": None, "unc_pct": 2.4},
           "tables": [], "series": [], "heat_paths": arrows(closed), "limits": [], "statements": ["Made-up sentence with 12.5 W."], "sources": [], "compare": None,
           "losses": ([{"id": "copper_dc", "label": "Copper", "part": "winding", "watts": 97.4, "basis": "calculated", "source": "em", "where": "solid", "counted": True, "note": ""}] if coupled else []) + [
               {"id": "gap_air", "label": "Air friction", "part": "air", "watts": 0.5, "basis": "calculated", "source": "", "where": "air", "counted": True, "note": ""}],
           "coupling": {"held": "losses of the duty", "start": "today", "passes": ROUNDS, "settled": True, "limit_k": 0.3, "steps": steps, "starts": [start(steps=steps)], "other_start": None} if coupled else None,
           "views": [{"id": "cuts", "title": "Cuts", "note": "", "default_field": "speed", "files": [{**f, "layer": "cut %d" % k, "on": True} for k, f in enumerate(files)], "fields": [{"key": "speed", "label": "Air speed", "unit": "m/s", "scale": "linear", "min": 0.0, "max": 3.0, "digits": 1}]},
                     {"id": "walls", "title": "Surfaces", "note": "", "default_field": "heat_flux", "files": [{**walls, "layer": "ring", "on": True}], "fields": [{"key": "heat_flux", "label": "Heat flux", "unit": "W/m2", "scale": "linear", "min": 0.0, "max": 2.0, "digits": 1}]}]}
    if settings is not None:
        doc["settings"] = settings
    (folder / "result.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def around(name, cells, value, **change):
    """The numbers of one mesh of the air around a made-up motor in the wash."""
    return {"name": name, "role": "mesh", "cells": cells, "value": value, "unit": "W", "steps": 2000, "heat_in_w": value, "heat_out_w": 1.005 * value, "heat_balance_pct": -0.5, "part_balance_pct": -1.2, "layers_pct": 97.0, "y_plus": 0.7, "at_limit_pct": 0.0, "open": 0,
            "thrust_pct": 0.4, "swing_pct": 1.5, "why": "", "slots_g_s": 0.6, "shape": "skin-1", "programs": "flow-1", **change}


def whole(folder, belongs, coupled=True, propeller="made-up 10 x 5", ok=True, **kw):
    """A made-up result for a whole open motor in the wash of its propeller: 120 W go into the air, 15 W of them in the gap and the slot mouths."""
    doc = document(folder, belongs, coupled=coupled, **kw)
    meshes = [around("o0", 400000, 118.0, slots_g_s=0.59), around("o1", 1200000, 120.0)] + [mesh(n, w, "gap", name=g, slots_g_s=q, stream_pct=100.0 * (q / 0.6 - 1.0)) for g, n, w, q in (("g_cc", 1000, 15.2, 0.6), ("g_co", 3000, 15.0, 0.585))]
    gives = {"end_turns": 50.0, "outside": 30.0, "front": 12.0, "back": 8.0, "faces": 5.0, "rotor": 1.0, "magnet": 2.0, "stator": 8.0, "winding": 4.0}
    node = lambda i, kind="solid": {"id": i, "label": i, "kind": kind, "temperature_c": {"mean": 100.0 if kind == "solid" else None, "max": None}, "loss_w": None}  # noqa: E731
    link = lambda a, b, w, app=None: {"from": a, "to": b, "watts": w, "how": "film", "basis": "calculated", "app_watts": app}  # noqa: E731
    words = lambda i, value=None, unit="": {"id": i, "text": "made-up: " + i, "value": value, "unit": unit}  # noqa: E731
    inside = [{**c, "id": "gap_" + c["id"], "name": "Gap: " + c["name"].lower()} for c in checks(False) if c["id"] and c["id"] != "watts"]
    outside = [check("heat_balance", "Heat balance", 0.4 if ok else 7.5, limit=2.0, ok=ok), check("y_plus", "Wall distance", 0.7, "", 1.0), check("wall_layers", "Wall layers", 97.0), check("speed_limit", "At the speed limit", 0.0, limit=0.001),
               check("settled", "Reasons", 0, "", 0), check("mesh", "Mesh", 5.0, limit=10.0), check("swing", "Swing", 1.5, limit=5.0), check("stream", "Stream", -2.5, limit=6.0)] + ([check("thrust", "Thrust", 0.4, limit=2.0)] if propeller else [])
    rounds = [c for c in doc["conditions"] if c["id"] in ("steps", "preview", "losses_held", "given_surfaces", "pole_pattern")]
    doc.update(kind="open_motor", title="Made-up motor in the wash", meshes=meshes, checks=outside + inside + [c for c in checks(coupled) if c["id"].startswith("loop")],
               headline=[{"name": "Heat taken by the air", "value": 120.0, "unit": "W", "unc": 24.0, "low": 96.0, "high": 144.0, "note": ""}], scope={**doc["scope"], "around": 150000, "propeller": propeller},
               mesh_study={"quantity": "Heat", "unit": "W", "levels": [{"cells": 400000, "value": 118.0}, {"cells": 1200000, "value": 120.0}], "order": None, "extrapolated": None, "unc_pct": 5.0},
               fingerprint={**doc["fingerprint"], "cases": {m["name"]: hashlib.sha256(m["name"].encode()).hexdigest() for m in meshes}},
               heat_paths={"nodes": [*(node(i) for i in gives), node("air", "air"), node("out", "outside")], "links": [link(i, "air", w, 40.0 if i == "end_turns" else None) for i, w in gives.items()] + [link("air", "out", 119.5)], "balance": {"in_w": 120.0, "out_w": 119.5, "open_pct": 0.4}},
               conditions=[words("not_measured_motor"), *rounds, words("one_motor", 5.0, "%"), words("conduction_app"), words("air_at", 60.0, "C"), words("no_transition_outside"), words("touching_parts"), words("no_radiation_out", 3.0, "W"), *([words("distance", 24.0, "mm"), words("fans_metal")] if propeller else [])])
    (Path(folder) / "result.json").write_text(json.dumps(doc), encoding="utf-8")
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

    rounds = ROUNDS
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
    order, closed = {**spec, "machine": "another one"} if what == 17 else spec, not spec["settings"]["air_speed_ms"]
    motor = {**spec["machine"]["die"]["geometry"], **(spec["machine"]["configuration"].get("geometry_overrides") or {})}
    gap = motor["stator_inner_radius"] - motor["rotor_outer_radius"]
    document(run / "result", belongs, coupled=spec["settings"]["coupled"], ok=what != 13, rid=spec["id"], closed=closed, settings=spec["settings"], order=print_of(order), version="stand-in-2" if what == 18 else VERSION, steps=48 if spec["settings"]["fineness"] == "coarse" else 96,
             made_for=scope(closed, gap_mm=gap, stack_mm=motor["motor_length"], stack=motor["motor_length"] / gap, slots=motor["num_slots"], poles=22 if what == 19 else motor["num_poles"]))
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
