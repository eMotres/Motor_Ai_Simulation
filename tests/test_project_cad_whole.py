"""Whole assembly tickets bind accessible pins and exact packed bytes."""
import hashlib
import json

from motor_ai_sim.development import project_cad_assembly as PA
from motor_ai_sim.routes import cad_editor as CE
from tests.test_project_cad_assembly import assembly_client, call, new, pin, ticket


def _pin(client, parent, child, child_version=1, child_project="proj1"):
    response = call(client, "admin", "PUT", f"/{parent}/parts",
                    json={"ticket": ticket(client, parent), "based_on": 1,
                          "parts": [pin(child_project, child, child_version)]})
    assert response.status_code == 200, response.text
    return 2


def _record(client, model, number, expected_pins, **change):
    source = client.models / model / ("v%04d.sc" % number)
    meta = json.loads(source.with_suffix(".meta.json").read_text())
    folder = CE.solidcraft_queue.folder(CE._models().parent / "project_files", model, "v%04d.sc" % number)
    folder.mkdir(parents=True, exist_ok=True)
    data = b"synthetic whole container"
    record = {"state": "done", "source_sha256": meta["sha256"],
              "assembly_sha256": meta["assembly_sha256"], "sha256": hashlib.sha256(data).hexdigest(),
              "program": CE.PINNED_VERSION, "packing_revision": 2,
              "pins": expected_pins, "name": ""}
    record.update(change)
    (folder / "whole.sc").write_bytes(data)
    (folder / "whole.json").write_text(json.dumps(record))
    return folder, data


def _entry(client, model, number=1, project="proj1"):
    meta = json.loads((client.models / model / ("v%04d.meta.json" % number)).read_text())
    return {"project_id": project, "model_id": model, "version": number,
            "sha256": meta["sha256"], "assembly_sha256": meta.get("assembly_sha256")}


def test_whole_requires_edit_and_hides_unready(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    assert call(assembly_client, "owner", "POST", f"/{root}/versions/2/whole").status_code == 403
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole").status_code == 404


def test_whole_ticket_sends_exact_bytes_and_no_pin_source(assembly_client, monkeypatch):
    from motor_ai_sim.development import project_cad as PC
    traces = []
    monkeypatch.setattr(PC.PM, "_trace", lambda *args: traces.append(args))
    assembly_client.app.include_router(CE.router)
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    _folder, data = _record(assembly_client, root, 2, [_entry(assembly_client, child)])
    answer = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert "path" in body and "source" not in body and child not in answer.text
    opened = assembly_client.get(body["path"])
    assert opened.status_code == 200 and opened.content == data
    assert body["packed_sha256"] == hashlib.sha256(opened.content).hexdigest()
    assert body["packed_size"] == len(opened.content)
    assert traces[-1][2] == "proj1" and traces[-1][3]["id"] == root
    assert traces[-1][3]["size"] == len(data) and traces[-1][4] == "project_cad_source"
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole",
                headers={"X-CAD-Ticket": "expired"}).status_code == 403
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole",
                headers={"X-CAD-Ticket": ticket(assembly_client, root)}).status_code == 200


