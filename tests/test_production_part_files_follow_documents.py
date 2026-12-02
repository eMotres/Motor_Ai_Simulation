"""The part's drawing and model follow the CURRENT documents (owner 2026-12-02, regression of the archive on G2): when the part's own link points at an archived or
replaced file, the previews, part files, factory Excel, ZIP and order package take the current document of the part; archiving the linked file moves the link to its
replacement - for a released file only the pointer moves.  Generic fixtures only."""
from __future__ import annotations

import io
import json

from openpyxl import load_workbook

from motor_ai_sim.production import models, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

OLD_PDF, OLD_STP, NEW_PDF, NEW_STP = "f_old_pdf_0000001", "f_old_stp_0000001", "f_new_pdf_0000001", "f_new_stp_0000001"
NEW_PDF_NAME, NEW_STP_NAME = "Rotor_shaft_G2_drawing_revC.pdf", "Rotor_shaft_G2_3d_revC.step"


def _doc(i, name, fid, **kw):
    return {"id": i, "file_id": fid, "name": name, "part_id": "pt_shaft", "uploader_email": "x@example.com", "uploaded_at": kw.pop("at", "2026-11-01T00:00:00Z"), **kw}


def _seed(released=True, old_internal=True):
    for f in (OLD_PDF, OLD_STP, NEW_PDF, NEW_STP):
        put_file(f, b"%PDF-1.4 " + f.encode())
    store.save_file(DIE, CONFIG, "documents.json", {"documents": [
        _doc("d_old_pdf", "shaft_old.pdf", OLD_PDF, internal=old_internal), _doc("d_old_stp", "shaft_old.step", OLD_STP, internal=old_internal),
        _doc("d_new_pdf", NEW_PDF_NAME, NEW_PDF, at="2026-12-01T00:00:00Z"), _doc("d_new_stp", NEW_STP_NAME, NEW_STP, at="2026-12-01T00:00:00Z")]})

    def mut(d):
        for p in d["parts"]:
            if p["id"] == "pt_shaft":
                p["drawing_files"] = [{"file_id": OLD_PDF, "kind": "pdf", "name": "shaft_old.pdf"}]
                p["optional_step"] = {"file_id": OLD_STP}
    store.mutate_file(DIE, CONFIG, "parts.json", mut)
    if released:       # revision 1.0 released the old files (a snapshot of file ids, as a publish writes it)
        store.save_file(DIE, CONFIG, "revisions.json", {"revisions": [{"number": "1.0", "date": "2026-11-15T00:00:00Z", "files": {"released_files": [OLD_PDF, OLD_STP]}}]})


def _shaft(team, who_):
    parts = {p["id"]: p for p in team["client"].get(f"{URL}/parts", headers=who(team)[who_]).json()["parts"]}
    return parts["pt_shaft"]


def test_a_part_whose_link_is_archived_shows_its_current_documents_to_everybody(team):
    _seed(released=False)
    def arch(d):
        for x in d["documents"]:
            if x["id"] in ("d_old_pdf", "d_old_stp"):
                x["archived"] = True
    store.mutate_file(DIE, CONFIG, "documents.json", arch)                  # archived by hand, the part's link not moved
    for who_ in ("owner", "oem", "holder"):
        s = _shaft(team, who_)
        cur = [f for f in s["drawing_files"] if not f.get("stale")]
        assert [f["file_id"] for f in cur] == [NEW_PDF] and cur[0]["name"] == NEW_PDF_NAME, who_
        assert s["optional_step"] == {"file_id": NEW_STP, "name": NEW_STP_NAME, "from_document": True}, who_
    names = {f["name"] for o in team["client"].get(f"{URL}/part_files", headers=who(team)["oem"]).json()["parts"] for f in o["files"]}
    assert {NEW_PDF_NAME, NEW_STP_NAME} <= names and not names & {"shaft_old.pdf", "shaft_old.step"}
    flat = " ".join(str(c) for row in load_workbook(io.BytesIO(team["client"].get(f"{URL}/bom.xlsx", headers=who(team)["oem"]).content)).active.iter_rows(values_only=True) for c in row if c)
    assert NEW_PDF_NAME in flat and NEW_STP_NAME in flat and "shaft_old" not in flat


