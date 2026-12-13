"""The data-file specification of a PROPELLER project (owner 2026-12-13; fields from US · propeller): schema in EN + zh-CN, typed
validation with hard limits, cross-field checks, the motor-spec edit rule, a recorded change per save; every other type has none."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, users
from motor_ai_sim.development import store
from motor_ai_sim.development import typed_spec as TS
from motor_ai_sim.development.routes import router

H = {"Authorization": "Bearer dev"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    who = {"email": "admin@example.test", "role": "admin"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(who) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True})
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    for pid, extra in (("prop", {"project_type": "propeller"}), ("mot", {}), ("ctl", {"project_type": "controller"})):
        assert c.post("/api/projects", headers=H, json={"id": pid, "title": "T", "customer_org": "O", **extra}).status_code == 200
    p = store.get_project("prop")
    old = list(p["members"])
    p["members"] = old + [{"email": "eng@example.test", "role": "engineer"}, {"email": "cust@example.test", "role": "customer"}]
    store.save_json("prop", "project.json", p)
    store.sync_membership_index("prop", old, p["members"])
    return {"c": c, "who": who, "root": tmp_path / "projects"}


GOOD = {"application": "drone", "vehicle_mass_kg": 2.4, "rotor_count": 4, "ducted": False,
        "diameter_max_mm": 381.0, "diameter_min_mm": 330.0, "blade_count": "2", "rotation": "pair",
        "design_points": [{"name": "hover", "thrust_N": 5.9, "airspeed_ms": 0, "priority": "main"},
                          {"name": "cruise", "label": "cruise 12", "thrust_N": 3.0, "airspeed_ms": 12, "rpm": 6000, "priority": "check"},
                          {"name": None, "label": "", "thrust_N": None}],
        "fluid": "air", "mount_type": "bolt_pattern", "bolt_circle_mm": 12, "bolt_count": 4, "bolt_size": "M3",
        "standards": ["ISO 21940", "ISO 21940", ""], "notes": "  first sample pair  "}


def test_the_schema_has_nine_steps_every_label_in_both_languages_and_the_required_fields_of_the_list():
    s = TS.schema("propeller")
    assert len(s["sections"]) == 9 and s["title"]["en"] == "Propeller specification"
    for sec in s["sections"]:
        assert sec["title"]["en"] and sec["title"]["zh-CN"]
        for f in sec["fields"]:
            assert f["label"]["en"] and f["label"]["zh-CN"], f["id"]
            for o in f.get("options") or []:
                assert o["label"]["en"] and o["label"]["zh-CN"], (f["id"], o["value"])
            for c in f.get("columns") or []:
                assert c["label"]["en"] and c["label"]["zh-CN"], (f["id"], c["id"])
            if f.get("tip"):
                assert f["tip"]["en"] and f["tip"]["zh-CN"], f["id"]
    required = {fid for fid, f in TS.fields("propeller").items() if f.get("required")}
    assert required == {"application", "ducted", "diameter_max_mm", "blade_count", "rotation", "design_points", "fluid", "mount_type"}
    assert TS.fields("propeller")["design_points"]["max_rows"] == 6
    assert not any("price" in fid or "cost" in fid for fid in TS.fields("propeller"))


def test_a_save_is_normalized_stored_with_its_history_and_audit(env):
    c = env["c"]
    r = c.get("/api/projects/prop/type-spec", headers=H)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["kind"] == "propeller" and got["revision"] == 0 and got["fields"] == {} and got["can_edit"] is True
    assert got["completeness"] == {"answered": 0, "total": 8, "missing": got["completeness"]["missing"]}
    r = c.put("/api/projects/prop/type-spec", headers=H, json={"fields": GOOD, "revision": 0})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["revision"] == 1
    f = saved["fields"]
    assert f["rotor_count"] == 4 and isinstance(f["rotor_count"], int)
    assert len(f["design_points"]) == 2                                 # the empty row is dropped, the order kept
    assert f["standards"] == ["ISO 21940"] and f["notes"] == "first sample pair"
    assert f["ducted"] is False                                         # "no" is an answer, not an empty field
    assert saved["completeness"]["answered"] == 8 and saved["completeness"]["missing"] == []
    assert any(ch["level"] == "info" for ch in saved["checks"]) is False  # a hover row exists: no suggestion
    disk = json.loads((env["root"] / "prop" / "propeller_spec.json").read_text())
    assert disk["fields"] == f and disk["updated_by"] == "admin@example.test"
    hist = [json.loads(x) for x in (env["root"] / "prop" / "propeller_spec_history.jsonl").read_text().splitlines()]
    assert hist[0]["revision"] == 1 and "design_points" in [ch["field"] for ch in hist[0]["changes"]]
    audit = [json.loads(x) for x in (env["root"] / "prop" / "audit.jsonl").read_text().splitlines()]
    assert any(a["action"] == "update" and "propeller_spec" in json.dumps(a) for a in audit)
    # the same map again: no new revision; a stale revision: 409
    assert c.put("/api/projects/prop/type-spec", headers=H, json={"fields": GOOD, "revision": 1}).json()["revision"] == 1
    r = c.put("/api/projects/prop/type-spec", headers=H, json={"fields": {**GOOD, "rotor_count": 6}, "revision": 0})
    assert r.status_code == 409
    r = c.put("/api/projects/prop/type-spec", headers=H, json={"fields": {**GOOD, "rotor_count": 6}, "revision": 1})
    assert r.status_code == 200 and r.json()["changed"] == ["rotor_count"]
    g = c.get("/api/projects/prop/type-spec", headers=H).json()
    assert g["history"][0]["revision"] == 2 and g["history"][0]["changes"][0]["before"] == 4


@pytest.mark.parametrize("bad, word", [
    ({"diameter_max_mm": 30}, "at least 50"),
    ({"diameter_max_mm": 300, "diameter_min_mm": 320}, "smallest diameter"),
    ({"rotor_count": 2.5}, "whole number"),
    ({"application": "rocket"}, "choices"),
    ({"ducted": "no"}, "yes / no"),
    ({"design_points": [{"thrust_N": 1e6}]}, "at most 20000"),
    ({"design_points": [{"colour": "red"}]}, "columns"),
    ({"design_points": [{"thrust_N": 1}] * 7}, "at most 6 rows"),
    ({"price": 1}, "unknown fields"),
    ({"ambient_temp_C": {"min": 50, "max": 10}}, "min is above max"),
])
def test_a_wrong_value_is_refused_by_name_and_nothing_is_stored(env, bad, word):
    r = env["c"].put("/api/projects/prop/type-spec", headers=H, json={"fields": bad, "revision": 0})
    assert r.status_code == 422 and word in r.json()["detail"], r.text
    assert not (env["root"] / "prop" / "propeller_spec.json").exists()


def test_the_cross_field_checks_warn_and_suggest():
    v = TS.normalize("propeller", {"application": "drone", "vehicle_mass_kg": 2.0, "rotor_count": 4, "diameter_max_mm": 762,
                                   "design_points": [{"name": "cruise", "rpm": 12000, "airspeed_ms": 10},
                                                     {"name": "climb", "thrust_N": 9, "altitude_m": 100, "density_kgm3": 1.1}]})
    got = TS.checks("propeller", v)
    msgs = " | ".join(c["message"] for c in got)
    assert "give a thrust or a shaft power" in msgs
    assert "density is used" in msgs
    assert "airspeed" in msgs                                            # the climb row has none
    tip = [c for c in got if "tip_speed_ms" in c]
    assert tip and tip[0]["tip_speed_ms"] == pytest.approx(3.14159 * 0.762 * 12000 / 60, rel=1e-3)   # 479 m/s > Mach 0.7
    hover = [c for c in got if c["level"] == "info"]
    assert hover and hover[0]["hover_thrust_N"] == pytest.approx(2.0 * 9.80665 / 4, rel=1e-3)
    marine = TS.checks("propeller", {"application": "marine", "fluid": "sea_water", "diameter_max_mm": 200, "tip_speed_max_ms": 30,
                                     "design_points": [{"name": "cruise", "thrust_N": 100, "airspeed_ms": 3, "rpm": 3600}]})
    assert [c["tip_speed_ms"] for c in marine if "tip_speed_ms" in c] == [pytest.approx(37.7, abs=0.1)]


def test_the_edit_rule_is_the_specifications_and_other_types_have_no_such_form(env):
    c, who = env["c"], env["who"]
    who.update(email="eng@example.test", role="engineer")                # a project engineer reads, does not edit
    r = c.get("/api/projects/prop/type-spec", headers=H)
    assert r.status_code == 200 and r.json()["can_edit"] is False
    assert c.put("/api/projects/prop/type-spec", headers=H, json={"fields": GOOD, "revision": 0}).status_code == 403
    who.update(email="admin@example.test", role="admin")
    for pid in ("mot", "ctl"):
        assert c.get(f"/api/projects/{pid}/type-spec", headers=H).status_code == 404
        assert c.put(f"/api/projects/{pid}/type-spec", headers=H, json={"fields": {}, "revision": 0}).status_code == 404


def test_a_stored_value_that_no_longer_fits_the_schema_is_left_out_of_the_read():
    assert TS.stored("propeller", {"application": "rocket", "rotor_count": 4, "gone": 1}) == {"rotor_count": 4}


def test_changes_name_the_rows_added_removed_and_edited():
    a = [{"name": "hover", "thrust_N": 5.0}]
    b = [{"name": "hover", "thrust_N": 6.0}, {"name": "cruise", "thrust_N": 3.0}]
    ch = TS.changes("propeller", {"design_points": a}, {"design_points": b})
    assert ch == [{"field": "design_points", "before": a, "after": b, "rows": {"added": 1, "removed": 0, "edited": 1}}]
