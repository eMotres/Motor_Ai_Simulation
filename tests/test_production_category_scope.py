"""A factory member limited to part categories (owner 2026-12-15, TASK_oem_category_scope_and_quotes; design
``docs/OEM_CATEGORY_SCOPE_AND_QUOTES.md``, answers of the same day).

Pinned, for a member row ``{"role": "oem", "categories": ["cnc"]}`` (a CNC supplier):

* every production route that is not open to him answers exactly what a stranger gets (404 for the production's own routes), swept over
  every route of the app under ``/api/production/{die}/{config}``; outside the production: no die timeline, no bench tests, no project
  panel entry, no whole-motor model;
* he lists, opens and downloads only parts whose STORED category is ``cnc`` - their files, BOM lines, threads, proposals, revision lines and
  checklist items; a part without a category is hidden; a category change moves a part in or out at once;
* no money (cost view ``none`` even with ``share_costs_with_oem``; never the orders right), no member list, no other uploader;
* the zip carries his parts' files and no process document;
* revision e-mails only for revisions that touch his parts, with only their lines, mailed at once (he gets no digest); acknowledgement only
  for those revisions;
* the admin sets and previews the scope (the exact parts and files; the parts only PROPOSED as CNC listed apart);
* an unscoped factory member and the engineer see the whole production as before.
Synthetic data only."""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

ADMIN, ENG, OEM, SUP, SUP2, STRANGER = ("admin@example.com", "eng@example.com", "factory@example.com", "cnc@example.com",
                                        "cnc2@example.com", "stranger@example.com")
D, C = "Demo die", "M1"
F = {k: "file%s0000000000" % k for k in ("CncDrw", "CncStp", "CncDoc", "CncInt", "MagDrw", "Genrl", "Prop", "Mag2")}


