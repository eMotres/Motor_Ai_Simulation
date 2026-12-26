"""The diagrams of a project (tab Schemas): made from the tree and the specifications, several per project with versions, one-call save by a person
or an agent account, and a part the reader may not open is nowhere in the answer."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, users
from motor_ai_sim.development import controller_spec, project_schema as PS, project_schema_facts as F, store
from motor_ai_sim.development.project_schema_routes import router as schemas
from motor_ai_sim.development.routes import router

H = {"Authorization": "Bearer dev"}
ADMIN, OWNER, ENG, PART, OUT = (f"{n}@example.test" for n in ("admin", "owner", "eng", "part", "out"))


def _row(parameter, value, unit, group=""):
    return {"group": group, "parameter": parameter, "value": value, "unit": unit}


TREE = {  # id: (title, type, parent, rows)
    "rig": ("Test rig", "other", "", [_row("Payload", "250", "kg")]),
    "rig-battery": ("Battery", "other", "rig", [_row("Operating voltage", "78.4-99.4", "V"), _row("Energy", "9.2", "kWh"), _row("Continuous current", "120", "A")]),
    "rig-drive": ("Drive module", "other", "rig", []),
    "rig-inverter": ("Inverter", "controller", "rig-drive", None),
    "rig-gearbox": ("Gearbox", "other", "rig-drive", [_row("Gear ratio", "13.7:1", ""), _row("Input torque", "40", "N·m"), _row("Continuous", "480", "N·m", "Output torque")]),
    "rig-wheel": ("Wheel motor", "motor", "rig-drive", None),
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    who = {"email": ADMIN, "role": "admin"}
    monkeypatch.setattr(auth, "resolve_user", lambda token: dict(who) if token else None)
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True, "name": email.split("@")[0].title()})
    app = FastAPI()
    app.include_router(router)
    app.include_router(schemas)
    c = TestClient(app)
    for pid, (title, form, above, rows) in TREE.items():
        assert c.post("/api/projects", headers=H, json={"id": pid, "title": title, "customer_org": "O", "project_type": form}).status_code == 200
        project = store.get_project(pid)
        old = list(project["members"])
        project["members"] = [{"email": OWNER, "role": "owner"}, {"email": ENG, "role": "engineer"}]
        if pid in ("rig", "rig-battery"):
            project["members"] += [{"email": PART, "role": "engineer"}, {"email": OUT, "role": "customer"}]
        if above:
            project["parent_project"] = above
        store.save_json(pid, "project.json", project)
        store.sync_membership_index(pid, old, project["members"])
        if rows is not None:
            store.save_json(pid, "other_spec.json", {"schema_version": 1, "revision": 1, "fields": {"requirements": rows}})
    store.save_json("rig-inverter", controller_spec.FILE, {"revision": 1, "fields": {
        "bus_voltage": {"values": {"requirement": {"value": {"min": 60, "nom": 84, "max": 90}}}}}})

    def as_(email, role="user"):
        who.update(email=email, role="admin" if email == ADMIN else role)
        return c
    return as_


def _get(c, schema="main", project="rig"):
    r = c.get(f"/api/projects/{project}/schemas/{schema}", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def _put(c, body, schema="main", project="rig"):
    return c.put(f"/api/projects/{project}/schemas/{schema}", headers=H, json=body)


def _rows(d):
    return {r["id"]: r for r in d["groups"] + d["nodes"]}


SMALL = {"format": "project-diagram-1", "nodes": [{"id": "sw", "title": "Main switch"}, {"id": "bat", "part": "rig-battery"}],
         "edges": [{"from": "bat", "to": "sw", "layer": "dc", "label": "M8 stud"}]}


def test_the_first_diagram_is_made_from_the_tree(env):
    got = _get(env(ADMIN))
    d, rows = got["diagram"], _rows(got["diagram"])
    assert got["automatic"] is True and got["revision"] == 0 and got["versions"] == [] and got["can_edit"] is True
    assert set(rows) == {f"p-{pid}" for pid in TREE} and {g["id"] for g in d["groups"]} == {"p-rig", "p-rig-drive"}
    assert rows["p-rig-drive"]["closed"] is True and "closed" not in rows["p-rig"] and rows["p-rig-gearbox"]["group"] == "p-rig-drive"
    assert rows["p-rig-battery"]["kind"] == F.BATTERY and {f["key"]: f["text"] for f in rows["p-rig-battery"]["facts"]} == {
        "voltage": "78.4-99.4 V", "energy": "9.2 kWh", "current": "120 A"}
    assert rows["p-rig-wheel"]["facts"] == []                                  # nobody entered anything: nothing is shown
    assert all(r["placed"] is False for r in rows.values())
    links = {(e["from"], e["to"], e["layer"]) for e in d["edges"]}
    assert links == {("p-rig-battery", "p-rig-inverter", "dc"), ("p-rig-inverter", "p-rig-wheel", "phases"), ("p-rig-wheel", "p-rig-gearbox", "shaft")}


def test_the_two_sides_of_a_link_are_compared(env):
    edges = {(e["from"], e["to"]): e for e in _get(env(ADMIN))["diagram"]["edges"]}
    (issue,) = edges["p-rig-battery", "p-rig-inverter"]["issues"]
    assert issue["code"] == "voltage_high" and "99.4" in json.dumps(issue) and "90" in json.dumps(issue)
    assert edges["p-rig-inverter", "p-rig-wheel"]["issues"] == []              # one side states nothing: nothing is compared


def test_a_motor_project_without_parts_is_not_empty(env):
    d = _get(env(ADMIN), project="rig-wheel")["diagram"]
    assert {r.get("role") or "me" for r in d["nodes"]} == {"me", F.SUPPLY, F.CONTROLLER, F.LOAD, F.COOLING}
    assert len(d["edges"]) == 4


def test_a_save_holds_references_and_a_new_part_comes_by_itself(env):
    c = env(ENG)
    sent = _get(c)["diagram"]
    for n, row in enumerate(sent["groups"] + sent["nodes"]):
        row.update(x=n * 10, y=5, w=100, h=50)
        row.pop("placed")
    sent["nodes"].append({"id": "note1", "title": "Key switch", "x": 1, "y": 2, "w": 10, "h": 10})
    r = _put(c, {"revision": 0, "note": "arranged", "diagram": sent})
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 1 and r.json()["automatic"] is False and r.json()["versions"][0]["note"] == "arranged"
    text = json.dumps(store.load_json("rig", PS.FILE, {}))
    assert "78.4" not in text and "Gearbox" not in text and '"facts"' not in text and '"issues"' not in text and "Key switch" in text
    c = env(ADMIN)
    assert c.post("/api/projects", headers=H, json={"id": "rig-charger", "title": "Battery charger", "customer_org": "O", "project_type": "other"}).status_code == 200
    store.save_json("rig-charger", "project.json", {**store.get_project("rig-charger"), "parent_project": "rig"})
    store.save_json("rig-gearbox", "project.json", {k: v for k, v in store.get_project("rig-gearbox").items() if k != "parent_project"})
    d = _get(c)["diagram"]
    rows = _rows(d)
    assert rows["p-rig-charger"]["placed"] is False and "p-rig-gearbox" not in rows and rows["p-rig-battery"]["w"] == 100 and rows["note1"]["title"] == "Key switch"
    assert ("p-rig-charger", "p-rig-battery") in {(e["from"], e["to"]) for e in d["edges"]}
    old = c.get("/api/projects/rig/schemas/main/versions/1", headers=H).json()["diagram"]
    assert "p-rig-charger" not in _rows(old)                                   # an earlier version as it was saved


def test_an_agent_account_makes_and_renews_a_diagram_with_one_call(env, monkeypatch):
    monkeypatch.setattr(users, "get_user", lambda email: {"email_verified": True, "kind": "agent", "name": "Agent"})
    c = env(ENG)
    r = _put(c, {"revision": 0, "name": "Wiring", "note": "first", "diagram": SMALL}, "wiring")
    assert r.status_code == 200, r.text
    d = r.json()["diagram"]
    assert [layer["id"] for layer in d["layers"]] == [layer["id"] for layer in PS.LAYERS] and _rows(d)["sw"]["placed"] is False
    assert d["edges"][0]["id"] == "w1" and "fromPort" not in d["edges"][0] and set(_rows(d)) == {"sw", "bat"}     # nothing is added to a hand-made diagram
    assert _put(c, {"revision": 1, "note": "second", "diagram": SMALL}, "wiring").json()["revision"] == 2
    got = c.get("/api/projects/rig/schemas", headers=H).json()
    assert [(s["id"], s["name"], s["automatic"], s["revision"]) for s in got["schemas"]] == [("main", "", True, 0), ("wiring", "Wiring", False, 2)] and got["first"] == "main"
    late = _put(c, {"revision": 1, "diagram": SMALL}, "wiring")
    assert late.status_code == 409 and late.json()["detail"]["revision"] == 2 and late.json()["detail"]["by"]
    assert _get(c, "wiring")["revision"] == 2


@pytest.mark.parametrize("change, place", [
    ({"format": "x"}, "format"), ({"edges": [{"from": "bat", "to": "nowhere", "layer": "dc"}]}, "edges[0]: its two blocks"),
    ({"edges": [{"from": "bat", "to": "sw", "layer": "gas"}]}, "edges[0].layer"), ({"nodes": [{"id": "a b"}]}, "nodes[0].id"),
    ({"nodes": [{"id": "a", "part": "no-such-project"}], "edges": []}, "a: the project does not exist"),
    ({"nodes": [{"id": "a", "title": "x", "x": "1", "y": 2}], "edges": []}, "nodes[0].x"),
    ({"nodes": [{"id": "a", "title": "x"}, {"id": "a", "title": "y"}], "edges": []}, "duplicate id"),
    ({"layers": [{"id": "l", "title": "L", "color": "red"}]}, "layers[0].color")])
def test_a_refusal_names_the_place_of_the_fault_and_nothing_is_written(env, change, place):
    r = _put(env(ENG), {"revision": 0, "name": "Wiring", "diagram": {**SMALL, **change}}, "wiring")
    assert r.status_code == 422 and place in r.json()["detail"]
    assert PS.entries("rig") == {}


def test_what_else_is_refused(env):
    c = env(ENG)
    assert _put(c, {"revision": 0, "diagram": SMALL}, "wiring").status_code == 422                       # a new diagram needs a name
    assert _put(c, {"name": "W", "diagram": SMALL}, "wiring").status_code == 422                         # and says that it is new
    assert _put(c, {"revision": 0, "name": "W", "diagram": SMALL}, "Wiring 1").status_code == 422
    assert _put(c, {"revision": 0, "name": "W", "diagram": SMALL, "version": 1}, "wiring").status_code == 422
    big = {**SMALL, "nodes": SMALL["nodes"] + [{"id": f"n{i}", "title": "x", "note": "y" * 2000} for i in range(300)]}
    assert _put(c, {"revision": 0, "name": "W", "diagram": big}, "wiring").status_code == 422
    assert _put(env(OUT), {"revision": 0, "name": "W", "diagram": SMALL}, "wiring").status_code == 403   # a customer looks
    assert _put(env("nobody@example.test"), {"revision": 0, "name": "W", "diagram": SMALL}, "wiring").status_code == 404
    assert env(OUT).patch("/api/projects/rig/schemas/main", headers=H, json={"first": True}).status_code == 403
    assert _get(env(OUT))["can_edit"] is False


def test_a_part_the_reader_may_not_open_is_nowhere(env):
    c = env(ENG)
    drawn = {**SMALL, "note": "See the Gearbox drawing", "layers": [{"id": "dc", "title": "DC power", "color": "#b91c1c"}],
             "groups": [{"id": "frame", "title": "Rear", "x": 0, "y": 0, "w": 900, "h": 900}],
             "nodes": [{"id": "bat", "part": "rig-battery", "x": 10, "y": 10, "w": 50, "h": 50, "note": "keep away from the wheel motor", "open": ["cable to the Inverter", "fuse"]},
                       {"id": "gear", "part": "rig-gearbox"}, {"id": "inv", "title": "Power stage", "project": "rig-inverter"},
                       {"id": "oil", "title": "Oil pump"}, {"id": "lamp", "title": "Lamp", "params": [["feeds", "Gearbox side"], ["power", "5 W"]]}, {"id": "g2", "title": "Gearbox stand"}],
             "edges": [{"from": "bat", "to": "gear", "layer": "dc"}, {"from": "oil", "to": "gear", "layer": "dc"},
                       {"from": "bat", "to": "lamp", "layer": "dc", "label": "along rig-gearbox"}, {"from": "bat", "to": "inv", "layer": "dc"}]}
    assert _put(c, {"revision": 0, "note": "gearbox added", "diagram": drawn}).status_code == 200
    assert _put(c, {"revision": 1, "note": "again", "diagram": drawn}).status_code == 200
    only = {"format": "project-diagram-1", "nodes": [{"id": "gear", "part": "rig-gearbox"}]}
    assert _put(c, {"revision": 0, "name": "Inside", "diagram": only}, "inside").status_code == 200
    assert _put(c, {"revision": 0, "name": "Gearbox oil", "diagram": SMALL}, "oil").status_code == 200
    assert _put(c, {"revision": 0, "name": "Oil", "diagram": SMALL}, "rig-gearbox").status_code == 200
    for person in (OUT, PART):
        c = env(person)
        answers = [_get(c), c.get("/api/projects/rig/schemas/main/versions/1", headers=H).json(), c.get("/api/projects/rig/schemas", headers=H).json(), _get(c, "oil")]
        text = json.dumps(answers).lower()
        for word in ("gearbox", "inverter", "wheel motor", "drive module", "oil pump", "power stage", "p-rig-wheel"):
            assert word not in text, (person, word)
        assert set(_rows(answers[0]["diagram"])) == {"frame", "bat", "lamp"} and answers[0]["diagram"]["edges"][0].get("label") is None
        assert _rows(answers[0]["diagram"])["bat"]["open"] == ["fuse"] and [s["id"] for s in answers[2]["schemas"]] == ["main", "oil"]
        for hidden in ("inside", "rig-gearbox"):
            assert c.get(f"/api/projects/rig/schemas/{hidden}", headers=H).status_code == 404
            assert c.get(f"/api/projects/rig/schemas/{hidden}/versions/1", headers=H).status_code == 404
    # an engineer of one part saves what they see, and nothing of the rest is lost
    c = env(PART)
    sent = _get(c)["diagram"]
    _rows(sent)["lamp"]["x"] = 333
    r = _put(c, {"revision": 2, "diagram": sent})
    assert r.status_code == 200 and "gearbox" not in r.text.lower()
    kept = PS.entries("rig")["main"]["diagram"]
    rows = _rows(kept)
    assert rows["lamp"]["x"] == 333 and rows["gear"]["part"] == "rig-gearbox" and rows["oil"] and rows["g2"] and kept["note"] == "See the Gearbox drawing"
    assert rows["bat"]["open"] == ["fuse", "cable to the Inverter"] and ["feeds", "Gearbox side"] in rows["lamp"]["params"] and len(kept["edges"]) == 4
    assert _put(c, {"revision": 3, "diagram": {**SMALL, "nodes": [{"id": "bat", "part": "rig-gearbox"}, {"id": "sw", "title": "x"}]}}).status_code == 422


def test_versions_are_seen_and_put_back_and_a_diagram_goes_to_the_archive(env):
    c = env(ENG)
    second = {**SMALL, "nodes": [{"id": "sw", "title": "Second"}, SMALL["nodes"][1]]}
    for n, d in enumerate((SMALL, second)):
        assert _put(c, {"revision": n, "name": "Wiring", "diagram": d}, "wiring").status_code == 200
    assert _rows(c.get("/api/projects/rig/schemas/wiring/versions/1", headers=H).json()["diagram"])["sw"]["title"] == "Main switch"
    r = _put(c, {"revision": 2, "version": 1, "note": "back"}, "wiring")
    assert r.status_code == 200 and r.json()["revision"] == 3 and _rows(r.json()["diagram"])["sw"]["title"] == "Main switch"
    assert [(v["revision"], v["note"]) for v in r.json()["versions"]] == [(3, "back"), (2, ""), (1, "")] and r.json()["versions"][0]["at"]
    assert _put(c, {"revision": 3, "version": 9}, "wiring").status_code == 404
    with (store.path_for("rig") / PS.HISTORY).open("a") as f:                  # a save that broke off between the two files
        f.write(json.dumps({"schema": "wiring", "revision": 4, "diagram": SMALL}) + "\n")
    assert c.get("/api/projects/rig/schemas/wiring/versions/4", headers=H).status_code == 404

    def patch(schema, body):
        return c.patch(f"/api/projects/rig/schemas/{schema}", headers=H, json=body)
    assert patch("wiring", {"first": True}).json()["first"] == "wiring"
    got = patch("wiring", {"name": "Cables", "archived": True}).json()
    assert [s["id"] for s in got["schemas"]] == ["main"] and got["first"] == "main" and got["archived"] == [{"id": "wiring", "name": "Cables"}]
    assert patch("wiring", {"archived": False}).json()["schemas"][1]["revision"] == 3
    assert patch("main", {"name": "x"}).status_code == 409 and patch("nothing", {"first": True}).status_code == 404 and patch("wiring", {}).status_code == 422


def test_a_diagram_document_becomes_the_first_version(env, monkeypatch, tmp_path):
    written = {**SMALL, "title": "Rig", "layers": [{"id": "can1", "title": "CAN 500 kbit/s", "color": "#1d4ed8"}],
               "groups": [{"id": "g", "title": "Power", "x": 0, "y": 0, "w": 500, "h": 300}],
               "nodes": [{"id": "a", "title": "A", "x": 20, "y": 40, "w": 190, "h": 64}, {"id": "b", "title": "B", "x": 700, "y": 40, "w": 190, "h": 64}],
               "edges": [{"id": "e1", "from": "a", "to": "b", "fromPort": "r4", "toPort": "l4", "layer": "can1", "mismatch": ["250 against 500 kbit/s"]}]}
    path = tmp_path / "f.json"
    path.write_text(json.dumps(written), encoding="utf-8")
    base = {"file_id": "f", "revision": 1}
    docs = [{**base, "id": "doc-1", "name": "Rig.diagram.json"}, {**base, "id": "doc-2", "name": "in.diagram.json", "internal": True}, {**base, "id": "doc-3", "name": "a.pdf"},
            {**base, "id": "doc-4", "name": "cost.diagram.json", "price_restricted": True}]
    monkeypatch.setattr(store, "load_documents", lambda pid: [dict(d) for d in docs])
    monkeypatch.setattr(store, "read_document_file", lambda pid, fid: path)
    c = env(ENG)
    assert c.get("/api/projects/rig/schemas", headers=H).json()["documents"] == [{"id": "doc-1", "name": "Rig.diagram.json"}]
    for closed in ("doc-2", "doc-3", "doc-4", "doc-9"):
        assert _put(c, {"revision": 0, "document": closed}).status_code == 404
    r = _put(c, {"revision": 0, "document": "doc-1"})
    assert r.status_code == 200, r.text
    d = r.json()["diagram"]
    assert _rows(d)["a"]["group"] == "g" and "group" not in _rows(d)["b"] and d["layers"][0]["kind"] == "signal" and d["edges"][0]["open"] == ["250 against 500 kbit/s"]
    assert c.get("/api/projects/rig/schemas", headers=H).json()["documents"] == []       # taken over once
    assert env(OUT).get("/api/projects/rig/schemas", headers=H).json()["documents"] == []


def test_a_diagram_is_internal_until_somebody_opens_it(env, monkeypatch, tmp_path):
    def listed(c):
        return {s["id"]: s.get("internal", False) for s in c.get("/api/projects/rig/schemas", headers=H).json()["schemas"]}
    path = tmp_path / "f.json"
    path.write_text(json.dumps(SMALL), encoding="utf-8")
    monkeypatch.setattr(store, "load_documents", lambda pid: [{"id": "doc-2", "name": "in.diagram.json", "internal": True, "file_id": "f", "revision": 1}])
    monkeypatch.setattr(store, "read_document_file", lambda pid, fid: path)
    c = env(ADMIN)
    assert c.get("/api/projects/rig/schemas", headers=H).json()["documents"] == [{"id": "doc-2", "name": "in.diagram.json", "internal": True}]
    assert _put(c, {"revision": 0, "document": "doc-2"}).json()["internal"] is True
    assert _put(c, {"revision": 0, "name": "Open", "internal": False, "diagram": SMALL}, "open").status_code == 200
    asked = _put(c, {"revision": 1, "document": "doc-2"}, "open")
    assert asked.status_code == 422 and "internal" in asked.json()["detail"]
    assert _put(c, {"revision": 0, "name": "Mine", "internal": "no", "diagram": SMALL}, "mine").status_code == 422
    assert listed(c) == {"main": True, "open": False}
    for who in (ENG, OUT):                                                     # they see the automatic one, and nothing of the other
        c = env(who)
        seen = _get(c)
        assert listed(c) == {"main": False, "open": False} and seen["automatic"] and seen["revision"] == 0 and not seen["versions"] and not seen["can_edit"]
        assert "Main switch" not in json.dumps(seen) and c.get("/api/projects/rig/schemas/main/versions/1", headers=H).status_code == 404
    c = env(ENG)
    assert _put(c, {"revision": 0, "diagram": SMALL}).status_code == 403 and _put(c, {"revision": 1, "version": 1}).status_code == 403
    assert _put(c, {"revision": 0, "name": "X", "internal": True, "diagram": SMALL}, "x").status_code == 422
    assert c.patch("/api/projects/rig/schemas/open", headers=H, json={"internal": True}).status_code == 403
    c = env(ADMIN)
    assert _put(c, {"revision": 1, "diagram": SMALL}).json()["internal"] is True                                             # it stays what it was
    assert c.patch("/api/projects/rig/schemas/main", headers=H, json={"internal": False}).status_code == 200
    c = env(OUT)
    assert [v["revision"] for v in _get(c)["versions"]] == [2] and c.get("/api/projects/rig/schemas/main/versions/1", headers=H).status_code == 404
    assert c.get("/api/projects/rig/schemas/main/versions/2", headers=H).status_code == 200


def test_a_diagram_of_an_agent_account_is_internal_by_default(env, monkeypatch):
    monkeypatch.setattr(users, "is_agent", lambda email: email == ENG)
    c = env(ENG)
    assert _put(c, {"revision": 0, "name": "Wiring", "diagram": SMALL}, "wiring").json()["internal"] is True and _get(c, "wiring")["revision"] == 1
    assert _put(c, {"revision": 0, "name": "Open", "internal": False, "diagram": SMALL}, "open").status_code == 200
    assert [s["id"] for s in env(OUT).get("/api/projects/rig/schemas", headers=H).json()["schemas"]] == ["main", "open"]


def test_a_hidden_name_does_not_come_with_a_refused_save(env):
    c = env(ENG)
    assert _put(c, {"revision": 0, "note": "x", "diagram": SMALL}).status_code == 200
    r = _put(env(PART), {"revision": 0, "diagram": SMALL})
    assert r.status_code == 409 and set(r.json()["detail"]) == {"message", "revision", "by", "at"} and "@" not in r.json()["detail"]["by"]
