"""The strength runs of a project: who sees and who computes, one full run through the queue, a run whose part has changed."""
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth, jobs
from motor_ai_sim import model3d as M
from motor_ai_sim.development import project_model3d as PM
from motor_ai_sim.development import store
from motor_ai_sim.routes import structural as R
from motor_ai_sim.structural import arrays, runs

from .grid import STEEL

cq = pytest.importorskip("cadquery")

ROLES = {"t-owner": ("owner@example.test", "user"), "t-customer": ("customer@example.test", "user"), "t-outsider": ("outsider@example.test", "user"),
         "t-staff": ("engineer@example.test", "engineer"), "t-admin": ("admin@example.test", "admin"), "t-oem": ("factory@example.test", "oem")}
URL = "/api/structural/proj1"
hdr = lambda who: {"Authorization": "Bearer " + who}


def bar(tmp_path, length=60.0):
    p = tmp_path / ("bar%g.step" % length)
    cq.exporters.export(cq.Workplane("XY").box(length, 20, 10, centered=False), str(p))
    return p.read_bytes()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("CAD_DOWNLOAD_LOG", str(tmp_path / "downloads.jsonl"))
    monkeypatch.setenv("MOTRES_SOLVE_ADMIN_ONLY", "0")

    def resolve(token):
        if not token:
            return None
        email, role = ROLES[token.split()[-1]]
        return {"email": email, "role": role}
    monkeypatch.setattr(auth, "resolve_user", resolve)
    monkeypatch.setattr(M, "can_download", lambda ident, rec=None: bool(ident.get("is_admin")))
    store.create_project({"id": "proj1", "title": "Pump", "customer_org": "Org", "status": "design", "created_at": "t", "updated_at": "t",
                          "owner_engineer": "owner@example.test", "linked_motors": [], "notes": "", "pending_invites": [],
                          "members": [{"email": "owner@example.test", "role": "owner"}, {"email": "customer@example.test", "role": "customer"}]})
    jobs.reset_queue()
    app = FastAPI()
    app.include_router(R.router)
    app.include_router(PM.router)
    yield TestClient(app)
    jobs.reset_queue()