def _write_data():
    from motor_ai_sim.production import store
    store.save_file(D, C, "parts.json", {"parts": [
        {"id": "pt_cnc1", "name": {"en": "Housing", "zh": "壳体"}, "category": "cnc", "material": "aluminium 6061", "drawing_files": [{"file_id": F["CncDrw"], "name": "Housing_M1_drawing_revA.pdf"}],
         "optional_step": {"file_id": F["CncStp"], "name": "Housing_M1_3d_revA.step"}},
        {"id": "pt_cnc2", "name": {"en": "Shaft", "zh": "轴"}, "category": "cnc", "material": "steel 42CrMo"},
        {"id": "pt_mag", "name": {"en": "Magnet", "zh": "磁钢"}, "category": "magnet", "material": "N42SH", "drawing_files": [{"file_id": F["MagDrw"], "name": "Magnet_M1_drawing_revA.pdf"}]},
        {"id": "pt_none", "name": {"en": "End cap", "zh": "端盖"}, "material": "aluminium 6061"},
    ]})
    store.save_file(D, C, "bom.json", {"rows": [{"part_id": p, "qty_per_motor": 1} for p in ("pt_cnc1", "pt_cnc2", "pt_mag", "pt_none")]})
    store.save_file(D, C, "costs.json", {"rows": [{"part_id": "pt_cnc1", "unit_price": 12.5, "currency": "CNY"},
                                                  {"part_id": "pt_mag", "unit_price": 3.0, "currency": "CNY"}], "extras": [], "margin_pct": 30.0})
    store.save_file(D, C, "documents.json", {"documents": [
        {"id": "doc_c", "file_id": F["CncDoc"], "part_id": "pt_cnc1", "name": "Housing tolerances.pdf", "uploader_email": ENG, "internal": False},
        {"id": "doc_ci", "file_id": F["CncInt"], "part_id": "pt_cnc1", "name": "Housing cost notes.pdf", "uploader_email": ENG, "internal": True},
        {"id": "doc_g", "file_id": F["Genrl"], "part_id": None, "name": "General notes.pdf", "uploader_email": ENG, "internal": False},
        {"id": "doc_m", "file_id": F["Mag2"], "part_id": "pt_mag", "name": "Magnet grade.pdf", "uploader_email": OEM, "internal": False},
    ]})
    for fid in F.values():
        store.save_uploaded_file(D, C, fid, b"%PDF-1.4 " + fid.encode())
    store.save_file(D, C, "threads.json", {"threads": [
        {"id": "th_c", "part_id": "pt_cnc1", "messages": [{"id": "m1", "author_email": ENG, "text": {"en": "check the bore"}}]},
        {"id": "th_m", "part_id": "pt_mag", "messages": [{"id": "m2", "author_email": OEM, "text": {"en": "grade?"}}]},
        {"id": "th_g", "part_id": None, "messages": [{"id": "m3", "author_email": ENG, "text": {"en": "general"}}]},
    ]})
    store.save_file(D, C, "proposals.json", {"proposals": [{"id": "pr_c", "part_id": "pt_cnc1", "text": {"en": "x"}},
                                                           {"id": "pr_m", "part_id": "pt_mag", "text": {"en": "y"}}]})
    store.save_file(D, C, "revisions.json", {"revisions": [
        {"number": "1.1", "date": "2026-12-01T00:00:00Z", "author_email": ENG, "summary": {"en": "cnc"},
         "changes": [{"en": "bore", "part_id": "pt_cnc1"}, {"en": "magnet grade", "part_id": "pt_mag"}],
         "files": {"new": [{"file_id": F["CncDoc"], "part_id": "pt_cnc1", "name": "Housing tolerances.pdf"},
                           {"file_id": F["Mag2"], "part_id": "pt_mag", "name": "Magnet grade.pdf"}], "superseded": []},
         "acknowledgements": [{"email": OEM, "time": "2026-12-02T00:00:00Z"}]},
        {"number": "1.2", "date": "2026-12-03T00:00:00Z", "author_email": ENG, "summary": {"en": "magnet only"},
         "changes": [{"en": "coating", "part_id": "pt_mag"}], "files": {"new": [], "superseded": []}, "acknowledgements": []},
    ]})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    from motor_ai_sim.motor_tests import model_source
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv("MOTRES_MOTOR_TESTS_ROOT", str(tmp_path / "motor_tests"))
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-category-scope-1234567")
    monkeypatch.delenv("CATALOG_GRANT_ALL_REGISTERED", raising=False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    monkeypatch.setattr(model_source, "collect", lambda die, config: {"available": False, "duties": [], "noload": [], "r_ref": None,
                                                                       "l_ref": None, "l_stator_only": None, "magnet": {"points": []},
                                                                       "mass_kg": None, "mech": None, "connection": "star",
                                                                       "has_bearings": False})
    U.create_user(ADMIN, "password-admin", role="admin", name="Admin")
    U.create_user(ENG, "password-eng", role="engineer", name="Engineer")
    for e, n in ((OEM, "Factory"), (SUP, "Cnc supplier"), (SUP2, "Cnc supplier two")):
        U.create_user(e, "password-" + n.replace(" ", ""), role="oem", name=n)
        U.set_nda(e, True, "2026-10-01", by=ADMIN)
    U.create_user(STRANGER, "password-stranger", role="oem", name="Stranger")
    U.set_nda(STRANGER, True, "2026-10-01", by=ADMIN)
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in (ADMIN, ENG, OEM, SUP, SUP2, STRANGER)}
    client = TestClient(app)
    r = client.post(f"/api/admin/production/{D}/{C}", headers=h[ADMIN], json={
        "title": {"en": "Motor", "zh": "电机", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
        "order_quantity": 10, "product_type": "motor",
        "members": [{"email": ENG, "role": "engineer"}, {"email": OEM, "role": "oem"}]})
    assert r.status_code == 200, r.text
    for e in (SUP, SUP2):
        r = client.post(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN], json={"email": e, "role": "oem", "categories": ["cnc"]})
        assert r.status_code == 200, r.text
    _write_data()
    return client, h


P = f"/api/production/{D}/{C}"


# ── the gate ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _fill(path: str) -> str:
    vals = {"die": D, "config": C, "file_id": F["MagDrw"], "part_id": "pt_mag", "thread_id": "th_m", "message_id": "m2",
            "rev_number": "1.2", "doc_id": "doc_m", "proposal_id": "pr_m", "email": OEM, "order_id": "or_x", "duty": "rated",
            "kind": "thermal", "token": "tok", "offer_id": "of_x", "invoice_id": "inv_x"}
    out = path
    for k, v in vals.items():
        out = out.replace("{%s}" % k, v)
    import re
    return re.sub(r"\{[^}]+\}", "x", out)


def test_every_route_outside_his_scope_answers_like_for_a_stranger(env):
    from motor_ai_sim.api import app
    from motor_ai_sim.production import scope
    client, h = env
    checked = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/production/{die}/{config}"):
            continue
        for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
            if (method, path[len("/api/production"):]) in scope.SCOPED_ROUTES:
                continue
            url = _fill(path)
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            got = client.request(method, url, headers=h[SUP], **kw)
            ref = client.request(method, url, headers=h[STRANGER], **kw)
            assert got.status_code == ref.status_code, (method, path, got.status_code, ref.status_code, got.text[:200])
            if ref.status_code != 200:                                      # a signed-in-only route (access, request_access) answers him too
                assert got.status_code in (401, 403, 404, 405, 422), (method, path, got.status_code)
            checked += 1
    assert checked > 80                                                     # the sweep really walked the module


