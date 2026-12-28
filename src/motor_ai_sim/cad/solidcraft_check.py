# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Does a SolidCraft model follow the model standard, and is it the motor of this die and configuration?

  python -m motor_ai_sim.cad.solidcraft_check --model M.sc --die "<die>" --config <config> [--dies-dir D] [--json-out F] [--rebuild] [--probe all|key,key]

The standard is docs/SOLIDCRAFT_MODEL_STANDARD.md; every finding names its rule.  ``error``: the model is not this motor or cannot follow it.
``warning``: allowed for now, to be looked at.  ``info``: a fact for the reader.  Exit code 0 without errors, 1 with errors, 2 when the model or
the motor could not be read.

``check`` is pure (facts in, findings out); only ``main`` starts the program.  The model and the catalogue are read, never written.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set

from motor_ai_sim.cad import solidcraft, store

#: full rebuild on the server, without a window
REBUILD_LIMIT_S = 30.0
#: how far a size is moved to see whether the model follows; one that fails is asked again with the small step, because a big one may be a
#: motor that cannot be built (a screw hole that meets the slot, a bearing larger than the rotor's bore)
STEP, SMALL_STEP = 0.03, 0.01
#: keys that draw nothing whatever their value is
ELECTRICAL_ONLY = {"wire_parallel": "parallel wires are electrical only", "slot_hs": "not read by the calculation"}
#: keys of the calculation's own stand-in parts: the model draws the real part instead, so the key may drive nothing there
STAND_IN = {"shaft_height": "wall of the stand-in shaft of the calculation; the model draws the real shaft"}
#: keys a model with round wire (it has the parameter ``wire_od``) need not draw: the turns touch, the calculation spaces their equal-area rectangles
ROUND_WIRE = {"wire_spacing_y": "round wires lie turn against turn; the spacing is that of the equal-area rectangle in the calculation"}
#: counts whose change must add or remove bodies, and sizes whose change names the bodies that stay where they are
COUNTS, PLACES = ("num_wires_per_slot", "wire_split"), ("motor_length", "stator_diameter")
#: keys that draw nothing while they are zero
NOTHING_WHEN_ZERO = ("sleeve_thickness", "magnet_lamination", "rotor_fill_r")
#: read by no calculation and drawn by nothing: another value than the catalogue is worth a look, it is not another motor
READ_NOWHERE = ("slot_hs",)
#: geometry of the application outside the key map: what value means "not used"; anything else must have a parameter of that name in the model
OUTSIDE_KEYS = {"wire_omit": 0, "magnet_flat": 0, "magnet_width": 0, "magnet_pocket_clearance": 0, "rotor_rib_root_fillet_r": 0,
                "stator_outer_notches": 1}
#: names of the old Fusion models -> the key that replaced them
OLD_NAMES = {"stator_r": "stator_fillet_r", "stator_r1": "stator_fillet_r1", "rotor_r1": "rotor_fill_r", "stator_up_r": "stator_diameter",
             "slot_h": "slot_height", "core_h": "core_thickness", "N1": "num_seg", "Nm": "num_poles_per_segment", "gap": "air_gap",
             "teeth_w": "tooth_width", "tooth2_w": "tooth2_width", "cut_down": "cut_width", "ins_w": "insulation_thickness",
             "wire_w": "wire_width", "wire_h": "wire_height", "wire_dist_x": "wire_spacing_x", "wire_dist_y": "wire_spacing_y",
             "wire_N": "num_wires_per_slot", "magnet_h": "magnet_height", "r_housing_h": "rotor_house_height", "mag_r": "magnet_fill_radius",
             "mag_sh": "magnet_up_gap", "mag_hole": "rotor_hole", "mag_down_h": "magnet_down_height", "stator_w": "motor_length"}
ACTIVE = ("Stator", "Rotor", "Magnet", "Coil")
SLOW_IN_PATTERN = ("OffsetFacesFeature",)
FINISHED = ("BaseFeature",)
#: relative tolerance of a parameter value, absolute tolerance of a measured size [mm]
VALUE_TOL, SIZE_TOL_MM = 1e-6, 0.01


def _finding(level: str, rule: str, subject: str, text: str, **values: Any) -> Dict[str, Any]:
    return {"level": level, "rule": rule, "subject": subject, "text": text, **values}


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return float(v)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= VALUE_TOL * max(1.0, abs(a), abs(b))