def upload(client, data, who="t-staff", name="bracket_r1.step"):
    r = client.post(URL + "/upload", headers=hdr(who), files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()


def wait(client, url, who="t-staff", limit=90):
    end = time.time() + limit
    while time.time() < end:
        r = client.get(url, headers=hdr(who)).json()
        if r["status"] not in ("queued", "running"):
            return r
        time.sleep(0.2)
    raise AssertionError(r)


def reading(client, src, who="t-staff"):
    r = client.post(URL + "/geometry", headers=hdr(who), json={"kind": src["kind"], "id": src["id"]})
    assert r.status_code == 200, r.text
    out = wait(client, "%s/geometry/%s" % (URL, r.json()["key"]), who)
    assert out["status"] == "done", out
    return out


def plan(geo):
    wall = [f["id"] for f in geo["faces"] if f.get("normal") == [-1, 0, 0]]
    end = [f["id"] for f in geo["faces"] if f.get("normal") == [1, 0, 0]]
    return {"bodies": [{"material": STEEL}], "supports": [{"kind": "fixed", "faces": wall}], "modes": 1, "mesh": {"size": 8.0},
            "loads": [{"kind": "force", "faces": end, "vector": [0, 0, -100.0]}]}


def finished(client, g, who="t-staff", **kw):
    r = client.post(URL + "/runs", headers=hdr(who), json={"geometry": g["key"], "setup": plan(g["geometry"]), "name": "Bracket", **kw})
    assert r.status_code == 200, r.text
    return wait(client, "%s/runs/%s" % (URL, r.json()["id"]), who)


def test_one_run_from_the_upload_to_the_pdf(client, tmp_path):
    src = upload(client, bar(tmp_path))
    g = reading(client, src)
    assert len(g["geometry"]["faces"]) == 6 and g["geometry"]["source"]["sha256"] == src["sha256"]
    r = finished(client, g)
    assert r["status"] == "done", r
    # E 210000, 100 N at 60 mm, 20 x 10: F l3 / 3 E I + shear
    assert r["summary"]["u"] == pytest.approx(100 * 60 ** 3 / (3 * 210000 * 20 * 1000 / 12), rel=0.04)
    assert r["summary"]["upper_bound"] is True and r["outdated"] is False and r["result"]["balance"] < 1e-6
    assert client.get("%s/runs/%s/report.pdf" % (URL, r["id"]), headers=hdr("t-staff")).content[:5] == b"%PDF-"
    f = tmp_path / "f.bin"
    f.write_bytes(client.get("%s/runs/%s/fields.bin" % (URL, r["id"]), headers=hdr("t-staff")).content)
    assert {"pos", "tri", "u0", "vm0", "mode0"} <= set(arrays.read(f))
    # the same STEP is read once
    assert client.post(URL + "/geometry", headers=hdr("t-staff"), json={"kind": "upload", "id": src["id"]}).json()["status"] == "done"
    # the run belongs to no motor of the catalogue, whatever is loaded
    assert jobs.queue().status(r["id"]).target == {}
    kinds = [json.loads(x)["action"] for x in (tmp_path / "projects" / "proj1" / "audit.jsonl").read_text().splitlines()]
    assert {"structural.upload", "structural.run"} <= set(kinds)

    # a longer part comes in as the next revision: the run says so, and its set-up finds the faces again
    two = upload(client, bar(tmp_path, 80.0), name="bracket_r2.step")
    now = client.get("%s/runs/%s" % (URL, r["id"]), headers=hdr("t-staff")).json()
    assert now["outdated"] is True and now["why"] == "newer"
    g2 = reading(client, two)
    m = client.post("%s/runs/%s/match" % (URL, r["id"]), headers=hdr("t-staff"), json={"geometry": g2["key"]}).json()
    assert all(v["state"] in ("same", "changed") for v in m["faces"].values()) and m["bodies"] == [0]
    assert client.get(URL + "/runs", headers=hdr("t-staff")).json()["runs"][0]["outdated"] is True


def test_the_report_of_everything_a_set_up_can_hold(client, tmp_path):
    """Bolts with a seat, a spring support, a joint with a stiffness, a mass and every kind of load: one page, and it is there."""
    plate = cq.Workplane("XY").box(80, 40, 10, centered=(True, True, False)).faces(">Z").workplane().pushPoints([(-30, 0), (30, 0)]).hole(8)
    block = cq.Workplane("XY").box(30, 30, 20, centered=(True, True, False)).translate((0, 0, 10))
    cq.exporters.export(cq.Workplane(cq.Compound.makeCompound([plate.val(), block.val()])), str(tmp_path / "stand.step"))
    g = reading(client, upload(client, (tmp_path / "stand.step").read_bytes(), name="stand_r1.step"))
    faces = g["geometry"]["faces"]
    walls = [f["id"] for f in faces if f.get("hole")]
    top = [f["id"] for f in faces if f.get("normal") == [0, 0, 1] and f["centre"][2] > 29]
    side = [f["id"] for f in faces if f.get("normal") == [1, 0, 0] and f["body"] == faces[top[0]]["body"]]
    setup = {"bodies": [{"material": STEEL}] * 2, "modes": 2, "mesh": {"size": 8.0}, "power_w": 1000,
             "supports": [{"kind": "bolts", "name": "Two bolts", "faces": walls, "hold": "seat", "seat_d": 14.0, "end": 0, "k": [1e5, 1e5, 2e5]}],
             "joints": [{"name": "Glue", "a": 0, "b": 1, "k": [1e6, 1e6, 1e6]}],
             "masses": [{"name": "Rotor", "faces": top, "kg": 1.0, "inertia": [1e-4, 1e-4, 1e-4], "centre": [0, 0, 40], "link": "spread"}],
             "loads": [{"kind": "g", "case": "shock", "vector": [10, 0, 0]}, {"kind": "force", "case": "shock", "faces": side, "vector": [-100, 0, 0]},
                       {"kind": "torque", "case": "turn", "faces": top, "vector": [0, 0, 2]}, {"kind": "pressure", "case": "press", "faces": top, "mpa": 0.5},
                       {"kind": "temperature", "case": "warm", "dT": 50}]}
    r = client.post(URL + "/runs", headers=hdr("t-staff"), json={"geometry": g["key"], "setup": setup, "name": "Stand"})
    assert r.status_code == 200, r.text
    r = wait(client, "%s/runs/%s" % (URL, r.json()["id"]))
    assert r["status"] == "done", r
    assert [c["case"] for c in r["result"]["fine"]["cases"]] == ["shock", "turn", "press", "warm"]
    assert max(c["balance"] for c in r["result"]["fine"]["cases"]) < 1e-6, "heat alone too: nothing is put on from outside"
    assert r["summary"]["upper_bound"] is False
    pdf = client.get("%s/runs/%s/report.pdf" % (URL, r["id"]), headers=hdr("t-staff")).content
    assert pdf[:5] == b"%PDF-" and pdf.count(b"/Type /Page\n") == 1


def test_who_sees_and_who_computes(client, tmp_path):
    data = bar(tmp_path)
    src = upload(client, data)
    g = reading(client, src)
    r = finished(client, g)
    one = "%s/runs/%s" % (URL, r["id"])
    # staff work is internal until staff say otherwise
    for who in ("t-owner", "t-customer"):
        assert client.get(URL + "/runs", headers=hdr(who)).json()["runs"] == [] and client.get(one, headers=hdr(who)).status_code == 404
        assert client.get(one + "/fields.bin", headers=hdr(who)).status_code == 404
        assert client.get("%s/geometry/%s" % (URL, g["key"]), headers=hdr(who)).status_code == 404
        assert client.get(URL + "/sources", headers=hdr(who)).json()["sources"] == []
    assert client.get(URL + "/runs", headers=hdr("t-outsider")).status_code in (403, 404)
    assert client.get(URL + "/runs", headers=hdr("t-oem")).status_code in (403, 404)
    assert client.get(URL + "/runs").status_code == 401
    # a customer who is not the owner of the project reads and does not change
    cust = hdr("t-customer")
    assert client.post(URL + "/upload", headers=cust, files={"file": ("a.step", data)}).status_code == 403
    assert client.post(URL + "/geometry", headers=cust, json={"kind": "upload", "id": src["id"]}).status_code == 403
    assert client.patch(one, headers=hdr("t-staff"), json={"internal": False}).status_code == 200
    seen = client.get(one, headers=cust).json()
    assert seen["status"] == "done" and "internal" not in seen and "author" not in seen
    assert client.get(one + "/fields.bin", headers=cust).status_code == 200
    assert client.get("%s/geometry/%s/surface.bin" % (URL, g["key"]), headers=cust).status_code == 200
    assert {json.loads(x)["kind"] for x in (tmp_path / "downloads.jsonl").read_text().splitlines()} == {"project_structural_view"}
    assert client.patch(one, headers=cust, json={"name": "x"}).status_code == 403
    assert client.patch(one, headers=hdr("t-owner"), json={"internal": True}).status_code == 403
    assert client.post(one + "/stop", headers=cust).status_code == 403
    # archived: gone for the customer side, still there for staff
    assert client.patch(one, headers=hdr("t-owner"), json={"archived": True}).status_code == 200
    assert client.get(one, headers=cust).status_code == 404 and client.get(one, headers=hdr("t-staff")).status_code == 200


def test_who_may_only_look_changes_nothing(client, tmp_path):
    """Every route that starts, stops, renames, archives or adds something, tried by a member who may only look (the customer role)."""
    data = bar(tmp_path)
    src = upload(client, data, "t-owner")
    g = reading(client, src, "t-owner")
    r = finished(client, g, "t-owner")
    look, one = hdr("t-customer"), "%s/runs/%s" % (URL, r["id"])
    before = client.get(URL + "/runs", headers=look).json()
    assert [x["id"] for x in before["runs"]] == [r["id"]] and before["can_edit"] is False
    tries = [client.post(URL + "/upload", headers=look, files={"file": ("a.step", data)}),
             client.post(URL + "/geometry", headers=look, json={"kind": "upload", "id": src["id"]}),
             client.post(URL + "/runs", headers=look, json={"geometry": g["key"], "setup": plan(g["geometry"]), "name": "Mine"}),
             client.post(one + "/stop", headers=look), client.patch(one, headers=look, json={"name": "x"}), client.patch(one, headers=look, json={"archived": True})]
    assert [t.status_code for t in tries] == [403] * len(tries)
    # there is no route that deletes, for nobody
    assert {client.delete(one, headers=hdr(w)).status_code for w in ("t-customer", "t-owner", "t-admin")} == {405}
    assert client.get(URL + "/runs", headers=look).json() == before


def test_a_run_on_a_project_model_is_as_visible_as_the_model(client, tmp_path):
    row = client.post("/api/projects/proj1/model3d", headers=hdr("t-staff"), files={"file": ("bracket.step", bar(tmp_path))}, data={"revision": "A"}).json()
    src = next(s for s in client.get(URL + "/sources", headers=hdr("t-staff")).json()["sources"] if s["kind"] == "model3d")
    assert src["id"] == row["id"] and src["newest"] is True
    r = finished(client, reading(client, src), internal=False)
    assert client.get("%s/runs/%s" % (URL, r["id"]), headers=hdr("t-customer")).status_code == 404            # the model is internal
    assert client.patch("/api/projects/proj1/model3d/" + row["id"], headers=hdr("t-staff"), json={"visible_to_customer": True}).status_code == 200
    assert client.get("%s/runs/%s" % (URL, r["id"]), headers=hdr("t-customer")).status_code == 200


def test_a_part_out_of_the_cad_model_of_a_linked_motor(client, tmp_path, monkeypatch):
    """Chosen bodies of the motor's STEP; whoever may not download that STEP sees neither the source nor a run on it, shared or not."""
    die, config, mid = "TRIAL 100_20", "L20", "TRIAL_100_20_L20"
    d = tmp_path / "cad" / die / config
    d.mkdir(parents=True)
    a = cq.Assembly()
    a.add(cq.Workplane("XY").box(60, 20, 10, centered=False), name="Housing")
    a.add(cq.Workplane("XY").box(10, 10, 10, centered=False).translate((0, 0, 40)), name="Shaft")
    a.save(str(d / (mid + "_active.step")))
    (d / (mid + "_full.glb")).write_bytes(b"glTF")
    files = {f.name: {"sha256": M.sha256_bytes(f.read_bytes()), "bytes": f.stat().st_size} for f in d.iterdir()}
    (d / "manifest.json").write_text(json.dumps({"motor_id": mid, "die": die, "config": config, "built_at": "2026-12-01T00:00:00+00:00", "template": {"version": "A.1"}, "files": files}))
    monkeypatch.setenv("MOTRES_CAD_ROOT", str(tmp_path / "cad"))
    monkeypatch.setattr("motor_ai_sim.motor_access.may_see_config", lambda *_: True)         # everybody here may look at the motor; its STEP is another right
    store.mutate_project("proj1", lambda p: p.update(linked_motors=[{"die": die, "config": config, "status": "current"}]))
    of = lambda who: [s for s in client.get(URL + "/sources", headers=hdr(who)).json()["sources"] if s["kind"] == "motor"]
    assert of("t-customer") == [] and of("t-owner") == []
    src = of("t-staff")[0]
    assert src["id"] == die + "/" + config and src["sha256"] == files[mid + "_active.step"]["sha256"] and src["revision"] == "A.1"
    whole = reading(client, src)
    assert [b["name"] for b in whole["geometry"]["bodies"]] == ["Housing", "Shaft"]
    r = client.post(URL + "/geometry", headers=hdr("t-staff"), json={"kind": "motor", "id": src["id"], "bodies": [0]})
    g = wait(client, "%s/geometry/%s" % (URL, r.json()["key"]))
    assert g["status"] == "done" and [b["name"] for b in g["geometry"]["bodies"]] == ["Housing"] and g["key"] != whole["key"]
    r = finished(client, g, internal=False)
    assert r["status"] == "done" and r["source"]["kind"] == "motor" and r["outdated"] is False
    for who in ("t-owner", "t-customer"):
        assert client.get(URL + "/runs", headers=hdr(who)).json()["runs"] == []
        for what in ("runs/" + r["id"], "runs/%s/fields.bin" % r["id"], "runs/%s/report.pdf" % r["id"], "geometry/" + g["key"]):
            assert client.get(URL + "/" + what, headers=hdr(who)).status_code == 404, what
        assert client.post(URL + "/geometry", headers=hdr(who), json={"kind": "motor", "id": src["id"]}).status_code in (403, 404)
    # the motor is built again with other dimensions: the run stays and says so
    files[mid + "_active.step"]["sha256"] = "0" * 64
    (d / "manifest.json").write_text(json.dumps({"motor_id": mid, "die": die, "config": config, "files": files}))
    assert client.get("%s/runs/%s" % (URL, r["id"]), headers=hdr("t-staff")).json()["outdated"] is True


def test_only_who_may_solve_starts_a_calculation(client, tmp_path, monkeypatch):
    src = upload(client, bar(tmp_path))
    monkeypatch.setattr(jobs, "require_solve_allowed", lambda: auth.refuse_solve_unless_admin({"id": "engineer@example.test", "is_admin": False}))
    monkeypatch.setenv("MOTRES_SOLVE_ADMIN_ONLY", "1")
    assert client.post(URL + "/geometry", headers=hdr("t-staff"), json={"kind": "upload", "id": src["id"]}).status_code == 403


@pytest.mark.parametrize("name,data,code", [("a.step", b"MZ\x90 not a step", 422), ("a.exe", b"ISO-10303-21;", 422), ("..\\..\\x.step", b"ISO-10303-21;\nHEADER;\n", 200)])
def test_what_an_upload_may_be(client, tmp_path, name, data, code):
    r = client.post(URL + "/upload", headers=hdr("t-staff"), files={"file": (name, data)})
    assert r.status_code == code, r.text
    if code == 200:
        assert "\\" not in r.json()["name"] and "/" not in r.json()["name"]
    left = list((tmp_path / "projects" / "proj1" / "structural" / "files").glob("*")) if code != 200 else []
    assert left == []


def test_a_file_that_is_no_part_ends_with_a_sentence(client):
    src = upload(client, b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
    r = client.post(URL + "/geometry", headers=hdr("t-staff"), json={"kind": "upload", "id": src["id"]}).json()
    out = wait(client, "%s/geometry/%s" % (URL, r["key"]))
    assert out["status"] == "failed" and out["error"] and "Traceback" not in out["error"]
    assert client.post(URL + "/runs", headers=hdr("t-staff"), json={"geometry": r["key"], "setup": {}}).status_code == 409


def test_keys_and_ids_from_the_address_never_leave_the_folder(client):
    h = hdr("t-staff")
    for bad in ("..", "%2e%2e", "0" * 23, "g" * 24, "..%2f..%2fproject"):
        assert client.get("%s/geometry/%s" % (URL, bad), headers=h).status_code in (404, 405)
        assert client.get("%s/runs/%s" % (URL, bad), headers=h).status_code in (404, 405)
    assert client.post(URL + "/geometry", headers=h, json={"kind": "file", "id": "/etc/passwd"}).status_code == 422
    assert client.post(URL + "/geometry", headers=h, json={"kind": "upload", "id": "../runs.json"}).status_code == 404


def test_stop(client, tmp_path):
    g = reading(client, upload(client, bar(tmp_path)))
    slow = plan(g["geometry"]); slow["mesh"] = {"size": 1.6}
    rid = client.post(URL + "/runs", headers=hdr("t-staff"), json={"geometry": g["key"], "setup": slow}).json()["id"]
    assert client.post("%s/runs/%s/stop" % (URL, rid), headers=hdr("t-staff")).status_code == 200
    out = wait(client, "%s/runs/%s" % (URL, rid), limit=30)
    assert out["status"] == "stopped" and not (runs.folder("proj1") / "runs" / rid).exists()


@pytest.mark.parametrize("a,b,same", [("Bracket_r1.step", "bracket_R2.STP", True), ("housing v3.step", "housing v12.step", True),
                                      ("plate_2026-11-02.step", "plate_2026-12-01.step", True), ("bracket.step", "bracket_left.step", False),
                                      ("part_rev_A.step", "part_rev_B.step", True), ("m8.step", "m10.step", False)])
def test_revisions_of_one_part_by_name(a, b, same):
    assert (runs.stem(a) == runs.stem(b)) is same