def test_outside_the_production(env):
    client, h = env
    assert client.get(f"/api/production/{D}/timeline", headers=h[SUP]).json()["productions"] == []
    assert client.get(f"/api/production/{D}/timeline", headers=h[OEM]).json()["productions"]
    assert client.get(f"/api/motor-tests/{D}/{C}", headers=h[SUP]).status_code == 404
    assert client.get(f"/api/motor-tests/{D}/{C}", headers=h[OEM]).status_code == 200
    assert client.get("/api/model3d/models", headers=h[SUP]).status_code == 404
    assert client.get(f"/api/model3d/{D}/{C}/model.glb", headers=h[SUP]).status_code == 404
    lst = client.get("/api/production", headers=h[SUP]).json()["productions"]
    assert len(lst) == 1 and [m["email"] for m in lst[0]["members"]] == [SUP] and "share_costs_with_oem" not in lst[0]


# ── what he sees ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_header_lists_and_no_money(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "production.json", lambda d: d.update(share_costs_with_oem=True))
    head = client.get(P, headers=h[SUP]).json()
    assert [m["email"] for m in head["members"]] == [SUP] and head["cost_view"] == "none" and head["can_order_and_price"] is False
    assert head["scope"] == {"categories": ["cnc"]} and "order_rights" not in head
    assert [p["id"] for p in client.get(P + "/parts", headers=h[SUP]).json()["parts"]] == ["pt_cnc1", "pt_cnc2"]
    bom = client.get(P + "/bom", headers=h[SUP]).json()
    assert [r["part_id"] for r in bom["rows"]] == ["pt_cnc1", "pt_cnc2"]
    assert not any(k in json.dumps(bom) for k in ("unit_price", "margin", "line_total", "summary"))
    assert [p["part_id"] for p in client.get(P + "/part_files", headers=h[SUP]).json()["parts"]] == ["pt_cnc1", "pt_cnc2"]
    docs = client.get(P + "/documents", headers=h[SUP]).json()["documents"]
    assert [d["id"] for d in docs] == ["doc_c"] and "uploader_email" not in docs[0]
    # the unscoped factory member: everything as before (but not the internal document)
    assert len(client.get(P + "/parts", headers=h[OEM]).json()["parts"]) == 4
    assert {d["id"] for d in client.get(P + "/documents", headers=h[OEM]).json()["documents"]} == {"doc_c", "doc_g", "doc_m"}
    assert client.get(P, headers=h[OEM]).json()["cost_view"] == "cost"


def test_files_and_zip(env):
    client, h = env
    for fid in ("CncDrw", "CncStp", "CncDoc"):
        assert client.get(P + "/files/" + F[fid], headers=h[SUP]).status_code == 200, fid
    for fid in ("CncInt", "MagDrw", "Genrl", "Mag2"):
        assert client.get(P + "/files/" + F[fid], headers=h[SUP]).status_code == 404, fid
    z = client.get(P + "/documents.zip", headers=h[SUP])
    assert z.status_code == 200, z.text
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert not any(n.startswith("process/") for n in names) and "MANIFEST.txt" in names
    blob = b"".join(zipfile.ZipFile(io.BytesIO(z.content)).read(n) for n in names)
    assert F["CncDrw"].encode() in blob and F["MagDrw"].encode() not in blob and F["Genrl"].encode() not in blob
    x = client.get(P + "/bom.xlsx", headers=h[SUP])
    from openpyxl import load_workbook
    cells = " ".join(str(c.value) for ws in load_workbook(io.BytesIO(x.content)).worksheets for row in ws.iter_rows() for c in row if c.value)
    assert x.status_code == 200 and "Housing" in cells and "Magnet" not in cells and "End cap" not in cells


def test_category_change_moves_a_part_at_once(env):
    client, h = env
    ids = lambda: [p["id"] for p in client.get(P + "/parts", headers=h[SUP]).json()["parts"]]      # noqa: E731
    assert "pt_none" not in ids()                                            # no stored category: hidden (only proposed)
    assert client.patch(P + "/parts/pt_none", headers=h[ENG], json={"category": "cnc"}).status_code == 200
    assert "pt_none" in ids()
    assert client.patch(P + "/parts/pt_cnc2", headers=h[ENG], json={"category": "magnet"}).status_code == 200
    assert "pt_cnc2" not in ids()
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 200
    assert client.patch(P + "/parts/pt_cnc1", headers=h[ENG], json={"category": "other"}).status_code == 200
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 404


