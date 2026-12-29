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
    monkeypatch.setenv("SUPPORT_STORE_DIR", str(tmp_path / "support"))      # a request for access is a support ticket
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
    models = client.get("/api/model3d/models", headers=h[SUP])                 # the list: never his motor (other motors stay, F6)
    assert models.status_code == 200 and not any(m.get("die") == D and m.get("config") == C for m in models.json().get("models", []))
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


def test_the_preview_says_who_is_mailed_at_the_publish(env, monkeypatch):
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")
    """The page said "in the daily digest" for everybody, while the supplier limited to a category gets no digest and is mailed at once."""
    from motor_ai_sim.production import access, revision_alert, store
    prod, revs = access.load_production(D, C), store.load_file(D, C, "revisions.json")["revisions"]
    when = {r["email"]: r.get("when") for r in revision_alert.preview(D, C, prod, revs[0])["recipients"]}
    assert when[SUP] == "now" and when[OEM] is None and when[ENG] is None
    when = {r["email"]: r.get("when") for r in revision_alert.preview(D, C, prod, revs[1])["recipients"]}      # a magnet only
    assert when[SUP] == revision_alert.OUT_OF_SCOPE and when[OEM] is None


def test_revision_mail_and_reminders(env, monkeypatch):
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")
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


# ── independent review (Astra, 2026-12-15): one test per finding ─────────────────────────────────────────────────────────────────

SHARED, ASM, GRANT, MAGNEW = "fileShared000000000", "fileAsmDrw000000000", "fileGrant0000000000", "fileMagNew000000000"


def _extra():
    """A STEP shared by a CNC part and the magnet, an assembly row stamped cnc, a document an editor shared with CNC, a CNC drawing
    replaced by a magnet file, a checklist evidence on a general document."""
    from motor_ai_sim.production import store
    for fid in (SHARED, ASM, GRANT, MAGNEW):
        store.save_uploaded_file(D, C, fid, b"%PDF-1.4 " + fid.encode())

    def parts(d):
        for p in d["parts"]:
            if p["id"] == "pt_cnc2":
                p["optional_step"] = {"file_id": SHARED, "name": "Common_M1_3d_revA.step"}
                p["parent_id"] = "pt_asm"
                p["drawing_files"] = [{"file_id": F["CncInt"], "name": "Shaft_internal.pdf"}]
            if p["id"] == "pt_mag":
                p["optional_step"] = {"file_id": SHARED, "name": "Common_M1_3d_revA.step"}
                p["drawing_files"] = p.get("drawing_files", []) + [{"file_id": MAGNEW, "name": "Magnet secret rev B.pdf"}]   # the magnet's own file
        d["parts"].append({"id": "pt_asm", "name": {"en": "Rotor assembly", "zh": "转子组件"}, "kind": "assembly", "category": "cnc",
                           "drawing_files": [{"file_id": ASM, "name": "Rotor_M1_drawing_revA.pdf"}]})
    store.mutate_file(D, C, "parts.json", parts)
    store.mutate_file(D, C, "documents.json", lambda d: d["documents"].extend([
        {"id": "doc_grant", "file_id": GRANT, "part_id": None, "name": "Anodising spec.pdf", "uploader_email": ENG, "internal": False,
         "for_categories": ["cnc"]},
        {"id": "doc_cold", "file_id": F["CncDoc"], "part_id": "pt_cnc1", "name": "Housing tolerances.pdf", "uploader_email": ENG,
         "internal": False, "status": "superseded", "superseded_by": {"file_id": MAGNEW, "name": "Magnet secret rev B.pdf", "revision": "1.3"}}]) or None)

    def revs(d):
        d["revisions"].append({"number": "1.3", "date": "2026-12-05T00:00:00Z", "author_email": ENG,
                               "summary": {"en": "Production-wide: new magnet supplier"},
                               "changes": [{"en": "bore tolerance", "part_id": "pt_cnc1"}],
                               "files": {"new": [], "superseded": [{"file_id": F["CncDoc"], "part_id": "pt_cnc1", "name": "Housing tolerances.pdf",
                                                                     "replaced_by": {"file_id": MAGNEW, "name": "Magnet secret rev B.pdf"}}]},
                               "acknowledgements": []})
    store.mutate_file(D, C, "revisions.json", revs)


