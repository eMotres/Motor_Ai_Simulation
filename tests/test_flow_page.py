"""Flow and heat (CFD): reading a result, who may see it, what a failed check takes away, start / stop / progress with a stand-in solver, the outside runner.

Everything here is made up (``flow_standin_solver``): no flow is calculated and no real motor is named.
"""
import ast
import io
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

import flow_standin_solver as FAKE
from motor_ai_sim import auth
from motor_ai_sim.flow_runs import area as A, host as H, prints as PR, result as R, runs as RUNS, settings as S, store as ST, today as T
from test_config_visibility import DIE, DUTY, ENG, NOSUCH, PRIV, PUB, _same_as_missing, client, env  # noqa: F401 - env is the fixture

P = "/api/thermal/flow"
STANDIN = Path(FAKE.__file__)
OWN = {"die": DIE, "configuration": PUB, "duty": DUTY}
#: a made-up gap inside of what the calculation was checked for: rotor radius 13.75 mm, 0.25 mm wide, and a stack 60 clearances long
GAP, STACK = {"core_thickness": 2.0, "slot_height": 4.0, "air_gap": 0.25, "stator_inner_radius": 14.0, "rotor_outer_radius": 13.75}, 15.0


def reshape(env, stack=None, **change):                      # noqa: F811
    for f, part, new in (("die", "geometry", change), *((c, "geometry_overrides", {"motor_length": stack} if stack else {}) for c in (PUB, PRIV))):
        f = env["dies_dir"] / DIE / (f + ".yaml")
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        doc[part].update(new)
        f.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


@pytest.fixture()
def flow(env, tmp_path, monkeypatch):                        # noqa: F811
    monkeypatch.setenv("MOTRES_FLOW_DIR", str(tmp_path / "flow"))
    monkeypatch.setenv("MOTRES_SOLVE_ADMIN_ONLY", "0")
    monkeypatch.delenv("MOTRES_FLOW_COMMAND", raising=False)
    ST._cache.clear()
    reshape(env, STACK, **GAP)
    return env


def put(rid="made-up", config=PUB, change=None, **kw):
    folder = ST.results_dir() / rid
    FAKE.document(folder, {**OWN, "configuration": config}, rid=rid, **kw)
    if change:
        doc = json.loads((folder / "result.json").read_text())
        change(doc)
        (folder / "result.json").write_text(json.dumps(doc))
    return folder


def plan(env, who="eng", config=PUB, **settings):            # noqa: F811
    return client.post(P + "/plan", json={"die": DIE, "config": config, "duty": DUTY, "settings": settings}, headers=env[who])


# ── the reader ──

def test_reader_takes_a_whole_result_and_names_what_is_wrong(tmp_path):
    FAKE.document(tmp_path / "a", OWN)
    doc = R.read(tmp_path / "a")
    good = {"status": "passed", "usable": True, "failed": [], "missing": [], "open": 1, "preview": None, "not_compared": []}
    assert R.verdict(doc) == {**good, "judged": 16}
    FAKE.document(tmp_path / "b", OWN, closed=True, coupled=False)
    assert R.verdict(R.read(tmp_path / "b")) == {**good, "judged": 13}
    raw = json.loads((tmp_path / "a" / "result.json").read_text())

    def wrong(**change):
        return R.problems({**raw, **change}, tmp_path / "a")
    assert "version" in wrong(version=2)[0] and wrong(checks=None) == ["checks is not a list"] and "kind" in wrong(kind="soup")[0]
    assert "belongs_to" in wrong(belongs_to={"die": "x"})[0]
    views = [{"id": "v", "files": [{"file": "../../users.json"}]}]
    assert "not allowed" in wrong(views=views)[0]
    assert wrong(views=[{"id": "v", "files": [{"file": "gone.glb"}]}]) == ["gone.glb: missing"]


@pytest.mark.parametrize("cut,why", [(lambda b: b[:-8], "not a glb"), (lambda b: b"nope" + b[4:], "not a glb"), (lambda b: b[:12] + struct.pack("<I", 2 ** 31) + b[16:], "not a glb")])
def test_a_damaged_picture_is_refused(tmp_path, cut, why):
    FAKE.document(tmp_path, OWN)
    f = tmp_path / "walls.glb"
    f.write_bytes(cut(f.read_bytes()))
    with pytest.raises(R.ResultError, match=why):
        R.read(tmp_path)


def test_a_picture_that_loads_something_else_is_refused(tmp_path):
    js = json.dumps({"asset": {"version": "2.0"}, "buffers": [{"byteLength": 0, "uri": "http://example.invalid/x"}]}).encode()
    js += b" " * (-len(js) % 4)
    (tmp_path / "x.glb").write_bytes(struct.pack("<IIIII", 0x46546C67, 2, 28 + len(js), len(js), 0x4E4F534A) + js + struct.pack("<II", 0, 0x004E4942))
    assert R.glb_problem(tmp_path / "x.glb") == "refers to something outside the file"


def test_temperatures_come_only_from_what_was_calculated():
    given = {"heat_paths": {"nodes": [{"id": "winding", "temperature_c": {"mean": 91.0}}]}}
    assert R.temperatures(given) == []                       # a surface temperature the run was given is not an answer
    passes = [{"n": 1, "winding_c": 120.0}, {"n": 2, "winding_c": 116.0, "magnet_c": 77.0}]
    assert R.temperatures({"coupling": {"passes": passes, "settled": False}}) == []
    assert [(t["part"], t["mean_c"]) for t in R.temperatures({"coupling": {"passes": passes, "settled": True}})] == [("winding", 116.0), ("magnet", 77.0)]
    assert R.temperatures({"temperatures": [{"part": "housing", "max": 60.0, "basis": "calculated"}, {"part": "winding", "max": 99.0, "basis": "assumed"}]}) == [
        {"part": "housing", "mean_c": None, "max_c": 60.0, "unc": None, "low_c": None, "high_c": None, "max_low_c": None, "max_high_c": None, "formulas_mean_c": None, "formulas_max_c": None, "from": "result"}]
    row = {"part": "winding", "mean": 100.0, "low": 97.0, "high": 104.0, "max": 105.0, "basis": "calculated"}
    got = R.temperatures({"temperatures": [row]})[0]
    assert (got["low_c"], got["high_c"], got["max_low_c"], got["max_high_c"]) == (97.0, 104.0, None, None)      # the range of the mean is not that of the hottest place
    assert R.temperatures({"temperatures": [{**row, "max_low": 102.0, "max_high": 109.5}]})[0]["max_high_c"] == 109.5
    beside = R.temperatures({"temperatures": [{**row, "formulas_mean": 112.0, "formulas_max": 118.5}]})[0]
    assert (beside["formulas_mean_c"], beside["formulas_max_c"]) == (112.0, 118.5)      # the same losses by today's formulas stand beside the answer, never in its place
    assert R.temperatures({"temperatures": [{"part": "stator", "formulas_mean": 112.0, "basis": "calculated"}]}) == []      # and are no answer alone


# ── a failed check ──

def test_a_failed_check_takes_every_number_out_of_the_answer(flow):
    put("good")
    put("bad", ok=False)
    good, bad = (client.get("%s/results/%s" % (P, i), headers=flow["eng"]).json() for i in ("good", "bad"))
    assert good["verdict"]["usable"] and good["headline"][0]["value"] == 12.5 and len(good["coupling"]["passes"]) == 3 and good["temperatures"][0]["mean_c"] == 115.8
    assert bad["verdict"]["status"] == "failed" and bad["verdict"]["failed"] == ["heat_balance"]
    assert {"headline", "losses", "coupling", "statements"} <= set(bad["withheld"])
    for k in R.NUMBERS:
        assert not bad[k], k
    text = json.dumps({k: v for k, v in bad.items() if k not in ("checks", "views", "today")})
    assert "12.5" not in text and "115.8" not in text
    assert next(c for c in bad["checks"] if c["ok"] is False)["value"] == 7.5       # the check itself says by how much


@pytest.mark.parametrize("change,status", [(lambda d: d.update(state="stopped"), "unfinished"), (lambda d: d.update(checks=[]), "unchecked"), (lambda d: [c.update(ok=None) for c in d["checks"]], "unchecked"),
                                           (lambda d: d.update(checks=d["checks"][:1]), "unchecked")])       # one passed check is not enough
def test_without_every_needed_check_there_is_no_result(flow, change, status):
    put("run-x", change=change)
    d = client.get(P + "/results/run-x", headers=flow["eng"]).json()
    assert d["verdict"]["status"] == status and not d["headline"] and not d["temperatures"]


def test_which_checks_a_result_needs(tmp_path):
    good = FAKE.document(tmp_path, OWN)

    def judged(ids=(), **change):
        """The good document without the checks ``ids`` and with these changes."""
        return R.verdict({**good, "checks": [c for c in good["checks"] if c["id"] not in ids], **change})
    for i in R.REQUIRED["gap", "open"] + R.REQUIRED_COUPLED:                     # each of them alone is enough to hold the numbers back
        v = judged([i])
        assert v["status"] == "unchecked" and v["missing"] == [i] and not v["usable"], i
    loop = set(R.REQUIRED_COUPLED)
    assert judged(loop, coupling=None)["status"] == "passed"                     # a run of the flow alone needs none of the coupling
    assert judged(loop, coupling=None, settings={"coupled": True})["missing"] == [*R.REQUIRED_COUPLED, "loop_settled"]      # unless it was ordered
    assert judged(losses=[*good["losses"], {"id": "bearings", "watts": 0.0, "counted": True}])["missing"] == ["loop_bearing"]              # friction that hangs on the temperature of the bearing
    assert judged(settings={"fineness": "fine"})["missing"] == judged(coupling={**good["coupling"], "other_start": {"winding_c": 115.8}})["missing"] == ["loop_starts", "starts"]
    assert set(judged(variant="closed")["missing"]) == {"torque_balance", "top_speed"}
    for other in ({"variant": None}, {"kind": "whole_motor"}, {"kind": "propeller"}):                           # nothing it could have been held against
        assert judged(**other)["missing"][0] == "reference_case"
    more = [*good["checks"], FAKE.check("of_its_own", "Something new", None, limit=20.0, ok=None)]
    assert judged(checks=more)["missing"] == ["Something new"]                   # a check of its own that nobody answered
    more[-1].update(value=35.0, ok=True)
    assert judged(checks=more)["failed"] == ["Something new"]                    # the word of the file against its own numbers
    more[-1].update(value=None, limit=None)
    assert judged(checks=more)["status"] == "passed" and judged(checks=[{**c, "value": None} for c in good["checks"]])["status"] == "unchecked"


BEYOND = {"complete": 60.0, "heat_balance": 2.1, "mass_balance": -0.6, "watts": 0.2, "y_plus": 1.1, "y_plus_sides": 4.2, "mesh": 11.0, "settled_heat": -3.5, "viscous_number": 1176.0, "records": 5.0, "both_sides": 1, "one_shape": -0.8, "torque_balance": 4.0, "top_speed": 1.3,
          "loop_balance": 2.5, "loop_table": 1.2, "loop_change": 0.4, "loop_in_out": -0.4}


