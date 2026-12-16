"""One current file per kind on a part (owner 2026-12-04: "always leave only one drawing, no ambiguities"): the link kind comes from the file, a new file of a kind
replaces the current one (the old document goes to the Archive), every page reads one file per kind, and the repair lists and fixes what is left.  Generic fixtures."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import models, store, superseded_links
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

PDF, DXF, PNG, OLD = "file_id_0000000a", "file_id_0000000b", "file_id_0000000c", "file_id_0000000d"


def _doc(i, fid, name, uploaded, **kw):
    return {"id": f"doc_{i}", "file_id": fid, "name": name, "part_id": "pt_shaft", "uploaded_at": uploaded, "internal": False, "uploader_email": OWNER, **kw}


def test_the_link_kind_comes_from_the_extension_and_the_slot_only_from_a_standard_name():
    for name, kind, slot in (("Rotor_x_CILN_drawing_revA.pdf", "pdf", "drawing"), ("Rotor_x_CILN_nesting_revA.dxf", "dxf", "nesting"), ("Rotor_x_CILN_flat_revB.DXF", "dxf", "flat"),
                             ("Rotor_x_CILN_nesting_revA.png", "png", "nesting_preview"), ("Rotor_x_CILN_3d_revA.step", "png", "3d"),
                             ("Rotor_x_CILN_drawing_rev1.0_sheet2.pdf", "pdf", "drawing_sheet2"),
                             # outside the standard: no slot at all
                             ("copper_nesting_130x443_1motor_2026-12-01.png", "png", None), ("plain.pdf", "pdf", None), ("cut.dxf", "dxf", None),
                             ("HEATSINK_INFA_R10a_rev1.0.png", "png", None), ("fem_front_holder_49N.png", "png", None), ("Rotor_x_drawing_revA.png", "png", "drawing_preview"),
                             ("Rotor_x_3d_revA.pdf", "pdf", None)):
        assert models.link_kind(name, "png") == kind and models.file_slot(name) == slot, name
    assert models.link_kind("", "pdf") == "pdf" and models.link_kind("", None) == "png"
    link = models.normalize_part({"drawing_files": [{"file_id": DXF, "name": "a_nesting_revA.dxf", "kind": "png"}]})["drawing_files"][0]
    assert link["kind"] == "dxf"                                                   # not what the uploader picked


def test_a_new_drawing_replaces_the_old_link_and_the_old_document_is_archived(team):
    c, h = team["client"], who(team)
    store.save_file(DIE, CONFIG, "documents.json", {"documents": [_doc(1, PDF, "Shaft_X_drawing_revA.pdf", "2026-11-01T10:00:00"), _doc(2, OLD, "Shaft_X_drawing_revB.pdf", "2026-12-01T10:00:00")]})
    links = [{"file_id": PDF, "name": "Shaft_X_drawing_revA.pdf", "kind": "pdf"}, {"file_id": OLD, "name": "Shaft_X_drawing_revB.pdf", "kind": "pdf"}]
    r = c.patch(f"{URL}/parts/pt_shaft", headers=h["owner"], json={"drawing_files": links})
    assert r.status_code == 200, r.text
    assert [f["file_id"] for f in r.json()["drawing_files"]] == [OLD]              # one drawing: the newest link
    docs = {d["id"]: d for d in store.load_file(DIE, CONFIG, "documents.json")["documents"]}
    assert docs["doc_1"]["status"] == "superseded" and docs["doc_1"]["superseded_by"]["reason"] == "replaced by Shaft_X_drawing_revB.pdf"
    assert "status" not in docs["doc_2"]                                           # the file is kept, only archived


def test_files_of_different_kinds_stay_together(team):
    c, h = team["client"], who(team)
    links = [{"file_id": PDF, "name": "S_X_drawing_revA.pdf", "kind": "png"}, {"file_id": DXF, "name": "S_X_nesting_revA.dxf", "kind": "png"}, {"file_id": PNG, "name": "S_X_nesting_revA.png", "kind": "png"}]
    r = c.patch(f"{URL}/parts/pt_shaft", headers=h["owner"], json={"drawing_files": links})
    assert [(f["kind"], f["name"]) for f in r.json()["drawing_files"]] == [("pdf", "S_X_drawing_revA.pdf"), ("dxf", "S_X_nesting_revA.dxf"), ("png", "S_X_nesting_revA.png")]


def test_every_read_shows_one_current_file_per_kind_the_newest():
    p = {"id": "p1", "drawing_files": [{"file_id": PDF, "name": "a_drawing_revA.pdf", "kind": "pdf"}, {"file_id": OLD, "name": "a_drawing_revB.pdf", "kind": "pdf"}], "optional_step": None}
    docs = [{"file_id": PDF, "name": "a_drawing_revA.pdf", "part_id": "p1", "uploaded_at": "2026-12-02T00:00:00"}, {"file_id": OLD, "name": "a_drawing_revB.pdf", "part_id": "p1", "uploaded_at": "2026-11-01T00:00:00"}]
    out = models.resolve_part_files(p, docs, set())
    assert [f["file_id"] for f in out["drawing_files"]] == [PDF]                   # by the upload time of the document, not the list order
    assert [f["file_id"] for f in models.resolve_part_files(p, [], set())["drawing_files"]] == [PDF, OLD]    # no document rows: nothing is hidden


def _links(*names):
    return [{"file_id": "file_id_%08x" % (0x100 + i), "name": n, "kind": models.link_kind(n)} for i, n in enumerate(names)]


def test_files_outside_the_standard_are_never_hidden_replaced_or_dropped(team):
    """The shapes of the live data: a drawing picture AND a FEM picture; two sheets; two different PDFs (a coil and its tests), none with a document row."""
    c, h = team["client"], who(team)
    shapes = (("front_holder_CIANO14_40_new_L12.png", "fem_front_holder_49N.png"), ("HEATSINK_INFA_R10a_rev1.0.png", "HEATSINK_INFA_R10a_rev1.0_sheet2.png"),
              ("coil_CIANO28_80_12_drawing.pdf", "coil_tests_CIANO28_80_12.pdf"), ("Coil_X_drawing_revA_sheet1.pdf", "Coil_X_drawing_revA_sheet2.pdf"))
    for names in shapes:
        store.save_file(DIE, CONFIG, "documents.json", {"documents": []})
        links = _links(*names)
        out = models.resolve_part_files({"id": "p1", "drawing_files": links, "optional_step": None}, [], set())          # read: both shown
        assert [f["name"] for f in out["drawing_files"]] == list(names), names
        r = c.patch(f"{URL}/parts/pt_shaft", headers=h["owner"], json={"drawing_files": links})                         # write: both kept
        assert [f["name"] for f in r.json()["drawing_files"]] == list(names), names
        mine = _mine(superseded_links.repair(DIE, CONFIG, apply=True))                                                   # repair: nothing dropped
        assert not [c_ for c_ in mine if c_["action"] in ("drop_duplicate", "drop_stale", "replaced", "dropped")], (names, mine)
        assert [f["name"] for f in next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_shaft")["drawing_files"]] == list(names)
    first = _mine(superseded_links.repair(DIE, CONFIG))
    assert {c_["action"] for c_ in first} <= {"no_document", "not_by_standard"}                                          # informational only


def test_a_link_with_no_document_row_is_left_alone_and_listed(team):
    store.save_file(DIE, CONFIG, "documents.json", {"documents": []})
    store.mutate_file(DIE, CONFIG, "parts.json", lambda d: next(x for x in d["parts"] if x["id"] == "pt_shaft").update({"drawing_files": _links("Shaft_X_drawing_revA.pdf")}))
    mine = _mine(superseded_links.repair(DIE, CONFIG, apply=True))
    assert [c_["action"] for c_ in mine] == ["no_document"]
    assert len(next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_shaft")["drawing_files"]) == 1


def _mine(changes):
    """The changes of the part under test: the fixture's other parts link files that have no document row (the repair lists those as stale, too)."""
    return [c for c in changes if c["part_id"] == "pt_shaft"]