def test_f3_files_shared_with_hidden_parts_and_assembly_rows_are_not_his(env):
    client, h = env
    _extra()
    assert client.get(P + "/files/" + SHARED, headers=h[SUP]).status_code == 404
    assert client.get(P + "/files/" + ASM, headers=h[SUP]).status_code == 404
    assert client.get(P + "/files/" + GRANT, headers=h[SUP]).status_code == 200            # shared with his category on purpose
    assert "pt_asm" not in [p["id"] for p in client.get(P + "/parts", headers=h[SUP]).json()["parts"]]
    names = zipfile.ZipFile(io.BytesIO(client.get(P + "/documents.zip", headers=h[SUP]).content)).namelist()
    assert not any("Common" in n or "Rotor" in n for n in names)
    pv = client.get(f"/api/admin/production/{D}/{C}/scope-preview?categories=cnc", headers=h[ADMIN]).json()
    assert SHARED in {f["file_id"] for f in pv["shared_hidden"]} and SHARED not in {f["file_id"] for f in pv["files"]}


def test_f5_parts_projection(env):
    client, h = env
    _extra()
    shaft = next(p for p in client.get(P + "/parts", headers=h[SUP]).json()["parts"] if p["id"] == "pt_cnc2")
    assert "parent_id" not in shaft and shaft["drawing_files"] == [] and shaft["optional_step"] is None
    assert F["CncInt"] not in json.dumps(shaft)


def test_f2_revision_summary_replacement_and_warning(env):
    from motor_ai_sim.production import access, revision_alert, store
    client, h = env
    _extra()
    rev = next(r for r in client.get(P + "/revisions", headers=h[SUP]).json()["revisions"] if r["number"] == "1.3")
    assert rev["summary"] == {"en": "Changes to your parts", "zh": "您的零件有变更"}
    assert rev["files"]["superseded"][0]["replaced_by"] is None and "Magnet secret" not in json.dumps(rev)
    sent = []
    old = revision_alert.SEND
    revision_alert.SEND = lambda to, s, b: sent.append((to, b)) or "sent"
    try:
        r13 = next(r for r in store.load_file(D, C, "revisions.json")["revisions"] if r["number"] == "1.3")
        revision_alert.deliver(D, C, access.load_production(D, C), r13, ENG, urgent=True)
    finally:
        revision_alert.SEND = old
    body = dict(sent)[SUP]
    assert "Production-wide" not in body and "Magnet secret" not in body and dict(sent)[OEM].count("Magnet secret") >= 1
    w = client.get(P + "/files/" + F["CncDoc"], headers=h[SUP])
    assert w.status_code == 409 and "Magnet secret" not in w.text


def test_f4_checklist_evidence_and_identity(env):
    from motor_ai_sim.production import store
    client, h = env
    items = {i["key"]: i for i in client.get(P + "/checklist", headers=h[ENG]).json()["items"]}
    assert "part:pt_cnc1" in items
    r = client.put(P + "/checklist", headers=h[ENG], json={"key": "part:pt_cnc1", "status": "done", "evidence": {"doc_id": "doc_g", "note": "see general notes"}})
    assert r.status_code == 200, r.text
    mine = next(i for i in client.get(P + "/checklist", headers=h[SUP]).json()["items"] if i["key"] == "part:pt_cnc1")
    assert mine["evidence"] is None and ENG not in json.dumps(mine)
    x = client.get(P + "/checklist.xlsx", headers=h[SUP])
    from openpyxl import load_workbook
    cells = " ".join(str(c.value) for ws in load_workbook(io.BytesIO(x.content)).worksheets for row in ws.iter_rows() for c in row if c.value)
    assert "General notes" not in cells and "see general notes" not in cells and ENG not in cells
    del store


def test_f6_model_refused_only_for_his_motor(env, monkeypatch):
    from motor_ai_sim import motor_access as MA
    from motor_ai_sim.production import scope
    from motor_ai_sim.routes import model3d as R
    _client, h = env
    monkeypatch.setattr(R.M, "find", lambda die, config: {"die": die, "config": config})
    monkeypatch.setattr(MA, "may_see_config", lambda access, die, config: True)
    assert scope.scoped_for_motor(SUP, D, C) and not scope.scoped_for_motor(SUP, "Other die", "M2")
    with pytest.raises(Exception) as e:
        R._entry_for(h[SUP]["Authorization"], D, C)
    assert getattr(e.value, "status_code", None) == 404
    assert R._entry_for(h[SUP]["Authorization"], "Other die", "M2") == {"die": "Other die", "config": "M2"}


