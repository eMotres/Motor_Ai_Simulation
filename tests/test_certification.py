"""The "Certification" section of a project: /api/projects/{id}/certification and /api/certification/standards - who reads, who edits,
the stale-page guard, the change history, the admin-edited standards list, the files and the audit."""
from __future__ import annotations

import io
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from motor_ai_sim import auth
from motor_ai_sim.development import certification as C
from motor_ai_sim.development import store

OWNER, MEMBER, ENGMEMBER = "owner@example.test", "member@example.test", "eng-member@example.test"
OUTSIDER, STAFF, ADMIN, FACTORY = "outsider@example.test", "engineer@example.test", "admin@example.test", "factory@example.test"
ROLES = {"t-owner": (OWNER, "user"), "t-member": (MEMBER, "user"), "t-engmember": (ENGMEMBER, "engineer"), "t-outsider": (OUTSIDER, "user"),
         "t-staff": (STAFF, "engineer"), "t-admin": (ADMIN, "admin"), "t-oem": (FACTORY, "oem")}
URL = "/api/projects/proj1/certification"


def hdr(who: str) -> dict:
    return {"Authorization": "Bearer " + who}


def _pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(72, 800, "Customer test requirements")
    c.showPage()
    c.save()
    return buf.getvalue()


PDF = _pdf()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("CAD_DOWNLOAD_LOG", str(tmp_path / "downloads.jsonl"))
    monkeypatch.setenv("MOTRES_CERTIFICATION_STORE_ROOT", str(tmp_path / "shared" / "certification"))
    monkeypatch.delenv("MOTOR_AI_SIM_PRIVATE_DATA", raising=False)

    def resolve(token):
        if not token:
            return None
        email, role = ROLES[token.split()[-1]]
        return {"email": email, "role": role}

    monkeypatch.setattr(auth, "resolve_user", resolve)
    store.create_project({"id": "proj1", "title": "Project", "customer_org": "Org", "status": "simulation", "created_at": "t",
                          "updated_at": "t", "owner_engineer": OWNER, "linked_motors": [], "notes": "", "pending_invites": [],
                          "members": [{"email": OWNER, "role": "owner"}, {"email": MEMBER, "role": "customer"}, {"email": ENGMEMBER, "role": "engineer"}]})
    app = FastAPI()
    app.include_router(C.router)
    app.include_router(C.standards_router)
    return TestClient(app)


def read(client, who="t-owner") -> dict:
    return client.get(URL, headers=hdr(who)).json()


def save(client, form, who="t-owner", version=None):
    v = read(client)["version"] if version is None else version
    return client.put(URL, headers=hdr(who), json={"version": v, "form": form})


# ── who reads, who edits ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_new_form_is_blank_and_carries_the_standards_list(client):
    body = read(client)
    assert body["version"] == 0 and body["history"] == [] and body["files"] == [] and body["form"]["markets"] == [] and body["form"]["scope"] == ""
    assert [s["id"] for s in body["standards"]][:3] == ["ce-lvd", "ce-emc", "rohs"] and len(body["standards"]) == 11
    assert all(s["code"] and s["description"] and s["zh"]["title"] for s in body["standards"])
    assert body["markets"] == ["EU", "UK", "USA", "Canada", "China", "other"]


@pytest.mark.parametrize("who,reads,edits", [("t-owner", True, True), ("t-member", True, True), ("t-engmember", True, True), ("t-admin", True, True),
                                             ("t-staff", True, False), ("t-outsider", False, False), ("t-oem", False, False)])
def test_owner_and_members_edit_staff_read_everybody_else_gets_404(client, who, reads, edits):
    r = client.get(URL, headers=hdr(who))
    assert r.status_code == (200 if reads else 404)
    if reads:
        assert r.json()["can_edit"] is edits
    w = client.put(URL, headers=hdr(who), json={"version": 0, "form": {"scope": "machine_only"}})
    assert w.status_code == (200 if edits else (403 if reads else 404))


def test_no_sign_in_is_401(client):
    assert client.get(URL).status_code == 401


def test_a_factory_account_that_is_a_member_still_never_sees_it(client):
    store.mutate_project("proj1", lambda p: p["members"].append({"email": FACTORY, "role": "customer"}))
    assert client.get(URL, headers=hdr("t-oem")).status_code == 404


# ── saving, the history and the stale-page guard ──────────────────────────────────────────────────────────────────────

FORM = {"markets": ["UK", "EU", "other"], "markets_other": "Brazil", "standards": ["ce-lvd", "iec-60034-5"], "standards_other": "ISO 13849",
        "scope": "complete_product", "certifier": "help_needed", "wanted_date": "2027-03-31", "notes": "Outdoor use.\nSalt spray."}


