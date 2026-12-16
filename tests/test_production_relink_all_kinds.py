"""Stale links of EVERY drawing file kind (dxf, png, pdf) move to the part's current document of the same extension (owner 2026-12-02: the PCB parts of a
production kept links to archived internal dxf files).  The factory never gets a stale link nor an internal document.  Generic fixtures only."""
from __future__ import annotations

from motor_ai_sim.production import models, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

OLD_DXF, NEW_DXF, OLD_PNG, NEW_PNG = "f_old_dxf_0000001", "f_new_dxf_0000001", "f_old_png_0000001", "f_new_png_0000001"


def _d(i, name, fid, **kw):
    return {"id": i, "file_id": fid, "name": name, "part_id": "pt_shaft", "uploader_email": "x@example.com", "uploaded_at": kw.pop("at", "2026-11-01T00:00:00Z"), **kw}


def _docs():
    return [_d("d1", "old_flat.dxf", OLD_DXF, archived=True, internal=True), _d("d2", "Shaft_G2_flat_revA.dxf", NEW_DXF, at="2026-12-01T00:00:00Z"),
            _d("d3", "old_nest.png", OLD_PNG, archived=True, internal=True), _d("d4", "Shaft_G2_nesting_revA.png", NEW_PNG, at="2026-12-01T00:00:00Z", internal=True)]


def _part():
    return {"id": "pt_shaft", "drawing_files": [{"file_id": OLD_DXF, "kind": "png", "name": "old_flat.dxf"}, {"file_id": OLD_PNG, "kind": "png", "name": "old_nest.png"}]}


def test_a_stale_dxf_and_png_link_get_the_current_document_of_the_same_extension():
    docs = _docs()
    out = models.resolve_part_files(_part(), docs, models.stale_file_ids(docs))
    cur = [f for f in out["drawing_files"] if not f.get("stale")]
    assert {f["file_id"]: f.get("from_document") for f in cur} == {NEW_DXF: True, NEW_PNG: True}
    assert [f["file_id"] for f in out["drawing_files"] if f.get("stale")] == [OLD_DXF, OLD_PNG]      # an editor still sees the old links, flagged


def test_the_factory_gets_no_stale_link_and_no_internal_document():
    docs = _docs()
    out = models.resolve_part_files(_part(), docs, models.stale_file_ids(docs), include_internal=False)
    assert [f["file_id"] for f in out["drawing_files"]] == [NEW_DXF]          # the png replacement is internal: not offered, the old link is not shown either


def test_relink_moves_dxf_and_png_links_dry_run_first(team):
    for f in (OLD_DXF, NEW_DXF, OLD_PNG, NEW_PNG):
        put_file(f, b"x" + f.encode())
    store.save_file(DIE, CONFIG, "documents.json", {"documents": _docs()})
    store.mutate_file(DIE, CONFIG, "parts.json", lambda d: [p.update(drawing_files=_part()["drawing_files"]) for p in d["parts"] if p["id"] == "pt_shaft"] and None)
    c = team["client"]
    r = c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={})
    assert r.json()["applied"] is False and r.json()["count"] == 1               # the png replacement is internal: the factory-visible rule leaves it alone
    assert c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={"apply": True}).json()["applied"] is True
    p = next(p for p in store.load_file(DIE, CONFIG, "parts.json")["parts"] if p["id"] == "pt_shaft")
    assert [f["file_id"] for f in p["drawing_files"]] == [NEW_DXF, OLD_PNG]
    assert c.post(f"{URL}/parts/relink", headers=who(team)["owner"], json={"apply": True}).json()["count"] == 0