def closure(start: str, step: Mapping[str, Iterable[str]]) -> Set[str]:
    """Everything reached from ``start`` (without itself)."""
    seen: Set[str] = set()
    todo = [start]
    while todo:
        for nxt in step.get(todo.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def _parameters(facts, geometry, names, out) -> int:
    have = {p["name"]: p for p in facts["parameters"] if not p.get("model")}
    users, uses = defaultdict(list), defaultdict(list)
    for user, used in facts["edges"]:
        users[used].append(user)
        uses[user].append(used)
    equal = 0
    for key, name in names.items():
        want, p = _number(geometry.get(key)), have.get(name)
        if p is None:
            out.append(_finding("error", "keys", key, "the model has no parameter %s" % name, catalogue=want))
            continue
        got = _number(p.get("value"))
        if p.get("error") or got is None:
            out.append(_finding("error", "keys", key, "the parameter %s has no value: %s" % (name, p.get("error"))))
            continue
        if want is None:
            out.append(_finding("info", "values", key, "the catalogue has no value for this key", model=got))
        elif _same(got, want):
            equal += 1
        else:
            out.append(_finding("warning" if key in READ_NOWHERE else "error", "values", key, "model %g, catalogue %g" % (got, want), model=got, catalogue=want))
        if key in ELECTRICAL_ONLY or (key in NOTHING_WHEN_ZERO and got == 0):
            continue
        if not any(u.startswith("Feature:") for u in closure(name, users)):
            if key in STAND_IN:
                out.append(_finding("info", "drives", key, STAND_IN[key], model=got))
            else:
                out.append(_finding("error", "drives", key, "the parameter changes nothing in the model", model=got))
    for old, key in OLD_NAMES.items():
        if old in have and old not in names.values() and names.get(key) not in closure(old, uses):
            out.append(_finding("error", "old names", old, "an old name with its own value beside %s" % key, model=have[old].get("value")))
    for key, unused in OUTSIDE_KEYS.items():
        want = _number(geometry.get(key))
        if want is None or (key not in have and _same(want, unused)):
            continue
        got = _number(have[key].get("value")) if key in have else None
        if got is None:
            out.append(_finding("error", "keys", key, "the calculation draws it and the model has no such parameter", catalogue=want))
        elif not _same(got, want):
            out.append(_finding("error", "values", key, "model %g, catalogue %g" % (got, want), model=got, catalogue=want))
    return equal


def _components(facts, geometry, winding, out) -> None:
    comps = facts["components"]
    count = Counter(c["name"] for c in comps)
    if "Core" in count:
        out.append(_finding("error", "components", "Core", "the sheet pack belongs to Stator, a component Core is not used"))
    for name in ACTIVE:
        if count[name] != 1:
            out.append(_finding("error", "components", name, "expected one component of this name, found %d" % count[name]))
    placed = {c["name"]: len(c.get("occurrences") or ()) for c in comps if count[c["name"]] == 1}
    seg = _number(geometry.get("num_seg")) or 0
    slots = round(seg * (_number(geometry.get("num_slots_per_segment")) or 0))
    poles = round(seg * (_number(geometry.get("num_poles_per_segment")) or 0))
    layers = _number((winding or {}).get("layers"))
    coils = {1.0: slots // 2, 2.0: slots}.get(layers)
    for name, want in (("Magnet", poles), ("Coil", coils)):
        if want and name in placed and placed[name] != want:
            out.append(_finding("error", "counts", name, "model %d, motor %d" % (placed[name], want), model=placed[name], catalogue=want))
    bodies = {b["name"]: b for b in facts["bodies"]}
    for c in comps:
        if c["name"] == "Stator" and len(c["bodies"]) == 1 and c["bodies"][0] in bodies:
            lo, hi = (bodies[c["bodies"][0]]["bbox"][k] for k in ("min", "max"))
            for label, key, size in (("outer diameter", "stator_diameter", max(hi[0] - lo[0], hi[1] - lo[1])), ("length", "motor_length", hi[2] - lo[2])):
                want = _number(geometry.get(key))
                if want is not None and abs(size - want) > SIZE_TOL_MM:
                    out.append(_finding("error", "size", "Stator", "%s of the body %.3f mm, catalogue %.3f mm" % (label, size, want), model=size, catalogue=want))
        elif c["name"] == "Stator":
            out.append(_finding("error", "components", "Stator", "expected one body, found %d" % len(c["bodies"])))
    _history(facts, {slots, poles, coils or 0}, out)


def _history(facts, motor_counts, out) -> None:
    owner = {f: c["name"] for c in facts["components"] for f in c.get("features", ())}
    kind = {t["id"]: t for t in facts["timeline"]}
    for t in facts["timeline"]:
        if t.get("error"):
            out.append(_finding("error", "history", t["name"], "the step failed: %s" % t["error"]))
        elif t.get("warning"):
            out.append(_finding("warning", "history", t["name"], str(t["warning"])))
        if t.get("suppressed") or t.get("rolled_back"):
            out.append(_finding("warning", "history", t["name"], "the step is switched off"))
        if t.get("type") in FINISHED and owner.get(t["name"]) in ACTIVE:
            out.append(_finding("error", "history", t["name"], "%s holds a finished body without sketches" % owner[t["name"]]))
    for name, why in (facts.get("joints") or {}).items():
        out.append(_finding("error", "history", name, "the joint does not hold: %s" % why))
    for p in facts["patterns"]:
        slow = [kind[i]["name"] for i in p["definition"].get("features") or () if kind.get(i, {}).get("type") in SLOW_IN_PATTERN]
        if slow:
            out.append(_finding("warning", "speed", p["name"], "a pattern repeats a face offset (%s): offset one body, then pattern the bodies" % ", ".join(slow)))
        for q in p.get("inputs") or ():
            number = _number(q.get("expression"))
            if "quantity" in str(q.get("label")).lower() and number is not None and number > 6 and number in motor_counts:
                out.append(_finding("warning", "drives", p["name"], "the count %g is typed in; slots, poles and coils come from the parameters" % number))
    for s in facts["sketches"]:
        if s.get("status") != "solved" or s.get("wires_ok") is False:
            out.append(_finding("error", "sketches", s["name"], "the sketch is not solved (%s)" % s.get("status")))
    loose = [s["name"] for s in facts["sketches"] if s.get("dof")]
    if loose:
        out.append(_finding("info", "sketches", "%d of %d" % (len(loose), len(facts["sketches"])), "sketches with free dimensions: %s" % ", ".join(loose)))


def probe_changes(geometry: Mapping[str, Any], names: Mapping[str, str], units: Mapping[str, str], keys: Iterable[str],
                  step: float = STEP) -> Dict[str, str]:
    """``{parameter: expression}``: each asked key moved a little, one step of a count, ``step`` of a size.  The counts of slots, poles and segments
    are another motor, and what draws nothing has nothing to show: both are left out."""
    out: Dict[str, str] = {}
    for key in keys:
        value = _number(geometry.get(key))
        if not value or key in ELECTRICAL_ONLY or key in STAND_IN or key.startswith("num_seg") or key.endswith("_per_segment") or key not in names:
            continue
        if key in COUNTS:
            out[names[key]] = "%d" % (round(value) - 1 if value > 1 else 2)
        else:
            out[names[key]] = ("%.6g %s" % (value * (1 - step), units.get(names[key]) or "")).strip()
    return out


def _probes(probes, names, round_wire, out) -> None:
    key_of = {name: key for key, name in names.items()}
    for p in probes:
        key = key_of.get(p["name"], p["name"])
        near = p.get("near")
        if near and near["changed"] and not near["failed"] and not near.get("refused"):
            out.append(_finding("warning", "follows", key, "holds with %s, not with %s: %s" % (
                near["expression"], p["expression"], p.get("refused") or ", ".join(p["failed"]))))
        elif p.get("refused") and key in COUNTS and p["expression"] == "2":
            out.append(_finding("warning", "follows", key, "a second one does not fit into this motor: %s" % p["refused"]))
        elif p.get("refused"):
            out.append(_finding("error", "follows", key, "%s is not taken: %s" % (p["expression"], p["refused"])))
        elif p["failed"]:
            out.append(_finding("error", "follows", key, "with %s these steps fail: %s" % (p["expression"], ", ".join(p["failed"]))))
        elif not p["changed"] and round_wire and key in ROUND_WIRE:
            out.append(_finding("info", "follows", key, ROUND_WIRE[key]))
        elif not p["changed"]:
            out.append(_finding("error", "follows", key, "with %s no body changes" % p["expression"]))
        elif key in COUNTS and not p.get("added", 1):
            out.append(_finding("warning", "follows", key, "with %s the number of bodies stays: the wires must be drawn again by hand" % p["expression"]))
        if key in PLACES and p.get("still"):
            out.append(_finding("info", "follows", key, "bodies that stay with %s: %s" % (p["expression"], ", ".join(p["still"]))))


def check(facts: Mapping[str, Any], geometry: Mapping[str, Any], names: Mapping[str, str], winding: Optional[Mapping[str, Any]] = None,
          rebuild_s: Optional[float] = None, probes: Iterable[Mapping[str, Any]] = ()) -> Dict[str, Any]:
    """``{ok, keys, equal, bodies, findings}``; ``names`` is the key map (application key -> parameter of the model)."""
    out: List[Dict[str, Any]] = []
    equal = _parameters(facts, geometry, names, out)
    _components(facts, geometry, winding, out)
    probes = list(probes)
    _probes(probes, names, any(p["name"] == "wire_od" for p in facts["parameters"]), out)
    if rebuild_s is not None and rebuild_s > REBUILD_LIMIT_S:
        out.append(_finding("warning", "speed", "full rebuild", "%.0f s, the limit is %.0f s" % (rebuild_s, REBUILD_LIMIT_S), model=rebuild_s))
    order = {"error": 0, "warning": 1, "info": 2}
    out.sort(key=lambda f: order[f["level"]])
    return {"ok": not any(f["level"] == "error" for f in out), "keys": len(names), "equal": equal, "bodies": len(facts["bodies"]),
            "rebuild_s": rebuild_s, "probed": [p["name"] for p in probes], "findings": out}


def text(result: Mapping[str, Any]) -> str:
    lines = ["%s: %d of %d values equal the catalogue, %d bodies%s" % (
        "OK" if result["ok"] else "NOT OK", result["equal"], result["keys"], result["bodies"],
        "" if result.get("rebuild_s") is None else ", full rebuild %.1f s" % result["rebuild_s"])]
    return "\n".join(lines + ["  %-7s %-10s %s: %s" % (f["level"], f["rule"], f["subject"], f["text"]) for f in result["findings"]])


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--die", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--dies-dir", default=None)
    ap.add_argument("--cli", default=None, help="command line of solidcraft-cli (default: $SOLIDCRAFT_CLI)")
    ap.add_argument("--rebuild", action="store_true", help="also compute every step again and time it")
    ap.add_argument("--probe", default="", help="change these keys one after another and see what no longer builds: all, or key,key")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)
    try:
        eff = store.load_effective(a.dies_dir or store.default_dies_dir(), a.die, a.config)
        found = solidcraft.version(a.cli)
        facts = solidcraft.read_model(a.model, cli=a.cli)
        names, probes, seconds = store.load_mapping()["map"], [], None
        if a.probe:
            units = {p["name"]: p.get("unit") or "" for p in facts["parameters"]}
            asked = list(names) if a.probe == "all" else [k.strip() for k in a.probe.split(",")]
            probes = solidcraft.probe(a.model, probe_changes(eff["geometry"], names, units, asked), cli=a.cli)
            broken = {p["name"]: p for p in probes if p["failed"] or p.get("refused")}
            small = {n: e for n, e in probe_changes(eff["geometry"], names, units, asked, SMALL_STEP).items()
                     if n in broken and e != broken[n]["expression"]}
            for row in solidcraft.probe(a.model, small, cli=a.cli) if small else []:
                broken[row["name"]]["near"] = row
        if a.rebuild:
            began = time.monotonic()
            solidcraft.run(a.model, [{"command": "timeline.compute_all", "params": {}}], cli=a.cli)
            seconds = time.monotonic() - began
    except (solidcraft.SolidCraftError, OSError, ValueError, KeyError) as e:
        print("could not check: %s" % e, file=sys.stderr)
        return 2
    result = check(facts, eff["geometry"], names, eff["winding"], seconds, probes)
    result.update(model=a.model, die=a.die, config=a.config, program=found)
    if found != solidcraft.PINNED_VERSION:
        result["findings"].append(_finding("warning", "program", found, "the models are checked with %s" % solidcraft.PINNED_VERSION))
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, ensure_ascii=False)
    print(text(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
