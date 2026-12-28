"""``/api/thermal/field`` — the persistent "don't recompute" layer.

Owner, 2026-09-22: a repeat launch of the same solve parameters must load the
stored answer, not solve again, and a "Recompute" (``fresh=true``) must
always solve. Mirrors ``tests/test_mechanical_history.py`` — the solver
(``solve_thermal_field``) is monkeypatched out so these stay fast and
physics-free; the real solve is proven elsewhere (``tests/test_thermal_routes.py``).
"""
from __future__ import annotations

import pytest
import json
from copy import deepcopy
from collections import OrderedDict


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from motor_ai_sim.api import app
    return TestClient(app)


def _fake_solve(*args, **kwargs):
    _fake_solve.calls += 1
    _fake_solve.kwargs = deepcopy(kwargs)
    ambient = kwargs.get("ambient_temp", 25.0)
    return {
        "ok": True, "T_max": float(ambient) + 80.0, "T_min": float(ambient) + 5.0,
        "geometry_fingerprint": "fake-fp", "cached": False,
        "n_triangles": 10, "n_vertices": 10, "vertices": [], "triangles": [],
        "domain_per_tri": [], "temperature_per_node": [], "cooling": {},
        "provenance": deepcopy(_fake_solve.provenance),
        **({"added_heat": deepcopy(kwargs["added_heat"])} if kwargs.get("added_heat") else {}),
    }


@pytest.fixture(autouse=True)
def _patch_solver(monkeypatch, tmp_path):
    from motor_ai_sim.routes import thermal as th

    from tests.thermal_identity_stub import patch_identity_context
    from motor_ai_sim import run_history, duty_results
    from motor_ai_sim.routes import simulation
    identity = patch_identity_context(monkeypatch, fingerprint="fake-fp")
    real_capture = identity.capture

    def capture(**kwargs):
        result = real_capture(**kwargs)
        _fake_solve.provenance = deepcopy(result)
        return result

    def history_dir(self):
        path = tmp_path / self.kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setattr(identity, "capture", capture)
    monkeypatch.setattr(run_history.RunHistory, "_dir", history_dir)
    monkeypatch.setattr(run_history, "code_version", lambda: "1234567890abcdef")
    monkeypatch.setattr(simulation, "_config_physics_fingerprint", lambda **kw: "test-physics")
    monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: {"assignment": {}, "P_bearings_W": 0.0})
    monkeypatch.setattr(duty_results, "active_context", lambda: None)
    monkeypatch.setattr(th, "_persist_last", lambda: None)
    monkeypatch.setattr(th, "_COUPLED_CACHE", OrderedDict())
    _fake_solve.calls = 0
    _fake_solve.provenance = None
    _fake_solve.kwargs = {}
    monkeypatch.setattr(th, "solve_thermal_field", _fake_solve, raising=True)
    monkeypatch.setattr(th, "_FIELD_CACHE", {}, raising=True)
    monkeypatch.setattr(th, "_LAST", {}, raising=True)
    monkeypatch.setattr(th, "_LAST_LOADED", True, raising=True)
    monkeypatch.setattr(th, "_last_store_path",
                        lambda: str(tmp_path / "last.pkl"))
    # The latest Electromagnetic run the route adopts (2026-09-30) — faked
    # like the solve, since there is no real run behind a fake solve.
    from tests.em_run_stub import patch_latest_em_run
    patch_latest_em_run(monkeypatch)
    yield


def _params(ambient: float) -> dict:
    return {"ambient_temp": ambient, "mesh_size_mm": 3.0, "min_size_mm": 0.5}


def test_first_call_solves_and_stores_history(client):
    r = client.get("/api/thermal/field", params=_params(25.01))
    assert r.status_code == 200, r.text[:600]
    out = r.json()
    assert _fake_solve.calls == 1
    assert not out.get("served_from_history")
    assert out["history_key"]


def test_identical_repeat_loads_from_history_without_solving(client):
    p = _params(25.02)
    first = client.get("/api/thermal/field", params=p).json()
    assert _fake_solve.calls == 1

    from motor_ai_sim.routes import thermal as th
    th._FIELD_CACHE.clear()

    again = client.get("/api/thermal/field", params=p).json()
    assert _fake_solve.calls == 1, "a repeat of an identical request re-solved"
    assert again["served_from_history"] is True
    assert again["computed_at"]
    assert again["history_key"] == first["history_key"]
    assert again["T_max"] == first["T_max"]


def test_fresh_true_always_solves(client):
    p = _params(25.03)
    client.get("/api/thermal/field", params=p)
    from motor_ai_sim.routes import thermal as th
    th._FIELD_CACHE.clear()
    assert _fake_solve.calls == 1

    out = client.get("/api/thermal/field", params={**p, "fresh": True}).json()
    assert _fake_solve.calls == 2, "fresh=true must ignore the stored history"
    assert not out.get("served_from_history")


def test_a_changed_field_solves_again(client):
    p = _params(25.04)
    client.get("/api/thermal/field", params=p)
    from motor_ai_sim.routes import thermal as th
    th._FIELD_CACHE.clear()
    assert _fake_solve.calls == 1

    client.get("/api/thermal/field", params={**p, "h_conv": 25.0})
    assert _fake_solve.calls == 2