def _stored_phase_board():
    """The real case: the drawing, the nesting DXF linked as kind png, its preview, and an old picture with no live document."""
    docs = [_doc(1, PDF, "Board_X_drawing_revA.pdf", "2026-12-01T10:00:00"), _doc(2, DXF, "Board_X_nesting_revA.dxf", "2026-12-01T10:00:00"),
            _doc(3, PNG, "Board_X_nesting_revA.png", "2026-12-01T10:00:00"),
            _doc(4, OLD, "Board_copper_nesting_130x443_1motor_2026-12-01.png", "2026-12-01T09:00:00", status="superseded", archived_at="2026-12-02T00:00:00")]
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    def m(d):
        p = next(x for x in d["parts"] if x["id"] == "pt_shaft")
        p["drawing_files"] = [{"file_id": PDF, "name": "Board_X_drawing_revA.pdf", "kind": "pdf"}, {"file_id": DXF, "name": "Board_X_nesting_revA.dxf", "kind": "png"},
                              {"file_id": PNG, "name": "Board_X_nesting_revA.png", "kind": "png"},
                              {"file_id": OLD, "name": "Board_copper_nesting_130x443_1motor_2026-12-01.png", "kind": "png"}]
    store.mutate_file(DIE, CONFIG, "parts.json", m)