def test_old_linked_whole_is_not_served_until_repacked(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    _record(assembly_client, root, 2, [_entry(assembly_client, child)], packing_revision=1)
    answer = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert answer.status_code == 404


def test_whole_rejects_stale_root_pin_file_and_program(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    entry = _entry(assembly_client, child)
    folder, data = _record(assembly_client, root, 2, [entry])
    route = f"/{root}/versions/2/whole"
    for changed in ({"source_sha256": "0" * 64}, {"assembly_sha256": "0" * 64},
                    {"pins": [{**entry, "sha256": "0" * 64}]}, {"program": "old"},
                    {"sha256": "0" * 64}):
        _record(assembly_client, root, 2, [entry], **changed)
        assert call(assembly_client, "admin", "POST", route).status_code == 404
    _record(assembly_client, root, 2, [entry])
    (folder / "whole.sc").write_bytes(data + b"damaged")
    assert call(assembly_client, "admin", "POST", route).status_code == 404


def test_nested_hidden_project_is_generic_404(assembly_client, monkeypatch):
    root, middle = new(assembly_client), new(assembly_client)
    hidden = new(assembly_client, project="proj2")
    _pin(assembly_client, middle, hidden, child_project="proj2")
    _pin(assembly_client, root, middle, child_version=2)
    entries = [_entry(assembly_client, middle, 2), _entry(assembly_client, hidden, project="proj2")]
    folder, _ = _record(assembly_client, root, 2, entries)
    visible = PA._visible_project
    monkeypatch.setattr(PA, "_visible_project", lambda request, project: None if project == "proj2" else visible(request, project))
    response = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert response.status_code == 404 and hidden not in response.text and "proj2" not in response.text
    (folder / "whole.sc").unlink()
    (folder / "whole.json").write_text(json.dumps({"state": "failed", "message": "secret path"}))
    response = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert response.status_code == 404 and hidden not in response.text and "proj2" not in response.text
    assert "whole_failed" not in response.text and "secret path" not in response.text


def test_direct_hidden_project_is_generic_404(assembly_client, monkeypatch):
    root = new(assembly_client)
    hidden = new(assembly_client, project="proj2")
    _pin(assembly_client, root, hidden, child_project="proj2")
    _record(assembly_client, root, 2, [_entry(assembly_client, hidden, project="proj2")])
    visible = PA._visible_project
    monkeypatch.setattr(PA, "_visible_project", lambda request, project: None if project == "proj2" else visible(request, project))
    response = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert response.status_code == 404 and hidden not in response.text and "proj2" not in response.text


def test_nested_digest_change_is_rejected(assembly_client):
    root, middle = new(assembly_client), new(assembly_client)
    leaf = new(assembly_client)
    _pin(assembly_client, middle, leaf)
    _pin(assembly_client, root, middle, child_version=2)
    entries = [_entry(assembly_client, middle, 2), _entry(assembly_client, leaf)]
    _record(assembly_client, root, 2, entries)
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole").status_code == 200
    meta_path = assembly_client.models / middle / "v0002.meta.json"
    meta = json.loads(meta_path.read_text())
    meta["parts"][0]["place"]["position_mm"][0] = 9
    meta["assembly_sha256"] = PA.parts_digest(meta["sha256"], meta["parts"])
    meta_path.write_text(json.dumps(meta))
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole").status_code == 404


def test_limits_match_assembly_route():
    from motor_ai_sim.cad import solidcraft_assembly as A
    assert (A.MAX_DIRECT_PARTS, A.MAX_DEPTH, A.MAX_INSTANCES) == (PA.MAX_DIRECT_PARTS, PA.MAX_DEPTH, PA.MAX_INSTANCES)


def test_whole_route_stays_in_editor_inventory():
    from motor_ai_sim import assistant_ops as O
    route = "/api/projects/{project_id}/cad/models/{model_id}/versions/{number}/whole"
    assert (route, O.IN_EDITOR) in O.CLOSED


def test_whole_rejects_missing_pins_and_damaged_sources(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    entries = [_entry(assembly_client, child)]
    folder, _data = _record(assembly_client, root, 2, entries)
    route = f"/{root}/versions/2/whole"
    record_path = folder / "whole.json"
    record = json.loads(record_path.read_text())
    del record["pins"]
    record_path.write_text(json.dumps(record))
    assert call(assembly_client, "admin", "POST", route).status_code == 404
    _record(assembly_client, root, 2, entries)
    for model, version in ((child, 1), (root, 2)):
        source = assembly_client.models / model / ("v%04d.sc" % version)
        before = source.read_bytes()
        source.write_bytes(before + b"damaged")
        response = call(assembly_client, "admin", "POST", route)
        assert response.status_code == 404 and child not in response.text
        source.write_bytes(before)
    assert call(assembly_client, "admin", "POST", route).status_code == 200


def test_whole_reports_safe_build_state_after_authorizing_pins(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    folder, _ = _record(assembly_client, root, 2, [_entry(assembly_client, child)])
    (folder / "whole.sc").unlink()
    route = f"/{root}/versions/2/whole"
    secret = "C:/private/worker/source.sc"
    for state, code in (("building", "whole_building"), ("failed", "whole_failed")):
        (folder / "whole.json").write_text(json.dumps({"state": state, "message": secret,
                                                        "interrupted": 1, "at": 123.0}))
        response = call(assembly_client, "admin", "POST", route)
        assert response.status_code == 404
        assert response.json()["detail"] == {"code": code, "message": "No whole assembly of this version"}
        assert secret not in response.text and child not in response.text

def test_whole_malformed_records_are_generic(assembly_client):
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    folder, _ = _record(assembly_client, root, 2, [_entry(assembly_client, child)])
    route = f"/{root}/versions/2/whole"
    for record in ([], {"state": "done", "pins": [False]}, {"state": "done", "pins": []}):
        (folder / "whole.json").write_text(json.dumps(record))
        response = call(assembly_client, "admin", "POST", route)
        assert response.status_code == 404 and response.json()["detail"] == "No whole assembly of this version"



def test_whole_ticket_rechecks_issuer(assembly_client, monkeypatch):
    from motor_ai_sim import users
    assembly_client.app.include_router(CE.router)
    root, child = new(assembly_client), new(assembly_client)
    _pin(assembly_client, root, child)
    _record(assembly_client, root, 2, [_entry(assembly_client, child)])
    response = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert response.status_code == 200
    address = response.json()["path"]
    assert assembly_client.get(address).status_code == 200
    # Revoking the actual staff account defeats a ticket despite its remaining lifetime.
    monkeypatch.setattr(users, "get_user", lambda email: {"email": email, "role": "user"})
    assert assembly_client.get(address).status_code == 404


def test_whole_ticket_rechecks_child_project_access(assembly_client, monkeypatch):
    from motor_ai_sim.development import access
    assembly_client.app.include_router(CE.router)
    root, child = new(assembly_client), new(assembly_client, project="proj2")
    _pin(assembly_client, root, child, child_project="proj2")
    _record(assembly_client, root, 2, [_entry(assembly_client, child, project="proj2")])
    response = call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole")
    assert response.status_code == 200
    address = response.json()["path"]
    assert assembly_client.get(address).status_code == 200
    original = access.can_view
    monkeypatch.setattr(access, "can_view", lambda user, project: project["id"] != "proj2" and original(user, project))
    assert assembly_client.get(address).status_code == 404
    assert call(assembly_client, "admin", "POST", f"/{root}/versions/2/whole").status_code == 404
