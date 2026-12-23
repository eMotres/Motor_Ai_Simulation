"""Documents of the public site out of Production > Documents (owner 2026-12-23): what a stranger can and cannot reach, who may mark, and what a new version does."""
from __future__ import annotations

import hashlib
import io
import json

import pytest

from tests.test_production_access import ADMIN, CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_files import _create

BASE = "/api/production/%s/%s/documents" % (DIE, CONFIG)
PUB = "/api/public/documents"
SKU = "DEMO42"
TITLE = {"en": "User manual", "sl": "Navodila za uporabo", "zh": "用户手册"}


def pdf(text="hello", **info) -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.add_metadata({"/Subject": text, **{"/" + k: v for k, v in info.items()}})
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


@pytest.fixture
def env(prod_env, tmp_path, monkeypatch):  # noqa: F811
    from motor_ai_sim.routes import public_documents as routes
    monkeypatch.setenv("MOTRES_PUBLIC_DOCUMENTS_ROOT", str(tmp_path / "pubdoc"))
    monkeypatch.delenv("MOTRES_REGION", raising=False)
    routes.reset_limits()
    _create(prod_env)
    yield prod_env
    routes.reset_limits()


def upload(env, name="manual_revB.pdf", data=None, who="admin", **form):
    r = env["client"].post(BASE, headers=env[who], data=form, files={"file": (name, data if data is not None else pdf(name), "application/pdf")})
    assert r.status_code in (200, 201), r.text
    return r.json()


def review(env, doc, who="admin"):
    return env["client"].get("%s/%s/public" % (BASE, doc["id"]), headers=env[who])


def mark(env, doc, who="admin", **over):
    seen = review(env, doc)
    body = {"sku": SKU, "kind": "manual", "title": TITLE, "order": 1, "revision": "B", "sha256": seen.json().get("sha256") if seen.status_code == 200 else "0" * 64, **over}
    return env["client"].put("%s/%s/public" % (BASE, doc["id"]), headers=env[who], json=body)


def listed(env, sku=SKU):
    r = env["client"].get(PUB, params={"motor": sku})
    assert r.status_code == 200, r.text
    return r.json()


def fetch(env, pid, **kw):
    return env["client"].get("%s/%s/file" % (PUB, pid), **kw)


def rows_of(env):
    return next(env["root"].rglob("documents.json"))


def edit_row(env, doc_id, **patch):
    path = rows_of(env)
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = next(d for d in doc["documents"] if d["id"] == doc_id)
    row.update(patch)
    path.write_text(json.dumps(doc), encoding="utf-8")


def code(r):
    return r.json()["detail"]["code"]


# -- the visitor --------------------------------------------------------------------------------------------------------------------

def test_a_marked_document_is_served_and_nothing_else_is(env, monkeypatch):
    from motor_ai_sim import auth
    data = pdf("the manual")
    doc, other = upload(env, data=data), upload(env, "drawing.pdf")
    assert listed(env) == []
    m = mark(env, doc)
    assert m.status_code == 200, m.text
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)             # the closed exhibit: a visitor has no credentials at all
    got = listed(env)
    assert [set(x) for x in got] == [{"id", "kind", "title", "fileName", "revision", "updatedAt", "bytes"}]
    assert (got[0]["kind"], got[0]["title"], got[0]["fileName"], got[0]["revision"], got[0]["bytes"]) == ("manual", TITLE, "DEMO42_manual_revB.pdf", "B", len(data))
    text = json.dumps(got)
    assert DIE not in text and ADMIN not in text and doc["file_id"] not in text and doc["id"] not in text and "manual_revB.pdf" not in text.replace("DEMO42_manual_revB.pdf", "")
    r = fetch(env, got[0]["id"])
    assert r.status_code == 200 and r.content == data and r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["content-disposition"] == 'inline; filename="DEMO42_manual_revB.pdf"'
    # not the other document of the same production, by any id it has
    for wrong in (other["id"], other["file_id"], doc["id"], doc["file_id"], "0" * 32, got[0]["id"][:-1], got[0]["id"].upper(), "..%2f..%2fregistry.json"):
        bad = fetch(env, wrong)
        assert bad.status_code in (400, 401, 404) and data[:8] not in bad.content, wrong
    c = env["client"]
    assert c.get(BASE).status_code == 401 and c.get("%s/%s/public" % (BASE, doc["id"])).status_code == 401
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert c.request(method, "%s/%s/file" % (PUB, got[0]["id"])).status_code in (401, 405)
        assert c.request(method, PUB).status_code in (401, 405)