def test_threads_proposals_uploads(env):
    client, h = env
    assert [t["id"] for t in client.get(P + "/threads", headers=h[SUP]).json()["threads"]] == ["th_c"]
    assert client.post(P + "/threads", headers=h[SUP], json={"part_id": "pt_cnc2"}).status_code == 200
    assert client.post(P + "/threads", headers=h[SUP], json={"part_id": "pt_mag"}).status_code == 404
    assert client.post(P + "/threads", headers=h[SUP], json={"part_id": None}).status_code == 404
    assert client.post(P + "/threads/th_m/messages", headers=h[SUP], json={"text": {"en": "hi"}}).status_code == 404
    assert client.post(P + "/threads/th_g/read", headers=h[SUP], json={}).status_code == 404
    assert [p["id"] for p in client.get(P + "/proposals", headers=h[SUP]).json()["proposals"]] == ["pr_c"]
    assert client.post(P + "/proposals", headers=h[SUP], json={"part_id": "pt_mag", "text": {"en": "z"}}).status_code == 404
    up = lambda part: client.post(P + "/documents", headers=h[SUP], files={"file": ("photo.png", b"\x89PNG....", "image/png")},   # noqa: E731
                                  data={"part_id": part} if part else {})
    assert up("pt_cnc1").status_code == 200
    assert up("pt_mag").status_code == 404 and up(None).status_code == 404


def test_revisions_and_acknowledgement(env):
    client, h = env
    revs = client.get(P + "/revisions", headers=h[SUP]).json()["revisions"]
    assert [r["number"] for r in revs] == ["1.1"]
    assert [c["part_id"] for c in revs[0]["changes"]] == ["pt_cnc1"] and revs[0]["acknowledgements"] == []
    assert [f["part_id"] for f in revs[0]["files"]["new"]] == ["pt_cnc1"] and "author_email" not in revs[0]
    assert client.post(P + "/revisions/1.2/ack", headers=h[SUP], json={}).status_code == 404
    r = client.post(P + "/revisions/1.1/ack", headers=h[SUP], json={})
    assert r.status_code == 200 and [a["email"] for a in r.json()["acknowledgements"]] == [SUP]


def test_revision_mail_and_reminders(env):
    from motor_ai_sim.production import access, revision_ack, revision_alert, store
    _client, _h = env
    sent = []
    old = revision_alert.SEND
    revision_alert.SEND = lambda to, s, b: sent.append((to, b)) or "sent"
    try:
        prod = access.load_production(D, C)
        revs = store.load_file(D, C, "revisions.json")["revisions"]
        rec = revision_alert.deliver(D, C, prod, revs[0], ENG, urgent=False)
        rows = {r["email"]: r["mail"] for r in rec["recipients"]}
        assert rows[OEM] == revision_alert.DIGEST_STATUS and rows[SUP] == "sent"      # he gets no digest: mailed at once
        body = dict(sent)[SUP]
        assert "bore" in body and "magnet grade" not in body and "Magnet grade.pdf" not in body
        sent.clear()
        rec2 = revision_alert.deliver(D, C, prod, revs[1], ENG, urgent=True)
        assert {r["email"]: r["mail"] for r in rec2["recipients"]}[SUP] == revision_alert.OUT_OF_SCOPE and SUP not in dict(sent)
    finally:
        revision_alert.SEND = old
    pend = revision_ack.pending(D, C, prod, [dict(r, alert={"sent_at": "2026-12-01T00:00:00Z", "mode": "urgent"}) for r in revs], 2e9)
    assert {(p["number"], p["email"]) for p in pend if p["email"] == SUP} == {("1.1", SUP)}


def test_no_digest_for_him(env):
    from motor_ai_sim.digest import build
    from motor_ai_sim.production import access
    g = build.production_group(access.load_production(D, C))
    assert SUP not in {e for e, _r in g.members} and OEM in {e for e, _r in g.members}


def test_checklist(env):
    client, h = env
    items = client.get(P + "/checklist", headers=h[SUP]).json()["items"]
    assert {i["key"] for i in items} == {"part:pt_cnc1", "part:pt_cnc2"}
    assert client.put(P + "/checklist", headers=h[SUP], json={"key": "part:pt_mag", "status": "done"}).status_code == 404
    assert client.put(P + "/checklist", headers=h[SUP], json={"key": "sheet:motor_tests", "status": "done"}).status_code == 404
    assert len(client.get(P + "/checklist", headers=h[OEM]).json()["items"]) > 2