def test_f7_other_people_are_role_labels(env):
    client, h = env
    th = client.get(P + "/threads", headers=h[SUP]).json()["threads"]
    text = json.dumps(th)
    assert ENG not in text and "MOTRES engineer" in text and set(th[0].get("names") or {}) <= {SUP}
    r = client.post(P + "/threads/th_c/messages", headers=h[SUP], json={"text": {"en": "ok", "zh": "好"}})
    assert r.status_code == 200 and ENG not in r.text
    client.post(P + "/proposals", headers=h[ENG], json={"part_id": "pt_cnc1", "text": {"en": "z"}})
    assert ENG not in json.dumps(client.get(P + "/proposals", headers=h[SUP]).json())
    assert ENG in json.dumps(client.get(P + "/threads", headers=h[OEM]).json())          # unchanged for an unscoped member


def test_f8_no_spec_block_and_f1_bulk_refuses_unknown_ids(env):
    from motor_ai_sim.production import access
    client, h = env
    assert "spec" not in client.get(P + "/bom", headers=h[SUP]).json()
    members = access.load_production(D, C)["members"]
    bad = [{**m, "categories": ["cnc", "unknown"]} if m["email"] == SUP else m for m in members]
    assert client.put(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN], json={"members": bad}).status_code == 422
    assert client.post(f"/api/admin/production/{D}/{C}/members", headers=h[ADMIN],
                       json={"email": SUP, "role": "oem", "categories": ["unknown"]}).status_code == 422


# ── independent review, round 2 (R1 - R8) ────────────────────────────────────────────────────────────────────────────────────

def test_r1_preview_keeps_three_states(env):
    client, h = env
    base = f"/api/admin/production/{D}/{C}/scope-preview"
    assert client.get(base, headers=h[ADMIN]).json()["whole_production"] is True                # absent = All
    none = client.get(base + "?categories=", headers=h[ADMIN]).json()                            # present, empty = no part
    assert none.get("whole_production") is not True and none["part_count"] == 0 and none["files"] == []
    assert client.get(base + "?categories=CNC", headers=h[ADMIN]).json()["part_count"] == 2


def test_r2_archived_rows_follow_the_file_rule(env):
    client, h = env
    _extra()
    from motor_ai_sim.production import store
    store.mutate_file(D, C, "documents.json", lambda d: [x.update(archived_by=ENG, archive_reason="replaced by Magnet secret rev B")
                                                         for x in d["documents"] if x["id"] == "doc_cold"] and None)
    rows = client.get(P + "/documents?archived=1", headers=h[SUP]).json()["documents"]
    cold = next(x for x in rows if x["id"] == "doc_cold")
    assert "superseded_by" not in cold and "archive_reason" not in cold and cold.get("archived_by") == "MOTRES engineer"
    assert "Magnet secret" not in json.dumps(rows) and ENG not in json.dumps(rows)


def test_r3_old_superseded_file_follows_the_file_rule(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "revisions.json", lambda d: d["revisions"].append({
        "number": "1.4", "date": "2026-12-06T00:00:00Z", "summary": {"en": "x"}, "changes": [{"en": "y", "part_id": "pt_cnc1"}],
        "files": {"new": [], "superseded": [{"file_id": F["CncInt"], "part_id": "pt_cnc1", "name": "Housing cost notes.pdf",
                                             "replaced_by": {"file_id": F["CncDrw"], "name": "Housing_M1_drawing_revA.pdf"}}]},
        "acknowledgements": []}) or None)
    r = next(x for x in client.get(P + "/revisions", headers=h[SUP]).json()["revisions"] if x["number"] == "1.4")
    assert r["files"]["superseded"] == [] and "cost notes" not in json.dumps(r)


def test_r4_thread_attachments_follow_the_file_rule(env):
    from motor_ai_sim.production import store
    client, h = env

    def attach(d):
        for t in d["threads"]:
            if t["id"] == "th_c":
                t["messages"][0]["attachments"] = [{"file_id": F["CncDrw"], "name": "Housing.pdf"}, {"file_id": F["MagDrw"], "name": "Magnet.pdf"}]
    store.mutate_file(D, C, "threads.json", attach)
    th = next(t for t in client.get(P + "/threads", headers=h[SUP]).json()["threads"] if t["id"] == "th_c")
    assert [a["file_id"] for a in th["messages"][0]["attachments"]] == [F["CncDrw"]]
    ans = client.post(P + "/threads/th_c/messages", headers=h[SUP], json={"text": {"en": "ok", "zh": "好"}})
    assert ans.status_code == 200 and F["MagDrw"] not in ans.text and "Magnet.pdf" not in ans.text


