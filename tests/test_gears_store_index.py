"""GET /api/gears/boxes/index: every saved gearbox of every scope with its project title (a gearbox picker, owner 2026-11-30).  Read only; the existing
list / record routes are not touched (their own tests, tests/test_gears_store.py, run beside this one)."""
from __future__ import annotations

import json

from tests.test_gears_store import B, as_, body, client, enforced, make, req          # noqa: F401


def put(client, scope, **kw):
    r = client.post(B + ("?project=" + scope if scope else ""), json=body(**kw))
    assert r.status_code == 200, r.text
    return r.json()


def test_index_lists_every_scope_with_counts_stages_and_ratio(client, monkeypatch, tmp_path):
    from motor_ai_sim.development import store as projects
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    projects.create_project({"id": "proj-1", "title": "Generic Actuator", "members": []})
    w = put(client, None, z2=40)
    a = put(client, "proj-1", z2=60)
    b = put(client, "proj-1", with_response=False)
    gone = put(client, "proj-1")
    assert client.delete(f"{B}/{gone['id']}?project=proj-1").status_code == 200           # archived
    (client.root / "empty-scope").mkdir()                                                  # a scope without a gearbox
    (client.root / "no title").mkdir()                                                     # not a valid scope folder: reported, never breaks
    r = client.get(B + "/index")
    assert r.status_code == 200, r.text
    d = r.json()
    ids = {i["id"]: i for i in d["items"]}
    assert set(ids) == {w["id"], a["id"], b["id"]}                                         # active only by default
    assert ids[w["id"]]["scope"] == "_workspace" and ids[w["id"]]["project_title"] is None
    assert ids[a["id"]]["scope"] == "proj-1" and ids[a["id"]]["project_title"] == "Generic Actuator"
    assert ids[a["id"]]["ratio"] == 3.0 and ids[b["id"]]["ratio"] is None and ids[b["id"]]["has_response"] is False
    st = ids[a["id"]]["stages"]
    assert st == [{"name": "p", "kind": "spur_pair", "z": {"gear1": 20, "gear2": 60}, "module_mm": 1.0}]
    sc = {x["scope"]: x for x in d["scopes"]}
    assert sc["proj-1"]["active"] == 2 and sc["proj-1"]["archived"] == 1 and sc["proj-1"]["project_title"] == "Generic Actuator" and sc["proj-1"]["updated_at"]
    assert sc["empty-scope"]["active"] == 0 and sc["empty-scope"]["archived"] == 0 and sc["empty-scope"]["updated_at"] is None
    assert sc["_workspace"]["active"] == 1
    assert d["unreadable"] == [{"scope": "no title", "file": "", "error": "not a valid scope folder"}]
    newest = [i["updated_at"] for i in d["items"]]
    assert newest == sorted(newest, reverse=True)


def test_index_states_and_a_damaged_file(client):
    a = put(client, "proj-1")
    gone = put(client, "proj-1")
    client.delete(f"{B}/{gone['id']}?project=proj-1")
    (client.root / "proj-1" / "gb_00000000000000ff.json").write_text("{not json", encoding="utf-8")
    d = client.get(B + "/index?state=all").json()
    assert {i["id"] for i in d["items"]} == {a["id"], gone["id"]}
    assert [u["file"] for u in d["unreadable"]] == ["gb_00000000000000ff.json"] and d["unreadable"][0]["scope"] == "proj-1"
    assert {i["id"] for i in client.get(B + "/index?state=archived").json()["items"]} == {gone["id"]}
    assert client.get(B + "/index?state=bogus").status_code == 422


def test_an_empty_store_and_the_index_is_not_a_record_id(client):
    assert client.get(B + "/index").json() == {"items": [], "scopes": [], "unreadable": []}
    assert client.get(f"{B}/gb_0123456789abcdef").status_code == 404                       # a record id still goes to the record route


def test_the_existing_answers_are_unchanged(client):
    a = put(client, "proj-1")
    lst = client.get(B + "?project=proj-1").json()
    assert set(lst) == {"scope", "items", "unreadable"} and [i["id"] for i in lst["items"]] == [a["id"]]
    assert set(lst["items"][0]) == {"id", "name", "scope", "state", "version", "created_at", "updated_at", "author", "updated_by", "core_version", "request_hash", "flags",
                                    "response_stale", "has_response"}                      # no stages / ratio / project_title leaked into the old summary
    assert set(client.get(f"{B}/{a['id']}?project=proj-1").json()) >= {"request", "response", "flags", "response_stale"}


def test_the_index_is_staff_only_like_the_list(enforced):
    assert enforced.get(B + "/index").status_code == 401
    assert enforced.get(B + "/index", headers=as_("user")).status_code == 403
    assert enforced.get(B + "/index", headers=as_("engineer")).status_code == 200
