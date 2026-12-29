"""Synthetic integration checks for the stored CAD profile guard.

No catalogue or production model is loaded by these fixtures.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from motor_ai_sim import agent_actions, agent_keys, users
from motor_ai_sim.development import profile_unlock
from motor_ai_sim.routes import cad_editor as CE
from tests.test_cad_editor import gated  # noqa: F401 - pytest fixture
from tests.test_project_cad import client, call, new, save, ticket  # noqa: F401 - pytest fixture
from tests.test_project_cad_assembly import assembly_client  # noqa: F401 - pytest fixture


def motor(value, **more):
    return json.dumps({"params": [{"name": "stator_diameter", "expr": value, "unit": "mm", "model": False}],
                       "features": [{"type": "plate"}], **more})


def motor_with_stack(sheet=40, gap="0.25 mm", stack="20 mm", rows=None):
    doc = json.loads(motor(sheet))
    doc["params"].extend([
        {"name": "air_gap", "expr": gap, "unit": "mm", "model": False},
        {"name": "motor_length", "expr": stack, "unit": "mm", "model": False},
    ])
    doc["configs"] = {"columns": [{"param": "motor_length"}],
                      "rows": [{"name": name, "cells": [value]} for name, value in (rows or [("local_only", stack)])]}
    return json.dumps(doc)


def _bind_die(model_path, die="synthetic_die"):
    path = model_path / "model.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update({"die": die, "config": "L20"})
    path.write_text(json.dumps(record), encoding="utf-8")


def _set_first(model_path, text):
    import hashlib
    source = model_path / "v0001.sc"
    source.write_text(text, encoding="utf-8")
    note_path = source.with_suffix(".meta.json")
    note = json.loads(note_path.read_text(encoding="utf-8")) if note_path.exists() else {}
    note["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    note_path.write_text(json.dumps(note), encoding="utf-8")


def _catalogue(monkeypatch, **geometry):
    monkeypatch.setattr(CE, "_profile_catalogue", lambda _model, config_name=None: ({"geometry": geometry}, None))
    CE._differs_seen.clear()


def _listed(client, headers, route="/api/cad-editor/models/synthetic"):
    return {v["number"]: v.get("profile_differs") for v in client.get(route + "/history", headers=headers).json()["versions"]}


def test_admin_unlock_agent_stores_and_names_both(gated, monkeypatch):
    """An issuer unlocks once; an authorized agent consumes it and is audited."""
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    _catalogue(monkeypatch, stator_diameter=40)
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                      json={"die": "d", "reason": "Profile review"}).status_code == 200
    saved = client.put(route, headers=who["agent"],
                       json={"based_on": "v0001.sc", "text": motor(41), "note": "agent change",
                             "session": "worker-1"})
    assert saved.status_code == 200, saved.text
    note = CE._meta(model / "v0002.sc")["profile_unlock"]
    assert note["who"] == "owner@example.test"
    assert note["stored_by"] == "agent1@example.test" and note["stored_by_agent"] is True
    assert note["stored_as"] == "worker-1 (agent1@example.test)"
    audit = json.loads((model / "profile_audit.json").read_text(encoding="utf-8"))[-1]
    assert audit["who"] == "owner@example.test" and audit["stored_by"] == "agent1@example.test"


def test_other_sketches_with_equal_values_are_no_catalogue_difference(gated, monkeypatch):
    client, model, who = gated
    _catalogue(monkeypatch, stator_diameter=40)
    outline = lambda points: [{"name": "StatorSketch", "points": points}]
    (model / "v0001.sc").write_text(motor(40, sketches=outline([[0, 1], [1, 0]])), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    other = motor(40, sketches=outline([[1, 0], [0, 1]]))
    assert client.put(route, headers=who["owner"], json={"based_on": "v0001.sc", "text": other}).status_code == 409   # the lock itself is as before
    assert client.post(route + "/profile-unlock", headers=who["owner"], json={"die": "d", "reason": "Review"}).status_code == 200
    saved = client.put(route, headers=who["owner"], json={"based_on": "v0001.sc", "text": other})
    assert saved.status_code == 200, saved.text
    status = client.get(route + "/profile", headers=who["owner"]).json()
    assert status["structural_differs"] is True and status["since_first"]
    assert status["differs"] is False and status["differences"] == []
    meta = CE._meta(model / "v0002.sc")
    assert meta["profile_differs_from_catalogue"] is False and meta["profile_since_first"] == status["since_first"]
    assert _listed(client, who["owner"])[2] is False


def test_one_other_value_is_marked_with_its_name(gated, monkeypatch):
    client, model, who = gated
    _catalogue(monkeypatch, stator_diameter=40, air_gap=0.25)
    (model / "v0001.sc").write_text(motor_with_stack(gap="0.30 mm"), encoding="utf-8")
    status = client.get("/api/cad-editor/models/synthetic/profile", headers=who["owner"]).json()
    assert status["differs"] is True
    assert [(d["name"], d["model"], d["catalogue"]) for d in status["differences"]] == [("air_gap", 0.30, 0.25)]


def test_a_formula_that_cannot_be_worked_out_is_no_difference(gated, monkeypatch):
    client, model, who = gated
    _catalogue(monkeypatch, stator_diameter=40)
    (model / "v0001.sc").write_text(motor("sqrt(1600)"), encoding="utf-8")
    status = client.get("/api/cad-editor/models/synthetic/profile", headers=who["owner"]).json()
    assert status["differs"] is False
    assert any("stator_diameter" in w for w in status["warnings"])


def test_without_a_catalogue_record_there_is_no_mark(client):
    mid = new(client, text=motor(40))
    folder = client.models / mid
    first = json.loads((folder / "v0001.meta.json").read_text(encoding="utf-8"))
    (folder / "v0002.sc").write_text(motor(41, sketches=[{"name": "StatorSketch", "points": [[0, 1]]}]), encoding="utf-8")
    note = {**first, "based_on": "v0001.sc", "profile_differs_from_catalogue": True}
    del note["sha256"]
    (folder / "v0002.meta.json").write_text(json.dumps(note), encoding="utf-8")          # stored before the repair
    before = (folder / "v0002.meta.json").read_bytes()
    row = next(r for r in call(client, "admin", "GET").json()["models"] if r["id"] == mid)
    assert row["profile_differs"] is False
    status = client.get("/api/cad-editor/models/" + mid + "/profile", headers={"Authorization": "Bearer admin"}).json()
    assert status["locked"] is True and status["differs"] is False and status["structural_differs"] is True
    assert (folder / "v0002.meta.json").read_bytes() == before


def test_an_old_mark_is_looked_at_again_when_it_is_read(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    (model / "v0001.meta.json").write_text(json.dumps({"profile_differs_from_catalogue": True}), encoding="utf-8")
    _catalogue(monkeypatch, stator_diameter=40)
    assert _listed(client, who["owner"])[1] is False
    _catalogue(monkeypatch, stator_diameter=39)
    assert _listed(client, who["owner"])[1] is True


def test_project_page_compares_evaluated_numbers_and_keeps_board_free(client):
    motor_id = new(client, text=motor(40))
    same = save(client, motor_id, 1, motor("40.0 mm"))
    assert same.status_code == 200, same.text
    changed = save(client, motor_id, 2, motor(41))
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "profile_locked"
    assert "stator_diameter" in changed.json()["detail"]["message"]
    assert sorted(p.name for p in (client.models / motor_id).glob("v????.sc")) == ["v0001.sc", "v0002.sc"]
    board_id = new(client, title="Board")
    from tests.test_project_cad import plate
    assert save(client, board_id, 1, plate(8)).status_code == 200
    board_row = next(row for row in call(client, "admin", "GET").json()["models"] if row["id"] == board_id)
    assert "profile_differs" not in board_row
    board_profile = client.get("/api/cad-editor/models/" + board_id + "/profile",
                               headers={"Authorization": "Bearer admin"})
    assert board_profile.status_code == 200 and board_profile.json()["locked"] is False


def test_bridge_put_and_return_both_refuse_profile_change(client):
    mid = new(client, text=motor(40))
    _bind_die(client.models / mid)
    route = "/api/cad-editor/models/" + mid
    headers = {"Authorization": "Bearer admin"}
    put = client.put(route, headers=headers, json={"based_on": "v0001.sc", "text": motor(42), "note": "edit"})
    assert put.status_code == 409 and put.json()["detail"]["code"] == "profile_locked"
    # A formerly authorized version can be returned only after another unlock.
    path = client.models / mid
    (path / "v0002.sc").write_text(motor(42), encoding="utf-8")
    import hashlib
    (path / "v0002.meta.json").write_text(json.dumps({"format": "json", "sha256": hashlib.sha256(motor(42).encode()).hexdigest()}), encoding="utf-8")
    returned = client.post(route + "/return", headers=headers,
                           json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert returned.status_code == 409 and returned.json()["detail"]["code"] == "profile_locked"
    assert not (path / "v0003.sc").exists()


def test_solidcraft_configuration_row_is_locked(gated):
    client, model, who = gated
    def table(value):
        return json.dumps({"configs": {"columns": [{"param": "stator_diameter"}],
                                       "rows": [{"name": "c", "cells": [value]}]},
                           "features": [{"kind": "synthetic", "value": 1}], "timeline": []})
    (model / "v0001.sc").write_text(table("40 mm"), encoding="utf-8")
    refused = client.put("/api/cad-editor/models/synthetic", headers=who["owner"],
                         json={"based_on": "v0001.sc", "text": table("41 mm")})
    assert refused.status_code == 409
    assert "config:c:stator_diameter" in refused.json()["detail"]["message"]


def test_unlock_exact_name_one_version_expiry_and_audit(gated, monkeypatch):
    client, model, who = gated
    _catalogue(monkeypatch, stator_diameter=40)
    route = "/api/cad-editor/models/synthetic"
    bad = client.post(route + "/profile-unlock", headers=who["owner"],
                      json={"die": "wrong", "reason": "Profile review"})
    assert bad.status_code == 422
    granted = client.post(route + "/profile-unlock", headers=who["owner"],
                          json={"die": "d", "reason": "Profile review"})
    assert granted.status_code == 200, granted.text
    assert granted.json()["expires_in"] == 900
    first = client.put(route, headers=who["owner"], json={"based_on": "v0001.sc", "text": motor(41)})
    assert first.status_code == 200, first.text
    meta = CE._meta(model / "v0002.sc")
    assert meta["profile_unlock"]["reason"] == "Profile review"
    assert meta["profile_unlock"]["who"] == "owner@example.test"
    assert meta["profile_differs_from_catalogue"] is True
    status = client.get(route + "/profile?version=v0002.sc", headers=who["owner"])
    assert status.status_code == 200 and status.json()["differs"] is True
    audit = json.loads((model / "profile_audit.json").read_text(encoding="utf-8"))
    assert audit[-1]["values"][0]["key"] == "stator_diameter"
    again = client.put(route, headers=who["owner"], json={"based_on": "v0002.sc", "text": motor(42)})
    assert again.status_code == 409
    unchanged = client.put(route, headers=who["owner"], json={"based_on": "v0002.sc", "text": motor(41)})
    assert unchanged.status_code == 200
    assert CE._meta(model / "v0003.sc")["profile_differs_from_catalogue"] is True
    assert client.get(route + "/profile?version=v0003.sc", headers=who["owner"]).json()["differs"] is True
    next_grant = client.post(route + "/profile-unlock", headers=who["owner"],
                             json={"die": "d", "reason": "Second review"})
    assert next_grant.status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "time", SimpleNamespace(time=lambda: next_grant.json()["expires_at"]))
        expired = client.put(route, headers=who["owner"], json={"based_on": "v0003.sc", "text": motor(42)})
    assert expired.status_code == 409
    assert not (model / "v0004.sc").exists()


def test_catalogue_agreement_clears_the_mark(gated, monkeypatch):
    client, model, who = gated
    _catalogue(monkeypatch, stator_diameter=40)
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    assert client.put(route, headers=who["owner"],
                      json={"based_on": "v0001.sc", "text": motor(41)}).status_code == 200
    assert CE._meta(model / "v0002.sc")["profile_differs_from_catalogue"] is True
    monkeypatch.setattr(CE, "_profile_catalogue", lambda _model, config_name=None:
                        ({"geometry": {"stator_diameter": 41}}, None))
    saved = client.put(route, headers=who["owner"],
                       json={"based_on": "v0002.sc", "text": motor(41)})
    assert saved.status_code == 200, saved.text
    assert CE._meta(model / "v0003.sc")["profile_differs_from_catalogue"] is False


def test_audit_failure_refuses_publication_and_keeps_grant(gated, monkeypatch):
    client, model, who = gated
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    grant_file = model / ".profile-unlock.json"
    original_grant = grant_file.read_bytes()
    def broken_audit(*_args, **_kwargs):
        raise OSError("audit unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(CE, "_profile_audit", broken_audit)
        refused = client.put(route, headers=who["owner"],
                             json={"based_on": "v0001.sc", "text": motor(41)})
    assert refused.status_code == 503
    assert not (model / "v0002.sc").exists()
    assert grant_file.read_bytes() == original_grant
    from motor_ai_sim import auth
    owner = auth.resolve_user(who["owner"]["Authorization"])
    grant = profile_unlock.current(model, owner, "d", "v0001.sc")
    assert grant and not grant["used"]
    saved = client.put(route, headers=who["owner"],
                       json={"based_on": "v0001.sc", "text": motor(41)})
    assert saved.status_code == 200, saved.text
    assert profile_unlock.current(model, owner, "d", "v0001.sc") is None
    assert json.loads(grant_file.read_text(encoding="utf-8"))["used"] is True


def test_agent_admin_and_delegated_admin_cannot_unlock(gated):
    client, model, who = gated
    users.create_agent_user("admin-agent@example.test", role="engineer")
    assert not profile_unlock.person_admin({"email": "admin-agent@example.test", "role": "admin"})
    admin_key = agent_keys.create_key("admin-agent@example.test", "admin test", scopes=["web_api"])[0]
    admin_agent = client.post("/api/cad-editor/models/synthetic/profile-unlock",
                              headers={"Authorization": "Bearer " + admin_key},
                              json={"die": "d", "reason": "agent"})
    assert admin_agent.status_code in (401, 403)
    with agent_actions.use_principal(object()):
        assert not profile_unlock.person_admin({"email": "owner@example.test", "role": "admin"})
    assert client.post("/api/cad-editor/models/synthetic/profile-unlock", headers=who["agent"],
                       json={"die": "d", "reason": "agent"}).status_code == 403


def test_missing_die_uses_exact_model_title_and_grant_kind(gated):
    client, model, who = gated
    model_json = model / "model.json"
    record = json.loads(model_json.read_text(encoding="utf-8"))
    record.pop("die")
    model_json.write_text(json.dumps(record), encoding="utf-8")
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    status = client.get(route + "/profile", headers=who["owner"])
    assert status.status_code == 200
    assert status.json()["locked"] is True
    assert status.json()["can_unlock"] is True
    assert status.json()["unlock_name_kind"] == "model"
    assert status.json()["unlock_name"] == "Synthetic"
    wrong = client.post(route + "/profile-unlock", headers=who["owner"],
                        json={"unlock_name": "synthetic", "reason": "Review"})
    assert wrong.status_code == 422
    granted = client.post(route + "/profile-unlock", headers=who["owner"],
                          json={"unlock_name": "Synthetic", "reason": "Review"})
    assert granted.status_code == 200, granted.text
    assert profile_unlock.current(model, users.get_user("owner@example.test"), "Synthetic",
                                  "v0001.sc", "die") is None
    saved = client.put(route, headers=who["owner"],
                       json={"based_on": "v0001.sc", "text": motor(41)})
    assert saved.status_code == 200, saved.text
    assert "die" not in CE._meta(model / "v0002.sc")["profile_unlock"]


def test_die_without_catalogue_configuration_is_informational(gated, monkeypatch, tmp_path):
    from motor_ai_sim import workspace
    client, model, who = gated
    record_path = model / "model.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record.pop("config")
    record_path.write_text(json.dumps(record), encoding="utf-8")
    (model / "v0001.sc").write_text(motor_with_stack(), encoding="utf-8")
    die_dir = tmp_path / "generic_die"
    die_dir.mkdir()
    (die_dir / "die.yaml").write_text("geometry:\n  stator_diameter: 40\n  air_gap: 0.25\n  motor_length: 99\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "resolve_die_dir", lambda _die: die_dir)
    monkeypatch.setattr(workspace, "resolve_config_file", lambda _die, _config: None)
    route = "/api/cad-editor/models/synthetic"
    status = client.get(route + "/profile", headers=who["owner"])
    assert status.status_code == 200, status.text
    assert status.json()["no_catalogue_config"] is True
    assert status.json()["differs"] is False
    assert not any("No configuration in the catalogue" in item for item in status.json()["warnings"])
    record["config"] = "local_only"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    local_config_status = client.get(route + "/profile", headers=who["owner"])
    assert local_config_status.status_code == 200
    assert local_config_status.json()["no_catalogue_config"] is True
    assert local_config_status.json()["differs"] is False
    drift = CE._profile_status(record, CE.profile_lock.parse_design(motor_with_stack(gap="0.30 mm").encode("utf-8")), model)
    assert {d["name"]: (d["model"], d["catalogue"]) for d in drift["differences"]}["air_gap"] == (0.30, 0.25)
    assert not any(d["name"] == "motor_length" for d in drift["differences"])
    gap_drift = client.put(route, headers=who["owner"],
                           json={"based_on": "v0001.sc", "text": motor_with_stack(gap="0.30 mm")})
    assert gap_drift.status_code == 409
    assert "air_gap" in gap_drift.text
    stack_change = client.put(route, headers=who["owner"],
                              json={"based_on": "v0001.sc", "text": motor_with_stack(stack="21 mm", rows=[("local_only", "21 mm")])})
    assert stack_change.status_code == 409
    assert "motor_length" in stack_change.text
    changed = client.put(route, headers=who["owner"],
                         json={"based_on": "v0001.sc", "text": motor(41)})
    assert changed.status_code == 409


def test_missing_local_configuration_does_not_hide_known_stack_drift(gated, monkeypatch, tmp_path):
    from motor_ai_sim import workspace
    client, model, who = gated
    record_path = model / "model.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["config"] = "local_only"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    (model / "v0001.sc").write_text(motor_with_stack(rows=[("local_only", "20 mm"), ("known", "31 mm")]), encoding="utf-8")
    die_dir = tmp_path / "generic_die"
    die_dir.mkdir()
    (die_dir / "die.yaml").write_text("geometry:\n  stator_diameter: 40\n  air_gap: 0.25\n", encoding="utf-8")
    config_file = die_dir / "known.yaml"
    config_file.write_text("geometry_overrides:\n  motor_length: 30\n", encoding="utf-8")
    monkeypatch.setattr(workspace, "resolve_die_dir", lambda _die: die_dir)
    monkeypatch.setattr(workspace, "resolve_config_file", lambda _die, name: config_file if name == "known" else None)
    status = client.get("/api/cad-editor/models/synthetic/profile", headers=who["owner"])
    assert status.status_code == 200, status.text
    assert status.json()["no_catalogue_config"] is True
    assert status.json()["differs"] is True
    differences = {row["name"]: row for row in status.json()["differences"]}
    assert differences["config:known:motor_length"]["model"] == 31
    assert differences["config:known:motor_length"]["catalogue"] == 30
    assert "config:local_only:motor_length" not in differences


def test_agent_new_establishes_a_baseline_then_put_is_locked(gated):
    client, _model, who = gated
    created = client.post("/api/cad-editor/projects/example-project/models", headers=who["agent"],
                          json={"title": "Synthetic motor", "text": motor(40), "note": "first version"})
    assert created.status_code == 200, created.text
    mid = created.json()["id"]
    changed = client.put("/api/cad-editor/models/" + mid, headers=who["agent"],
                         json={"based_on": "v0001.sc", "text": motor(41), "note": "change"})
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "profile_locked"


def test_adoption_refuses_changed_profile_history(client):
    source = CE._models() / "synthetic_source"
    source.mkdir(parents=True)
    (source / "model.json").write_text(json.dumps({"id": "synthetic_source", "title": "Motor",
                                                    "die": "synthetic_die", "config": "L20"}), encoding="utf-8")
    (source / "v0001.sc").write_text(motor(40), encoding="utf-8")
    (source / "v0002.sc").write_text(motor(41), encoding="utf-8")
    result = call(client, "admin", "POST", "/adopt", json={"entry": "synthetic_source"})
    assert result.status_code == 409
    assert not json.loads((source / "model.json").read_text(encoding="utf-8")).get("moved_to")


def test_unregistered_model_uses_its_previous_version_as_profile_baseline(tmp_path):
    model = tmp_path / "unregistered"
    model.mkdir()
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    unchanged = CE._save_locked(model, "v0001.sc", CE._check_design(motor("40.0 mm")))
    assert unchanged["version"] == "v0002.sc"
    assert not (model / "model.json").exists()
    from fastapi import HTTPException
    import pytest
    with pytest.raises(HTTPException) as error:
        CE._save_locked(model, "v0002.sc", CE._check_design(motor(41)))
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "profile_locked"
    assert not (model / "v0003.sc").exists()


def test_corrupt_adjacent_model_metadata_refuses_save(tmp_path):
    from fastapi import HTTPException
    import pytest
    model = tmp_path / "damaged"
    model.mkdir()
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    model_file = model / "model.json"
    for bad in ("{", "[]", json.dumps({"id": "another", "title": "Motor"})):
        model_file.write_text(bad, encoding="utf-8")
        with pytest.raises(HTTPException) as error:
            CE._save_locked(model, "v0001.sc", CE._check_design(motor(40)))
        assert error.value.status_code == 409
        assert not (model / "v0002.sc").exists()


def test_unreadable_base_refuses_page_and_assembly_pins(assembly_client):
    from tests.test_project_cad_assembly import call as assembly_call, new as assembly_new
    mid = assembly_new(assembly_client)
    path = assembly_client.models / mid
    _bind_die(path)
    (path / "v0001.sc").write_bytes(b"not a stored design")
    import hashlib
    meta_path = path / "v0001.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["sha256"] = hashlib.sha256(b"not a stored design").hexdigest()
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    write_ticket = assembly_call(assembly_client, "admin", "POST", f"/{mid}/right", json={}).json()["ticket"]
    page = assembly_call(assembly_client, "admin", "PUT", f"/{mid}",
                         json={"ticket": write_ticket, "based_on": 1, "text": motor(40)})
    assert page.status_code == 409 and "base version" in page.text.lower()
    pins = assembly_call(assembly_client, "admin", "PUT", f"/{mid}/parts",
                         json={"ticket": write_ticket, "based_on": 1, "parts": []})
    assert pins.status_code == 409 and "base version" in pins.text.lower()
    assert not (path / "v0002.sc").exists()


def test_agent_grant_scope_and_one_use(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    grant = client.post(route + "/profile-unlock", headers=who["owner"],
                        json={"die": "d", "reason": "Review"})
    assert grant.status_code == 200
    assert client.get(route + "/profile", headers=who["agent"]).json()["unlock_expires_at"] == grant.json()["expires_at"]
    assert profile_unlock.current(model, {"email": "agent1@example.test", "agent": True}, "other", "v0001.sc") is None
    assert profile_unlock.current(model, {"email": "agent1@example.test", "agent": True}, "d", "v0002.sc") is None
    assert profile_unlock.current(model, {"email": "agent1@example.test", "agent": True}, "d", "v0001.sc", "model") is None
    first = client.put(route, headers=who["agent"], json={"based_on": "v0001.sc", "text": motor(40), "note": "same"})
    assert first.status_code == 200, first.text
    # Nothing locked was changed: the unlock stands on the new version, with the same end.
    kept = json.loads((model / ".profile-unlock.json").read_text())
    assert kept["used"] is False and kept["version"] == "v0002.sc" and kept["expires_at"] == grant.json()["expires_at"]
    assert "profile_unlock" not in CE._meta(model / "v0002.sc") and not (model / "profile_audit.json").exists()
    assert client.get(route + "/profile", headers=who["agent"]).json()["unlock_expires_at"] == grant.json()["expires_at"]
    second = client.put(route, headers=who["agent"], json={"based_on": "v0002.sc", "text": motor(41), "note": "change"})
    assert second.status_code == 200, second.text
    assert json.loads((model / ".profile-unlock.json").read_text())["used"] is True
    third = client.put(route, headers=who["agent"], json={"based_on": "v0003.sc", "text": motor(42), "note": "change"})
    assert third.status_code == 409 and third.json()["detail"]["code"] == "profile_locked"
    assert client.get(route + "/profile", headers=who["agent"]).json()["unlock_expires_at"] is None


def test_ordinary_saves_do_not_prolong_the_unlock(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    end = client.post(route + "/profile-unlock", headers=who["owner"], json={"die": "d", "reason": "Review"}).json()["expires_at"]
    for number in (1, 2):
        assert client.put(route, headers=who["agent"],
                          json={"based_on": "v%04d.sc" % number, "text": motor(40, extra=number), "note": "ordinary"}).status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "time", SimpleNamespace(time=lambda: end))
        refused = client.put(route, headers=who["agent"], json={"based_on": "v0003.sc", "text": motor(41), "note": "change"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "profile_locked"


def test_an_unlock_that_cannot_follow_a_save_is_closed(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"], json={"die": "d", "reason": "Review"}).status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "follow", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
        assert client.put(route, headers=who["agent"], json={"based_on": "v0001.sc", "text": motor(40), "note": "ordinary"}).status_code == 200
    refused = client.put(route, headers=who["agent"], json={"based_on": "v0002.sc", "text": motor(41), "note": "change"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "profile_locked"


def test_a_used_or_ended_unlock_does_not_read_the_account_registry(tmp_path, monkeypatch):
    user = {"email": "owner@example.test"}
    asked = []
    monkeypatch.setattr(profile_unlock, "_registry_admin", lambda email: asked.append(email) or True)
    record = profile_unlock.grant(tmp_path, user, "d", "v0001.sc", "Review")
    assert profile_unlock.current(tmp_path, user, "d", "v0001.sc") == record and len(asked) == 1
    assert profile_unlock.current(tmp_path, user, "d", "v0002.sc") is None
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "time", SimpleNamespace(time=lambda: record["expires_at"]))
        assert profile_unlock.current(tmp_path, user, "d", "v0001.sc") is None
    profile_unlock.consume(tmp_path, record)
    assert profile_unlock.current(tmp_path, user, "d", "v0001.sc") is None and len(asked) == 1


def test_issuer_registry_revocation_fails_closed(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    original = users._load
    for record in ({"role": "admin", "disabled": True}, {"role": "engineer"},
                   {"role": "admin", "kind": "agent"}, None):
        def registry(record=record):
            value = original()
            if record is None:
                value.pop("owner@example.test", None)
            else:
                value["owner@example.test"] = record
            return value
        with monkeypatch.context() as patch:
            patch.setattr(users, "_load", registry)
            refused = client.put(route, headers=who["agent"],
                                 json={"based_on": "v0001.sc", "text": motor(41), "note": "change"})
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "profile_locked"
        assert not (model / "v0002.sc").exists()
    with monkeypatch.context() as patch:
        patch.setattr(users, "_load", lambda: (_ for _ in ()).throw(OSError("registry unavailable")))
        assert profile_unlock.current(model, {"email": "agent1@example.test"}, "d", "v0001.sc") is None
    assert json.loads((model / ".profile-unlock.json").read_text())["used"] is False


def test_agent_audit_failure_keeps_grant(gated, monkeypatch):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(CE, "_profile_audit", lambda *_args, **_kw: (_ for _ in ()).throw(OSError("audit failed")))
        refused = client.put(route, headers=who["agent"],
                             json={"based_on": "v0001.sc", "text": motor(41), "note": "change"})
    assert refused.status_code == 503 and not (model / "v0002.sc").exists()
    assert json.loads((model / ".profile-unlock.json").read_text())["used"] is False
    assert client.put(route, headers=who["agent"],
                      json={"based_on": "v0001.sc", "text": motor(41), "note": "change"}).status_code == 200


def test_project_poll_shows_expiry_only_to_editors(client, monkeypatch):
    mid = new(client, text=motor(40), title="Synthetic motor")
    folder = client.models / mid
    _bind_die(folder, "synthetic_die")
    monkeypatch.setattr(users, "_load", lambda: {"admin@example.test": {"role": "admin", "kind": "person"}})
    route = "/api/cad-editor/models/" + mid
    granted = client.post(route + "/profile-unlock", headers={"Authorization": "Bearer admin"},
                          json={"die": "synthetic_die", "reason": "Review"})
    assert granted.status_code == 200, granted.text
    editor = call(client, "admin", "GET").json()["models"][0]
    assert editor["profile"] == {"unlock_expires_at": granted.json()["expires_at"]}
    reader = call(client, "customer", "GET")
    assert reader.status_code == 200
    assert "profile" not in reader.json()["models"][0]
    assert save(client, mid, 1, motor(41), who="admin").status_code == 200
    assert call(client, "admin", "GET").json()["models"][0]["profile"] == {"unlock_expires_at": None}


def test_project_agent_save_audits_both_people_and_ignores_forged_body(gated):
    client, model, who = gated
    project_model = model.parent.parent / "project_models" / "prj-example"
    _set_first(project_model, motor(40))
    route = "/api/cad-editor/models/prj-example"
    grant = client.post(route + "/profile-unlock", headers=who["owner"],
                        json={"unlock_name": "Example plate", "reason": "Review"})
    assert grant.status_code == 200, grant.text
    saved = client.put(route, headers=who["agent"],
                       json={"based_on": "v0001.sc", "text": motor(41), "note": "change",
                             "session": "worker-1", "stored_by": "forged@example.test"})
    assert saved.status_code == 200, saved.text
    note = CE._meta(project_model / "v0002.sc")["profile_unlock"]
    assert note["who"] == "owner@example.test"
    assert note["stored_by"] == "agent1@example.test"
    assert note["stored_by_agent"] is True
    assert note["stored_as"] == "worker-1 (agent1@example.test)"
    assert note["unlocked_at"]
    audit = json.loads((project_model / "profile_audit.json").read_text(encoding="utf-8"))[-1]
    assert audit["who"] == note["who"] and audit["stored_by"] == note["stored_by"]
    rows = [json.loads(line) for line in (model.parent.parent.parent / "projects" / "example-project" / "audit.jsonl").read_text().splitlines()]
    profile_rows = [row for row in rows if row["action"] == "cad.profile_change"]
    assert len(profile_rows) == 1 and profile_rows[0]["actor_email"] == "agent1@example.test"
    details = profile_rows[0]["details"]
    assert all(details[key] == note[key] for key in ("who", "unlocked_at", "stored_by", "stored_by_agent", "stored_as"))


def test_another_administrator_consumes_and_is_named(gated):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    users.create_user("second@example.test", "password-second", role="admin")
    second = {"Authorization": "Bearer " + users.issue_token("second@example.test")}
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    saved = client.put(route, headers=second, json={"based_on": "v0001.sc", "text": motor(41)})
    assert saved.status_code == 200, saved.text
    note = CE._meta(model / "v0002.sc")["profile_unlock"]
    assert note["who"] == "owner@example.test" and note["stored_by"] == "second@example.test"
    assert note["stored_by_agent"] is False and note["stored_as"] == "second@example.test"


def test_agent_return_of_older_profile_needs_fresh_grant(gated):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "First"}).status_code == 200
    assert client.put(route, headers=who["agent"],
                      json={"based_on": "v0001.sc", "text": motor(41), "note": "first"}).status_code == 200
    refused = client.post(route + "/return", headers=who["agent"],
                          json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "profile_locked"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Return"}).status_code == 200
    returned = client.post(route + "/return", headers=who["agent"],
                           json={"version": "v0001.sc", "based_on": "v0002.sc"})
    assert returned.status_code == 200, returned.text
    note = CE._meta(model / "v0003.sc")["profile_unlock"]
    assert note["who"] == "owner@example.test" and note["stored_by"] == "agent1@example.test"


def test_project_access_refusal_does_not_consume_unlock(gated):
    client, model, who = gated
    project_model = model.parent.parent / "project_models" / "prj-example"
    _set_first(project_model, motor(40))
    route = "/api/cad-editor/models/prj-example"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"unlock_name": "Example plate", "reason": "Review"}).status_code == 200
    before = (project_model / ".profile-unlock.json").read_bytes()
    signed_out = client.put(route, json={"based_on": "v0001.sc", "text": motor(41)})
    assert signed_out.status_code == 401
    denied = client.put(route, headers=who["plain agent"],
                        json={"based_on": "v0001.sc", "text": motor(41), "note": "change"})
    assert denied.status_code in (403, 404)
    assert (project_model / ".profile-unlock.json").read_bytes() == before
    assert not (project_model / "v0002.sc").exists()


def test_browser_write_right_refuses_agent_then_grant_survives(gated):
    from motor_ai_sim.development import cad_write_right as right
    client, model, who = gated
    project_model = model.parent.parent / "project_models" / "prj-example"
    _set_first(project_model, motor(40))
    route = "/api/cad-editor/models/prj-example"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"unlock_name": "Example plate", "reason": "Review"}).status_code == 200
    ticket = right.take("prj-example", "owner@example.test")["ticket"]
    body = {"based_on": "v0001.sc", "text": motor(41), "note": "agent change"}
    refused = client.put(route, headers=who["agent"], json=body)
    assert refused.status_code == 409 and "active write right" in refused.text.lower()
    assert json.loads((project_model / ".profile-unlock.json").read_text())["used"] is False
    right.release("prj-example", "owner@example.test", ticket)
    saved = client.put(route, headers=who["agent"], json=body)
    assert saved.status_code == 200, saved.text


def test_two_savers_consume_one_version(gated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    start = Barrier(2)
    def save_once(value):
        start.wait()
        return client.put(route, headers=who["agent"],
                          json={"based_on": "v0001.sc", "text": motor(value), "note": "change"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save_once, (41, 42)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert sorted(path.name for path in model.glob("v????.sc")) == ["v0001.sc", "v0002.sc"]
    assert json.loads((model / ".profile-unlock.json").read_text())["used"] is True


def test_assembly_save_without_locked_change_keeps_the_grant(client, monkeypatch):
    mid = new(client, text=motor(40), title="Synthetic motor")
    folder = client.models / mid
    _bind_die(folder, "synthetic_die")
    monkeypatch.setattr(users, "_load", lambda: {"admin@example.test": {"role": "admin", "kind": "person"}})
    route = "/api/cad-editor/models/" + mid
    assert client.post(route + "/profile-unlock", headers={"Authorization": "Bearer admin"},
                       json={"die": "synthetic_die", "reason": "Review"}).status_code == 200
    result = call(client, "admin", "PUT", f"/{mid}/parts",
                  json={"ticket": ticket(client, mid), "based_on": 1, "parts": [], "note": "assembly"})
    assert result.status_code == 200, result.text
    assert json.loads((folder / ".profile-unlock.json").read_text())["used"] is False


def test_route_access_denial_happens_before_unlock_lookup(client, monkeypatch):
    mid = new(client, text=motor(40), title="Synthetic motor")
    folder = client.models / mid
    _bind_die(folder, "synthetic_die")
    monkeypatch.setattr(users, "_load", lambda: {"admin@example.test": {"role": "admin", "kind": "person"}})
    route = "/api/cad-editor/models/" + mid
    accounts = (None, "customer", "factory", "outsider")
    baseline = {account: call(client, account, "PUT", f"/{mid}",
                              json={"based_on": "v0001.sc", "text": motor(41)}) for account in accounts}
    assert all(response.status_code in (401, 403, 404) for response in baseline.values())
    assert client.post(route + "/profile-unlock", headers={"Authorization": "Bearer admin"},
                       json={"die": "synthetic_die", "reason": "Review"}).status_code == 200
    before = (folder / ".profile-unlock.json").read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "current", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("unlock consulted")))
        for account in accounts:
            response = call(client, account, "PUT", f"/{mid}", json={"based_on": "v0001.sc", "text": motor(41)})
            assert (response.status_code, response.json()) == (baseline[account].status_code, baseline[account].json())
    assert (folder / ".profile-unlock.json").read_bytes() == before


def test_agent_expiry_other_model_and_unknown_saver(gated, monkeypatch):
    from fastapi import HTTPException
    import pytest
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    grant = client.post(route + "/profile-unlock", headers=who["owner"],
                        json={"die": "d", "reason": "Review"})
    assert grant.status_code == 200
    other = model.parent / "other"
    other.mkdir()
    assert profile_unlock.current(other, {"email": "agent1@example.test", "agent": True}, "d", "v0001.sc") is None
    for saver in (None, {}, {"role": "admin"}, {"email": ""}):
        with pytest.raises(HTTPException) as error:
            CE._save_locked(model, "v0001.sc", CE._check_design(motor(41)), user=saver)
        assert error.value.status_code == 409 and error.value.detail["code"] == "profile_locked"
    assert json.loads((model / ".profile-unlock.json").read_text())["used"] is False
    with monkeypatch.context() as patch:
        patch.setattr(profile_unlock, "time", SimpleNamespace(time=lambda: grant.json()["expires_at"]))
        expired = client.put(route, headers=who["agent"],
                             json={"based_on": "v0001.sc", "text": motor(41), "note": "change"})
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "profile_locked"
    assert not (model / "v0002.sc").exists()


def test_unlock_file_is_not_a_version_or_ticket(gated):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic"
    assert client.post(route + "/profile-unlock", headers=who["owner"],
                       json={"die": "d", "reason": "Review"}).status_code == 200
    for suffix in ("/versions/.profile-unlock.json", "/versions/.profile-unlock.json/file"):
        response = client.get(route + suffix, headers=who["owner"])
        assert response.status_code == 404
        assert "owner@example.test" not in response.text
    ticket = client.post(route + "/ticket", headers=who["owner"],
                         json={"version": ".profile-unlock.json"})
    assert ticket.status_code == 404
    status = client.get(route + "/profile", headers=who["agent"]).json()
    assert not any(key in status for key in ("who", "email", "stored_by"))


def test_adoption_keeps_old_profile_provenance_without_inventing_saver(client):
    source = CE._models() / "synthetic_old"
    source.mkdir(parents=True)
    (source / "model.json").write_text(json.dumps({"id": "synthetic_old", "title": "Motor",
                                                    "die": "synthetic_die", "config": "L20"}), encoding="utf-8")
    (source / "v0001.sc").write_text(motor(40), encoding="utf-8")
    (source / "v0002.sc").write_text(motor(41), encoding="utf-8")
    old = {"who": "reviewer@example.test", "when": "2026-01-01T00:00:00Z",
           "reason": "Historical review", "values": [{"key": "stator_diameter", "old": 40, "new": 41}]}
    (source / "v0002.meta.json").write_text(json.dumps({"profile_unlock": old}), encoding="utf-8")
    adopted = call(client, "admin", "POST", "/adopt", json={"entry": "synthetic_old"})
    assert adopted.status_code == 200, adopted.text
    destination = client.models / adopted.json()["id"]
    note = CE._meta(destination / "v0002.sc")["profile_unlock"]
    assert note == old
    audit = json.loads((destination / "profile_audit.json").read_text(encoding="utf-8"))[-1]
    assert audit["who"] == old["who"]
    assert all(field not in audit for field in ("unlocked_at", "stored_by", "stored_by_agent", "stored_as"))


def test_administrator_agent_key_cannot_create_or_renew_unlock(gated):
    client, model, who = gated
    (model / "v0001.sc").write_text(motor(40), encoding="utf-8")
    route = "/api/cad-editor/models/synthetic/profile-unlock"
    first = client.post(route, headers=who["owner"], json={"die": "d", "reason": "Review"})
    assert first.status_code == 200
    before = (model / ".profile-unlock.json").read_bytes()
    key = agent_keys.create_key("owner@example.test", "admin key", scopes=["web_api"])[0]
    denied = client.post(route, headers={"Authorization": "Bearer " + key},
                         json={"die": "d", "reason": "Renew"})
    assert denied.status_code in (401, 403)
    assert (model / ".profile-unlock.json").read_bytes() == before