def test_r5_a_nested_replacement_reference_counts(env):
    from motor_ai_sim.production import store
    client, h = env
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 200
    store.mutate_file(D, C, "documents.json", lambda d: d["documents"].append(
        {"id": "doc_mag_old", "file_id": F["Mag2"], "part_id": "pt_mag", "name": "Magnet old.pdf", "status": "superseded",
         "superseded_by": {"file_id": F["CncDrw"], "name": "reused"}}) or None)
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 404           # also the replacement of a hidden part's row


def test_r6_an_editor_shares_an_ambiguous_file(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "documents.json", lambda d: d["documents"].append(
        {"id": "doc_gen_link", "file_id": F["CncDrw"], "part_id": None, "name": "Housing drawing (General)"}) or None)
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 404           # ambiguous: denied until shared
    pv = client.get(f"/api/admin/production/{D}/{C}/scope-preview?categories=cnc", headers=h[ADMIN]).json()
    assert F["CncDrw"] in {f["file_id"] for f in pv["shared_hidden"]}
    url = P + "/files/" + F["CncDrw"] + "/share"
    assert client.put(url, headers=h[OEM], json={"categories": ["cnc"]}).status_code == 403
    assert client.put(url, headers=h[ENG], json={"categories": ["nope"]}).status_code == 422
    assert client.put(P + "/files/" + F["CncInt"] + "/share", headers=h[ENG], json={"categories": ["cnc"]}).status_code == 422   # internal
    assert client.put(url, headers=h[ENG], json={"categories": ["CNC"]}).json()["categories"] == ["cnc"]
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 200
    assert any(json.loads(x).get("entity") == "file_share" for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines())
    assert client.put(url, headers=h[ENG], json={"categories": None}).json()["categories"] == []
    assert client.get(P + "/files/" + F["CncDrw"], headers=h[SUP]).status_code == 404


def test_r7_bulk_write_keeps_an_untouched_legacy_value(env):
    from motor_ai_sim.production import access
    client, h = env
    _set_raw(["retired_category"])
    members = access.load_production(D, C)["members"]
    url = f"/api/admin/production/{D}/{C}/members"
    assert client.put(url, headers=h[ADMIN], json={"members": members}).status_code == 200            # untouched: accepted
    row = next(m for m in access.load_production(D, C)["members"] if m["email"] == SUP)
    assert row["categories"] == ["retired_category"] and client.get(P + "/parts", headers=h[SUP]).json()["parts"] == []
    changed = [{**m, "categories": ["retired_category", "nope"]} if m["email"] == SUP else m for m in members]
    assert client.put(url, headers=h[ADMIN], json={"members": changed}).status_code == 422             # a changed unknown id: refused
    pv = client.get(f"/api/admin/production/{D}/{C}/scope-preview?categories=cnc&email={SUP}", headers=h[ADMIN]).json()
    assert pv["current_unknown"] == ["retired_category"] and pv["current_raw"] == ["retired_category"]


def test_r8_read_answer_counts_his_threads_only(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "threads.json", lambda d: [t["messages"].append({"id": "m9", "author_email": ENG, "text": {"en": "new"}})
                                                       for t in d["threads"]] and None)
    r = client.post(P + "/threads/th_c/read", headers=h[SUP], json={})
    assert r.status_code == 200 and r.json()["unread"] == 0                     # th_m and th_g are not his: not counted


# ── independent review, round 3 (Q3 - Q5; Q1 / Q2 / Q6 are web: scopeEdit.test.mjs, tsc, the build) ─────────────────────────────

def test_q3_the_file_share_is_authoritative_over_the_legacy_mark(env):
    from motor_ai_sim.production import store
    client, h = env
    _extra()                                                                    # doc_grant: legacy for_categories ["cnc"]
    assert client.get(P + "/files/" + GRANT, headers=h[SUP]).status_code == 200
    r = client.put(P + "/files/" + GRANT + "/share", headers=h[ENG], json={"categories": None})
    assert r.status_code == 200 and r.json()["categories"] == []
    assert client.get(P + "/files/" + GRANT, headers=h[SUP]).status_code == 404           # the legacy mark does not revive it
    audit = [json.loads(x) for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines()]
    row = [a for a in audit if a.get("entity") == "file_share"][-1]["snapshot"]
    assert row["effective_old"] == ["cnc"] and row["effective_new"] == []
    # clearing a share of an internal file is allowed; setting one is not
    assert client.put(P + "/files/" + F["CncInt"] + "/share", headers=h[ENG], json={"categories": None}).status_code == 200
    assert client.put(P + "/files/" + F["CncInt"] + "/share", headers=h[ENG], json={"categories": ["cnc"]}).status_code == 422