def test_save_and_load_round_trip_with_markets_in_list_order(client):
    r = save(client, FORM)
    assert r.status_code == 200 and r.json()["version"] == 1
    form = read(client, "t-member")["form"]
    assert form["markets"] == ["EU", "UK", "other"]                                  # the list's own order, not the click order
    assert {k: form[k] for k in FORM if k != "markets"} == {k: FORM[k] for k in FORM if k != "markets"}


def test_a_partial_save_keeps_the_other_fields(client):
    save(client, FORM)
    save(client, {"notes": "changed"})
    form = read(client)["form"]
    assert form["notes"] == "changed" and form["standards"] == ["ce-lvd", "iec-60034-5"] and form["scope"] == "complete_product"


def test_every_change_is_one_history_row_with_who_when_and_what(client):
    save(client, FORM, who="t-owner")
    save(client, {"scope": "machine_only", "notes": "x" * 300}, who="t-member")
    h = read(client)["history"]
    assert [row["by"] for row in h] == [MEMBER, OWNER] and [row["version"] for row in h] == [2, 1]      # newest first
    assert h[0]["at"] and {c["field"] for c in h[0]["changes"]} == {"scope", "notes"}
    scope = next(c for c in h[0]["changes"] if c["field"] == "scope")
    assert scope["from"] == "complete_product" and scope["to"] == "machine_only"
    assert next(c for c in h[0]["changes"] if c["field"] == "notes")["to"].endswith("…")           # a long text is cut in the history
    first = {c["field"]: c for c in h[1]["changes"]}
    assert first["standards"]["from"] == [] and first["standards"]["to"] == ["ce-lvd", "iec-60034-5"]


def test_saving_the_same_values_is_not_a_change(client):
    save(client, FORM)
    r = save(client, FORM)
    assert r.status_code == 200 and r.json()["version"] == 1 and len(read(client)["history"]) == 1


def test_a_stale_page_is_a_409_and_nothing_is_overwritten(client):
    save(client, FORM)
    stale = client.put(URL, headers=hdr("t-member"), json={"version": 0, "form": {"notes": "lost update"}})
    assert stale.status_code == 409 and read(client)["form"]["notes"] == FORM["notes"]
    assert client.put(URL, headers=hdr("t-owner"), json={"form": {}}).status_code == 422          # the version is required


@pytest.mark.parametrize("form,word", [({"markets": ["Mars"]}, "markets"), ({"standards": ["nope"]}, "unknown standard"), ({"scope": "both"}, "scope"),
                                       ({"certifier": "x"}, "certifier"), ({"wanted_date": "31.03.2027"}, "wanted_date"), ({"notes": "n" * 4001}, "notes"),
                                       ({"markets_other": 5}, "markets_other"), ("text", "object")])
def test_bad_values_are_refused_with_the_field_named(client, form, word):
    r = save(client, form)
    assert r.status_code == 422 and word in r.json()["detail"] and read(client)["version"] == 0


# ── the standards list ───────────────────────────────────────────────────────────────────────────────────────────────

NEW_LIST = [{"id": "ce-lvd", "code": "CE LVD", "title": "Low voltage", "description": "Electrical safety."},
            {"id": "csa-c22-2", "code": "CSA C22.2 No. 100", "title": "Motors and generators (Canada)", "description": "Canadian safety standard.",
             "zh": {"title": "电动机和发电机(加拿大)", "description": "加拿大安全标准。"}}]


def test_any_signed_in_account_reads_the_list_only_an_admin_replaces_it(client):
    assert client.get("/api/certification/standards", headers=hdr("t-outsider")).status_code == 200
    assert client.get("/api/certification/standards").status_code == 401
    for who in ("t-owner", "t-staff", "t-oem"):
        assert client.put("/api/certification/standards", headers=hdr(who), json={"standards": NEW_LIST}).status_code == 403
    r = client.put("/api/certification/standards", headers=hdr("t-admin"), json={"standards": NEW_LIST})
    assert r.status_code == 200 and [s["id"] for s in r.json()["standards"]] == ["ce-lvd", "csa-c22-2"]
    got = client.get("/api/certification/standards", headers=hdr("t-owner")).json()
    assert got["stored"] is True and [s["id"] for s in got["standards"]] == ["ce-lvd", "csa-c22-2"]
    assert [s["id"] for s in read(client)["standards"]] == ["ce-lvd", "csa-c22-2"]               # the form chooses from the stored list