# ── the admin side ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_admin_sets_and_previews(env):
    from motor_ai_sim.production import access
    client, h = env
    pv = client.get(f"/api/admin/production/{D}/{C}/scope-preview?categories=cnc&email={OEM}", headers=h[ADMIN]).json()
    assert [p["id"] for p in pv["parts"]] == ["pt_cnc1", "pt_cnc2"] and pv["part_count"] == 2
    assert {f["file_id"] for f in pv["files"]} == {F["CncDrw"], F["CncStp"], F["CncDoc"]}
    assert pv["current"] is None
    assert client.get(f"/api/admin/production/{D}/{C}/scope-preview?categories=cnc", headers=h[SUP]).status_code in (401, 403, 404)
    r = client.post(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN], json={"email": ENG, "role": "engineer", "categories": ["cnc"]})
    assert r.status_code == 422
    # the bulk member write keeps a scope it is not told about
    members = access.load_production(D, C)["members"]
    assert client.put(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN],
                      json={"members": [{"email": m["email"], "role": m["role"]} for m in members]}).status_code == 200
    assert next(m for m in access.load_production(D, C)["members"] if m["email"] == SUP)["categories"] == ["cnc"]
    # taking the scope off: the whole production again
    assert client.post(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "categories": None}).status_code == 200
    assert len(client.get(P + "/parts", headers=h[SUP]).json()["parts"]) == 4


# ── fail closed (coordinator review 2026-12-15) ─────────────────────────────────────────────────────────────────────────────────

def _set_raw(value):
    """Write SUP's member row as a client or an old record might have it, bypassing the admin route."""
    from motor_ai_sim.production import store

    def put(d):
        for m in d.get("members") or []:
            if m.get("email") == SUP:
                m["categories"] = value
    store.mutate_file(D, C, "production.json", put)


def test_categories_that_clean_to_nothing_leave_him_scoped(env):
    from motor_ai_sim.production import scope
    client, h = env
    ids = lambda: [p["id"] for p in client.get(P + "/parts", headers=h[SUP]).json()["parts"]]      # noqa: E731
    _set_raw("CNC")
    assert ids() == ["pt_cnc1", "pt_cnc2"]                                     # case and spaces normalised
    _set_raw([" Cnc ", "unknown"])
    assert ids() == ["pt_cnc1", "pt_cnc2"]
    for raw in (["unknown"], [], ["a_category_removed_later"], 7, {"x": 1}):
        _set_raw(raw)
        assert ids() == [], raw                                                # scoped with NO parts, never the whole production
        assert client.get(P + "/files/" + F["MagDrw"], headers=h[SUP]).status_code == 404
        assert client.get(P + "/costs", headers=h[SUP]).status_code == 404
        assert client.get(P, headers=h[SUP]).json()["scope"] == {"categories": []}
    assert scope.clean_categories(None, "oem") is None and scope.clean_categories(["cnc"], "engineer") is None


def test_only_an_explicit_null_removes_the_limit(env):
    from motor_ai_sim.production import access
    client, h = env
    url = f"/api/admin/production/{D}/{C}/members"
    row = lambda: next(m for m in access.load_production(D, C)["members"] if m["email"] == SUP)       # noqa: E731
    assert client.post(url, headers=h[ADMIN], json={"email": SUP, "role": "oem", "categories": ["CNC"]}).status_code == 200
    assert row()["categories"] == ["cnc"]
    assert client.post(url, headers=h[ADMIN], json={"email": SUP, "role": "oem"}).status_code == 200      # no key: the stored scope stays
    assert row()["categories"] == ["cnc"]
    assert client.post(url, headers=h[ADMIN], json={"email": SUP, "role": "oem", "categories": ["nope"]}).status_code == 422
    assert client.post(url, headers=h[ADMIN], json={"email": SUP, "role": "oem", "categories": []}).status_code == 200
    assert row()["categories"] == [] and client.get(P + "/parts", headers=h[SUP]).json()["parts"] == []
    members = [{k: v for k, v in m.items() if k != "categories"} for m in access.load_production(D, C)["members"]]
    assert client.put(url, headers=h[ADMIN], json={"members": members}).status_code == 200                # bulk write without the key keeps it
    assert row()["categories"] == []
    members = [{**m, "categories": None} if m["email"] == SUP else m for m in members]
    assert client.put(url, headers=h[ADMIN], json={"members": members}).status_code == 200                # an explicit null removes it
    assert "categories" not in row() and len(client.get(P + "/parts", headers=h[SUP]).json()["parts"]) == 4
