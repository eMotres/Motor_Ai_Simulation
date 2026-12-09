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
    import yaml
    d = _yaml(cat / DIE / "die.yaml")                              # a stored die states the whole stator: a stamp needs it to certify anything
    d["geometry"].update({"tooth2_width": 4.5, "cut_width": 1.2})
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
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


# ── review of #1141 (Astra, head fdb75377) ────────────────────────────────────────────────────────────────────────────────────

def _set_overrides(cat, **ov):
    import yaml
    c = _yaml(cat / DIE / f"{CFG}.yaml")
    c["geometry_overrides"].update(ov)
    (cat / DIE / f"{CFG}.yaml").write_text(yaml.safe_dump(c, sort_keys=False), encoding="utf-8")
    return {**_yaml(cat / DIE / "die.yaml")["geometry"], **c["geometry_overrides"]}


def _routes(client, sig):
    """the three routes with the same stamp: (duty_result, duty_run, duty with a summary)"""
    return (client.post("/api/family/duty_result", json=_body(sig)),
            client.post("/api/family/duty_run", json={"die": DIE, "config": CFG, "duty": "rated", "drive": "current", "result": dict(RESULT), "allow_unverified": True, "summary": {"_geoSig": sig}}),
            client.post("/api/family/duty", json={"die": DIE, "config": CFG, "duty": {"name": "rated", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0,
                                                                                    "from_current": False, "summary": {"torque_nm": 1.2, "_geoSig": sig}}}))


def test_finding_1_a_configuration_with_its_own_wire_override_saves_its_results(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO))
    eff = _set_overrides(cat, wire_width=4.2)                                        # the configuration's own wire: the pocket it builds is 4.5, not the die's 4.3
    for r in _routes(client, _geo_sig(eff)):
        assert r.status_code == 200, r.text                                          # on fdb75377: 409 pocket_width 4.3 -> 4.5 on all three
    for ov in ({"motor_length": 99.0}, {"num_wires_per_slot": 7}, {"wire_height": 0.9}):    # a stamp of ANOTHER stack / turns / wire of the same die is refused (the pre-existing omission)
        r = client.post("/api/family/duty_result", json=_body(_geo_sig({**eff, **ov})))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "result_machine_mismatch" and next(iter(ov)) in " ".join(r.json()["detail"]["diffs"]), (ov, r.text)


@pytest.mark.parametrize("edit", [{"wire_bore_margin": "0"}, {"magnet_flat": True}, {"magnet_pocket_clearance": "0.04"}, {"sleeve_thickness": "0.2"}, {"wire_bore_margin": 0.042}])
def test_finding_2_an_accepted_spelling_is_stamped_as_the_builder_reads_it(client, cat, monkeypatch, edit):
    import yaml
    d = _yaml(cat / DIE / "die.yaml"); d["geometry"].update(edit)
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    _live(monkeypatch, dict(GEO))
    sig = _geo_sig(_yaml(cat / DIE / "die.yaml")["geometry"])
    assert next(iter(edit)) + ":" in sig                                             # the writer no longer drops it
    assert client.post("/api/family/duty_result", json=_body(sig)).status_code == 200


def test_finding_2_an_older_stamp_that_lacks_a_key_is_not_stated_not_another_machine(client, cat, monkeypatch):
    import yaml
    d = _yaml(cat / DIE / "die.yaml"); d["geometry"].update({"wire_bore_margin": 0.042, "magnet_flat": 1})
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    _live(monkeypatch, dict(GEO))
    old = _geo_sig({k: v for k, v in d["geometry"].items() if k not in ("wire_bore_margin", "magnet_flat")})       # a stamp from before those keys existed
    assert client.post("/api/family/duty_result", json=_body(old)).status_code == 200


@pytest.mark.parametrize("sig", ["x:1", "magnet_height:4", "stator_diameter:80|core_thickness:3|slot_height:9|tooth_width:4|tooth2_width:4.5|cut_width:1.2|air_gap:0.6|magnet_height:nan"])
def test_finding_3_an_insufficient_or_non_finite_stamp_certifies_nothing(client, cat, monkeypatch, sig):
    _live(monkeypatch, dict(GEO, magnet_height=99.0))                                # destination 4, live 99
    before = (cat / DIE / f"{CFG}.yaml").read_bytes()
    for r in _routes(client, sig):
        assert r.status_code == 409 and r.json()["detail"]["code"] == "target_not_live", r.text      # falls to the no-stamp rule (locked die, live differs)
    assert (cat / DIE / f"{CFG}.yaml").read_bytes() == before
    _live(monkeypatch, dict(GEO))                                                    # and with the live machine being the destination the no-stamp rule passes
    assert client.post("/api/family/duty_result", json=_body(sig)).status_code == 200


def test_finding_4_allow_move_does_not_switch_the_provenance_check_off(client, cat, monkeypatch):
    _live(monkeypatch, dict(GEO))
    other = _geo_sig({**_yaml(cat / DIE / "die.yaml")["geometry"], "magnet_height": 99.0})
    spec = {"name": "rated", "mode": "motor", "current_arms": 30.0, "rpm": 3000.0, "gamma_deg": 0.0, "from_current": False, "result": dict(RESULT), "summary": {"_geoSig": other}}
    before = (cat / DIE / f"{CFG}.yaml").read_bytes()
    for mv in (False, True):
        r = client.post("/api/family/duty", json={"die": DIE, "config": CFG, "allow_move": mv, "duty": spec})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "result_machine_mismatch", (mv, r.text)         # on fdb75377: 200 with allow_move true
    assert (cat / DIE / f"{CFG}.yaml").read_bytes() == before
    own = {**spec, "summary": {"_geoSig": _die_machine_sig(cat)}}
    assert client.post("/api/family/duty", json={"die": DIE, "config": CFG, "allow_move": True, "duty": own}).status_code == 200


def test_finding_5_an_uncomparable_destination_is_a_refusal_with_its_own_code(client, cat, monkeypatch):
    import yaml
    _live(monkeypatch, dict(GEO))
    good = _die_machine_sig(cat)
    d = _yaml(cat / DIE / "die.yaml"); d["geometry"]["air_gap"] = 10 ** 400
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    r = client.post("/api/family/duty_result", json=_body(good))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "result_provenance_unreadable", r.text         # on fdb75377: 200
    d = _yaml(cat / DIE / "die.yaml"); d["geometry"] = ["bad"]
    (cat / DIE / "die.yaml").write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    r = client.post("/api/family/duty_result", json=_body(good))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "result_provenance_unreadable", r.text