def test_unknown_and_not_public_answer_the_same(env):
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    assert env["client"].delete("%s/%s/public" % (BASE, doc["id"]), headers=env["admin"]).status_code == 200
    gone, unknown = fetch(env, pid), fetch(env, "f" * 32)
    assert gone.status_code == unknown.status_code == 404 and gone.content == unknown.content
    assert gone.headers["cache-control"] == unknown.headers["cache-control"] == "no-store"
    assert listed(env) == [] == listed(env, "NOSUCH") == listed(env, "")


def test_head_and_if_none_match(env):
    data = pdf("etag")
    pid = mark(env, upload(env, data=data)).json()["id"]
    c = env["client"]
    url = "%s/%s/file" % (PUB, pid)
    h = c.head(url)
    assert h.status_code == 200 and h.content == b"" and h.headers["content-length"] == str(len(data))
    assert h.headers["etag"] == '"%s"' % hashlib.sha256(data).hexdigest() and h.headers["cache-control"] == "no-cache"
    assert c.head(PUB, params={"motor": SKU}).status_code == 200
    assert c.get(url, headers={"If-None-Match": h.headers["etag"]}).status_code == 304
    assert c.get(url, headers={"If-None-Match": '"old"'}).status_code == 200


def test_the_rate_limit(env, monkeypatch):
    from motor_ai_sim.routes import public_documents as routes
    monkeypatch.setitem(routes.MAX_HITS, "file", 2)
    codes = [fetch(env, "a" * 32) for _ in range(3)]
    assert [r.status_code for r in codes] == [404, 404, 429] and codes[-1].headers["retry-after"]
    assert listed(env) == []                                    # the list has its own counter


def test_the_other_region_serves_and_marks_nothing(env, monkeypatch):
    from motor_ai_sim.production import public_documents as PD
    from motor_ai_sim.regions import config as RC
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    monkeypatch.setenv(RC.ENV_REGION, "us")
    assert not PD.available() and listed(env) == [] and fetch(env, pid).status_code == 404
    assert (review(env, doc).status_code, code(review(env, doc))) == (409, "wrong_region")
    assert code(mark(env, doc)) == "wrong_region"


# -- closed in Production = off the site, at once ------------------------------------------------------------------------------------

def test_archive_takes_it_down_and_restore_brings_the_same_id_back(env):
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    c, url = env["client"], "%s/%s/archive" % (BASE, doc["id"])
    assert c.post(url, headers=env["admin"], json={"reason": "wrong file"}).status_code == 200
    assert fetch(env, pid).status_code == 404 and listed(env) == []
    assert code(mark(env, doc)) == "archived"
    assert c.post(url, headers=env["admin"], json={"restore": True}).status_code == 200
    assert fetch(env, pid).status_code == 200


@pytest.mark.parametrize("patch,why", [
    ({"internal": True}, "internal"), ({"price_restricted": True}, "priced"), ({"kind": "invoice"}, "priced"), ({"kind": "order_document"}, "priced"),
    ({"order_id": "o1"}, "priced"), ({"archived": True}, "archived"),
])
def test_a_closed_document_is_refused_and_a_public_one_that_closes_is_gone(env, patch, why):
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    assert fetch(env, pid).status_code == 200
    edit_row(env, doc["id"], **patch)
    assert fetch(env, pid).status_code == 404 and listed(env) == []
    for r in (review(env, doc), mark(env, doc)):
        assert (r.status_code, code(r)) == (422, why)


def test_an_internal_row_of_the_same_file_closes_it(env):
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    path = rows_of(env)
    all_rows = json.loads(path.read_text(encoding="utf-8"))
    row = next(d for d in all_rows["documents"] if d["id"] == doc["id"])
    all_rows["documents"].append(dict(row, id="twin", internal=True))
    path.write_text(json.dumps(all_rows), encoding="utf-8")
    assert fetch(env, pid).status_code == 404 and code(mark(env, doc)) == "internal"


def test_changed_bytes_and_a_lost_file_are_not_served(env):
    from motor_ai_sim.production import store
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    path = store.read_uploaded_file(DIE, CONFIG, doc["file_id"])
    path.write_bytes(pdf("something else entirely"))
    assert fetch(env, pid).status_code == 404 and listed(env) == []
    path.unlink()
    assert fetch(env, pid).status_code == 404 and listed(env) == []


# -- a new version ------------------------------------------------------------------------------------------------------------------

