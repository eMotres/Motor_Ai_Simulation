"""Flow and heat (CFD): reading a result, who may see it, what a failed check takes away, start / stop / progress with a stand-in solver, the outside runner.

Everything here is made up (``flow_standin_solver``): no flow is calculated and no real motor is named.
"""
import json
import os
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
from motor_ai_sim.flow_runs import host as H, result as R, runs as RUNS, settings as S, store as ST, today as T
from test_config_visibility import DIE, DUTY, ENG, NOSUCH, PRIV, PUB, _same_as_missing, client, env  # noqa: F401 - env is the fixture

P = "/api/thermal/flow"
STANDIN = Path(FAKE.__file__)
OWN = {"die": DIE, "configuration": PUB, "duty": DUTY}


@pytest.fixture()
def flow(env, tmp_path, monkeypatch):                        # noqa: F811
    monkeypatch.setenv("MOTRES_FLOW_DIR", str(tmp_path / "flow"))
    monkeypatch.setenv("MOTRES_SOLVE_ADMIN_ONLY", "0")
    monkeypatch.delenv("MOTRES_FLOW_COMMAND", raising=False)
    ST._cache.clear()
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
    assert R.verdict(doc) == {"status": "passed", "usable": True, "failed": [], "missing": [], "judged": 9, "open": 1}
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
        {"part": "housing", "mean_c": None, "max_c": 60.0, "unc": None, "low_c": None, "high_c": None, "from": "result"}]
    assert R.temperatures({"temperatures": [{"part": "winding", "mean": 100.0, "low": 97.0, "high": 104.0, "basis": "calculated"}]})[0]["high_c"] == 104.0


# ── a failed check ──

def test_a_failed_check_takes_every_number_out_of_the_answer(flow):
    put("good")
    put("bad", ok=False)
    good, bad = (client.get("%s/results/%s" % (P, i), headers=flow["eng"]).json() for i in ("good", "bad"))
    assert good["verdict"]["usable"] and good["headline"][0]["value"] == 12.5 and len(good["coupling"]["passes"]) == 3 and good["temperatures"][0]["mean_c"] == 115.8
    assert bad["verdict"]["status"] == "failed" and bad["verdict"]["failed"] == ["Heat balance"]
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
    assert judged(loop, coupling=None, settings={"coupled": True})["missing"] == list(R.REQUIRED_COUPLED)      # unless it was ordered
    assert judged(variant="closed")["missing"] == ["torque_balance", "top_speed"]
    for other in ({"variant": None}, {"kind": "open_motor"}, {"kind": "propeller"}):                           # nothing it could have been held against
        assert judged(**other)["missing"][0] == "reference_case"
    more = [*good["checks"], FAKE.check("settled_cross_flow", "Cross flow", None, limit=20.0, ok=None)]
    assert judged(checks=more)["missing"] == ["Cross flow"]                      # a check of its own that nobody answered
    more[-1].update(value=35.0, ok=True)
    assert judged(checks=more)["failed"] == ["Cross flow"]                       # the word of the file against its own numbers
    more[-1].update(value=None, limit=None)
    assert judged(checks=more)["status"] == "passed" and judged(checks=[{**c, "value": None} for c in good["checks"]])["status"] == "unchecked"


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
    kept["cooling"]["end_windings"] = {"mode": "air", "air_speed_mps": 15.0}
    assert T._open("D", "C", cfg, "rated") is True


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
    H.write(ST.root() / H.RUNNER, {"at": time.time()})
    e = plan(flow).json()["engine"]
    assert e["connected"] and not e["cases"] and not e["fineness"] and e["coupled"] is False
    assert [x["code"] for x in plan(flow).json()["problems"]] == ["not_delivered"] * 3
    H.write(ST.root() / H.RUNNER, {"at": time.time(), "cases": ["gap", "propeller"], "fineness": "all", "coupled": "yes"})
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
    only = T.of_row({"duty": "x", "electromagnetic": {"loss_mech_w": 2.0}})
    assert only["losses"] == [{"part": "mechanical", "watts": 2.0, "source": "formula"}] and only["temperatures"] == [] and only["rpm"] is None


# ── a run in the worker ──

@pytest.fixture()
def solver(flow, tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_FLOW_COMMAND", "%s %s" % (sys.executable, STANDIN))
    monkeypatch.setenv("MOTRES_FLOW_CAPABILITIES", str(tmp_path / "can.json"))
    (tmp_path / "can.json").write_text(json.dumps({"cases": ["gap"], "fineness": ["coarse", "medium", "fine"], "coupled": True}))
    monkeypatch.setattr(H, "GRACE_S", 1.0)
    return flow


def begin(env, who="eng", **settings):                       # noqa: F811
    r = client.post(P + "/runs", json={"die": DIE, "config": PUB, "duty": DUTY, "settings": settings}, headers=env[who])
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


def test_the_solver_cannot_file_its_result_under_another_motor(solver):
    rid = begin(solver, air_temp_c=15)
    until(solver, rid, ended)
    assert ST.open_result(rid)["belongs_to"] == OWN


def test_the_solver_does_not_get_the_secrets_of_the_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_SECRET", "s3cret")
    monkeypatch.setenv("SOME_API_KEY", "k")
    d = tmp_path / "flow-20260101T000000-abcdef"
    d.mkdir()
    code = "import os,sys,json,pathlib; p=pathlib.Path(sys.argv[1])/'result'; p.mkdir(); (p/'result.json').write_text(json.dumps(dict(os.environ)))"
    assert H.execute(d, [sys.executable, "-c", code], poll_s=0.02) is True
    assert not {"AUTH_SECRET", "SOME_API_KEY"} & set(json.loads((d / "result" / "result.json").read_text()))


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


# ── the outside runner ──

def test_order_goes_to_the_outside_runner_and_the_result_comes_back(flow, tmp_path):
    root = ST.root()
    root.mkdir(parents=True)
    caps = tmp_path / "caps.json"
    caps.write_text(json.dumps({"cases": ["gap"], "fineness": ["coarse", "medium"], "coupled": False, "cpus": 2, "measured": [{"case": "gap", "fineness": "coarse", "coupled": False, "minutes": 3, "cpus": 1, "memory_gb": 0.6}]}))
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
