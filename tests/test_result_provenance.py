"""A finished run's numbers are filed only under the machine they were solved on (2026-12-09, review of #1137).

``POST /duty_result``, ``/duty_run`` and ``/duty`` (with a result, from_current false) wrote into a configuration of a LOCKED die while the live machine differed in an optional die
key.  The run's own ``_geoSig`` stamp now says what was solved: it is compared with the destination's die; without a stamp a locked die outside a take needs the live machine to
be the destination.  Throw-away catalogue, real routes (TestClient)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim.api import app
from motor_ai_sim.routes.family import require_catalog_write
from motor_ai_sim.routes.presets import _geo_sig
from tests.test_no_implicit_die import CFG, DIE, GEO, _live, _yaml, cat, fam      # noqa: F401

RESULT = {"efficiency_pct": 91.23}


@pytest.fixture()
def client(cat, monkeypatch):
    app.dependency_overrides[require_catalog_write] = lambda: {"is_admin": True, "user": {"email": "owner@example.com"}}
    yield TestClient(app)
    app.dependency_overrides.clear()


def _unlock(cat):
    import yaml
    d = _yaml(cat / DIE / "die.yaml"); d["locked"] = False
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")


def _body(sig=None, **extra):
    return {"die": DIE, "config": CFG, "duty": "rated", "result": dict(RESULT), **({"geo_sig": sig} if sig else {}), **extra}


def _die_machine_sig(cat):
    return _geo_sig(_yaml(cat / DIE / "die.yaml")["geometry"])


def test_a_result_without_a_stamp_on_a_locked_die_needs_the_live_machine_to_be_the_destination(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO, magnet_flat=1))                    # the live machine has a flat magnet the locked die does not
    before = (cat / DIE / f"{CFG}.yaml").read_bytes()
    r = client.post("/api/family/duty_result", json=_body())
    assert r.status_code == 409 and r.json()["detail"]["code"] == "target_not_live", r.text           # on the base: 200 and the result is filed
    assert (cat / DIE / f"{CFG}.yaml").read_bytes() == before
    _live(monkeypatch, dict(GEO))                                                                     # the live machine IS the destination: saved as before
    assert client.post("/api/family/duty_result", json=_body()).status_code == 200


def test_a_stamp_of_the_destination_machine_is_filed_whatever_is_loaded_now(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO, magnet_flat=1, magnet_height=9.0))
    assert client.post("/api/family/duty_result", json=_body(_die_machine_sig(cat))).status_code == 200


@pytest.mark.parametrize("edit", [{"magnet_flat": 1}, {"magnet_pocket_clearance": 0.04}, {"wire_bore_margin": 0.042}, {"sleeve_thickness": 0.2}, {"magnet_height": 5.5}])
def test_a_stamp_of_another_machine_is_refused_naming_the_keys(client, cat, monkeypatch, edit):
    _live(monkeypatch, dict(GEO))
    before = (cat / DIE / f"{CFG}.yaml").read_bytes()
    r = client.post("/api/family/duty_result", json=_body(_geo_sig({**_yaml(cat / DIE / "die.yaml")["geometry"], **edit})))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "result_machine_mismatch", r.text
    assert next(iter(edit)) in " ".join(r.json()["detail"]["diffs"])
    assert (cat / DIE / f"{CFG}.yaml").read_bytes() == before


def test_the_duty_run_reads_the_stamp_of_its_summary(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO))
    base = {"die": DIE, "config": CFG, "duty": "rated", "drive": "current", "result": dict(RESULT), "allow_unverified": True}
    other = _geo_sig({**_yaml(cat / DIE / "die.yaml")["geometry"], "magnet_flat": 1})
    assert client.post("/api/family/duty_run", json={**base, "summary": {"_geoSig": other}}).status_code == 409
    assert client.post("/api/family/duty_run", json={**base, "summary": {"_geoSig": _die_machine_sig(cat)}}).status_code == 200
    _live(monkeypatch, dict(GEO, magnet_flat=1))
    assert client.post("/api/family/duty_run", json={**base, "summary": {"torque_nm": 1.2}}).status_code == 409      # no stamp, locked, live differs


def test_the_duty_save_that_carries_a_summary_is_checked_but_a_plain_duty_definition_is_not(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO, magnet_flat=1))
    spec = {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0, "from_current": False}
    ok = client.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": spec})
    assert ok.status_code == 200, ok.text                                                                       # an operating point carries no machine claim
    r = client.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {**spec, "summary": {"torque_nm": 1.2}}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "target_not_live", r.text                  # a summary is a claim about the machine, unstamped: needs the live machine
    stamped = {**spec, "summary": {"torque_nm": 1.2, "_geoSig": _geo_sig({**_yaml(cat / DIE / "die.yaml")["geometry"], "magnet_flat": 1})}}
    assert client.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": stamped}).status_code == 409
    own = {**spec, "summary": {"torque_nm": 1.2, "_geoSig": _die_machine_sig(cat)}}
    assert client.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": own}).status_code == 200      # the stamp is the destination's: filed whatever is loaded


def test_an_unlocked_die_and_a_take_keep_what_they_did(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO, magnet_flat=1))
    _unlock(cat)
    assert client.post("/api/family/duty_result", json=_body()).status_code == 200                              # unlocked die, no stamp: unchanged
    import yaml
    d = _yaml(cat / DIE / "die.yaml"); d["locked"] = True
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    from motor_ai_sim import takes
    monkeypatch.setattr(takes, "take_of_request", lambda: {"id": "tk_x", "die": DIE, "config": CFG, "scope": "config", "holder": "a@b"})
    assert client.post("/api/family/duty_result", json=_body()).status_code == 200                              # inside a take: unchanged
