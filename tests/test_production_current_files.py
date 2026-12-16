"""Only the CURRENT files are shown (owner 2026-12-02: «на странице показывается только актуальное... только один чертеж только одна модель»): the document list for every
role, the part's drawings, the factory's file names; the Archive for editors only; the one-off clean-up of internal files a current file replaces.  Generic fixtures only."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from motor_ai_sim.production import bom_xlsx, models, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401


def doc(i, name, file_id, **kw):
    return {"id": i, "file_id": file_id, "name": name, "part_id": "pt_shaft", "uploader_email": "x@example.com", "uploaded_at": "2026-11-01T00:00:00Z", **kw}


def _seed(extra=()):
    for f in ("f_cur_pdf", "f_old_pdf", "f_cur_step", "f_old_step", "f_arch_pdf", "f_inv", "f_other", "f_pic"):
        put_file(f, b"%PDF-1.4 " + f.encode())
    rows = [
        doc("d_cur_pdf", "Rotor_shaft_G_drawing_revC.pdf", "f_cur_pdf"),
        doc("d_old_pdf", "shaft_revB.pdf", "f_old_pdf", internal=True),                     # internal because it is old, a current pdf replaces it
        doc("d_cur_step", "Rotor_shaft_G_3d_revC.step", "f_cur_step"),
        doc("d_old_step", "shaft_old.step", "f_old_step", internal=True),
        doc("d_arch", "Rotor_shaft_G_drawing_revA.pdf", "f_arch_pdf", archived=True, archive_reason="old"),
        doc("d_sup", "Rotor_shaft_G_drawing_revB.pdf", "f_sup_pdf", status="superseded"),
        doc("d_inv", "invoice.pdf", "f_inv", internal=True, kind="invoice"),                # an internal DOCUMENT: stays
        doc("d_other", "cover_old.pdf", "f_other", internal=True, part_id="pt_cover"),       # internal, nothing replaces it: stays
        doc("d_pic", "step photo.pdf", "f_pic", internal=True, step_id="st1"),
        *extra,
    ]
    store.save_file(DIE, CONFIG, "documents.json", {"documents": rows})


def _set_part(pid, **fields):
    def mut(d):
        for p in d["parts"]:
            if p["id"] == pid:
                p.update(fields)
    store.mutate_file(DIE, CONFIG, "parts.json", mut)


def _ids(r):
    return {d["id"] for d in r.json()["documents"]}


def test_every_role_sees_only_current_documents(team):
    _seed()
    c = team["client"]
    for who_ in ("owner", "admin", "engineer"):
        r = c.get(f"{URL}/documents", headers=who(team)[who_])
        assert r.status_code == 200, (who_, r.text)
        ids = _ids(r)
        assert {"d_cur_pdf", "d_cur_step", "d_old_pdf", "d_inv", "d_other"} <= ids, who_       # internal documents stay in the editor's list
        assert not ids & {"d_arch", "d_sup"}, who_                                            # archived and replaced are not current
    for who_ in ("oem", "holder"):
        ids = _ids(c.get(f"{URL}/documents", headers=who(team)[who_]))
        assert {"d_cur_pdf", "d_cur_step"} <= ids and not ids & {"d_old_pdf", "d_old_step", "d_arch", "d_sup", "d_other"}, who_


def test_the_archive_is_for_editors_and_the_factory_never_sees_it(team):
    _seed()
    c = team["client"]
    for who_ in ("owner", "admin", "engineer"):
        r = c.get(f"{URL}/documents?view=archive", headers=who(team)[who_])
        assert r.status_code == 200 and _ids(r) == {"d_arch", "d_sup"}, (who_, r.text)
    for who_ in ("oem", "holder"):
        r = c.get(f"{URL}/documents?view=archive", headers=who(team)[who_])
        assert r.status_code == 403 and "d_arch" not in r.text, who_
    assert c.get(f"{URL}/documents?view=archive", headers=who(team)["stranger"]).status_code == 404


def test_only_archived_or_replaced_files_are_stale_nothing_is_hidden_by_order(team):
    _seed()
    _set_part("pt_shaft", drawing_files=[{"file_id": "f_cur_pdf", "kind": "pdf", "name": "drawing.pdf"}, {"file_id": "f_old_pdf", "kind": "png", "name": "calc_q1.png"},
                                         {"file_id": "f_arch_pdf", "kind": "pdf", "name": "old.pdf"}], optional_step={"file_id": "f_arch_pdf"})
    for who_ in ("owner", "oem"):
        parts = {p["id"]: p for p in team["client"].get(f"{URL}/parts", headers=who(team)[who_]).json()["parts"]}
        shaft = parts["pt_shaft"]
        want = {"f_cur_pdf": False, "f_old_pdf": False, "f_arch_pdf": True}
        if who_ == "oem":
            want.pop("f_arch_pdf")                                  # the factory is not shown a stale link at all
        assert {f["file_id"]: bool(f.get("stale")) for f in shaft["drawing_files"]} == want, who_   # the drawing AND the calculation picture stay
        assert shaft["optional_step"]["file_id"] == "f_cur_step" and shaft["optional_step"]["from_document"] is True     # its own model file is archived: the current STEP document stands in
        assert "stale" not in (parts["pt_cover"].get("optional_step") or {})


def test_the_factory_file_names_and_the_package_carry_current_files_only(team):
    _seed()
    _set_part("pt_shaft", drawing_files=[{"file_id": "f_arch_pdf", "kind": "pdf", "name": "Rotor_shaft_G_drawing_revA.pdf"},
                                         {"file_id": "f_cur_pdf", "kind": "pdf", "name": "Rotor_shaft_G_drawing_revC.pdf"}], optional_step=None)
    r = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)["oem"])
    assert r.status_code == 200
    flat = " ".join(str(c) for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True) for c in row if c)
    assert "drawing_revC" in flat and "revA" not in flat and "shaft_revB" not in flat and "old.step" not in flat
    names = {f["name"] for o in team["client"].get(f"{URL}/part_files", headers=who(team)["oem"]).json()["parts"] for f in o["files"]}
    assert "Rotor_shaft_G_drawing_revA.pdf" not in names and "Rotor_shaft_G_drawing_revC.pdf" in names


def test_the_cleanup_archives_only_internal_files_a_current_one_replaces(team):
    _seed()
    c = team["client"]
    r = c.post(f"{URL}/documents/archive-replaced", headers=who(team)["owner"], json={})                    # the default is a dry run
    assert r.status_code == 200 and r.json()["applied"] is False
    assert {d["doc_id"] for d in r.json()["documents"]} == {"d_old_pdf", "d_old_step"}
    assert {"d_old_pdf", "d_old_step"} <= _ids(c.get(f"{URL}/documents", headers=who(team)["owner"]))        # nothing moved yet
    assert c.post(f"{URL}/documents/archive-replaced", headers=who(team)["oem"], json={"apply": True}).status_code == 403
    assert c.post(f"{URL}/documents/archive-replaced", headers=who(team)["holder"], json={"apply": True}).status_code == 403
    r = c.post(f"{URL}/documents/archive-replaced", headers=who(team)["owner"], json={"apply": True})
    assert r.status_code == 200 and r.json()["applied"] is True and r.json()["count"] == 2
    ids = _ids(c.get(f"{URL}/documents", headers=who(team)["owner"]))
    assert not ids & {"d_old_pdf", "d_old_step"} and {"d_inv", "d_other", "d_pic", "d_cur_pdf", "d_cur_step"} <= ids      # an internal document, one with no replacement, a step picture stay
    arch = {d["id"]: d for d in c.get(f"{URL}/documents?view=archive", headers=who(team)["owner"]).json()["documents"]}
    assert {"d_old_pdf", "d_old_step"} <= set(arch) and "replaced by" in arch["d_old_pdf"]["archive_reason"]
    assert store.read_uploaded_file(DIE, CONFIG, "f_old_pdf") is not None                                    # nothing deleted
    again = c.post(f"{URL}/documents/archive-replaced", headers=who(team)["owner"], json={"apply": True}).json()
    assert again["count"] == 0 and again["applied"] is False


def test_models_stale_rules():
    assert models.is_stale_doc({"archived": True}) and models.is_stale_doc({"status": "superseded"})
    assert not models.is_stale_doc({"status": "superseded", "step_id": "s1"}) and models.is_stale_doc({"archived": True, "step_id": "s1"})
    p = {"drawing_files": [{"file_id": "a", "kind": "pdf"}, {"file_id": "b", "kind": "pdf"}, {"file_id": "c", "kind": "png"}], "optional_step": {"file_id": "s"}}
    m = models.mark_stale_files(p, set())
    assert [bool(f.get("stale")) for f in m["drawing_files"]] == [False, False, False] and "stale" not in m["optional_step"]
    assert p["drawing_files"][0].get("stale") is None                                                       # the stored part is not changed
    m = models.mark_stale_files(p, {"b", "s"})
    assert [bool(f.get("stale")) for f in m["drawing_files"]] == [False, True, False] and m["optional_step"]["stale"] is True