def test_q4_a_shared_general_document_is_in_his_list_and_zip(env):
    client, h = env
    assert client.put(P + "/files/" + F["Genrl"] + "/share", headers=h[ENG], json={"categories": ["cnc"]}).status_code == 200
    docs = client.get(P + "/documents", headers=h[SUP]).json()["documents"]
    assert "doc_g" in [d["id"] for d in docs] and "uploader_email" not in next(d for d in docs if d["id"] == "doc_g")
    zf = zipfile.ZipFile(io.BytesIO(client.get(P + "/documents.zip", headers=h[SUP]).content))
    blob = b"".join(zf.read(n) for n in zf.namelist())
    assert F["Genrl"].encode() in blob


def test_q5_no_global_remark_numbers_and_authorise_before_fixed_in(env):
    from motor_ai_sim.production import store

    def remark(d):
        for t in d["threads"]:
            if t["id"] == "th_c":
                t["messages"][0].update(kind="remark", number=7, state="open")
    store.mutate_file(D, C, "threads.json", remark)
    client, h = env
    th = next(t for t in client.get(P + "/threads", headers=h[SUP]).json()["threads"] if t["id"] == "th_c")
    assert all("number" not in m for m in th["messages"])
    url = P + "/threads/th_c/messages/m1/state"
    # not the author, not an editor: refused before the revision is looked at (403, not 422 for an unknown revision)
    assert client.put(url, headers=h[SUP], json={"state": "fixed", "fixed_in": "9.9"}).status_code == 403


# ── independent review, round 4 (N2, N3, N5; N1 / N4 are web: scopeEdit.test.mjs) ─────────────────────────────────────────────────

def test_n2_a_shared_row_names_no_hidden_part_and_no_step(env):
    from motor_ai_sim.production import store
    client, h = env
    store.mutate_file(D, C, "documents.json", lambda d: [x.update(part_id="pt_mag", step_id="st_rotor") for x in d["documents"] if x["id"] == "doc_g"] and None)
    assert client.put(P + "/files/" + F["Genrl"] + "/share", headers=h[ENG], json={"categories": ["cnc"]}).status_code == 200
    row = next(d for d in client.get(P + "/documents", headers=h[SUP]).json()["documents"] if d["id"] == "doc_g")
    assert "part_id" not in row and "step_id" not in row


def test_n3_post_authorises_before_fixed_in_and_hidden_revisions_are_neutral(env):
    from motor_ai_sim.production import store
    client, h = env

    def remark(d):
        for t in d["threads"]:
            if t["id"] == "th_c":
                t["messages"][0].update(kind="remark", number=7, state="fixed", fixed_in="1.2")      # 1.2 touches only the magnet
                t["messages"].append({"id": "n1", "author_email": ENG, "system": True, "reply_to": "m1",
                                      "text": {"en": "Fixed in revision 1.2", "zh": "已在版本 1.2 修复"},
                                      "state_change": {"from": "open", "to": "fixed", "fixed_in": "1.2"}})
    store.mutate_file(D, C, "threads.json", remark)
    th = next(t for t in client.get(P + "/threads", headers=h[SUP]).json()["threads"] if t["id"] == "th_c")
    assert "fixed_in" not in th["messages"][0] and "1.2" not in json.dumps(th)
    notice = next(m for m in th["messages"] if m["id"] == "n1")
    assert notice["text"]["en"] == "Marked fixed" and "fixed_in" not in notice["state_change"]
    # an answer with a state: refused (not an editor, not the author) before the revision is looked at
    r = client.post(P + "/threads/th_c/messages", headers=h[SUP], json={"text": {"en": "done", "zh": "好"}, "reply_to": "m1",
                                                                       "state": "fixed", "fixed_in": "9.9"})
    assert r.status_code == 403


def test_n5_share_with_him_adds_to_the_grant(env):
    client, h = env
    url = P + "/files/" + F["Genrl"] + "/share"
    assert client.put(url, headers=h[ENG], json={"categories": ["magnet"]}).json()["categories"] == ["magnet"]
    assert client.put(url, headers=h[ENG], json={"categories": ["cnc"], "add": True}).json()["categories"] == ["cnc", "magnet"]
    assert client.put(url, headers=h[ENG], json={"categories": ["cnc"]}).json()["categories"] == ["cnc"]        # a plain write replaces