def test_a_map_is_of_the_bearings_it_was_solved_with(client, monkeypatch):
    """Another pair, or other holder data, is another map: it used to be served
    the old one back, because the key held nothing of the bearing block."""
    from motor_ai_sim.routes import thermal as th

    block = {"A": {"card": "61814-2RS1"}, "B": {"card": "61814-2RS1"}}
    monkeypatch.setattr(th, "_resolve_mech_losses", lambda *a, **k: {
        "assignment": block, "P_bearings_W": 6.0})
    p = {**_params(25.06), "rpm": 3000.0}
    client.get("/api/thermal/field", params=p)
    client.get("/api/thermal/field", params=p)
    assert _fake_solve.calls == 1                            # the same machine: loaded
    block = {**block, "B": {"card": "61815-2RS1"}}
    client.get("/api/thermal/field", params=p)
    assert _fake_solve.calls == 2, "another bearing was served the old map"
    block = {**block, "thermal_path": {"A": {"holder": {"film_area_mm2": 9000}}}}
    client.get("/api/thermal/field", params=p)
    assert _fake_solve.calls == 3, "other holder data were served the old map"


def test_history_list_endpoint_shows_the_newest_entry(client):
    r = client.get("/api/thermal/field", params=_params(25.05))
    key = r.json()["history_key"]

    out = client.get("/api/history", params={"kind": "thermal.field"})
    assert out.status_code == 200, out.text[:400]
    rows = out.json()["kinds"]["thermal.field"]
    assert any(row["key"] == key for row in rows)


def _heat_params(name="stored label", watts=2.0, into="housing"):
    return {**_params(40.0), "cooling_mode": "robotics", "heat_path": "housing", "added_heat": json.dumps([
        {"name": name, "W": watts, "into": into}])}


def test_rename_reuses_the_answer_and_keeps_its_original_stored_labels(client):
    from motor_ai_sim.routes import thermal as th

    response = client.get("/api/thermal/field", params=_heat_params())
    assert response.status_code == 200, response.text
    first = response.json()
    stored = th._THERMAL_FIELD_HISTORY.get(first["history_key"])
    before_payload = deepcopy(stored["payload"])
    before_params = deepcopy(stored["entry"]["params"])
    computed_at = stored["entry"]["computed_at"]
    again = client.get("/api/thermal/field", params=_heat_params(name="new label"))
    assert again.status_code == 200, again.text
    answer = again.json()
    assert _fake_solve.calls == 1 and answer["served_from_history"] is True
    assert answer["history_key"] == first["history_key"]
    assert answer["computed_at"] == computed_at
    assert answer["added_heat"][0]["name"] == "stored label"
    stored_after = th._THERMAL_FIELD_HISTORY.get(first["history_key"])
    assert stored_after["payload"] == before_payload
    assert stored_after["entry"]["params"] == before_params
    assert th._LAST["field"]["params"]["added_heat"][0]["name"] == "stored label"


@pytest.mark.parametrize("over", [
    {"watts": 2.000000001}, {"into": "shaft"},
])
def test_a_physical_source_change_never_reuses_the_old_answer(client, over):
    first = client.get("/api/thermal/field", params=_heat_params()).json()
    response = client.get("/api/thermal/field", params=_heat_params(**over))
    assert response.status_code == 200, response.text
    assert _fake_solve.calls == 2
    assert response.json()["history_key"] != first["history_key"]


def test_field_get_preserves_array_names_and_arm_boundary(client):
    response = client.get("/api/thermal/field", params={**_heat_params(),
        "arm_g_w_per_k": 0.125, "arm_temp_c": 0.0})
    assert response.status_code == 200, response.text
    assert _fake_solve.kwargs["added_heat"] == [
        {"name": "stored label", "W": 2.0, "into": "housing"}]
    assert _fake_solve.kwargs["arm_g_w_per_k"] == 0.125
    assert _fake_solve.kwargs["arm_temp_c"] == 0.0


def test_a_history_entry_without_provenance_cannot_supply_temperatures(client):
    from motor_ai_sim.routes import thermal as th

    response = client.get("/api/thermal/field", params=_heat_params())
    assert response.status_code == 200, response.text
    key = response.json()["history_key"]
    original_get = th._THERMAL_FIELD_HISTORY.get

    def old_entry(request_key):
        found = original_get(request_key)
        if found is not None:
            found = deepcopy(found)
            found["entry"].pop("provenance", None)
            found["payload"].pop("provenance", None)
        return found

    # Return an old record without modifying the saved bytes or the source
    # result. The request must not accept its temperatures as current.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(th._THERMAL_FIELD_HISTORY, "get", old_entry)
        again = client.get("/api/thermal/field", params=_heat_params())
    assert again.status_code == 200, again.text
    assert _fake_solve.calls == 2
    assert not again.json().get("served_from_history")
    assert again.json()["history_key"] == key


def test_coupled_get_forwards_sources_and_rename_keeps_the_cached_label(client, monkeypatch):
    from motor_ai_sim.routes import thermal as th

    def fake_coupled(**kwargs):
        return {"ok": True, "field": _fake_solve(**kwargs),
                "geometry_fingerprint": "fake-fp", "converged": True}

    monkeypatch.setattr(th, "solve_coupled", fake_coupled)
    params = {**_heat_params(), "arm_g_w_per_k": 0.2, "arm_temp_c": 15.0}
    first = client.get("/api/thermal/coupled", params=params)
    assert first.status_code == 200, first.text
    assert _fake_solve.kwargs["added_heat"][0]["W"] == 2.0
    assert _fake_solve.kwargs["arm_temp_c"] == 15.0
    params["added_heat"] = _heat_params(name="renamed")["added_heat"]
    again = client.get("/api/thermal/coupled", params=params)
    assert again.status_code == 200, again.text
    assert _fake_solve.calls == 1 and again.json()["cached"] is True
    assert again.json()["field"]["added_heat"][0]["name"] == "stored label"