def test_the_factory_is_never_pointed_at_an_internal_document(team):
    _seed(released=False)
    store.mutate_file(DIE, CONFIG, "documents.json", lambda d: [x.update(internal=True) for x in d["documents"] if x["id"] in ("d_new_pdf", "d_new_stp")] and None)
    store.mutate_file(DIE, CONFIG, "documents.json", lambda d: [x.update(archived=True) for x in d["documents"] if x["id"] in ("d_old_pdf", "d_old_stp")] and None)
    s = _shaft(team, "oem")
    assert s["drawing_files"] == [] and s["optional_step"] is None                      # nothing current it may see; the stale links are not shown to it at all
    assert [f["file_id"] for f in _shaft(team, "owner")["drawing_files"] if not f.get("stale")] == [NEW_PDF]      # the editor still sees it


def test_archiving_the_linked_files_moves_a_released_parts_links_to_the_replacements(team):
    _seed(released=True)
    c = team["client"]
    r = c.post(f"{URL}/documents/archive-replaced", headers=who(team)["owner"], json={"apply": True})
    assert r.status_code == 200 and r.json()["count"] == 2, r.text
    part_ = next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == "pt_shaft")      # STORED, not computed
    assert part_["drawing_files"] == [{"file_id": NEW_PDF, "kind": "pdf", "name": NEW_PDF_NAME}]
    assert part_["optional_step"] == {"file_id": NEW_STP, "name": NEW_STP_NAME}
    assert store.released_files(DIE, CONFIG)[OLD_PDF] == "1.0" and store.read_uploaded_file(DIE, CONFIG, OLD_PDF) is not None     # the release and the old bytes are untouched
    for who_ in ("owner", "oem"):
        s = _shaft(team, who_)
        assert [f["file_id"] for f in s["drawing_files"] if not f.get("stale")] == [NEW_PDF] and s["optional_step"]["file_id"] == NEW_STP and "stale" not in s["optional_step"]
    names = {f["name"] for o in c.get(f"{URL}/part_files", headers=who(team)["oem"]).json()["parts"] for f in o["files"]}
    assert {NEW_PDF_NAME, NEW_STP_NAME} <= names
    lines = [json.loads(ln) for ln in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines()]
    assert any(ln.get("entity") == "parts" and "relink" in json.dumps(ln) for ln in lines)


def test_a_released_link_cannot_be_replaced_by_the_ordinary_part_edit(team):
    _seed(released=True)
    r = team["client"].patch(f"{URL}/parts/pt_shaft", headers=who(team)["owner"], json={"optional_step": {"file_id": NEW_STP}})
    assert r.status_code == 409 and "released" in r.text                      # the rule of the revisions is unchanged outside the relink


def test_the_repair_route_is_a_dry_run_first_and_for_editors_only(team):
    _seed(released=True)
    c = team["client"]
    store.mutate_file(DIE, CONFIG, "documents.json", lambda d: [x.update(archived=True) for x in d["documents"] if x["id"] in ("d_old_pdf", "d_old_stp")] and None)
    r = c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={})
    assert r.status_code == 200 and r.json()["applied"] is False and r.json()["count"] == 2
    assert next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == "pt_shaft")["optional_step"] == {"file_id": OLD_STP}
    assert c.post(f"{URL}/parts/relink", headers=who(team)["oem"], json={"apply": True}).status_code == 403
    assert c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={"apply": True}).json()["applied"] is True
    assert next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == "pt_shaft")["optional_step"]["file_id"] == NEW_STP
    assert c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={"apply": True}).json()["count"] == 0


def test_the_replacement_rules_of_the_model():
    docs = [{"id": "a", "file_id": "x", "name": "a.step", "part_id": "p", "uploaded_at": "1"}, {"id": "b", "file_id": "y", "name": "b.STP", "part_id": "p", "uploaded_at": "2"},
            {"id": "c", "file_id": "z", "name": "c.step", "part_id": "p", "uploaded_at": "3", "archived": True}, {"id": "d", "file_id": "w", "name": "d.step", "part_id": "p", "uploaded_at": "4", "internal": True},
            {"id": "e", "file_id": "v", "name": "e.step", "part_id": "p", "uploaded_at": "5", "step_id": "s1"}, {"id": "f", "file_id": "u", "name": "f.pdf", "part_id": "other", "uploaded_at": "6"}]
    assert models.replacement_file("p", docs, "step")["file_id"] == "y"                          # a factory-visible file first, the newest of those: the editor and the factory name the same one
    assert models.replacement_file("p", [d for d in docs if d["id"] == "d"], "step")["file_id"] == "w"      # an internal one only when nothing else is current
    assert models.replacement_file("p", docs, "step", include_internal=False)["file_id"] == "y"   # the factory's: not internal
    assert models.replacement_file("p", docs, "pdf") is None