def test_the_repair_dry_run_names_the_kind_fix_and_the_stale_picture_and_apply_does_exactly_that(team):
    _stored_phase_board()
    before = store.load_file(DIE, CONFIG, "parts.json")
    dry = _mine(superseded_links.repair(DIE, CONFIG))
    assert sorted((c["action"], c["from"]) for c in dry if c["action"] not in superseded_links.INFO) == [("drop_stale", "Board_copper_nesting_130x443_1motor_2026-12-01.png"), ("fix_kind", "Board_X_nesting_revA.dxf")]
    assert store.load_file(DIE, CONFIG, "parts.json") == before                    # a dry run writes nothing
    superseded_links.repair(DIE, CONFIG, apply=True)
    p = next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_shaft")
    assert [(f["kind"], f["name"]) for f in p["drawing_files"]] == [("pdf", "Board_X_drawing_revA.pdf"), ("dxf", "Board_X_nesting_revA.dxf"), ("png", "Board_X_nesting_revA.png")]
    assert [c for c in _mine(superseded_links.repair(DIE, CONFIG)) if c["action"] not in superseded_links.INFO] == []                       # idempotent


def test_two_files_of_one_kind_keep_the_newest_and_with_no_clear_newest_nothing_changes(team):
    docs = [_doc(1, PDF, "S_X_drawing_revA.pdf", "2026-11-01T10:00:00"), _doc(2, OLD, "S_X_drawing_revB.pdf", "2026-12-01T10:00:00")]
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    def m(d):
        next(x for x in d["parts"] if x["id"] == "pt_shaft")["drawing_files"] = [{"file_id": PDF, "name": "S_X_drawing_revA.pdf", "kind": "pdf"}, {"file_id": OLD, "name": "S_X_drawing_revB.pdf", "kind": "pdf"}]
    store.mutate_file(DIE, CONFIG, "parts.json", m)
    dry = _mine(superseded_links.repair(DIE, CONFIG))
    assert [(c["action"], c["from"], c["to"]) for c in dry] == [("drop_duplicate", "S_X_drawing_revA.pdf", "S_X_drawing_revB.pdf")]
    superseded_links.repair(DIE, CONFIG, apply=True)
    assert [f["file_id"] for f in next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_shaft")["drawing_files"]] == [OLD]
    assert next(d for d in store.load_file(DIE, CONFIG, "documents.json")["documents"] if d["id"] == "doc_1")["superseded_by"]["reason"].startswith("replaced by")
    # same upload time: nothing to pick from, nothing changes
    store.save_file(DIE, CONFIG, "documents.json", {"documents": [_doc(1, PDF, "S_X_drawing_revA.pdf", "2026-12-01T10:00:00"), _doc(2, OLD, "S_X_drawing_revB.pdf", "2026-12-01T10:00:00")]})
    store.mutate_file(DIE, CONFIG, "parts.json", m)
    dry = _mine(superseded_links.repair(DIE, CONFIG, apply=True))
    assert [c["action"] for c in dry] == ["needs_decision", "needs_decision"]
    assert len(next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_shaft")["drawing_files"]) == 2