def replace(env, old, new):
    edit_row(env, old["id"], status="superseded", superseded_by={"doc_id": new["id"], "file_id": new["file_id"], "name": new["name"], "version": None, "revision": "2"})


def test_a_new_version_waits_for_the_yes_and_keeps_the_link(env):
    first, second = pdf("version B"), pdf("version C")
    a, b = upload(env, "m_revB.pdf", first), upload(env, "m_revC.pdf", second)
    pid = mark(env, a).json()["id"]
    replace(env, a, b)
    assert fetch(env, pid).content == first and listed(env)[0]["revision"] == "B"      # what was approved stays
    row = next(d for d in env["client"].get(BASE, headers=env["admin"]).json()["documents"] if d["id"] == b["id"])
    assert (row["public"]["state"], row["public"]["id"], row["public"]["revision"]) == ("waiting", pid, "B")
    assert code(mark(env, a)) == "superseded"
    seen = review(env, b).json()
    assert seen["revision"] == "C" and seen["public"]["state"] == "waiting"
    r = mark(env, b, revision="C")
    assert r.status_code == 200 and r.json()["id"] == pid
    assert fetch(env, pid).content == second and [x["fileName"] for x in listed(env)] == ["DEMO42_manual_revC.pdf"]


def test_the_waiting_version_can_be_taken_down_and_a_retired_document_is_off(env):
    a, b = upload(env, "m_revB.pdf"), upload(env, "m_revC.pdf")
    pid = mark(env, a).json()["id"]
    replace(env, a, b)
    assert env["client"].delete("%s/%s/public" % (BASE, b["id"]), headers=env["admin"]).status_code == 200
    assert fetch(env, pid).status_code == 404
    assert mark(env, b, revision="C").json()["id"] == pid
    edit_row(env, b["id"], status="superseded")                 # retired, nothing in its place
    assert fetch(env, pid).status_code == 404


def test_the_link_outlives_a_take_down_and_another_document(env):
    a, b = upload(env, "a.pdf"), upload(env, "b.pdf")
    pid = mark(env, a).json()["id"]
    taken = mark(env, b)
    assert (taken.status_code, code(taken)) == (409, "slot_taken")
    assert mark(env, b, replace=True).json()["id"] == pid
    assert next(d for d in env["client"].get(BASE, headers=env["admin"]).json()["documents"] if d["id"] == a["id"]).get("public") is None
    env["client"].delete("%s/%s/public" % (BASE, b["id"]), headers=env["admin"])
    assert mark(env, a).json()["id"] == pid
    assert code(mark(env, a, kind="datasheet")) == "marked_elsewhere"
    assert mark(env, b, kind="declaration", order=0).json()["id"] != pid
    assert [x["kind"] for x in listed(env, SKU.lower())] == ["declaration", "manual"]          # by order; the SKU in any case


# -- who may mark -------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["engineer", "oem_nda", "oem_no_nda", "non_member"])
def test_only_a_global_admin_marks_and_only_he_sees_the_mark(env, who):
    doc = upload(env)
    sha = review(env, doc).json()["sha256"]
    c, url = env["client"], "%s/%s/public" % (BASE, doc["id"])
    no = 403 if who in ("engineer", "oem_nda") else 404         # not a member: the production itself is not there
    assert review(env, doc, who).status_code == no
    assert mark(env, doc, who, sha256=sha).status_code == no
    assert mark(env, doc).status_code == 200
    assert c.delete(url, headers=env[who]).status_code == no
    r = c.get(BASE, headers=env[who])
    assert r.status_code != 200 or all("public" not in d for d in r.json()["documents"])
    assert any("public" in d for d in c.get(BASE, headers=env["admin"]).json()["documents"])
    assert "public" not in rows_of(env).read_text(encoding="utf-8")


def test_an_agent_of_an_admin_may_not_mark(env, monkeypatch):
    from motor_ai_sim import agent_actions
    doc = upload(env)
    monkeypatch.setattr(agent_actions, "in_agent_call", lambda: True)
    assert (review(env, doc).status_code, code(review(env, doc))) == (403, "admin_required")
    assert mark(env, doc, sha256="0" * 64).status_code == 403
    assert env["client"].delete("%s/%s/public" % (BASE, doc["id"]), headers=env["admin"]).status_code == 403


