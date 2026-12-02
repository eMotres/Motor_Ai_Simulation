"""An editor renames a production file (owner 2026-12-02: «проще было просто файлы переименовать»): only the name changes (file id and bytes stay), the extension cannot,
the name is the same everywhere, the old name is kept and audited, the factory cannot, a released file may be renamed but never replaced.  Generic fixtures only."""
from __future__ import annotations

import io
import json

import pytest
from openpyxl import load_workbook

from motor_ai_sim.production import store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401
from tests.test_production_released_files import F1, setup_released
from tests.test_production_revision_alert import CFG as RCFG, DIE as RDIE, production


def _seed():
    put_file("f_pdf_00000000000", b"%PDF-1.4 x")
    put_file("f_stp_00000000000", b"ISO-10303-21;")
    store.save_file(DIE, CONFIG, "documents.json", {"documents": [
        {"id": "d1", "file_id": "f_pdf_00000000000", "name": "shaft_old.pdf", "part_id": "pt_shaft", "uploader_email": "x@example.com", "uploaded_at": "2026-11-01T00:00:00Z"},
        {"id": "d2", "file_id": "f_stp_00000000000", "name": "shaft_old.step", "part_id": "pt_shaft", "uploader_email": "x@example.com", "uploaded_at": "2026-11-01T00:00:00Z"}]})

    def mut(d):
        for p in d["parts"]:
            if p["id"] == "pt_shaft":
                p["drawing_files"] = [{"file_id": "f_pdf_00000000000", "kind": "pdf", "name": "shaft_old.pdf"}]
                p["optional_step"] = {"file_id": "f_stp_00000000000"}
    store.mutate_file(DIE, CONFIG, "parts.json", mut)


def _rename(team, who_, doc_id, name):
    return team["client"].patch(f"{URL}/documents/{doc_id}", headers=who(team)[who_], json={"name": name})


def test_the_name_changes_everywhere_and_the_old_name_is_kept_and_audited(team):
    _seed()
    r = _rename(team, "owner", "d1", "Rotor_shaft_CIANO28_200_65_drawing_revC.pdf")
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Rotor_shaft_CIANO28_200_65_drawing_revC.pdf" and r.json()["previous_names"] == ["shaft_old.pdf"] and r.json()["file_id"] == "f_pdf_00000000000"
    assert _rename(team, "engineer", "d2", "Rotor_shaft_CIANO28_200_65_3d_revC.step").status_code == 200
    docs = {d["id"]: d for d in store.load_file(DIE, CONFIG, "documents.json")["documents"]}
    assert docs["d1"]["name"].endswith("drawing_revC.pdf")
    shaft = next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == "pt_shaft")
    assert shaft["drawing_files"][0]["name"] == "Rotor_shaft_CIANO28_200_65_drawing_revC.pdf" and shaft["optional_step"] == {"file_id": "f_stp_00000000000", "name": "Rotor_shaft_CIANO28_200_65_3d_revC.step"}
    # the download carries the new name; the content is the same file
    d = team["client"].get(f"{URL}/files/f_pdf_00000000000", headers=who(team)["oem"])
    assert d.status_code == 200 and "drawing_revC.pdf" in d.headers["content-disposition"] and d.content == b"%PDF-1.4 x"
    # the factory's Excel and the part files
    x = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)["oem"])
    flat = " ".join(str(c) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True) for c in row if c)
    assert "drawing_revC.pdf" in flat and "3d_revC.step" in flat and "shaft_old" not in flat
    names = {f["name"] for o in team["client"].get(f"{URL}/part_files", headers=who(team)["oem"]).json()["parts"] for f in o["files"]}
    assert "Rotor_shaft_CIANO28_200_65_drawing_revC.pdf" in names and "shaft_old.pdf" not in names
    # the audit writes the old and the new name
    lines = [json.loads(ln) for ln in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines()]
    ren = [ln for ln in lines if "rename" in json.dumps(ln) and ln.get("entity") == "document"]
    assert ren and "shaft_old.pdf" in json.dumps(ren[0]) and "drawing_revC.pdf" in json.dumps(ren[0])


def test_the_extension_cannot_change_and_the_name_is_cleaned(team):
    _seed()
    r = _rename(team, "owner", "d1", "shaft.step")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "extension_changed"
    assert _rename(team, "owner", "d1", "   ").status_code == 422
    assert _rename(team, "owner", "d1", "noextension").status_code == 422
    r = _rename(team, "owner", "d1", "..\\evil/dir:<a>?.PDF")                                    # no folder, no forbidden characters; the case of the extension is free
    assert r.status_code == 200 and r.json()["name"] == "dira.PDF"
    assert store.load_file(DIE, CONFIG, "documents.json")["documents"][0]["file_id"] == "f_pdf_00000000000"


@pytest.mark.parametrize("who_", ["oem", "holder", "stranger"])
def test_the_factory_and_strangers_cannot_rename(team, who_):
    _seed()
    r = _rename(team, who_, "d1", "other.pdf")
    assert r.status_code in (403, 404)
    assert store.load_file(DIE, CONFIG, "documents.json")["documents"][0]["name"] == "shaft_old.pdf"


def test_a_released_file_may_be_renamed_but_never_replaced_or_removed():
    with production():
        setup_released()
        with store.rename_scope(RDIE, RCFG):
            store.mutate_file(RDIE, RCFG, "documents.json", lambda d: d["documents"][0].update(name="Shaft_X_drawing_revA.pdf"))
        assert store.load_file(RDIE, RCFG, "documents.json")["documents"][0]["name"] == "Shaft_X_drawing_revA.pdf"
        with store.rename_scope(RDIE, RCFG):
            with pytest.raises(store.ReleasedFileError):                                         # the scope loosens the name only
                store.mutate_file(RDIE, RCFG, "documents.json", lambda d: d["documents"][0].update(file_id="file_id_00000002"))
            with pytest.raises(store.ReleasedFileError):
                store.mutate_file(RDIE, RCFG, "documents.json", lambda d: d["documents"].clear())
        with pytest.raises(store.ReleasedFileError):                                             # outside the scope a rename is still refused
            store.mutate_file(RDIE, RCFG, "documents.json", lambda d: d["documents"][0].update(name="again.pdf"))