@pytest.mark.parametrize("closed", [False, True])
def test_the_limits_are_those_of_this_server(tmp_path, closed):
    """The word of the file lets nothing pass: not a limit that is missing, not one that it chose itself, not "passed" beside a value that is none."""
    good = FAKE.document(tmp_path, OWN, closed=closed, coupled=not closed)
    ids = R.required(good)

    def judged(i, **change):
        return R.verdict({**good, "checks": [{**c, **change} if c["id"] == i else c for c in good["checks"]]})
    for i in ids:
        for limit in (1e9, None, BEYOND[i]):                                     # beyond the limit of this server: failed, whatever limit and answer stand in the file
            v = judged(i, value=BEYOND[i], limit=limit, ok=True)
            assert v["status"] == "failed" and v["failed"] == [i], (i, limit)
        assert judged(i, ok=False)["failed"] == [i] and judged(i, ok=None)["missing"] == [i] and judged(i, value=None)["missing"] == [i] and judged(i, value="0.1")["missing"] == [i]
        if i != "complete":                                                      # good value, but nobody held it against anything
            assert judged(i, limit=None)["missing"] == [i] and judged(i, limit=float("nan"))["missing"] == [i], i
    assert judged("complete", value=0.0)["failed"] == ["complete"] and judged("complete", value=0.0, limit=0.0)["failed"] == ["complete"]
    seen = {c["id"]: c for c in R.checks({**good, "checks": [{**c, "limit": 1e9, "ok": True} for c in good["checks"] if c["id"]]})}
    assert seen["heat_balance"]["limit"] == 2.0 and seen["complete"]["at_least"] is True and seen["complete"]["limit"] == 99.9 and seen["watts"]["limit"] == pytest.approx(0.04 if closed else 0.125)


def test_a_loop_that_says_it_is_unsettled_does_not_pass(tmp_path):
    good = FAKE.document(tmp_path, OWN)
    for word in (False, None, "yes"):
        v = R.verdict({**good, "coupling": {**good["coupling"], "settled": word}})
        assert v["status"] == "failed" and v["failed"] == ["loop_settled"], word


@pytest.mark.parametrize("closed", [False, True])
def test_every_mesh_answers_for_itself(tmp_path, closed):
    good = FAKE.document(tmp_path, OWN, closed=closed, coupled=False)
    rows = good["meshes"]

    def judged(meshes, **change):
        return R.verdict({**good, "meshes": meshes, **change})
    for key, bad, check in (("reached_pct", 80.0, "complete"), ("heat_balance_pct", 6.0, "heat_balance"), ("heat_out_w", 0.9 * rows[0]["heat_out_w"], "heat_balance"), ("heat_halves_pct", 9.0, "settled_heat"), ("viscous_number", 1176.0, "viscous_number"),
                            ("unrecorded_pct", 30.0, "records"), ("recorded_turns", [0.01, 1.4], "both_sides"), ("recorded_turns", [0.6, 1.52], "both_sides"), ("y_plus", 1.2, "y_plus"), ("y_plus_sides", 4.4, "y_plus_sides"), ("air_mm2", 50.6, "one_shape"),
                            ("shape", "other lines", "one_shape"), ("poles", 10, "one_shape"), *((("torque_pct", 8.0, "torque_balance"), ("top_speed", 1.4, "top_speed")) if closed else (("mass_balance_pct", 2.0, "mass_balance"),))):
        for k in range(len(rows)):                                               # the coarse one, the finest one and, with open ends, the case with half the head
            assert judged([{**m, key: bad} if i == k else m for i, m in enumerate(rows)])["failed"] == [check], (key, k)
            assert judged([{**m, key: None} if i == k else m for i, m in enumerate(rows)])["missing"] == [check], (key, k)
    assert judged([])["missing"] == judged(rows[1:])["missing"] == ["meshes"]    # one mesh is no comparison
    twice = [{**m, "cells": 3000} for m in rows]                                 # nor is the same one twice
    assert judged(twice)["missing"] == ["meshes"]
    if not closed:
        assert judged(rows[:2])["missing"] == ["half_head"]
    far = [{**m, "value": 0.9 * m["value"]} if m["cells"] == 1000 and m["role"] == "mesh" else m for m in rows]
    assert "mesh" in judged(far, mesh_study={**good["mesh_study"], "levels": [{"cells": m["cells"], "value": m["value"]} for m in far[:2]]})["failed"]      # counted again here, whatever the check says
    assert judged(far)["failed"] == ["mesh"] and "same_numbers" in judged(far)["missing"]                                                                       # and the meshes are those of the study
    assert judged(rows, headline=[{**good["headline"][0], "value": 3.0 * good["headline"][0]["value"]}])["missing"] == ["same_numbers"]
    if closed:
        deep = [{**m, "layers": 12} for m in rows]
        assert judged(deep)["missing"] == ["settled_cross_flow"]                 # vortices: whether they are still growing


def test_a_sound_run_is_not_refused_for_a_second_definition(tmp_path):
    """The solver has counted the same numbers before and called them good; what is really out of its limit still fails, and the number that failed is shown."""
    good = FAKE.document(tmp_path, OWN, coupled=False)

    def judged(**change):
        doc = {**good, **change}
        return R.verdict(doc)["failed"], {c["id"]: (c["value"], c["ok"], c["note"]) for c in R.public(doc)["checks"]}
    areas = lambda *mm2: [{**m, "air_mm2": x} for m, x in zip(good["meshes"], mm2)]  # noqa: E731 - coarse, finest, half the head
    assert judged(meshes=areas(99.6, 100.0, 100.4))[0] == []                     # each 0.4 % from the finest one, 0.8 % from each other
    failed, shown = judged(meshes=areas(99.6, 100.0, 99.4))
    assert failed == ["one_shape"] and shown["one_shape"] == (pytest.approx(-0.6), False, R.RECOUNTED)

    def cold_rotor(out):
        """The stator gives 100 W, the rotor takes 90 W of them, the air carries ``out`` away: 0.3 W missing are 0.3 % of what passes and 3 % of what is left over."""
        rows = [{**m, "value": v, "heat_in_w": v, "heat_out_w": v - 10.0 + out} for m, v in zip(good["meshes"], (10.05, 10.0, 7.7))]
        links = [{"from": g, "to": "air", "watts": w} for g, w in (("rotor", -90.0), ("magnet", 0.0), ("stator", 60.0), ("winding", 40.0))] + [{"from": "air", "to": "out", "watts": out}]
        return {"meshes": rows, "headline": [{**good["headline"][0], "value": 10.0}], "mesh_study": {**good["mesh_study"], "levels": [{"cells": m["cells"], "value": m["value"]} for m in rows[:2]]}, "heat_paths": {**good["heat_paths"], "links": links}}
    assert judged(**cold_rotor(9.7))[0] == [] and R.public({**good, **cold_rotor(9.7)})["heat_paths"]["balance"]["open_pct"] == pytest.approx(0.3, abs=0.001)
    failed, shown = judged(**cold_rotor(6.5))
    assert failed == ["heat_balance"] and shown["heat_balance"][0] == pytest.approx(3.65, abs=0.01) and shown["heat_balance"][1] is False       # the worst of the three meshes

    def fine(*values):
        rows = [{**good["meshes"][1], "name": "m%d" % c, "cells": c, "layers": 8, "value": v, "heat_in_w": v, "heat_out_w": v} for c, v in zip((1000, 3000, 9000), values)] + [good["meshes"][2]]
        links = [{"from": "stator", "to": "air", "watts": values[-1]}, {"from": "air", "to": "out", "watts": values[-1]}]
        return {"meshes": rows, "headline": [{**good["headline"][0], "value": values[-1]}], "mesh_study": {**good["mesh_study"], "levels": [{"cells": m["cells"], "value": m["value"]} for m in rows[:3]]}, "heat_paths": {**good["heat_paths"], "links": links},
                "fingerprint": {**good["fingerprint"], "cases": {m["name"]: m["name"] for m in rows}}}
    assert judged(**fine(100.0, 110.0, 114.5))[0] == []                          # steps of 10 and 4.5 W: 4 W are left to a mesh without size
    failed, shown = judged(**fine(100.0, 110.0, 119.0))                          # steps of 10 and 9 W: nobody knows where this ends
    assert failed == ["mesh"] and shown["mesh"][0] > 50.0


def test_both_sides_count_the_same():
    """Numbers that the solver writes into its checks and this server counts again: one rule, whatever the numbers are."""
    gr, run = (pytest.importorskip("motor_ai_sim.simulation.flow." + m) for m in ("gap_result", "run"))
    r, close = random.Random(27), lambda v: pytest.approx(v, rel=1e-9, abs=1e-9)  # noqa: E731
    for k in range(400):
        is_open = k % 2 == 0
        q = {g: r.uniform(-90.0, 100.0) for g in gr.WHO}
        if is_open:
            q["ends"] = -sum(q.values()) * r.uniform(0.9, 1.1)
        paths = gr.heat_paths({"ends": "open" if is_open else "closed", "machine": {"heat_W_per_K": {"Trotor": q}, "drag_W": 0.0}}, {"wall_c": {g: float(g == "rotor") for g in gr.WHO}, "inlet_c": 0.0})
        assert R.heat_open_pct(*R.heat_through({"variant": "open" if is_open else "closed", "heat_paths": paths})) == close(paths["balance"]["open_pct"])
        cells, values = [1000.0], [100.0]
        for _ in range(r.choice((1, 2, 2, 3))):
            cells.append(cells[-1] * r.uniform(1.5, 4.0))
            values.append(values[-1] + r.uniform(-6.0, 9.0))
        levels, dims = list(zip(cells, values)), r.choice((2, 3))
        assert R.mesh_pct(levels, dims) == close(gr.mesh_study(levels, "", "", dims)["unc_pct"])
        rows = [{"role": role, "cells": c, "shape": "a", "poles": 12, "air_mm2": 100.0 * r.uniform(0.994, 1.006)} for role, c in (("mesh", 1.0), ("mesh", 3.0), ("half_head", 1.0))]
        theirs, ours = gr.one_shape(rows), R._Count({"one_shape": (R.MOST, 0.0)})
        R._one_motor(rows, {"poles_in_flow": 12}, ours)
        assert ours.failed["one_shape"] == close(theirs["value"]) and theirs["limit"] == R.LIMITS["one_shape"][1]
        given, gone = r.uniform(50.0, 100.0), r.uniform(50.0, 100.0)
        theirs = run.start_row({"start": "cold", "settled": True, "steps": 96, "in_w": given, "out_w": gone, "losses": [{"id": "copper_dc", "watts": given}], "budget": [{"path": "End turns", "watts": gone}],
                                "passes": [{"winding_c": 100.0, "magnet_c": 80.0, "loss_w": given, "change_k": 0.1}]})
        ours = R._Count({**R.LIMITS, "loop_balance": (R.MOST, 0.0)})
        R._starts({"coupling": {"starts": [theirs]}}, ours, False)
        assert ours.failed["loop_balance"] == close(theirs["balance_pct"])


@pytest.mark.parametrize("closed,times", [(False, 100.0), (True, 40.0)])
def test_arrows_of_a_slice_beside_the_answer_of_the_stack_do_not_pass(tmp_path, closed, times):
    """The balance in per cent is as good as before: only watts show it."""
    good = FAKE.document(tmp_path, OWN, closed=closed, coupled=False)
    small = {**good["heat_paths"], "links": [{**k, "watts": k["watts"] / times} for k in good["heat_paths"]["links"]]}
    own = [{**c, "value": c["value"] / times} if c["id"] == "watts" else c for c in good["checks"]]      # and the check of the solver counted the same slice
    assert R.verdict({**good, "heat_paths": small, "checks": own})["failed"] == ["arrows"]
    assert R.verdict({**good, "heat_paths": None})["missing"] == ["watts", "heat_balance"] and R.verdict({**good, "heat_paths": None})["failed"] == ["arrows"]


def test_the_air_that_leaves_is_weighed_against_the_heat_that_went_into_it(tmp_path):
    """The per cent that the file writes beside its arrows says 0 in all of these."""
    good = FAKE.document(tmp_path, OWN, coupled=False)
    assert R.public(good)["heat_paths"]["balance"] == {"in_w": 12.5, "out_w": 12.45, "open_pct": pytest.approx(0.4)}

    def judged(change):
        return R.verdict({**good, "heat_paths": {**good["heat_paths"], "links": [x for x in (change(k) for k in good["heat_paths"]["links"]) if x]}})
    assert judged(lambda k: {**k, "watts": 11.9} if k["to"] == "out" else k)["failed"] == ["heat_balance"]                      # 0.6 W are nowhere
    lost = judged(lambda k: None if k["to"] == "out" else k)
    assert not lost["usable"] and "heat_balance" in lost["missing"]                                                             # nobody says what leaves
    closed = FAKE.document(tmp_path / "c", OWN, closed=True, coupled=False)
    links = [{**k, "watts": -0.7} if k["from"] == "winding" else k for k in closed["heat_paths"]["links"]]                       # the cold side takes less than the warm one gives
    assert R.verdict({**closed, "heat_paths": {**closed["heat_paths"], "links": links}})["failed"] == ["heat_balance"]


