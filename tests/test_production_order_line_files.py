"""One order line on its own (owner 2026-12-15: «мне нужно отдельно чертежи и степ-файлы на эти позиции»).

Pinned: ``GET …/orders/{id}/lines/{part_id}`` gives the line as ordered (name, revision, quantities) and the part's CURRENT drawing and
STEP, one per kind, by the Parts tab's resolver (superseded and internal files left out); ``…/lines/{part_id}/package.zip`` is that line
only, named like the order package; reading a line writes nothing to the order (also for a draft); the access is the order page's own
(the factory without the orders right gets 403, a stranger 404).  Same generic fixture as ``test_production_order``."""
from __future__ import annotations

import io
import json
import zipfile

from motor_ai_sim.production import store
from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, PDF, URL, env, order, put_file  # noqa: F401 - the fixture


def test_a_line_shows_its_current_drawing_and_step(env):
    c = env["client"]
    oid = order(env, ["pt_shaft", "pt_cover"]).json()["order"]["id"]
    before = json.dumps(store.load_file(DIE, CONFIG, "orders.json"), sort_keys=True)
    r = c.get(f"{URL}/orders/{oid}/lines/pt_cover", headers=env["engineer"])
    assert r.status_code == 200, r.text
    ln = r.json()
    assert ln["position"] == 2 and ln["name"]["en"] == "End cover" and ln["revision"] == "B" and ln["qty"] == 20
    assert [(f["kind"], f["file_id"]) for f in ln["files"]] == [("pdf", "f_pdf_cover"), ("step", "f_step_cover")]   # no superseded, no internal
    assert json.dumps(store.load_file(DIE, CONFIG, "orders.json"), sort_keys=True) == before            # nothing written, a draft included
    assert c.get(f"{URL}/orders/{oid}/lines/pt_mag", headers=env["engineer"]).status_code == 404         # not a line of this order


def test_the_line_zip_is_that_line_only(env):
    c = env["client"]
    oid = order(env, ["pt_shaft", "pt_cover"]).json()["order"]["id"]
    z = c.get(f"{URL}/orders/{oid}/lines/pt_shaft/package.zip", headers=env["engineer"])
    assert z.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    assert sorted(zf.namelist()) == ["01_Rotor shaft/01_Rotor shaft_drawing_revB.pdf", "01_Rotor shaft/01_Rotor shaft_model.step"]
    assert zf.read("01_Rotor shaft/01_Rotor shaft_drawing_revB.pdf") == PDF + b"pt_shaft"
    assert any(json.loads(x).get("entity") == "order_line_package" for x in store.audit_path(DIE, CONFIG).read_text().splitlines())
    # the whole package is unchanged
    assert len(zipfile.ZipFile(io.BytesIO(c.get(f"{URL}/orders/{oid}/package.zip", headers=env["engineer"]).content)).namelist()) == 4


def test_a_part_without_files_has_no_line_zip_and_a_newer_drawing_is_shown(env):
    c = env["client"]
    oid = order(env, ["pt_shaft", "pt_bolt"]).json()["order"]["id"]
    assert c.get(f"{URL}/orders/{oid}/lines/pt_bolt", headers=env["engineer"]).json()["files"] == []
    assert c.get(f"{URL}/orders/{oid}/lines/pt_bolt/package.zip", headers=env["engineer"]).status_code == 404
    put_file("f_pdf_shaft_c", PDF + b"rev C")

    def relink(d):
        for p in d["parts"]:
            if p["id"] == "pt_shaft":
                p["drawing_files"] = [{"file_id": "f_pdf_shaft_c", "kind": "pdf", "name": "pt_shaft_revC.pdf"}]
    store.mutate_file(DIE, CONFIG, "parts.json", relink)
    files = c.get(f"{URL}/orders/{oid}/lines/pt_shaft", headers=env["engineer"]).json()["files"]
    assert files[0]["file_id"] == "f_pdf_shaft_c"                                                   # the CURRENT drawing, as on the part


def test_access_is_the_order_pages(env):
    c = env["client"]
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]
    for who, code in (("oem_nda", 403), ("oem_no_nda", 403), ("non_member", 404), ("admin", 200)):
        assert c.get(f"{URL}/orders/{oid}/lines/pt_shaft", headers=env[who]).status_code == code, who
        assert c.get(f"{URL}/orders/{oid}/lines/pt_shaft/package.zip", headers=env[who]).status_code == code, who