def test_every_step_is_in_the_audit(env, tmp_path):
    doc = upload(env)
    pid = mark(env, doc).json()["id"]
    env["client"].delete("%s/%s/public" % (BASE, doc["id"]), headers=env["admin"])
    from motor_ai_sim.production import store
    lines = [ln for ln in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines() if pid in ln]
    assert len(lines) == 2 and all(ADMIN in ln for ln in lines)
    slot = json.loads((tmp_path / "pubdoc" / "registry.json").read_text(encoding="utf-8"))["slots"][pid]
    assert [h["action"] for h in slot["history"]] == ["approve", "take_down"] and slot["active"] is False


# -- the file and the form ----------------------------------------------------------------------------------------------------------

def test_the_metadata_is_shown_before_the_yes(env):
    data = pdf("c:\\Users\\someone\\manual.docx", Author="Some Person", Creator="Writer", Title="Manual of %s" % DIE, Keywords="a@example.com")
    got = review(env, upload(env, "DEMO42_v2_manual_revD.pdf", data)).json()
    flags = {f["key"]: f["flag"] for f in got["pdf"]["fields"]}
    assert flags["Author"] == "person" and flags["Subject"] == "path" and flags["Title"] == "internal_name" and flags["Keywords"] == "email" and flags["Creator"] is None
    assert got["revision"] == "D" and got["pdf"]["pages"] == 1 and got["sha256"] == hashlib.sha256(data).hexdigest() and got["public"] is None


def _encrypted():
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf("secret"))))
    w.encrypt("", "owner", algorithm="RC4-128")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


@pytest.mark.parametrize("make,why", [(_encrypted, "encrypted_pdf"), (lambda: b"%PDF-1.4\nnot really", "unreadable_pdf"), (lambda: b"<html><script>1</script>", "not_pdf")])
def test_a_file_that_is_no_open_pdf_is_refused(env, make, why):
    doc = upload(env)
    from motor_ai_sim.production import store
    store.read_uploaded_file(DIE, CONFIG, doc["file_id"]).write_bytes(make())
    r = review(env, doc)
    assert (r.status_code, code(r)) == (422, why)
    sha = hashlib.sha256(make()).hexdigest()
    assert code(mark(env, doc, sha256=sha)) == why


@pytest.mark.parametrize("over,why", [
    ({"sku": "a/b"}, "bad_sku"), ({"kind": "drawing"}, "bad_kind"), ({"revision": ""}, "bad_revision"), ({"revision": 'B"\r\nX: y'}, "bad_revision"),
    ({"title": {"en": "x", "sl": "", "zh": "x"}}, "bad_title"), ({"title": "x"}, "bad_title"), ({"title": {**TITLE, "en": "Manual %s" % DIE}}, "die_name_in_title"),
    ({"order": -1}, "bad_order"), ({"order": True}, "bad_order"), ({"sha256": "0" * 64}, "file_changed"),
])
def test_the_form_is_checked(env, over, why):
    doc = upload(env)
    assert code(mark(env, doc, **over)) == why and listed(env) == []


@pytest.mark.parametrize("name,rev", [("DEMO42_manual_revB.pdf", "B"), ("x_rev.2.pdf", "2"), ("x_v1.3.pdf", "1.3"), ("x_v2_drawing_revB.pdf", "B"), ("review.pdf", ""), ("x.pdf", "")])
def test_the_revision_is_read_off_the_name(name, rev):
    from motor_ai_sim.production.public_documents import revision_of_name
    assert revision_of_name(name) == rev


# -- renames ------------------------------------------------------------------------------------------------------------------------

def test_a_rename_and_a_move_carry_the_source_and_a_copy_does_not():
    """Owner rule 2026-10-26: every store keyed by a die name follows ``die_rename`` (and ``config_move``)."""
    from motor_ai_sim import config_move as CM, die_rename as DRN
    from motor_ai_sim.production import public_documents as PD
    assert DRN.step_public_documents in DRN.GLOBAL_STEPS and CM.step_public_documents in CM.GLOBAL_STEPS
    doc = {"slots": {"p1": {"source": {"die": "A", "config": "L1", "doc_id": "d"}}, "p2": {"source": {"die": "A", "config": "L2", "doc_id": "d"}}, "p3": {}}}
    assert PD.rename_die_in(doc, "A", "B") == 2 and PD.rename_die_in(doc, "A", "B") == 0
    assert PD.move_config_in(doc, "B", "L1", "C", "L9") == 1
    assert [doc["slots"][k]["source"]["die"] + "/" + doc["slots"][k]["source"]["config"] for k in ("p1", "p2")] == ["C/L9", "B/L2"]
    copied = type("Ctx", (), {"copy": True})()
    assert CM.step_public_documents(copied) is None            # a copy touches nothing: any other attribute would raise