# ── every start of losses and temperatures ──

def _two(good, **second):
    """The good document with a second start of the rounds, changed by ``second``, and the checks as the solver writes them when it looks at the first one only."""
    a = {**good["coupling"]["starts"][0], "start": "cold", "bearings": True, "bearing_k": 0.4, "bearing_c": 60.0, "bearing_limit_k": 5.0}
    b = {**a, "start": "hot", "winding_c": 116.0, "change_k": 0.1, **second}
    more = [FAKE.check("loop_starts", "Starts", 0.2, "K", 0.6), FAKE.check("loop_starts_bearing", "Starts, bearings", 0.0, "K", 5.0), FAKE.check("loop_bearing", "Bearings", 0.4, "K", 5.0)]
    return {**good, "settings": {"fineness": "fine", "coupled": True}, "checks": [*good["checks"], *more], "coupling": {**good["coupling"], "starts": [a, b], "other_start": {"winding_c": b["winding_c"], "magnet_c": b["magnet_c"]}}}


@pytest.mark.parametrize("second,failed", [({"settled": False}, "loop_settled"), ({"change_k": 0.9}, "loop_change"), ({"in_out_k": -0.8}, "loop_in_out"), ({"table_pct": 3.0}, "loop_table"), ({"bearing_k": 12.0}, "loop_bearing"),
                                           ({"paths_w": {"End turns to the air": 50.0, "Stream in the gap": 37.7}, "out_w": 87.7}, "loop_balance"), ({"winding_c": 116.5}, "loop_starts"), ({"bearing_c": 70.0}, "loop_starts_bearing")])
def test_a_second_start_that_proves_nothing_does_not_pass(tmp_path, second, failed):
    """The checks of the file are those of the first start, and all of them are fine."""
    good = FAKE.document(tmp_path, OWN)
    assert R.verdict(_two(good))["status"] == "passed"
    v = R.verdict(_two(good, **second))
    assert v["status"] == "failed" and v["failed"] == [failed] and not v["usable"]


def test_every_start_brings_its_parts(tmp_path):
    good = FAKE.document(tmp_path, OWN)

    def judged(start=None, **change):
        """The good document with one start, changed like this; ``change`` = of the document."""
        return R.verdict({**good, "coupling": {**good["coupling"], "starts": [{**good["coupling"]["starts"][0], **(start or {})}]}, **change})
    assert judged()["status"] == "passed"
    assert R.verdict({**good, "coupling": {k: v for k, v in good["coupling"].items() if k != "starts"}})["missing"] == ["starts"]
    assert R.verdict(_two(good, start="cold"))["missing"] == ["starts"]                                                          # the same start twice
    for key, check in (("losses_w", "loop_balance"), ("paths_w", "loop_balance"), ("change_k", "loop_change"), ("in_out_k", "loop_in_out"), ("table_pct", "loop_table")):
        assert check in judged({key: None})["missing"], key
    assert "conditions" not in judged({"steps": None})["failed"] and "conditions" in judged({"steps": None})["missing"]
    assert judged({"in_w": 120.0})["missing"] == ["same_numbers"]                                                                # its own sum is not that of its parts
    assert judged({"bearings": True})["missing"] == ["loop_bearing"]
    assert judged({"winding_c": 101.0})["missing"] == ["same_numbers"]                                                           # the temperatures shown are not those of this start
    assert judged(losses=[{**good["losses"][0], "watts": 60.0}, good["losses"][1]])["missing"] == ["same_numbers"]               # nor are the losses
    table = {"id": "budget", "title": "Where the heat leaves the motor", "columns": [], "rows": [{"path": "End turns to the air", "watts": 60.0}, {"path": "Stream in the gap", "watts": 37.7}]}
    assert judged(tables=[table])["status"] == "passed" and judged(tables=[{**table, "rows": table["rows"][:1]}])["missing"] == ["same_numbers"]
    shown = [{"part": "winding", "mean": 115.8, "max": 120.0, "basis": "calculated"}, {"part": "magnet", "mean": 76.9, "max": 77.4, "basis": "calculated"}]
    assert judged(temperatures=shown)["status"] == "passed" and judged(temperatures=[{**shown[0], "mean": 109.0}, shown[1]])["missing"] == ["same_numbers"]


# ── what the numbers are worth ──

def test_few_time_steps_are_a_preview_and_say_so(flow):
    """48 steps an electrical period are for a first look; 96 make a point that may be shown as a result."""
    put("quick", steps=48)
    put("whole")
    put("alone", coupled=False)
    d = client.get(P + "/results/quick", headers=flow["eng"]).json()
    assert (d["verdict"]["status"], d["verdict"]["usable"], d["verdict"]["preview"]) == ("preview", True, 48) and d["temperatures"][0]["mean_c"] == 115.8
    assert next(c for c in d["conditions"] if c["id"] == "preview")["value"] == 48 and "steps" not in [c["id"] for c in d["conditions"]]
    assert {r["id"]: r["verdict"] for r in plan(flow).json()["results"]} == {"quick": "preview", "whole": "passed", "alone": "passed"}
    assert client.get(P + "/results/whole", headers=flow["eng"]).json()["verdict"]["preview"] is None
    put("one", change=lambda x: x["coupling"]["starts"][0].update(steps=48))     # the fewest count, whatever stands above
    assert client.get(P + "/results/one", headers=flow["eng"]).json()["verdict"]["status"] == "preview"


def test_what_the_numbers_hold_for_stands_beside_them(tmp_path):
    words, more = {"not_measured", "air_at", "no_radiation", "no_transition"}, {"wash", "fresh_air", "pole_pattern"}
    for closed, coupled, want in ((False, True, words | more | {"steps", "losses_held", "other_paths"}), (False, False, words | more | {"given_surfaces"}), (True, False, words | {"given_surfaces"})):
        good = FAKE.document(tmp_path, OWN, closed=closed, coupled=coupled)
        got = {c["id"]: c["value"] for c in R.public(good)["conditions"]}
        assert set(got) == want and got["air_at"] == 50.0 and got["no_radiation"] == 0.7
        bare = {c["id"] for c in R.conditions({**good, "conditions": []})}       # a file that says nothing about them does not make them go away
        assert bare == want and R.verdict({**good, "conditions": []})["missing"] == ["conditions"]
        for i in ("air_at", "no_radiation", *(() if closed else ("wash",))):
            assert R.verdict({**good, "conditions": [c for c in good["conditions"] if c["id"] != i]})["missing"] == ["conditions"], i
        assert R.conditions({**good, "conditions": [*good["conditions"], {"id": "of_its_own", "text": "Something new", "value": 3.0, "unit": "K"}]})[-1] == {"id": "of_its_own", "text": "Something new", "value": 3.0, "unit": "K"}
    assert next(c["value"] for c in R.conditions(FAKE.document(tmp_path, OWN)) if c["id"] == "pole_pattern") == 12


def test_a_motor_that_nobody_compared_is_called_so(tmp_path):
    def judged(closed=False, **change):
        return R.verdict(FAKE.document(tmp_path, OWN, closed=closed, coupled=False, made_for=FAKE.scope(closed, **change)))
    assert judged()["status"] == judged(True)["status"] == "passed"
    for change, key in (({"stack": 160.0}, "stack"), ({"opening": 7.5}, "opening"), ({"mouth": [2.3, 8.0]}, "mouth"), ({"recess": 4.8}, "recess"), ({"poles": 10}, "pattern"), ({"slots": 24, "poles": 20, "poles_in_flow": 24}, "pattern")):
        v = R.verdict({**(doc := FAKE.document(tmp_path, OWN, coupled=False, made_for=FAKE.scope(**change))), "meshes": [{**m, "poles": doc["scope"]["poles_in_flow"]} for m in doc["meshes"]]})
        assert (v["status"], v["usable"], [p["key"] for p in v["not_compared"]]) == ("unproved", True, [key]), change
    assert judged(True, stack=160.0)["status"] == "passed"                       # a closed gap has no ends: how long it is changes nothing
    assert judged(outside=["made-up reason"])["not_compared"] == [{"key": "words", "text": "made-up reason"}]      # the solver sees more than this server
    for gone in ("slots", "poles_in_flow", "stack", "mouth"):
        assert judged(**{gone: None})["missing"][:1] == ["scope"] or "scope" in judged(**{gone: None})["missing"], gone
    both = R.verdict(FAKE.document(tmp_path, OWN, steps=48, made_for=FAKE.scope(stack=160.0)))
    assert both["status"] == "preview" and both["preview"] == 48 and both["not_compared"][0]["key"] == "stack"      # both are told


# ── a whole motor in the wash of its propeller ──

def test_a_whole_motor_is_judged_by_checks_of_its_own(tmp_path):
    good = FAKE.whole(tmp_path, OWN)
    v, ids = R.verdict(good), R.required(good)
    assert (v["status"], v["failed"], v["missing"], v["judged"]) == ("passed", [], [], len(ids)) and R.verdict(FAKE.whole(tmp_path, OWN, coupled=False))["status"] == "passed"
    assert {"thrust", "stream", "wall_layers", "gap_mesh", "gap_one_shape", "loop_balance"} <= set(ids) and "watts" not in ids

    def judged(**change):
        return R.verdict({**good, **change})
    for i in ids:
        assert judged(checks=[c for c in good["checks"] if c["id"] != i])["missing"] == [i], i
        bad = {"wall_layers": 80.0, "speed_limit": 0.1, "settled": 2, "swing": 9.0, "thrust": -3.0, "stream": 8.0, **{"gap_" + k: x for k, x in BEYOND.items()}}.get(i, BEYOND.get(i))
        assert judged(checks=[{**c, "value": bad, "limit": 1e9, "ok": True} if c["id"] == i else c for c in good["checks"]])["failed"] == [i], i
    wind = FAKE.whole(tmp_path, OWN, propeller=None)                             # without a propeller nobody asks for its thrust or its distance
    assert R.verdict(wind)["status"] == "passed" and "thrust" not in R.required(wind) and "distance" not in [c["id"] for c in R.conditions(wind)]
    assert R.verdict({**wind, "scope": {k: x for k, x in wind["scope"].items() if k != "propeller"}})["missing"] == ["scope"]      # but the file has to say so
    failed = R.verdict(FAKE.whole(tmp_path, OWN, ok=False))
    assert (failed["status"], failed["failed"], failed["usable"]) == ("failed", ["heat_balance"], False)


