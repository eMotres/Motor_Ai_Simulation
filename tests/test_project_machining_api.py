"""Machining API access, cheap status reads and recursive monetary projection."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from motor_ai_sim.development import project_machining as M
from motor_ai_sim.machining.parts import part_id
from motor_ai_sim.machining.storage import atomic_json, public_part
from motor_ai_sim.machining.worker import canonical_hash, engine_hash, file_hash


def test_money_removed_recursively():
    value = {"route": [{"cost_EUR": 12, "rate_EUR_hour": 4, "time_minutes": 3}],
             "stock_variants": [{"alternatives": [{"material_EUR_kg": 8, "owner_cost": 6,
                                                      "currency": "EUR", "name": "bar"}]}],
             "estimate": {"price_per_part": 40, "setup_minutes": 10}}
    result = public_part(value, False)
    assert result == {"route": [{"time_minutes": 3}],
                      "stock_variants": [{"alternatives": [{"name": "bar"}]}],
                      "estimate": {"setup_minutes": 10}}
    assert public_part(value, True) == value


@pytest.fixture
def api(tmp_path, monkeypatch):
    root = tmp_path / "machining"
    model = tmp_path / "project_models" / "prj-test"
    model.mkdir(parents=True)
    (model / "v0002.sc").write_text("{}")
    step = tmp_path / "project_files" / "prj-test" / "v0002" / "model.step"
    step.parent.mkdir(parents=True)
    step.write_text("synthetic STEP")
    dest = root / "prj-test" / "v0002"
    key = part_id("Body")
    generation = "a" * 32
    part = {"id": key, "name": "Body", "version": 2, "verdict": "Can be made",
            "route": [{"time_minutes": 5, "cost_EUR": 9}], "stock_variants": [{"material_EUR_kg": 8}]}
    atomic_json(dest / "generations" / generation / "parts" / key / "part.json", part)
    (dest / "generations" / generation / "parts" / key / "scene.glb").write_bytes(b"glTF")
    atomic_json(root / "prj-test" / "parts.json", {"Body": {"machined": True, "material": "aluminium"}})
    rates = {"currency": "EUR", "rate_EUR_hour": 40}
    atomic_json(root / "rates.json", rates)
    result = {"model_id": "prj-test", "version": 2, "state": "ready", "generation": generation,
              "source_sha256": file_hash(model / "v0002.sc"), "step_sha256": file_hash(step),
              "selection_sha256": canonical_hash({"Body": {"machined": True, "material": "aluminium"}}),
              "rates_sha256": canonical_hash(rates), "engine_sha256": engine_hash(),
              "parts": [{"id": key, "name": "Body", "state": "ready", "verdict": "Can be made"}]}
    from motor_ai_sim.machining.catalogue import seed, digest
    result["catalogue_revision"] = digest(seed())
    result["result_sha256"] = canonical_hash(result)
    atomic_json(dest / "result.json", result)
    atomic_json(dest / "state.json", {"state": "ready"})
    monkeypatch.setattr(M, "_base", lambda: root)
    monkeypatch.setattr(M.CAD, "_root", lambda: model.parent)
    monkeypatch.setattr(M.CAD, "_files_root", lambda: step.parent.parent.parent)
    monkeypatch.setattr(M.CAD, "_versions", lambda p: [p / "v0002.sc"])
    monkeypatch.setattr(M.CAD, "_all", lambda: [{"id": "prj-test", "title": "Test", "projects": ["p1"]}])
    def find(project, mid):
        if project != "p1" or mid != "prj-test":
            raise HTTPException(404, "Model not found")
        return model, {"id": mid, "projects": ["p1"]}
    monkeypatch.setattr(M.CAD, "_model", find)
    monkeypatch.setattr(M.CAD, "_version_file", lambda p, n: p / f"v{n:04d}.sc" if n == 2 else (_ for _ in ()).throw(HTTPException(404)))
    monkeypatch.setattr(M.CAD, "may_view", lambda user, project, row=None: True)
    monkeypatch.setattr(M.CAD, "may_edit", lambda user, project: user["role"] == "admin")
    monkeypatch.setattr(M.access, "is_staff", lambda user: user["role"] in ("admin", "engineer"))
    monkeypatch.setattr(M.access, "membership", lambda email, project: "engineer" if email == "member@test.invalid" else "owner")
    monkeypatch.setattr(M.access, "sees_prices", lambda user, project: user["role"] == "admin")
    monkeypatch.setattr(M.PM, "_email", lambda user: user["email"])
    def context(request, project_id):
        if project_id != "p1":
            raise HTTPException(404)
        role = request.headers.get("x-role", "user")
        return {"role": role, "email": request.headers.get("x-email", "member@test.invalid")}, {}, None, False
    monkeypatch.setattr(M.PM, "_context", context)
    app = FastAPI()
    app.include_router(M.router)
    return TestClient(app), root, result, key


def test_project_boundary_rights(api):
    client, root, result, key = api
    prefix = "/api/projects/p1/machining/prj-test/v0002"
    assert client.get("/api/projects/p1/machining", headers={"x-email": "owner@test.invalid"}).status_code == 404
    assert client.get("/api/projects/p1/machining", headers={"x-role": "oem"}).status_code == 404
    assert client.get("/api/projects/p2/machining").status_code == 404
    assert client.get("/api/projects/p1/machining/prj-other/v0002/" + key).status_code == 404
    assert client.get(prefix + "/" + key).json()["route"] == [{"time_minutes": 5}]
    assert client.get(prefix + "/" + key, headers={"x-role": "admin"}).json()["route"][0]["cost_EUR"] == 9
    assert client.get(prefix + "/" + key + "/scene.glb").content == b"glTF"
    assert client.get(prefix + "/not-a-part").status_code == 404
    assert client.get("/api/projects/p1/machining/prj-test/v0003/" + key).status_code == 404
    assert client.get(prefix + "/" + key, headers={"x-role": "admin"}).status_code == 200


def test_result_pin_and_stale_sources(api):
    client, root, result, key = api
    prefix = "/api/projects/p1/machining/prj-test/v0002"
    wrong = "0" * 64
    assert client.get(prefix + "/" + key, params={"result_sha256": wrong}).status_code == 409
    assert client.get(prefix + "/" + key + "/scene.glb", params={"result_sha256": wrong}).status_code == 409
    assert client.get(prefix + "/" + key, params={"result_sha256": result["result_sha256"]}).status_code == 200
    assert client.get(prefix + "/" + key + "/scene.glb", params={"result_sha256": result["result_sha256"]}).status_code == 200
    assert client.get(prefix + "/" + key, headers={"x-role": "admin"}).status_code == 200
    verdict = client.get(prefix + "/verdict")
    assert verdict.status_code == 200
    assert verdict.json()["version"] == 2
    assert verdict.json()["state"] == "ready"


def test_symlinked_artifact_ancestor_is_rejected(api, tmp_path):
    client, root, result, key = api
    version = root / "prj-test" / "v0002"
    generation = version / "generations" / result["generation"]
    real = tmp_path / "real_generation"
    generation.rename(real)
    try:
        generation.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory symlinks are unavailable on this host")
    prefix = "/api/projects/p1/machining/prj-test/v0002/" + key
    assert client.get(prefix).status_code == 404
    assert client.get(prefix + "/scene.glb").status_code == 404


def test_list_exposes_successful_part_after_first_partial_failure(api):
    client, root, result, key = api
    result["state"] = "failed"
    result["parts"].append({"id": part_id("Other"), "name": "Other", "state": "failed",
                            "verdict": "Cannot be made: 1 place"})
    result["parts"][0]["machined"] = True
    result["result_sha256"] = canonical_hash({k: v for k, v in result.items() if k != "result_sha256"})
    atomic_json(root / "prj-test" / "v0002" / "result.json", result)
    atomic_json(root / "prj-test" / "v0002" / "state.json", {"state": "failed"})
    atomic_json(root / "prj-test" / "parts.json", {"Body": {"machined": False, "material": "steel"}})
    response = client.get("/api/projects/p1/machining")
    assert response.status_code == 200
    row = response.json()["models"][0]
    assert row["display_version"] == 2
    assert row["last_finished_version"] is None
    assert row["result_sha256"] == result["result_sha256"]
    assert row["parts"][0]["machined"] is False
    assert row["parts"][0]["material"] == "steel"
    assert client.get("/api/projects/p1/machining/prj-test/v0002/" + key,
                      params={"result_sha256": row["result_sha256"]}).status_code == 200


def test_list_survives_model_with_no_versions(api, monkeypatch):
    client, _root, _result, _key = api
    def no_versions(_path):
        raise HTTPException(404, "Version not found")
    monkeypatch.setattr(M.CAD, "_versions", no_versions)
    response = client.get("/api/projects/p1/machining")
    assert response.status_code == 200
    row = response.json()["models"][0]
    assert row["state"] == "waiting" and row["display_version"] is None


def test_verdict_reads_one_version_and_reports_failure_with_prior_ready(api, monkeypatch):
    client, root, result, key = api
    path = root / "prj-test" / "v0002"
    attempt = {"state": "failed", "error": "Tool path could not be calculated",
               "parts": [{"verdict": "Cannot be made: 1 place", "issue_count": 1}]}
    atomic_json(path / "attempt.json", attempt)
    atomic_json(path / "state.json", {"state": "failed", "error": "Tool path could not be calculated"})
    def forbidden(*_args, **_kwargs):
        raise AssertionError("GET must not hash model, STEP or engine inputs")
    monkeypatch.setattr(M, "canonical_hash", forbidden)
    monkeypatch.setattr(M.CAD, "_digest", forbidden)
    monkeypatch.setattr(M.CAD, "_files_root", forbidden)
    response = client.get("/api/projects/p1/machining/prj-test/v0002/verdict")
    assert response.status_code == 200
    assert response.json() == {"version": 2, "state": "failed",
                               "parts": [{"verdict": "Cannot be made: 1 place", "issue_count": 1}],
                               "error": "Tool path could not be calculated"}
    listed = client.get("/api/projects/p1/machining")
    assert listed.status_code == 200
    row = listed.json()["models"][0]
    assert row["state"] == "failed" and row["error"] == attempt["error"]
    assert row["last_finished_version"] == 2
    assert row["result_sha256"] == result["result_sha256"]


def test_verdict_waiting_and_empty_parts_are_small(api):
    client, root, _result, _key = api
    path = root / "prj-test" / "v0002"
    atomic_json(path / "state.json", {"state": "waiting", "reason": "STEP is being built"})
    response = client.get("/api/projects/p1/machining/prj-test/v0002/verdict")
    assert response.json() == {"version": 2, "state": "waiting", "reason": "STEP is being built"}
    atomic_json(path / "state.json", {"state": "no_parts", "reason": "No machined components are selected"})
    atomic_json(path / "result.json", {"state": "no_parts", "version": 2, "parts": [], "error": "No machined components are selected"})
    assert client.get("/api/projects/p1/machining/prj-test/v0002/verdict").json() == {
        "version": 2, "state": "no_parts", "reason": "No machined components are selected",
        "parts": [], "error": "No machined components are selected"}


def test_no_parts_is_terminal_in_list_and_does_not_show_old_part_result(api):
    client, root, _result, _key = api
    path = root / "prj-test" / "v0002"
    atomic_json(root / "prj-test" / "parts.json", {"Body": {"machined": False, "material": "aluminium", "material_given": False}})
    no_parts = {"state": "no_parts", "version": 2, "parts": [], "error": "No machined components are selected"}
    no_parts["result_sha256"] = canonical_hash(no_parts)
    atomic_json(path / "result.json", no_parts)
    atomic_json(path / "state.json", {"state": "no_parts", "reason": no_parts["error"]})
    row = client.get("/api/projects/p1/machining").json()["models"][0]
    assert row["state"] == "no_parts"
    assert row["display_version"] == 2
    assert row["parts"] == [{"id": part_id("Body"), "name": "Body", "machined": False,
                             "material": "aluminium", "material_given": True, "material_known": True}]
    assert client.get("/api/projects/p1/machining/prj-test/v0002/verdict").json()["state"] == "no_parts"


def test_partial_failure_keeps_success_and_reports_uncalculated_separately(api):
    client, root, result, key = api
    other = part_id("Other")
    atomic_json(root / "prj-test" / "parts.json", {
        "Body": {"machined": True, "material": "aluminium"},
        "Other": {"machined": True, "material": "aluminium"}})
    result["state"] = "failed"
    result["parts"].append({"id": other, "name": "Other", "state": "failed",
                            "verdict": "Could not be checked: calculation failed", "issue_count": 0})
    result["result_sha256"] = canonical_hash({k: v for k, v in result.items() if k != "result_sha256"})
    path = root / "prj-test" / "v0002"
    atomic_json(path / "result.json", result)
    atomic_json(path / "state.json", {"state": "failed", "error": "calculation failed"})
    row = client.get("/api/projects/p1/machining").json()["models"][0]
    assert row["parts"][0]["verdict"] == "Can be made"
    assert row["parts"][1]["verdict"].startswith("Could not be checked")
    assert row["parts"][1]["issue_count"] == 0
    assert client.get(f"/api/projects/p1/machining/prj-test/v0002/{key}").status_code == 200
    assert client.get(f"/api/projects/p1/machining/prj-test/v0002/{other}").status_code == 404


def test_verdict_reads_only_state_and_terminal_summary(api, monkeypatch):
    client, root, _result, _key = api
    path = root / "prj-test" / "v0002"
    read = M.read_json
    seen = []
    def tracked(source, *args, **kwargs):
        seen.append(source.name)
        assert source.parent == path
        return read(source, *args, **kwargs)
    monkeypatch.setattr(M, "read_json", tracked)
    url = "/api/projects/p1/machining/prj-test/v0002/verdict"
    for state in ("waiting", "running"):
        atomic_json(path / "state.json", {"state": state})
        seen.clear()
        assert client.get(url).json() == {"version": 2, "state": state}
        assert seen == ["state.json"]
    atomic_json(path / "state.json", {"state": "ready"})
    seen.clear()
    assert client.get(url).json()["state"] == "ready"
    assert seen == ["state.json", "result.json"]


def test_sixty_model_list_does_not_hash_or_write(api, monkeypatch):
    client, root, result, _key = api
    models = [{"id": f"prj-{n}", "title": str(n), "projects": ["p1"]} for n in range(60)]
    for model in models:
        dest = root / model["id"] / "v0002"
        atomic_json(dest / "state.json", {"state": "ready"})
        atomic_json(dest / "result.json", {**result, "model_id": model["id"]})
        atomic_json(dest.parent / "parts.json", {"Body": {"machined": True}})
    monkeypatch.setattr(M.CAD, "_all", lambda: models)
    monkeypatch.setattr(M.CAD, "_versions", lambda p: [p / "v0002.sc"])
    def forbidden(*_args, **_kwargs):
        raise AssertionError("GET must not hash inputs or write artifacts")
    monkeypatch.setattr(M, "canonical_hash", forbidden)
    monkeypatch.setattr(M, "atomic_json", forbidden)
    monkeypatch.setattr(M.CAD, "_digest", forbidden)
    monkeypatch.setattr("motor_ai_sim.machining.worker.engine_hash", forbidden)
    monkeypatch.setattr("motor_ai_sim.machining.worker.file_hash", forbidden)
    before = sorted(str(p) for p in root.rglob("*"))
    response = client.get("/api/projects/p1/machining")
    assert response.status_code == 200
    assert len(response.json()["models"]) == 60
    assert all(row["state"] == "ready" and row["parts"] for row in response.json()["models"])
    assert before == sorted(str(p) for p in root.rglob("*"))


def test_detail_gets_do_not_write_receipts(api, monkeypatch):
    client, root, _result, key = api
    before = sorted(str(p) for p in root.rglob("*"))
    def forbidden(*_args, **_kwargs):
        raise AssertionError("GET must not write machining artifacts")
    monkeypatch.setattr(M, "atomic_json", forbidden)
    url = "/api/projects/p1/machining/prj-test/v0002/" + key
    assert client.get(url).status_code == 200
    assert client.get(url + "/scene.glb").status_code == 200
    assert before == sorted(str(p) for p in root.rglob("*"))
    assert not list(root.rglob("reads.json"))
    assert not list(root.rglob("review.json"))


def test_verdict_access_and_path_guards(api):
    client, _root, _result, _key = api
    prefix = "/api/projects/p1/machining/prj-test/v0002/verdict"
    assert client.get(prefix, headers={"x-role": "oem"}).status_code == 404
    assert client.get(prefix, headers={"x-email": "owner@test.invalid"}).status_code == 404
    assert client.get(prefix.replace("/p1/", "/p2/")).status_code == 404
    assert client.get(prefix.replace("/v0002/", "/v0003/")).status_code == 404
    assert client.get(prefix.replace("/v0002/", "/..%2Fv0002/")).status_code in {404, 422}
    assert not any(route.path.endswith("/review") for route in M.router.routes)
    assert client.post(prefix.replace("/v0002/verdict", "/v0002/review")).status_code in {404, 405}


def test_tool_catalogue_company_revision_and_price_projection(api, monkeypatch):
    client, root, _, _ = api
    url = '/api/projects/p1/machining/tools'
    admin = {'x-role': 'admin'}
    initial = client.get(url, headers=admin).json()
    initial['catalogue']['tools'][0]['price'] = 15
    initial['catalogue']['tools'][0]['enabled'] = False
    saved = client.put(url, headers=admin, json=initial)
    assert saved.status_code == 200
    assert saved.json()['revision'] != initial['revision']
    assert client.put(url, headers=admin, json=initial).status_code == 409
    reader = client.get(url).json()
    assert reader['can_edit'] is False
    assert 'price' not in reader['catalogue']['tools'][0]
    assert client.put(url, json=reader).status_code == 403
    from motor_ai_sim.machining.storage import read_json
    assert read_json(root / 'tools.json')['revision'] == saved.json()['revision']
    # Staleness is derived without racing worker-owned state.json.
    assert client.get('/api/projects/p1/machining').json()['models'][0]['state'] == 'waiting'
    assert client.get('/api/projects/p1/machining/prj-test/v0002/verdict').json()['state'] == 'waiting'


def test_unknown_reader_is_read_only_and_get_does_not_write(api):
    client, root, _, _ = api
    row=client.get('/api/projects/p1/machining/tools').json()
    assert row['can_edit'] is False
    assert not (root/'tools.json').exists()


def test_non_money_tool_editor_preserves_hidden_price(api, monkeypatch):
    client, root, _, _ = api
    monkeypatch.setattr(M.CAD, 'may_edit', lambda *_: True)
    url = '/api/projects/p1/machining/tools'
    row = client.get(url, headers={'x-role':'admin'}).json()
    row['catalogue']['tools'][0]['price'] = 15
    assert client.put(url, headers={'x-role':'admin'}, json=row).status_code == 200
    row = client.get(url).json()
    row['catalogue']['tools'][0]['enabled'] = False
    assert client.put(url, json=row).status_code == 200
    assert client.get(url, headers={'x-role':'admin'}).json()['catalogue']['tools'][0]['price'] == 15
    row = client.get(url).json()
    row['catalogue']['tools'][0]['price'] = 20
    assert client.put(url, json=row).status_code == 403


def test_unknown_material_stays_in_the_one_list_with_material_question(api):
    client, root, result, key = api
    atomic_json(root / "prj-test" / "parts.json", {
        "Known": {"machined": True, "material": "40Cr"},
        "Unfamiliar": {"machined": False, "material": "unidentified"},
        "No material": {"machined": False, "material": ""},
    })
    response=client.get("/api/projects/p1/machining")
    assert response.status_code==200
    rows=response.json()['models'][0]['parts']
    assert [r['name'] for r in rows]==['Known','No material','Unfamiliar']
    assert [r['material_known'] for r in rows]==[True,False,False]
    assert [r['machined'] for r in rows]==[True,False,False]