def test_without_a_stored_list_the_seed_is_served(client):
    got = client.get("/api/certification/standards", headers=hdr("t-owner")).json()
    assert got["stored"] is False and len(got["standards"]) == 11


@pytest.mark.parametrize("rows", [[], "x", [{"id": "A B", "code": "c"}], [{"id": "a", "code": ""}], [{"id": "a", "code": "c"}, {"id": "a", "code": "d"}],
                                  [{"id": "a", "code": "c", "description": "d" * 401}], ["text"]])
def test_a_bad_list_is_refused_and_the_old_one_stays(client, rows):
    r = client.put("/api/certification/standards", headers=hdr("t-admin"), json={"standards": rows})
    assert r.status_code == 422
    assert client.get("/api/certification/standards", headers=hdr("t-owner")).json()["stored"] is False


def test_a_standard_removed_from_the_list_stays_in_the_projects_that_picked_it(client):
    save(client, {"standards": ["ce-lvd", "iec-60034-5"]})
    client.put("/api/certification/standards", headers=hdr("t-admin"), json={"standards": NEW_LIST})
    assert read(client)["form"]["standards"] == ["ce-lvd", "iec-60034-5"]                         # still readable
    assert save(client, {"standards": ["ce-lvd", "iec-60034-5", "csa-c22-2"]}).status_code == 200  # kept, and a new one added
    assert save(client, {"standards": ["rohs"]}).status_code == 422                                # a removed one cannot be picked anew


# ── files and the audit ──────────────────────────────────────────────────────────────────────────────────────────────

def up(client, who="t-member", name="requirements.pdf", data=PDF, **fields):
    return client.post(URL + "/files", headers=hdr(who), files={"file": (name, data)}, data=fields)


def audit_actions(tmp_path):
    out = []
    for line in (tmp_path / "projects" / "proj1" / "audit.jsonl").read_bytes().decode("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line)["action"])
        except ValueError:
            continue
    return out


def test_a_member_uploads_a_standard_list_and_everybody_who_reads_downloads_it(client, tmp_path):
    r = up(client, note="our test list")
    assert r.status_code == 200
    f = r.json()["files"][0]
    assert f["name"] == "requirements.pdf" and f["note"] == "our test list" and f["uploader_email"] == MEMBER and f["size"] == len(PDF)
    for who in ("t-owner", "t-staff"):
        d = client.get(f"{URL}/files/{f['id']}/download", headers=hdr(who))
        assert d.status_code == 200 and d.content == PDF
    assert client.get(f"{URL}/files/{f['id']}/download", headers=hdr("t-outsider")).status_code == 404
    assert "certification.upload" in audit_actions(tmp_path)


def test_a_staff_member_who_is_not_on_the_project_cannot_upload_or_remove(client):
    assert up(client, who="t-staff").status_code == 403
    fid = up(client).json()["files"][0]["id"]
    assert client.delete(f"{URL}/files/{fid}", headers=hdr("t-staff")).status_code == 403


def test_a_file_whose_bytes_do_not_match_its_name_or_type_is_refused(client):
    assert up(client, name="notes.txt", data=b"text").status_code == 422
    assert up(client, name="fake.pdf", data=b"not a pdf at all").status_code == 422
    assert read(client)["files"] == []


def test_removing_a_file_archives_it_and_the_history_stays_for_staff(client, tmp_path):
    fid = up(client).json()["files"][0]["id"]
    r = client.delete(f"{URL}/files/{fid}", headers=hdr("t-owner"))
    assert r.status_code == 200 and r.json()["files"] == []
    assert client.get(f"{URL}/files/{fid}/download", headers=hdr("t-member")).status_code == 404
    assert client.get(f"{URL}/files/{fid}/download", headers=hdr("t-staff")).status_code == 200      # staff still read it
    arch = client.get(URL + "?archived=true", headers=hdr("t-staff")).json()["files"]
    assert arch[0]["archived"] is True and arch[0]["archived_by"] == OWNER
    assert client.delete(f"{URL}/files/{fid}", headers=hdr("t-owner")).status_code == 404
    assert {"certification.upload", "certification.remove", "certification.download"} <= set(audit_actions(tmp_path))


def test_every_change_writes_a_project_audit_row(client, tmp_path):
    save(client, FORM)
    assert audit_actions(tmp_path).count("certification.update") == 1


def test_no_price_word_anywhere_in_what_the_section_returns(client):
    save(client, FORM)
    text = json.dumps(read(client)).lower()
    assert not any(w in text for w in ("price", "quote", "cost", "eur", "usd"))