def test_every_mesh_of_a_whole_motor_answers_for_itself(tmp_path):
    good = FAKE.whole(tmp_path, OWN, coupled=False)
    rows, paths = good["meshes"], good["heat_paths"]

    def judged(k, key, value):
        return R.verdict({**good, "meshes": [{**m, key: value} if i == k else m for i, m in enumerate(rows)]})
    around = (("heat_balance_pct", 6.0, "heat_balance"), ("heat_out_w", 100.0, "heat_balance"), ("y_plus", 1.3, "y_plus"), ("layers_pct", 70.0, "wall_layers"), ("at_limit_pct", 0.4, "speed_limit"), ("open", 1, "settled"), ("swing_pct", 8.0, "swing"), ("thrust_pct", -4.0, "thrust"))
    inside = (("reached_pct", 80.0, "gap_complete"), ("heat_out_w", 10.0, "gap_heat_balance"), ("mass_balance_pct", 2.0, "gap_mass_balance"), ("heat_halves_pct", 9.0, "gap_settled_heat"), ("viscous_number", 5.0, "gap_viscous_number"), ("unrecorded_pct", 30.0, "gap_records"),
              ("recorded_turns", [0.6, 1.52], "gap_both_sides"), ("y_plus", 1.2, "gap_y_plus"), ("y_plus_sides", 4.4, "gap_y_plus_sides"), ("shape", "other lines", "gap_one_shape"), ("poles", 10, "gap_one_shape"), ("slots_g_s", 0.4, "stream"))
    for these, which in ((around, (0, 1)), (inside, (2, 3))):
        for key, bad, check in these:
            for k in which:
                assert judged(k, key, bad)["failed"] == [check], (key, k)
                assert check in judged(k, key, None)["missing"], (key, k)
    assert judged(0, "shape", "another skin")["failed"] == ["one_shape"] and judged(1, "slots_g_s", 0.4)["failed"] == ["stream"]
    for gone in (rows[1:], rows[:3]):                                            # one mesh is no comparison: neither around the motor nor in its gap
        assert R.verdict({**good, "meshes": gone})["missing"] == ["meshes"]
    far = [{**rows[0], "value": 100.0}, *rows[1:]]
    assert R.verdict({**good, "meshes": far, "mesh_study": {**good["mesh_study"], "levels": [{"cells": m["cells"], "value": m["value"]} for m in far[:2]]}})["failed"] == ["mesh"]
    assert R.verdict({**good, "meshes": far})["missing"] == ["same_numbers"]
    assert judged(2, "value", 9.0)["failed"] == ["gap_mesh"]                      # 6 of 15 W, three times: 15 % of the whole answer
    moved = [{**k, "watts": k["watts"] + {"stator": -5.0, "outside": 5.0}.get(k["from"], 0.0)} for k in paths["links"]]      # the sum is right, but the gap has not calculated it like this
    assert R.verdict({**good, "heat_paths": {**paths, "links": moved}})["failed"] == ["arrows"]
    assert R.verdict({**good, "heat_paths": {**paths, "links": [{**k, "watts": 100.0} if k["to"] == "out" else k for k in paths["links"]]}})["failed"] == ["heat_balance"]
    assert R.verdict({**good, "headline": [{**good["headline"][0], "value": 150.0}]})["missing"] == ["same_numbers"]


def test_what_the_numbers_of_a_whole_motor_hold_for(tmp_path):
    words = {"not_measured_motor", "one_motor", "conduction_app", "air_at", "no_transition_outside", "touching_parts", "no_radiation_out", "distance", "pole_pattern"}
    for coupled, more in ((True, {"steps", "losses_held"}), (False, {"given_surfaces"})):
        good = FAKE.whole(tmp_path, OWN, coupled=coupled)
        assert {c["id"] for c in R.conditions(good)} == words | more | {"fans_metal"} and {c["id"] for c in R.conditions({**good, "conditions": []})} == words | more
        for i in ("air_at", "no_radiation_out", "distance", "one_motor"):
            assert R.verdict({**good, "conditions": [c for c in good["conditions"] if c["id"] != i]})["missing"] == ["conditions"], i
    v = R.verdict({**good, "scope": {**good["scope"], "around": 28600}})         # slower air around a smaller motor than any that was compared
    assert (v["status"], v["usable"]) == ("unproved", True) and [(x["key"], x["value"]) for x in v["not_compared"]] == [("around", 28600.0)]
    assert R.verdict({**good, "scope": {k: x for k, x in good["scope"].items() if k != "around"}})["missing"] == ["scope"]


def test_the_tables_are_those_of_the_solver():
    """One file that stands twice, beside the page and beside the solver: data only, and not part of the number of the solver."""
    text = (Path(A.__file__).parent / "compared.py").read_text(encoding="utf-8")
    made = {x.targets[0].id: ast.literal_eval(x.value) for x in ast.parse(text).body[1:]}
    assert made == {"AREA": A.AREA, "SLOWEST": A.SLOWEST_RPM, "SHAPES": A.SHAPES, "ROUNDING": A.ROUNDING, "PATTERNS": A.PATTERNS, "OUTSIDE": A.OUTSIDE}
    run = pytest.importorskip("motor_ai_sim.simulation.flow.run")
    assert (Path(run.__file__).parent / "compared.py").read_text(encoding="utf-8") == text and run.FINAL_STEPS == R.FINAL_STEPS


def test_a_length_of_the_table_may_be_rounded():
    """12 mm over 0.3 mm are 40 clearances, in the numbers of a computer a little less."""
    lo, hi = A.SHAPES["open"]["stack"]
    said = lambda v: [p["key"] for p in A.not_compared({**FAKE.scope(False), "stack": v}, True)]  # noqa: E731
    assert said(lo * (1 - 1e-9)) == said(0.996 * lo) == said(1.004 * hi) == [] and said(0.99 * lo) == said(1.01 * hi) == ["stack"]


def test_one_program_for_the_whole_answer(tmp_path):
    good = FAKE.document(tmp_path, OWN)
    mark = good["fingerprint"]
    for by in (None, {"app": "app-1"}, {"cfd": "flow-1"}, {"app": "app-1", "cfd": "flow-2"}):
        assert R.verdict({**good, "fingerprint": {**mark, "programs": by}})["missing"] == ["programs"], by
    assert R.verdict({**good, "meshes": [{**good["meshes"][0], "programs": "flow-0"}, *good["meshes"][1:]]})["missing"] == ["programs"]      # the image was renewed between two meshes


def test_a_result_without_the_fingerprint_of_its_order_is_none(tmp_path):
    good = FAKE.document(tmp_path, OWN)
    assert R.verdict({**good, "fingerprint": None})["missing"] == ["fingerprint", "programs"]
    for k in ("order", "solver", "cases"):
        assert R.verdict({**good, "fingerprint": {**good["fingerprint"], k: None}})["missing"] == ["fingerprint"], k
    cases = good["fingerprint"]["cases"]
    for other in ({k: v for k, v in cases.items() if k != "m1000"}, dict.fromkeys(cases, "same")):      # a mesh without a print of its own, one print for all
        assert R.verdict({**good, "fingerprint": {**good["fingerprint"], "cases": other}})["missing"] == ["fingerprint"]


def test_every_reason_has_its_words_in_both_languages():
    web = Path(__file__).resolve().parents[1] / "web" / "src" / "locales"
    if not web.is_dir():
        pytest.skip("no web side here")
    for lang in ("en", "zh-CN"):
        words = json.loads((web / lang / "flow.json").read_text(encoding="utf-8"))
        asked = {*R.LIMITS, "reference_case", "meshes", "half_head", "same_numbers", "arrows", "fingerprint", "loop_settled", "starts", "scope", "conditions", "programs"}
        assert not asked - set(words["need"]), lang
        assert set(A.FIELD) == set(words["area"]) == set(A.AREA["open"]) and all("{value}" in w and "{low}" in w and "{high}" in w for w in words["area"].values())
        assert set(words["shape"]) == {*A.SHAPES["open"], *A.OUTSIDE, "pattern", "patternAs"} and all("{%s}" % x in words["shape"][k] for k in (*A.SHAPES["open"], *A.OUTSIDE) for x in ("value", "low", "high"))
        assert set(R.WITH_NUMBER) <= {k for k, w in words["condition"].items() if "{value}" in w} and {"not_measured", "losses_held", "other_paths", "given_surfaces", "no_transition", "fresh_air"} <= set(words["condition"])
        assert set(R.USABLE) | {"failed", "unchecked", "unfinished"} <= set(words["verdict"]) and set(R.USABLE) | {"failed", "unchecked", "unfinished", "outdated"} <= set(words["runs"])
        assert {"not_compared", "poles", "preview", "shape_later"} <= set(words["hint"])
        assert {"area", "standing", "sleeve", "no_gap", "no_current", "closed_gap", "housed", "engine_unnamed", "range", "too_large"} <= set(words["problem"]) and "{size}" in words["problem"]["too_large"]


# ── who may see what ──

def test_tiers():
    assert auth.raw_tier("POST", P + "/runs") == "solve:engineer"
    for method, path in (("POST", P + "/plan"), ("GET", P + "/results/x"), ("GET", P + "/results/x/files/a.glb"), ("GET", P + "/runs/x"), ("POST", P + "/runs/x/cancel")):
        assert auth.raw_tier(method, path) == "engineer", path
    assert auth.raw_tier("DELETE", P + "/results/x") == "admin"


def test_a_customer_reaches_nothing_here(flow, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    put("good")
    for who in ("plain", "anon"):
        assert plan(flow, who).status_code in (401, 403)
        for path in ("/results/good", "/results/good/files/walls.glb"):
            assert client.get(P + path, headers=flow[who]).status_code in (401, 403)
    assert plan(flow, "eng").status_code == 200
    assert client.delete(P + "/results/good", headers=flow["eng"]).status_code == 403


def test_a_result_of_a_closed_motor_reads_like_one_that_is_not_there(flow):
    put("closed", config=PRIV)
    for path in ("/results/%s", "/results/%s/files/walls.glb"):
        for who in ("eng", "plain", "anon"):
            a, b = (client.get(P + path % i, headers=flow[who]) for i in ("closed", "nothere"))
            assert a.status_code == b.status_code == 404 and a.text == b.text, (who, path)
        for who in ("admin", "granted"):
            assert client.get(P + path % "closed", headers=flow[who]).status_code == 200, who
    _same_as_missing(plan(flow, "eng", PRIV), plan(flow, "eng", NOSUCH), PRIV)
    assert client.delete(P + "/results/closed", headers=flow["eng"]).status_code == 404
    assert [r["id"] for r in plan(flow, "granted", PRIV).json()["results"]] == ["closed"]
    assert plan(flow, "eng").json()["results"] == []


def test_a_result_without_a_motor_in_the_catalogue_is_the_administrators(flow):
    put("stray", config=NOSUCH)
    assert client.get(P + "/results/stray", headers=flow["granted"]).status_code == 404
    assert client.get(P + "/results/stray", headers=flow["admin"]).status_code == 200


def test_a_motor_of_ones_own_with_the_name_of_a_closed_one_opens_nothing(flow):
    if not flow["layered"]:
        pytest.skip("one catalogue: no motors of one's own")
    put("closed", config=PRIV)
    from motor_ai_sim import workspace as ws
    own = Path(str(ws.workspace_for_identity(ENG).root)) / "dies" / DIE
    own.mkdir(parents=True, exist_ok=True)
    for f in ("die.yaml", PUB + ".yaml"):
        shutil.copy2(flow["dies_dir"] / DIE / f, own / f)
    shutil.copy2(flow["dies_dir"] / DIE / (PUB + ".yaml"), own / (PRIV + ".yaml"))
    assert client.get(P + "/results/closed", headers=flow["eng"]).status_code == 404
    r = plan(flow, "eng", PRIV)
    assert r.status_code == 404 or (r.json()["results"] == [] and r.json()["problems"][0]["code"] == "own_motor")


def test_only_the_files_the_result_names_are_served(flow):
    folder = put("good")
    (folder / "secret.glb").write_bytes(b"x")
    (folder / "notes.txt").write_text("x")
    assert client.get(P + "/results/good/files/..%2Fgood%2Fwalls.glb", headers=flow["admin"]).status_code == 400
    for name in ("secret.glb", "notes.txt", "result.json"):
        assert client.get("%s/results/good/files/%s" % (P, name), headers=flow["admin"]).status_code == 404, name
    for rid in ("..", "%2e%2e", "a/b", ".good.part", "x" * 100):
        assert client.get("%s/results/%s" % (P, rid), headers=flow["admin"]).status_code in (400, 404, 405), rid
    r = client.get(P + "/results/good/files/walls.glb", headers=flow["eng"])
    assert r.status_code == 200 and r.content == (folder / "walls.glb").read_bytes() and r.headers["cache-control"] == "private, no-cache"
    again = client.get(P + "/results/good/files/walls.glb", headers={**flow["eng"], "If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and not again.content


# ── the plan ──

def test_plan_gives_defaults_and_says_plainly_that_no_solver_is_here(flow):
    p = plan(flow).json()
    assert p["defaults"] == {"case": "gap", "air_speed_ms": 10.0, "air_temp_c": 25.0, "rpm": 6000.0, "fineness": "medium", "coupled": True}
    assert p["defaults_basis"] == {"air_speed_ms": "assumed", "air_temp_c": "assumed", "rpm": "duty"}
    assert p["engine"]["connected"] is False and p["problems"][0]["code"] == "engine_none" and p["expected"] is None
    r = client.post(P + "/runs", json={"die": DIE, "config": PUB, "duty": DUTY}, headers=flow["eng"])
    assert r.status_code == 422 and not ST.runs_dir().exists()
    assert client.post(P + "/plan", json={"die": DIE, "config": PUB, "duty": "nosuch"}, headers=flow["eng"]).status_code == 404


@pytest.mark.parametrize("wrong,field", [({"air_speed_ms": 400}, "air_speed_ms"), ({"air_temp_c": "warm"}, "air_temp_c"), ({"case": "soup"}, "case"), ({"fineness": "best"}, "fineness"), ({"rpm": True}, "rpm"),
                                         ({"coupled": "yes"}, "coupled"), ({"colour": 1}, "colour"), ({"case": "housing_outside"}, "case")])
def test_a_wrong_setting_is_named_and_not_repaired(flow, wrong, field):
    assert [x["field"] for x in plan(flow, **wrong).json()["problems"]] == [field]


def test_a_housed_motor_starts_with_closed_ends_and_without_the_losses(flow, monkeypatch):
    from motor_ai_sim import duty_results
    d = S.defaults({"rpm": 100.0, "current_a": 5.0, "air_speed_ms": 15.0, "open": False})
    assert d["values"]["air_speed_ms"] == 0.0 and d["values"]["coupled"] is False and d["basis"]["air_speed_ms"] == "closed"      # what blows along its outside is not in its gap
    assert S.defaults({"rpm": 100.0, "air_speed_ms": 15.0, "open": True})["values"]["air_speed_ms"] == 15.0
    assert [(x["field"], x["code"]) for x in plan(flow, coupled=True, air_speed_ms=0).json()["problems"]][:1] == [("coupled", "closed_gap")]
    cfg = {"duties": [{"name": "rated"}]}
    assert T._open("D", "C", cfg, "rated") is None and T._open("D", "C", {**cfg, "thermal_defaults": {"frame": "open"}}, "rated") is True
    kept = {"point": {"cooling_mode": "air"}, "cooling": {"outer": {"mode": "air", "air_speed_mps": 15.0}, "end_windings": {"mode": "housed"}}}
    monkeypatch.setattr(duty_results, "get", lambda die, config: {"rated": {"thermal": kept}})
    assert T._open("D", "C", {**cfg, "thermal_defaults": {"frame": "open"}}, "rated") is False                                    # the stored map wins over the settings
    monkeypatch.setattr(duty_results, "get", lambda die, config: {DUTY: {"thermal": kept}})
    assert [(x["field"], x["code"]) for x in plan(flow, coupled=False, air_speed_ms=10).json()["problems"]] == [("air_speed_ms", "housed")]      # no stream through ends that are closed
    assert "housed" not in [x["code"] for x in plan(flow, coupled=False, air_speed_ms=0).json()["problems"]]
    kept["cooling"]["end_windings"] = {"mode": "air", "air_speed_mps": 15.0}
    monkeypatch.setattr(duty_results, "get", lambda die, config: {"rated": {"thermal": kept}})
    assert T._open("D", "C", cfg, "rated") is True
    for said in ({"thermal_defaults": {"frame": "housed"}}, {"thermal_defaults": {"coolMode": "housing"}}, {"duties": [{"name": "rated", "thermal": {"coolMode": "water"}}]}):
        assert T._open("D", "C", {**cfg, **said}, "rated") is False              # the solver reads the settings and closes the ends: the page says it before the order


def test_the_person_who_orders_knows_beforehand_what_the_answer_will_be_worth(flow):
    def said(**settings):
        p = plan(flow, **settings).json()
        assert not [x for x in p["problems"] if not x["code"].startswith("engine")]                                              # none of it forbids the order
        assert p["hints"][-1] == {"code": "shape_later"}                         # slot opening, mouth and recess are measured on the drawing, while the motor is being prepared
        return {h["code"]: h for h in p["hints"][:-1]}
    assert set(said()) == {"poles"} and (said()["poles"]["poles"], said()["poles"]["flow"]) == (14, 12)                          # open ends are calculated on two slots
    assert set(said(fineness="coarse")) == {"poles", "preview"} and set(said(fineness="coarse", coupled=False)) == {"poles"} and said(air_speed_ms=0, coupled=False) == {}
    reshape(flow, 40.0)
    parts = said()["not_compared"]["parts"]
    assert [(p["key"], p["shown"], p["low"], p["high"]) for p in parts] == [("stack", "160", *A.SHAPES["open"]["stack"])]
    reshape(flow, STACK, num_poles=10)
    assert said()["not_compared"]["parts"] == [{"key": "pattern", "slots": 12, "poles": 10, "flow": 12, "checked": [[12, 14]]}]
    assert plan(flow, rpm="fast").json()["hints"] == []


def test_still_air_is_a_question_for_the_gap():
    assert S.CASES == ("gap",) and not S.validate({"air_speed_ms": 0}, S.defaults({"rpm": 100.0})["values"])["problems"]


def test_losses_need_a_current(flow, monkeypatch):
    """Ordered without one the solver would find out only after its meshes."""
    assert S.defaults({"rpm": 100.0})["values"]["coupled"] is False and S.defaults({"rpm": 100.0, "current_a": 5.0})["values"]["coupled"] is True
    from motor_ai_sim.routes import flow as page
    real = page._motor
    monkeypatch.setattr(page, "_motor", lambda *a: (lambda die, config, path, doc: (die, config, path, {**doc, "duties": [{k: v for k, v in d.items() if k != "current_arms"} for d in doc["duties"]]}))(*real(*a)))
    assert [(x["field"], x["code"]) for x in plan(flow, coupled=True).json()["problems"]][:1] == [("coupled", "no_current")]
    assert "no_current" not in [x["code"] for x in plan(flow, coupled=False).json()["problems"]]


def test_what_the_solver_does_not_name_it_cannot_do(flow):
    ST.root().mkdir(parents=True)
    H.write(ST.root() / H.RUNNER, {"at": time.time(), "cases": ["gap"], "fineness": ["medium"], "coupled": True})
    assert [x["code"] for x in plan(flow).json()["problems"]] == ["engine_unnamed"]      # nobody could tell whose results it brings
    H.write(ST.root() / H.RUNNER, {"at": time.time(), "solver": "s1"})
    e = plan(flow).json()["engine"]
    assert e["connected"] and not e["cases"] and not e["fineness"] and e["coupled"] is False
    assert [x["code"] for x in plan(flow).json()["problems"]] == ["not_delivered"] * 3
    H.write(ST.root() / H.RUNNER, {"at": time.time(), "solver": "s1", "cases": ["gap", "propeller"], "fineness": "all", "coupled": "yes"})
    e = plan(flow).json()["engine"]
    assert e["cases"] == ["gap"] and not e["fineness"] and e["coupled"] is False       # what this page does not know is not offered either


def test_time_is_expected_only_from_measured_runs():
    want = {"case": "gap", "fineness": "medium", "coupled": True}
    rows = [{**want, "minutes": 20.0, "memory_gb": 1.0, "die": "A", "configuration": "1", "at": "2026-01-01"}, {**want, "minutes": 50.0, "cpus": 2, "die": "B", "configuration": "1", "at": "2026-01-02"},
            {**want, "coupled": False, "minutes": 1.0}, {**want, "fineness": "fine", "minutes": 900.0}]
    assert S.estimate(want, []) is None and S.estimate({**want, "case": "propeller"}, rows) is None
    e = S.estimate(want, rows)
    assert (e["minutes"], e["memory_gb"], e["basis"], e["runs"]) == (50.0, 1.0, "other_motor", 2)      # the longest, not the mean
    assert (S.estimate(want, rows, ("A", "1"))["minutes"], S.estimate(want, rows, ("A", "1"))["basis"]) == (20.0, "same_motor")
    assert S.clean_measured([{"case": "gap", "fineness": "fine", "minutes": -1}, "x", {"case": "gap", "fineness": "fine", "minutes": 3}]) == [
        {"case": "gap", "fineness": "fine", "minutes": 3, "cpus": None, "memory_gb": None, "cells": None, "die": None, "configuration": None, "at": None, "coupled": False}]


def test_todays_losses_and_temperatures_with_their_source():
    row = {"duty": "rated", "electromagnetic": {"p_stranded_w": 50.0, "p_core_w": 9.0, "p_solid_w": 3.0, "p_shaft_w": 0.0, "p_windage_w": 0.4, "p_bearings_w": 0.6, "loss_mech_w": 1.0, "rpm": 100.0},
           "comparison": {"temperatures_c": {"winding": 120.0, "magnet": 80.0, "gap_air": 70.0}}, "thermal": {"duty_temps": {"winding_c": 115.0, "bearing_c": 60.0}, "cooling_air_speed_mps": 13.6}}
    t = T.of_row(row)
    assert [(x["part"], x["watts"], x["source"]) for x in t["losses"]] == [("copper", 50.0, "em"), ("sheet", 9.0, "em"), ("solid", 3.0, "em"), ("air_friction", 0.4, "formula"), ("bearings", 0.6, "formula")]
    assert t["loss_w"] == 63.0 and t["air_speed_ms"] == 13.6
    assert {x["part"]: (x["mean_c"], x["max_c"]) for x in t["temperatures"]} == {"winding": (115.0, 120.0), "magnet": (None, 80.0), "bearing": (None, 60.0)}
    for more, want in (({"p_mag_w": 1.9, "p_shaft_w": 1.0}, [("magnets", 1.9), ("shaft", 1.0)]),                             # 0.1 W of rounding is no part of its own
                       ({"p_mag_w": 1.0, "p_shaft_w": 0.5}, [("magnets", 1.0), ("shaft", 0.5), ("solid", 1.5)]),               # the rest of the sum is shown, not lost
                       ({"p_mag_w": 1.0, "p_shaft_w": 0.5, "p_sleeve_w": 1.5}, [("magnets", 1.0), ("shaft", 0.5), ("sleeve", 1.5)]),
                       ({"p_mag_w": 3.0, "p_shaft_w": 0.0, "p_sleeve_w": 0.0042}, [("magnets", 3.0), ("sleeve", 0.0042)])):
        got = T.of_row({"electromagnetic": {"p_solid_w": 3.0, **more}})
        assert [(x["part"], x["watts"]) for x in got["losses"]] == want and got["loss_w"] == pytest.approx(3.0, abs=0.11)
    assert T._sleeve({"duties": [{"name": "a", "result": {"P_sleeve_W": 0.3}}, {"name": "b", "summary": {"P_sleeve_W": None}}]}, "a") == 0.3 and T._sleeve({}, "b") is None
    cold = T.of_row({"duty": "x", "electromagnetic": {"rpm": 0.0}, "comparison": {"temperatures_c": {}, "bearing_temp_c": 30.0}, "thermal": {"duty_temps": {"bearing_c": 0.0, "housing_c": 0.0}}, "operating_point": {"rpm": 500.0}})
    assert {x["part"]: (x["mean_c"], x["max_c"]) for x in cold["temperatures"]} == {"bearing": (None, 0.0), "housing": (None, 0.0)} and cold["rpm"] == 0.0      # 0 is a value and not a gap to be filled
    only = T.of_row({"duty": "x", "electromagnetic": {"loss_mech_w": 2.0}})
    assert only["losses"] == [{"part": "mechanical", "watts": 2.0, "source": "formula"}] and only["temperatures"] == [] and only["rpm"] is None


# ── a run in the worker ──

@pytest.fixture()
def solver(flow, tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_FLOW_COMMAND", "%s %s" % (sys.executable, STANDIN))
    monkeypatch.setenv("MOTRES_FLOW_CAPABILITIES", str(tmp_path / "can.json"))
    (tmp_path / "can.json").write_text(json.dumps({"solver": FAKE.VERSION, "cases": ["gap"], "fineness": ["coarse", "medium", "fine"], "coupled": True}))
    monkeypatch.setattr(H, "GRACE_S", 1.0)
    return flow


def begin(env, who="eng", config=PUB, **settings):           # noqa: F811
    r = client.post(P + "/runs", json={"die": DIE, "config": config, "duty": DUTY, "settings": settings}, headers=env[who])
    assert r.status_code == 202, r.text
    return r.json()["id"]


def until(env, rid, done, who="eng", seconds=30):            # noqa: F811
    t0, seen = time.time(), []
    while time.time() - t0 < seconds:
        s = client.get("%s/runs/%s" % (P, rid), headers=env[who]).json()
        seen.append(s)
        if done(s):
            return s, seen
        time.sleep(0.03)
    raise AssertionError(seen[-1])


def ended(s):
    return s["status"] not in RUNS.LIVE


def test_run_from_start_to_result(solver):
    before = {p: p.read_bytes() for p in solver["dies_dir"].rglob("*.yaml")}
    rid = begin(solver, air_speed_ms=12)
    s, seen = until(solver, rid, ended)
    assert s["status"] == "done" and s["result_id"] == rid, s
    running = [x for x in seen if x["status"] == "running"]
    assert running and any(x["passes"] for x in running) and all(0 <= x["fraction"] <= 1 for x in seen)
    d = client.get("%s/results/%s" % (P, rid), headers=solver["eng"]).json()
    assert d["verdict"]["usable"] and d["settings"]["air_speed_ms"] == 12 and d["belongs_to"] == OWN and d["run"]["measured"]["minutes"] >= 0 and d["outdated"] is False
    p = plan(solver, air_speed_ms=12).json()
    assert [(r["id"], r["fineness"], r["outdated"]) for r in p["results"]] == [(rid, "medium", False)] and p["runs"] == []
    assert not (ST.runs_dir() / rid / "result").exists()                                  # one copy, in the store
    assert before == {p: p.read_bytes() for p in solver["dies_dir"].rglob("*.yaml")}      # the catalogue is as it was
    order = json.loads((ST.runs_dir() / rid / "spec.json").read_text())
    assert order["machine"]["die"]["geometry"]["num_slots"] == 12 and order["settings"]["case"] == "gap" and order["build"]
    assert order["solver"] == FAKE.VERSION and order["fingerprint"] == PR.of_order(order) == ST.open_result(rid)["fingerprint"]["order"]
    assert isinstance(order["machine"].get("cards"), dict) == order["settings"]["coupled"]      # the library travels only with an order that calculates losses


def test_a_coupled_order_carries_the_cards_that_the_motor_names(monkeypatch):
    from motor_ai_sim import bearings, materials
    from motor_ai_sim.routes import flow
    monkeypatch.setattr(materials, "_load", lambda: {"note": "text", "steel": {"S1": {"loss": {50: 1.0}}, "S2": {"loss": {50: 2.0}}}, "magnet": {"F52SH": {"br": 1.2}, "M2": {"br": 1.3}}})
    monkeypatch.setattr(bearings, "_load", lambda: {"bearings": {"B1": {"d": 25, "lubricant": "G1"}, "B2": {"d": 30}}, "lubricants": {"G1": {"nu40": 100.0}, "G2": {"nu40": 50.0}}})
    got = {f: yaml.safe_load(t) for f, t in flow._cards({"die": {"geometry": {}}, "configuration": {"materials": {"stator_core": "S1", "magnet": "F52SH_150C"}, "bearings": {"front": {"name": "B1"}}}}).items()}
    assert got == {"materials_library.yaml": {"steel": {"S1": {"loss": {50: 1.0}}}, "magnet": {"F52SH": {"br": 1.2}}},
                   "bearings_library.yaml": {"bearings": {"B1": {"d": 25, "lubricant": "G1"}}, "lubricants": {"G1": {"nu40": 100.0}}}}


def test_a_changed_motor_makes_the_run_outdated(solver):
    rid = begin(solver)
    until(solver, rid, ended)
    f = solver["dies_dir"] / DIE / (PUB + ".yaml")
    f.write_text(f.read_text(encoding="utf-8").replace("wire_height: 1.0", "wire_height: 0.8"), encoding="utf-8")
    assert client.get("%s/results/%s" % (P, rid), headers=solver["eng"]).json()["outdated"] is True
    put("older")
    assert {r["id"]: r["outdated"] for r in plan(solver).json()["results"]} == {rid: True, "older": None}


def test_stop_ends_the_solver(solver):
    rid = begin(solver, air_temp_c=14)
    until(solver, rid, lambda s: s["status"] == "running" and s["fraction"] == 0.5)
    r = client.post(P + "/runs", json={"die": DIE, "config": PUB, "duty": DUTY}, headers=solver["eng"])
    assert r.status_code == 409                              # one run at a time for one person
    if solver["layered"]:                                    # with accounts: only the person who started it, and an administrator
        assert client.get("%s/runs/%s" % (P, rid), headers=solver["granted"]).json()["can_stop"] is False
        assert client.post("%s/runs/%s/cancel" % (P, rid), headers=solver["granted"]).status_code == 403
    assert client.post("%s/runs/%s/cancel" % (P, rid), headers=solver["eng"]).status_code == 200
    s, _ = until(solver, rid, ended)
    assert s["status"] == "cancelled" and plan(solver).json()["results"] == []
    assert "result_id" in s and s["result_id"] is None
    for p in Path("/proc").glob("[0-9]*/cmdline"):           # nothing of it goes on
        try:
            assert rid.encode() not in p.read_bytes()
        except OSError:
            pass


@pytest.mark.parametrize("temp,says", [(11, "made-up reason"), (12, "cannot be read")])
def test_a_solver_that_fails_or_delivers_nonsense_is_reported(solver, temp, says):
    rid = begin(solver, air_temp_c=temp)
    s, _ = until(solver, rid, ended)
    assert s["status"] == "error" and says in s["error"], s
    p = plan(solver).json()
    assert p["results"] == [] and [x["id"] for x in p["runs"]] == [rid]


def test_a_run_whose_check_failed_is_kept_without_numbers(solver):
    rid = begin(solver, air_temp_c=13)
    assert until(solver, rid, ended)[0]["status"] == "done"
    d = client.get("%s/results/%s" % (P, rid), headers=solver["eng"]).json()
    assert d["verdict"]["status"] == "failed" and not d["headline"] and not d["temperatures"]
    assert plan(solver).json()["results"][0]["verdict"] == "failed"


def test_a_run_that_leaves_a_check_out_is_kept_without_numbers(solver):
    rid = begin(solver, air_temp_c=16)
    assert until(solver, rid, ended)[0]["status"] == "done"
    d = client.get("%s/results/%s" % (P, rid), headers=solver["eng"]).json()
    assert d["verdict"]["status"] == "unchecked" and d["verdict"]["missing"] == ["mesh"] and not d["headline"] and not d["temperatures"]


@pytest.mark.parametrize("temp,says", [(15, "another motor, operating point or setting"), (17, "another motor, operating point or setting"), (18, "another version of the solver"), (19, "slots, poles or length are not those of the motor")])
def test_a_result_of_another_order_is_refused_and_not_relabelled(solver, temp, says):
    rid = begin(solver, air_temp_c=temp)
    s, _ = until(solver, rid, ended)
    assert s["status"] == "error" and says in s["error"] and s["error"].startswith("not the result of this order"), s
    assert plan(solver).json()["results"] == [] and not (ST.results_dir() / rid).exists() and not ST.all_results()
    assert RUNS._file(ST.runs_dir() / rid, {}, {}) == s["error"]                 # two people who look at the same moment: the second one gets the same answer, not one about a file that is gone
    assert (ST.runs_dir() / rid / "result" / "result.json").is_file()            # refused, not thrown away: it goes with its run
    RUNS.tidy(keep=0)
    assert not (ST.runs_dir() / rid).exists()


def test_whose_result_it_is():
    """Every part of the order counts: motor, materials, mesh, settings, version."""
    spec = {"format": "flow-run", "version": 1, "id": "flow-1", "solver": "v1", "belongs_to": OWN, "settings": {"rpm": 5000.0, "fineness": "medium"}, "machine": {"die": {"geometry": {"air_gap": 0.3}}, "configuration": {"materials": {"magnet": "M"}}}}
    spec["fingerprint"] = PR.of_order(spec)
    doc = {"id": "flow-1", "belongs_to": OWN, "settings": spec["settings"], "fingerprint": {"order": FAKE.print_of(spec), "solver": "v1", "cases": {}}}
    assert RUNS.foreign(doc, spec, {}) is None
    for other in ({"machine": {"die": {"geometry": {"air_gap": 0.31}}, "configuration": {"materials": {"magnet": "M"}}}}, {"machine": {"die": {"geometry": {"air_gap": 0.3}}, "configuration": {"materials": {"magnet": "N"}}}},
                  {"settings": {"rpm": 5000.0, "fineness": "coarse"}}, {"id": "flow-2"}, {"solver": "v2"}):
        assert RUNS.foreign({**doc, "fingerprint": {**doc["fingerprint"], "order": FAKE.print_of({**spec, **other})}}, spec, {}), other
    for wrong in ({"id": "flow-2"}, {"settings": {"rpm": 1.0}}, {"belongs_to": {**OWN, "duty": "peak"}}, {"fingerprint": None}, {"fingerprint": {**doc["fingerprint"], "solver": "v2"}}, {"fingerprint": {**doc["fingerprint"], "solver": None}}):
        assert RUNS.foreign({**doc, **wrong}, spec, {}), wrong
    for speed, variant in ((0.0, "open"), (10.0, "closed")):                     # the ends that were ordered, not the other ones
        s = {**spec, "settings": {**spec["settings"], "air_speed_ms": speed}}
        d = {**doc, "kind": "gap", "settings": s["settings"], "fingerprint": {**doc["fingerprint"], "order": PR.of_order(s)}}
        assert "ends" in RUNS.foreign({**d, "variant": variant}, s, {}) and RUNS.foreign({**d, "variant": "closed" if speed == 0.0 else "open"}, s, {}) is None
    old = {k: v for k, v in spec.items() if k != "solver"}                       # an order from before the versions
    assert RUNS.foreign({**doc, "fingerprint": {"order": PR.of_order(old), "solver": None}}, old, {})


def test_the_fingerprint_is_that_of_the_solver():
    """The same example stands in the tests of the solver: both sides count alike."""
    order = {"id": "flow-1", "settings": {"rpm": 5000.0, "fineness": "coarse"}, "machine": {"die": {"geometry": {"air_gap": 0.3}}, "configuration": {}}, "solver": "abc"}
    assert PR.of_order({**order, "fingerprint": "anything"}) == PR.of_order(order) == FAKE.print_of(order) == "eaca0edb759a52599e2f2af3e515cc6099c78854e8dba798834a6ca3d9107dac"


def test_a_motor_that_was_renamed_during_its_run_gets_its_result(solver):
    rid = begin(solver, air_temp_c=14)
    until(solver, rid, lambda s: s["status"] == "running" and s["fraction"] == 0.5)
    d = ST.runs_dir() / rid
    sent = json.loads((d / "spec.json").read_text(encoding="utf-8"))             # what the solver has in its hands
    undo = ST.retag((DIE, None), ("NEWDIE", None))
    spec, state = (json.loads((d / f).read_text(encoding="utf-8")) for f in ("spec.json", "state.json"))
    assert spec["belongs_to"]["die"] == "NEWDIE" and spec["fingerprint"] == PR.of_order(spec) != sent["fingerprint"] and state["renamed"] == [{"belongs_to": OWN, "fingerprint": sent["fingerprint"]}]
    doc = FAKE.document(d / "came", OWN, rid=rid, settings=sent["settings"], order=FAKE.print_of(sent))
    assert RUNS.foreign(doc, spec, state) is None and RUNS.foreign(doc, spec, {}) and RUNS.foreign({**doc, "belongs_to": spec["belongs_to"]}, spec, state)
    for path, raw in undo:
        path.write_bytes(raw)
    assert json.loads((d / "state.json").read_text(encoding="utf-8")).get("renamed") is None and json.loads((d / "spec.json").read_text(encoding="utf-8")) == sent
    client.post("%s/runs/%s/cancel" % (P, rid), headers=solver["eng"])
    until(solver, rid, ended)


# ── what the calculation was held against ──

def test_standing_still_and_what_was_never_checked_are_refused_in_one_line(flow):
    def said(**settings):
        return [(x["field"], x["code"]) for x in plan(flow, **settings).json()["problems"] if not x["code"].startswith("engine")]
    assert said() == [] and said(air_speed_ms=0, coupled=False) == []
    assert said(rpm=0) == said(rpm=50) == [("rpm", "standing")] and said(rpm=200000) == [("rpm", "range")]
    assert said(rpm=60000) == said(rpm=2000) == [("rpm", "area")] and said(air_speed_ms=30) == said(air_speed_ms=2) == [("air_speed_ms", "area")]
    x = next(x for x in plan(flow, rpm=60000).json()["problems"] if x["code"] == "area")
    keys = [p["key"] for p in x["values"]["parts"]]
    assert "surface" in keys and "air" not in keys and "rotor surface 86 m/s (checked 8 to 54)" in x["text"] and "\n" not in x["text"]
    assert said(rpm=11000) == [] and said(rpm=11000, air_speed_ms=0, coupled=False) == []
    assert said(rpm=15000, air_speed_ms=0, coupled=False) == [("rpm", "area")]    # a closed gap was checked up to a lower speed only
    reshape(flow, sleeve_thickness=0.3)
    assert said() == [("motor", "sleeve")]
    reshape(flow, sleeve_thickness=0.0, air_gap=1.0, rotor_outer_radius=13.0)
    assert ("motor", "area") in said()
    r = client.post(P + "/runs", json={"die": DIE, "config": PUB, "duty": DUTY, "settings": {}}, headers=flow["eng"])
    assert r.status_code == 422 and "clearance 1.00 mm" in r.json()["detail"]["error"]


def test_the_numbers_of_the_area():
    geo = {"rotor_outer_radius": 11.75, "stator_inner_radius": 12.0}
    n = A.numbers(geo, {"rpm": 13196.0, "air_speed_ms": 18.3, "air_temp_c": 30.0}, {"temperatures": []})
    assert n["clearance"] == pytest.approx(0.25) and n["surface"] == pytest.approx(16.24, abs=0.01) and 190 < n["reynolds"] < 230 and 800 < n["taylor"] < 1100 and n["mach"] == pytest.approx(0.067, abs=0.003)
    assert A.outside(n, True) == [] and [p["key"] for p in A.outside({**n, "mach": 0.4}, True)] == ["mach"]
    just = (("surface", 7.68, "7.7"), ("surface", 54.04, "54.04"), ("surface", 86.4, "86"), ("clearance", 0.652, "0.652"), ("reynolds", 99.6, "99.6"), ("taylor", 22301.2, "22301"))
    assert all(A.outside({**n, k: v}, True)[0]["shown"] == text for k, v, text in just)      # never "8 (checked 8 to 54)"
    for r, bore, is_open in ((11.75, 12.0, True), (29.1, 29.4, False), (72.55, 73.2, True)):      # the widths at the ends of the table are inside, however the subtraction rounds
        assert "clearance" not in [p["key"] for p in A.outside(A.numbers({"rotor_outer_radius": r, "stator_inner_radius": bore}, {"rpm": 3000.0, "air_speed_ms": 10.0, "air_temp_c": 20.0}, {}), is_open)]
    for bad in ({}, {**geo, "stator_inner_radius": None}, {**geo, "stator_inner_radius": 11.0}):
        assert A.numbers(bad, {"rpm": 1.0, "air_speed_ms": 0.0, "air_temp_c": 0.0}, {}) is None
    warm = {"temperatures": [{"part": "winding", "mean_c": 100.0}, {"part": "magnet", "mean_c": None, "max_c": 80.0}]}
    assert A.gap_air_c(warm, 0.0, False) == pytest.approx(0.5 * (80.0 + 85.0)) and A.gap_air_c(warm, 0.0, True) == pytest.approx(0.65 * 82.5)      # 0 C at the inlet is 0 C
    assert A.gap_air_c({"temperatures": [{"part": "stator", "mean_c": 0.0}, {"part": "magnet", "mean_c": 0.0}, {"part": "rotor", "mean_c": -5.0}]}, 20.0, False) == pytest.approx(-2.5)


def test_zero_degrees_reach_the_solver(solver):
    rid = begin(solver, air_temp_c=0)
    until(solver, rid, ended)
    assert json.loads((ST.runs_dir() / rid / "spec.json").read_text(encoding="utf-8"))["settings"]["air_temp_c"] == 0
    assert S.defaults({"rpm": 100.0, "air_temp_c": 0.0})["values"]["air_temp_c"] == 0.0 and S.defaults({"rpm": 0.0})["values"]["rpm"] == 0.0


def test_a_closed_gap_goes_the_whole_way(solver):
    rid = begin(solver, air_speed_ms=0, coupled=False)
    assert until(solver, rid, ended)[0]["status"] == "done"
    d = client.get("%s/results/%s" % (P, rid), headers=solver["eng"]).json()
    assert d["verdict"]["usable"] and d["variant"] == "closed" and d["headline"][0]["unit"] == "W/K"


def test_the_solver_does_not_get_the_secrets_of_the_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_SECRET", "s3cret")
    monkeypatch.setenv("SOME_API_KEY", "k")
    d = tmp_path / "flow-20260101T000000-abcdef"
    d.mkdir()
    code = "import os,sys,json,pathlib; p=pathlib.Path(sys.argv[1])/'result'; p.mkdir(); (p/'result.json').write_text(json.dumps(dict(os.environ)))"
    assert H.execute(d, [sys.executable, "-c", code], poll_s=0.02) is True
    assert not {"AUTH_SECRET", "SOME_API_KEY"} & set(json.loads((d / "result" / "result.json").read_text()))


def test_a_log_is_read_from_its_end_and_not_without_a_limit(tmp_path, monkeypatch):
    """A solver may print for a day: the reason of its end stands in the last lines."""
    big = tmp_path / "log.txt"
    with open(big, "wb") as f:                               # 3 GB on paper, a few bytes on the disk
        f.seek(3 * 2 ** 30)
        f.write(b"\nthe reason\n")
    asked = []

    class Counting(io.BufferedReader):
        def read(self, n=-1):
            asked.append(n)
            return super().read(n)
    monkeypatch.setattr(H, "open", lambda path, mode="r", **k: Counting(io.FileIO(path)), raising=False)
    monkeypatch.setattr(Path, "read_bytes", lambda s: pytest.fail("the whole file was read"))
    assert H._tail(big).endswith("the reason") and asked == [400]
    monkeypatch.undo()
    (tmp_path / "short.txt").write_bytes(b"no\n")
    assert H._tail(tmp_path / "short.txt") == "no" and H._tail(tmp_path / "gone.txt") == ""
    monkeypatch.setattr(H, "MAX_DOC", 200)
    H.write(tmp_path / "a.json", {"text": "x" * 100})
    (tmp_path / "b.json").write_text(json.dumps({"text": "x" * 300}), encoding="utf-8")
    assert H.read(tmp_path / "a.json") == {"text": "x" * 100} and H.read(tmp_path / "b.json") is None
    with pytest.raises(H.TooLarge):                          # and nobody writes what nobody would read
        H.write(tmp_path / "a.json", {"text": "x" * 300})
    assert H.read(tmp_path / "a.json") == {"text": "x" * 100} and sorted(p.name for p in tmp_path.glob("*.json")) == ["a.json", "b.json"]


def test_a_command_that_never_stops_printing_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "MAX_LOG", 100000)
    d = tmp_path / "flow-20260101T000000-abcdef"
    d.mkdir()
    assert H.execute(d, [sys.executable, "-c", "import sys, time\nwhile True: sys.stdout.write('x' * 9999); sys.stdout.flush(); time.sleep(0.01)"], poll_s=0.02, grace_s=1.0) is False
    end = H.read(d / H.FINISHED)
    assert end["ok"] is False and end["cancelled"] is False and "output grew beyond" in end["error"]


def test_a_run_nobody_works_on_any_more_is_said_so(solver):
    d = ST.runs_dir() / "flow-20260101T000000-abcdef"
    d.mkdir(parents=True)
    H.write(d / H.SPEC, {"belongs_to": OWN, "settings": {}})
    H.write(d / H.STATE, {"engine": "command", "owner": "x", "created": 1})
    assert H.claim(d, "worker") and not H.claim(d, "other")
    assert RUNS.status(d.name)["status"] == "running"
    os.utime(d / H.CLAIM, (1, 1))
    s = RUNS.status(d.name)
    assert s["status"] == "error" and "stopped answering" in s["error"]


def test_the_time_left_comes_from_the_measured_runs_first_and_from_the_run_itself_later():
    """The first whole order on the live page: 589 s, expected 9.4 min; after 14 % of the work, counted wrongly, the page said 21 min."""
    left = RUNS._left
    assert left(0.05, 30.0, 9.4) == 534 and left(0.0, 0.0, 9.4) == 564
    assert left(0.14, 205.0, 9.4) == 449 and left(0.24, 240.0, 9.4) == 477
    assert left(0.5, 280.0, 9.4) == 280 and left(0.9, 900.0, 9.4) == 100         # from half way on what the measured runs say does not count any more
    assert left(0.25, 200.0, None) == 600 and left(0.05, 30.0, None) is None
    assert left(0.0, 900.0, 9.4) == 0


def test_waiting_for_a_place_is_not_time_of_the_calculation(solver):
    """The first order on the live page stood in the queue of the server, and the page said "running for 6 min, about 197 s left"."""
    d, now = ST.runs_dir() / "flow-20260101T000000-abcdef", time.time()
    d.mkdir(parents=True)
    H.write(d / H.SPEC, {"belongs_to": OWN, "settings": {}})
    H.write(d / H.STATE, {"engine": "command", "owner": "x", "created": now - 400, "expected": {"minutes": 10.0}})
    H.write(d / H.CLAIM, {"by": "host", "at": now - 390})

    def said(**p):
        if p:
            H.write(d / H.PROGRESS, p)
        s = RUNS.status(d.name)
        return s["status"], s["waiting"], s["elapsed_s"] and round(s["elapsed_s"], -1), s["left_s"] and round(s["left_s"], -1)
    assert said() == ("running", None, None, None)                               # taken a moment ago, the solver has not said anything yet
    place = {"since": now - 380, "before": 2}
    assert said(stage="prepare", text=RUNS.WAITS, fraction=0.0, waiting=place, ran_s=0.0) == ("queued", place, 0, None)
    assert said(stage="prepare", text="Reading the motor", fraction=0.02, ran_s=0.0, since=now - 20) == ("running", None, 20, 580)      # it counts from the first step
    assert said(stage="solve", text=RUNS.WAITS, fraction=0.02, waiting={**place, "before": 0}, ran_s=30.0) == ("queued", {**place, "before": 0}, 30, None)
    assert said(stage="solve", text="Mesh 1 of 2", fraction=0.5, ran_s=30.0, since=now - 270) == ("running", None, 300, 300)
    assert said(stage="solve", text="x", fraction=0.5, waiting={"since": "soon", "before": -3}, ran_s="x")[:2] == ("queued", {"since": None, "before": None})
    # a solver of before, which has only the words: nothing about a time that nobody knows
    assert said(stage="prepare", text=RUNS.WAITS, fraction=0.0) == ("queued", {"since": now - 390, "before": None}, None, None)
    assert said(stage="solve", text=RUNS.WAITS, fraction=0.02) == ("queued", {"since": None, "before": None}, None, None)
    assert said(stage="solve", text="Mesh 1 of 2", fraction=0.5) == ("running", None, 390, 390)
    (d / H.CANCEL).touch()
    assert said(stage="solve", text=RUNS.WAITS, fraction=0.02, waiting=place, ran_s=30.0) == ("stopping", place, 30, None)


# ── the outside runner ──

def test_an_order_says_how_many_are_before_it(flow, monkeypatch):
    somebody_is_there()
    assert plan(flow).json()["ahead"] == 0
    one = begin(flow, coupled=False)
    order = H.read(ST.runs_dir() / one / H.SPEC)
    two = RUNS.start({k: v for k, v in order.items() if k not in ("format", "version", "id", "solver", "fingerprint")}, "somebody else", RUNS.engine(), None)
    waits = lambda rid: RUNS.status(rid)["waiting"]  # noqa: E731
    assert waits(one)["before"] == 0 and waits(two)["before"] == 1 and plan(flow).json()["ahead"] == 2
    assert waits(two)["since"] == H.read(ST.runs_dir() / two / H.STATE)["created"]
    a = ST.runs_dir() / one
    assert H.claim(a, "host") and waits(two)["before"] == 1                      # it is being calculated
    os.utime(a / H.CLAIM, (1, 1))
    assert waits(two)["before"] == 0 and plan(flow).json()["ahead"] == 1         # nobody works on it any more
    os.utime(a / H.CLAIM)
    H.finish(a, False, "x")
    assert waits(two)["before"] == 0 and plan(flow).json()["ahead"] == 1
    H.write(ST.root() / H.RUNNER, {**H.read(ST.root() / H.RUNNER), "at_once": 2})
    assert plan(flow).json()["ahead"] == 0                                       # there is room for a second one
    H.write(ST.root() / H.RUNNER, {"solver": FAKE.VERSION, "at": 1})
    assert waits(two) is None and RUNS.status(two)["waits_for"] == "solver"      # nobody is there to take it
    monkeypatch.setenv("MOTRES_FLOW_COMMAND", "x")
    assert RUNS.ahead() is None                                                  # the application calculates by itself, its own queue decides


def somebody_is_there():
    """An outside runner that says so and takes nothing."""
    ST.root().mkdir(parents=True, exist_ok=True)
    H.write(ST.root() / H.RUNNER, {"solver": FAKE.VERSION, "cases": ["gap"], "fineness": ["coarse", "medium"], "coupled": True, "at": time.time()})


def test_an_order_that_is_too_large_is_refused_in_words(flow, monkeypatch):
    """The whole stored motor goes into the order.  One that nobody could read again is not written: it would vanish from the list, and its result with it."""
    somebody_is_there()
    assert 2 * RUNS.MAX_ORDER <= H.MAX_DOC
    first = begin(flow)
    client.post("%s/runs/%s/cancel" % (P, first), headers=flow["eng"])
    f = flow["dies_dir"] / DIE / (PUB + ".yaml")
    before = f.read_text(encoding="utf-8")
    monkeypatch.setattr(RUNS, "MAX_ORDER", (ST.runs_dir() / first / "spec.json").stat().st_size + 2000)
    f.write_text(before + "\nnotes: %s\n" % ("x" * 3000), encoding="utf-8")
    r = client.post(P + "/runs", json={"die": DIE, "config": PUB, "duty": DUTY, "settings": {}}, headers=flow["eng"])
    said = r.json()["detail"]
    assert r.status_code == 422 and [(p["field"], p["code"]) for p in said["problems"]] == [("motor", "too_large")] and said["error"].startswith("nothing was ordered") and said["problems"][0]["values"]["size"] >= 0
    assert [d.name for d in ST.runs_dir().iterdir()] == [first]                  # nothing half written, nothing that waits
    f.write_text(before + "\nnotes: %s\n" % ("x" * 1000), encoding="utf-8")
    rid = begin(flow)                                                            # one that is just small enough goes, whole and readable, under a longer name as well
    assert H.read(ST.runs_dir() / rid / H.SPEC)["machine"]["configuration"]["notes"] == "x" * 1000
    ST.retag((DIE, PUB), (DIE, "L" + "5" * 60))
    assert RUNS.status(rid)["status"] == "queued" and RUNS.status(rid)["belongs_to"]["configuration"] == "L" + "5" * 60 and not RUNS.status(rid)["error"]


@pytest.mark.parametrize("how,why", [("large", "it has 17 MB and at most 16 are read"), ("damaged", "its file is damaged or gone"), ("gone", "its file is damaged or gone")])
def test_an_order_that_can_no_longer_be_read_keeps_its_place(flow, how, why):
    """Through list, progress, stop and filing, and closed to everybody who may not see its motor.  Nobody can say any more whose result comes back, so it is not taken over, but it is not
    thrown away either."""
    somebody_is_there()
    own = {**OWN, "configuration": PRIV}

    def spoil(rid):
        f = ST.runs_dir() / rid / "spec.json"
        raw = f.read_bytes()
        if how == "gone":
            f.unlink()
        else:
            f.write_bytes(raw[:-9] if how == "damaged" else raw[:-1] + b', "notes": "' + b"x" * H.MAX_DOC + b'"}')
        return f, raw

    def look(rid, who="granted"):
        r = client.get("%s/runs/%s" % (P, rid), headers=flow[who])
        return r.json() if r.status_code == 200 else r.status_code

    def listed():
        return plan(flow, "granted", PRIV).json()["runs"]
    rid = begin(flow, "granted", PRIV, coupled=False)
    spoil(rid)
    row = listed()
    assert [(s["id"], s["status"], s["belongs_to"], s["settings"]["fineness"], s["can_stop"]) for s in row] == [(rid, "queued", own, "medium", True)] and why in row[0]["error"]
    assert look(rid)["error"] == row[0]["error"] and look(rid, "eng") == look(rid, "anon") == 404
    assert client.post("%s/runs/%s/cancel" % (P, rid), headers=flow["granted"]).json()["status"] == "cancelled" and listed()[0]["status"] == "cancelled"
    stopped, rid = rid, begin(flow, "granted", PRIV, coupled=False)              # it holds nobody up
    d = ST.runs_dir() / rid
    order, (f, raw) = H.read(d / H.SPEC), spoil(rid)
    assert H.claim(d, "host") and look(rid)["status"] == "running" and why in look(rid)["error"]
    FAKE.document(d / H.RESULT, own, coupled=False, rid=rid, settings=order["settings"], order=order["fingerprint"])
    H.finish(d, True, seconds=60.0)
    for _ in range(2):
        assert look(rid)["status"] == "error" and why in look(rid)["error"] and look(rid)["error"].endswith("is kept and not taken over")
    assert {s["id"] for s in listed()} == {rid, stopped} and not ST.all_results()
    RUNS.tidy(keep=0)
    assert [x.name for x in ST.runs_dir().iterdir()] == [rid] and (d / H.RESULT / "result.json").is_file()      # the stopped one goes, this one waits for somebody who looks
    ST.retag((DIE, None), ("NEWDIE", None))
    assert [s["id"] for s in RUNS.recent("NEWDIE", PRIV)] == [rid] and not RUNS.recent(DIE, PRIV)               # its motor got another name: it goes with it
    ST.retag(("NEWDIE", None), (DIE, None))
    f.write_bytes(raw)                                                           # the order is back: so is the result
    s = look(rid)
    assert (s["status"], s["error"], s["result_id"]) == ("done", None, rid) and ST.open_result(rid)["belongs_to"] == own and not (d / H.RESULT).exists()


def test_order_goes_to_the_outside_runner_and_the_result_comes_back(flow, tmp_path):
    root = ST.root()
    root.mkdir(parents=True)
    caps = tmp_path / "caps.json"
    caps.write_text(json.dumps({"solver": FAKE.VERSION, "cases": ["gap"], "fineness": ["coarse", "medium"], "coupled": False, "cpus": 2, "measured": [{"case": "gap", "fineness": "coarse", "coupled": False, "minutes": 3, "cpus": 1, "memory_gb": 0.6}]}))
    H.write(root / H.RUNNER, {**json.loads(caps.read_text()), "at": time.time() - 1000})
    assert plan(flow).json()["problems"][0]["code"] == "engine_silent"
    script = Path(__file__).resolve().parents[1] / "scripts" / "flow_runner.py"
    proc = subprocess.Popen([sys.executable, str(script), "--root", str(root), "--capabilities", str(caps), "--", sys.executable, str(STANDIN)])
    try:
        for _ in range(200):
            p = plan(flow, coupled=False, fineness="coarse").json()
            if p["engine"]["connected"]:
                break
            time.sleep(0.05)
        assert not p["problems"] and p["expected"] == {"minutes": 3.0, "memory_gb": 0.6, "cpus": 1.0, "cells": None, "basis": "other_motor", "runs": 1}
        assert [(x["field"], x["code"]) for x in plan(flow, fineness="fine").json()["problems"]] == [("fineness", "not_delivered"), ("coupled", "not_delivered")]
        rid = begin(flow, coupled=False, fineness="coarse")
        s, _ = until(flow, rid, ended)
        assert s["status"] == "done", s
        assert client.get("%s/results/%s" % (P, rid), headers=flow["eng"]).json()["coupling"] is None
        rid = begin(flow, coupled=False, fineness="coarse")                      # nobody looks while it runs; the first one who comes finds its result
        for _ in range(600):
            if (ST.runs_dir() / rid / H.FINISHED).exists():
                break
            time.sleep(0.05)
        first = plan(flow).json()
        assert rid in [x["id"] for x in first["results"]] and first["runs"] == []
        rid = begin(flow, coupled=False, fineness="coarse", air_temp_c=14)
        until(flow, rid, lambda s: s["status"] == "running" and s["fraction"] == 0.5)
        client.post("%s/runs/%s/cancel" % (P, rid), headers=flow["eng"])
        assert until(flow, rid, ended)[0]["status"] == "cancelled"
    finally:
        proc.terminate()
        proc.wait(timeout=30)


def test_a_runner_that_was_restarted_ends_its_old_runs(tmp_path):
    d = tmp_path / "runs" / "flow-20260101T000000-abcdef"
    d.mkdir(parents=True)
    H.claim(d, "host")
    stop = threading.Event()
    stop.set()
    H.serve(tmp_path, ["unused"], tmp_path / "caps.json", stop=stop)
    assert "restarted" in H.read(d / H.FINISHED)["error"]


# ── the motor gets another name ──

def test_results_follow_a_renamed_motor(flow):
    put("one")
    put("two", config=PRIV)
    assert len(ST.retag((DIE, PUB), (DIE, "L50"), dry_run=True)) == 1 and ST.open_result("one")["belongs_to"]["configuration"] == PUB
    old = ST.retag((DIE, None), ("NEWDIE", None))
    assert len(old) == 2 and ST.open_result("one")["belongs_to"] == {"die": "NEWDIE", "configuration": PUB, "duty": DUTY}
    for path, raw in old:
        path.write_bytes(raw)
    ST._cache.clear()
    assert ST.open_result("two")["belongs_to"]["die"] == DIE


def test_delete_and_broken_folders(flow):
    put("good")
    bad = put("broken")
    (bad / "walls.glb").unlink()
    p = plan(flow, "admin").json()
    assert [r["id"] for r in p["results"]] == ["good"] and p["broken"] == [{"id": "broken", "why": "walls.glb: missing"}] and "broken" not in plan(flow, "eng").json()
    assert client.delete(P + "/results/good", headers=flow["admin"]).json() == {"deleted": "good"}
    assert client.get(P + "/results/good", headers=flow["admin"]).status_code == 404 and not (ST.results_dir() / "good").exists()


def test_store_lies_under_the_shared_root(monkeypatch, tmp_path):
    from motor_ai_sim import workspace as ws
    monkeypatch.delenv("MOTRES_FLOW_DIR", raising=False)
    assert ST.root() == Path(str(ws.shared_root())) / ".flow"
