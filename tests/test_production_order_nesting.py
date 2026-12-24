"""The laser nesting inside an order (production/order_nesting.py): groups by material + thickness from the part fields, blocked parts named, the
ZIP, the Excel line, the cache, the status, rights.  The worker runs in the caller (RUN_INLINE) except in the one test of the child process."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

ezdxf = pytest.importorskip("ezdxf")

from motor_ai_sim.production import models, order_nesting as NS, store  # noqa: E402
from tests.test_production_access import prod_env  # noqa: E402,F401
from tests.test_production_order import CONFIG, DIE, ENGINEER, URL, env, order, part, put_file, xlsx_cells  # noqa: E402,F401


def dxf_bytes(build) -> bytes:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    build(doc.modelspace())
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode()


RECT = lambda w, h: (lambda m: m.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True))      # noqa: E731
RING = lambda m: (m.add_circle((20, 20), 20), m.add_circle((20, 20), 8))                              # noqa: E731
OPEN = lambda m: (m.add_line((0, 0), (10, 0)), m.add_line((10, 0), (10, 10)))                         # noqa: E731


@pytest.fixture()
def laser(env, monkeypatch):
    monkeypatch.setattr(NS, "RUN_INLINE", True)
    parts = store.load_file(DIE, CONFIG, "parts.json")["parts"]
    docs = store.load_file(DIE, CONFIG, "documents.json")["documents"]
    bom = store.load_file(DIE, CONFIG, "bom.json")["rows"]
    specs = [("pt_cu1", "Copper busbar", "Copper", 2.0, RECT(80, 20)), ("pt_cu2", "Copper plate ring", "Copper", 2.0, RING),
             ("pt_fr4", "FR4 insulation sheet", "FR4", 1.6, RECT(60, 40)), ("pt_cu3", "Copper tab thin", "Copper", 1.0, RECT(30, 30)),
             ("pt_cu_open", "Copper strap", "Copper", 3.0, OPEN)]
    for pid, name, material, thickness, build in specs:
        p = part(pid, name, name, material=material, thickness_mm=thickness)
        p["category"] = "copper_plate" if material == "Copper" else "fr4_insulation"
        parts.append(p)
        put_file("f_dxf_" + pid, dxf_bytes(build))
        docs.append({"id": "doc_" + pid, "file_id": "f_dxf_" + pid, "name": pid + ".dxf", "part_id": pid, "uploaded_at": "2026-11-02T00:00:00Z"})
        bom.append({"part_id": pid, "qty_per_motor": 3, "order_total": 30})
    store.save_file(DIE, CONFIG, "parts.json", {"parts": parts})
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": bom})
    return env


def detail(env, oid):
    return env["client"].get(f"{URL}/orders/{oid}", headers=env["engineer"]).json()


def test_laser_parts_are_nested_per_material_and_thickness_and_ride_in_the_zip(laser):
    r = order(laser, ["pt_cu1", "pt_cu2", "pt_fr4", "pt_cu3"], qty={"pt_cu1": 5, "pt_cu2": 4})
    assert r.status_code == 200, r.text
    oid = r.json()["order"]["id"]
    n = detail(laser, oid)["nesting"]
    assert n["status"] == "ready" and n["held"] == [] and n["blocked"] == []
    by = {g["key"]: g for g in n["groups"]}
    assert set(by) == {"copper|2", "fr4|1.6", "copper|1"}                                   # material + thickness from the part fields
    cu = by["copper|2"]
    assert cu["parts"] == 9 and cu["width_mm"] == 500.0 and cu["gap_mm"] == 1.0 and cu["chord_tol_mm"] == 0.01 and 0 < cu["utilisation"] <= 1 and cu["length_mm"] > 0
    z = zipfile.ZipFile(io.BytesIO(laser["client"].get(f"{URL}/orders/{oid}/package.zip", headers=laser["engineer"]).content))
    names = z.namelist()
    assert sorted(x for x in names if x.startswith("nesting/")) == ["nesting/nesting_Copper_1mm.dxf", "nesting/nesting_Copper_1mm.png", "nesting/nesting_Copper_2mm.dxf",
                                                                 "nesting/nesting_Copper_2mm.png", "nesting/nesting_FR4_1.6mm.dxf", "nesting/nesting_FR4_1.6mm.png"]
    doc = ezdxf.read(io.StringIO(z.read("nesting/nesting_Copper_2mm.dxf").decode()))
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert layers == {"CUT", "SHEET"} and len([e for e in doc.modelspace() if e.dxf.layer == "CUT"]) == 5 + 4 * 2        # 5 bars; 4 rings = outer + hole
    # the Excel has a line per nesting
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(laser["client"].get(f"{URL}/orders/{oid}/order.xlsx", headers=laser["engineer"]).content))["Nesting 套料"]
    rows = [[c.value for c in row] for row in ws.iter_rows(min_row=4)]
    assert {(r[0], r[1]) for r in rows} == {("Copper", 2.0), ("FR4", 1.6), ("Copper", 1.0)}
    row = next(r for r in rows if r[1] == 2.0 and r[0] == "Copper")
    assert (row[2], row[6]) == (500.0, 9) and row[3] == cu["length_mm"] and row[5] == 1.0
    # every file of the ZIP is logged, the nesting files too
    from motor_ai_sim import model3d
    log = [json.loads(x) for x in model3d.download_log_path().read_text().splitlines()]
    assert {x["file"] for x in log if x.get("kind") == "order_package"} >= {"nesting/nesting_Copper_2mm.dxf", "nesting/nesting_FR4_1.6mm.png"}


def test_a_part_without_thickness_dxf_or_with_an_open_contour_holds_its_group_only(laser):
    parts = store.load_file(DIE, CONFIG, "parts.json")
    for p in parts["parts"]:
        if p["id"] == "pt_cu3":
            p.pop("thickness_mm")
    store.save_file(DIE, CONFIG, "parts.json", parts)
    docs = store.load_file(DIE, CONFIG, "documents.json")
    docs["documents"] = [d for d in docs["documents"] if d["part_id"] != "pt_fr4"]                    # the FR4 sheet has no DXF
    store.save_file(DIE, CONFIG, "documents.json", docs)
    oid = order(laser, ["pt_cu1", "pt_cu2", "pt_cu3", "pt_fr4"]).json()["order"]["id"]
    n = detail(laser, oid)["nesting"]
    codes = {b["part_id"]: b["code"] for b in n["blocked"]}
    assert codes == {"pt_cu3": "no_thickness", "pt_fr4": "no_dxf"}
    assert all("Copper tab thin" in b["message"] or "FR4 insulation sheet" in b["message"] for b in n["blocked"])    # the part is named
    assert n["status"] == "blocked" and n["groups"] == []                                            # copper is held (same material), FR4 has nothing to nest
    held = {h["key"]: h["reasons"] for h in n["held"]}
    assert set(held) == {"copper|2"} and "Copper tab thin" in held["copper|2"][0]
    # the rest of the package is still made
    assert laser["client"].get(f"{URL}/orders/{oid}/package.zip", headers=laser["engineer"]).status_code == 200
    # a part with no material blocks every group
    parts = store.load_file(DIE, CONFIG, "parts.json")
    for p in parts["parts"]:
        if p["id"] == "pt_cu3":
            p["thickness_mm"] = 1.0
            p["material"], p["material_i18n"] = "", {"en": "", "zh": ""}
    store.save_file(DIE, CONFIG, "parts.json", parts)
    assert laser["client"].delete(f"{URL}/orders/{oid}", headers=laser["engineer"]).status_code == 200        # a position is in one active order only
    oid2 = order(laser, ["pt_cu1", "pt_cu3"]).json()["order"]["id"]
    assert [b["code"] for b in detail(laser, oid2)["nesting"]["blocked"]] == ["no_material"] and detail(laser, oid2)["nesting"]["status"] == "blocked"


def test_an_open_contour_fails_the_group_with_the_part_named_and_the_other_groups_are_made(laser):
    oid = order(laser, ["pt_cu_open", "pt_fr4"]).json()["order"]["id"]
    n = detail(laser, oid)["nesting"]
    assert n["status"] == "ready" and [g["key"] for g in n["groups"]] == ["fr4|1.6"]
    assert n["failed"][0]["key"] == "copper|3" and n["failed"][0]["code"] == "open_contour" and "pt_cu_open.dxf" not in n["failed"][0]["message"]


def test_settings_a_new_width_nests_again_and_only_a_draft_changes_them(laser):
    c, h = laser["client"], laser["engineer"]
    oid = order(laser, ["pt_cu1", "pt_cu2"]).json()["order"]["id"]
    first = detail(laser, oid)["nesting"]
    r = c.put(f"{URL}/orders/{oid}/nesting", headers=h, json={"sheet_width_mm": {"copper|2": 300}, "gap_mm": 2.0, "mirror": False})
    assert r.status_code == 200, r.text
    n = r.json()["nesting"]
    assert n["status"] == "ready" and n["groups"][0]["width_mm"] == 300.0 and n["groups"][0]["gap_mm"] == 2.0 and n["key"] != first["key"]
    assert r.json()["nesting_settings"]["mirror"] is False and r.json()["nesting_settings"]["default_width_mm"] == 500.0
    assert "include_lamination" not in r.json()["nesting_settings"]
    for bad in ({"gap_mm": 0}, {"default_width_mm": 10}, {"mirror": "yes"}, {"sheet_width_mm": {"x": -1}}):
        assert c.put(f"{URL}/orders/{oid}/nesting", headers=h, json=bad).status_code == 422, bad
    back = c.put(f"{URL}/orders/{oid}/nesting", headers=h, json={"sheet_width_mm": {}, "gap_mm": 1.0, "mirror": True}).json()["nesting"]
    assert back["key"] == first["key"]                                                                   # the same input: the cached result
    c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={})
    assert c.put(f"{URL}/orders/{oid}/nesting", headers=h, json={"gap_mm": 3.0}).status_code == 409


def test_the_cache_answers_an_unchanged_set_without_a_worker(laser, monkeypatch):
    c, h = laser["client"], laser["engineer"]
    oid = order(laser, ["pt_cu1"], qty={"pt_cu1": 4}).json()["order"]["id"]
    calls = []
    real = NS.subprocess.run
    monkeypatch.setattr(NS.subprocess, "run", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert c.post(f"{URL}/orders/{oid}/nesting/run", headers=h).json()["nesting"]["status"] == "ready"
    assert calls == [1]                                                                                      # a forced run starts the worker
    c.patch(f"{URL}/orders/{oid}", headers=h, json={"items": [{"part_id": "pt_cu1", "qty": 4}]})
    assert calls == [1]                                                                                      # the same quantities: the cache


def test_the_settings_and_the_status_route_rights_and_a_part_thickness_edit(laser):
    c, h = laser["client"], laser["engineer"]
    oid = order(laser, ["pt_cu1"]).json()["order"]["id"]
    for who, code in (("oem_nda", 403), ("oem_no_nda", 403), ("non_member", 404)):
        assert c.put(f"{URL}/orders/{oid}/nesting", headers=laser[who], json={}).status_code == code
        assert c.post(f"{URL}/orders/{oid}/nesting/run", headers=laser[who]).status_code == code
    r = c.patch(f"{URL}/parts/pt_cu1", headers=h, json={"thickness_mm": 2.5})
    assert r.status_code == 200 and r.json()["thickness_mm"] == 2.5
    assert c.patch(f"{URL}/parts/pt_cu1", headers=h, json={"thickness_mm": -1}).status_code == 422
    assert c.patch(f"{URL}/parts/pt_cu1", headers=h, json={"thickness_mm": "abc"}).status_code == 422
    assert "thickness_mm" not in c.patch(f"{URL}/parts/pt_cu1", headers=h, json={"thickness_mm": None}).json()


def test_the_worker_child_process_makes_the_files_and_a_dead_worker_shows_failed(laser, monkeypatch):
    monkeypatch.setattr(NS, "RUN_INLINE", True)
    oid = order(laser, ["pt_cu1"]).json()["order"]["id"]
    assert detail(laser, oid)["nesting"]["groups"][0]["files"]["dxf"]["name"] == "nesting_Copper_2mm.dxf"              # made by `python -m ...nesting`
    rec = NS.status(DIE, CONFIG, oid)
    stale = {**rec, "status": "running", "queued_at": "2020-01-01T00:00:00Z"}
    NS._put(DIE, CONFIG, oid, stale)
    assert NS.status(DIE, CONFIG, oid)["status"] == "failed" and NS.status(DIE, CONFIG, oid)["error"]["code"] == "worker_lost"


def test_an_order_without_laser_parts_has_no_nesting(laser):
    oid = order(laser, ["pt_shaft", "pt_bolt"]).json()["order"]["id"]
    assert detail(laser, oid)["nesting"] is None
    names = zipfile.ZipFile(io.BytesIO(laser["client"].get(f"{URL}/orders/{oid}/package.zip", headers=laser["engineer"]).content)).namelist()
    assert not any(n.startswith("nesting/") for n in names)


def test_laminations_are_not_nested_but_their_dxf_stays_in_the_zip(laser):
    parts = store.load_file(DIE, CONFIG, "parts.json")["parts"]
    p = part("pt_stack", "Stator lamination stack", "定子叠片", material="Silicon steel", thickness_mm=0.35)
    p["category"] = "lamination"
    parts.append(p)
    put_file("f_dxf_stack", dxf_bytes(RING))
    docs = store.load_file(DIE, CONFIG, "documents.json")
    docs["documents"].append({"id": "doc_stack", "file_id": "f_dxf_stack", "name": "stack.dxf", "part_id": "pt_stack", "uploaded_at": "2026-11-02T00:00:00Z"})
    bom = store.load_file(DIE, CONFIG, "bom.json")
    bom["rows"].append({"part_id": "pt_stack", "qty_per_motor": 1, "order_total": 10})
    store.save_file(DIE, CONFIG, "parts.json", {"parts": parts})
    store.save_file(DIE, CONFIG, "documents.json", docs)
    store.save_file(DIE, CONFIG, "bom.json", bom)
    oid = order(laser, ["pt_stack"]).json()["order"]["id"]
    assert detail(laser, oid)["nesting"] is None                                                    # no nesting, no switch to ask for one
    names = zipfile.ZipFile(io.BytesIO(laser["client"].get(f"{URL}/orders/{oid}/package.zip", headers=laser["engineer"]).content)).namelist()
    assert any(n.endswith("_cut.dxf") for n in names) and not any(n.startswith("nesting/") for n in names)
    assert laser["client"].put(f"{URL}/orders/{oid}/nesting", headers=laser["engineer"], json={"include_lamination": True}).status_code == 200      # an unknown key is ignored


def test_a_cached_result_never_outlives_the_code_and_a_failed_group_is_never_cached(laser, monkeypatch):
    groups = [{"key": "copper|2", "parts": [{"part_id": "p", "dxf_sha256": "x", "qty": 1}]}]
    settings = {"gap_mm": 1.0, "mirror": True, "sheet_width_mm": {}, "default_width_mm": 500.0}
    k1 = NS.cache_key(groups, settings)
    with monkeypatch.context() as m:                                                                  # (never monkeypatch.undo(): it drops the fixtures' patches too)
        m.setattr(NS, "_CODE_VERSION", "another-build")                                               # a change of nesting.py is a new key
        assert NS.cache_key(groups, settings) != k1
    oid = order(laser, ["pt_cu_open", "pt_fr4"]).json()["order"]["id"]                                # copper fails (open contour), FR4 is made
    n = detail(laser, oid)["nesting"]
    assert n["status"] == "ready" and n["failed"] and not (NS._dir(DIE, CONFIG, n["key"]) / "result.json").exists()
    assert laser["client"].delete(f"{URL}/orders/{oid}", headers=laser["engineer"]).status_code == 200        # a position is in one active order only
    ok = order(laser, ["pt_cu1", "pt_fr4"]).json()["order"]["id"]                                     # a complete success IS cached
    n2 = detail(laser, ok)["nesting"]
    assert n2["failed"] == [] and (NS._dir(DIE, CONFIG, n2["key"]) / "result.json").is_file()


def test_the_layout_picture_of_a_group_is_served_with_the_package_rights(laser):
    oid = order(laser, ["pt_cu1", "pt_fr4"]).json()["order"]["id"]
    n = detail(laser, oid)["nesting"]
    assert n["status"] == "ready"
    r = laser["client"].get(f"{URL}/orders/{oid}/nesting/0/preview.png", headers=laser["engineer"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert laser["client"].get(f"{URL}/orders/{oid}/nesting/9/preview.png", headers=laser["engineer"]).status_code == 404
    assert laser["client"].get(f"{URL}/orders/nope/nesting/0/preview.png", headers=laser["engineer"]).status_code == 404
    for who, code in (("oem_nda", 403), ("oem_no_nda", 403), ("non_member", 404)):
        assert laser["client"].get(f"{URL}/orders/{oid}/nesting/0/preview.png", headers=laser[who]).status_code == code, who


def _sheet(env, oid):
    """What the package holds for the laser: {file name: number of contours on the layer CUT}."""
    z = zipfile.ZipFile(io.BytesIO(env["client"].get(f"{URL}/orders/{oid}/package.zip", headers=env["engineer"]).content))
    return {n.split("/")[1]: len([e for e in ezdxf.read(io.StringIO(z.read(n).decode())).modelspace() if e.dxf.layer == "CUT"])
            for n in z.namelist() if n.startswith("nesting/") and n.endswith(".dxf")}


def _change(name, key, pid, **values):
    store.mutate_file(DIE, CONFIG, name, lambda d: [r.update(values) for r in d[key] if (r.get("part_id") or r.get("id")) == pid] and None)


def test_the_package_never_carries_the_nesting_of_earlier_lines(laser):
    oid = order(laser, ["pt_cu1"]).json()["order"]["id"]
    assert _sheet(laser, oid) == {"nesting_Copper_2mm.dxf": 30}                               # 3 per motor x 10 motors
    _change("bom.json", "rows", "pt_cu1", qty_per_motor=2)                                     # each change alone, read by the package only: no page was opened
    assert _sheet(laser, oid) == {"nesting_Copper_2mm.dxf": 20}
    _change("parts.json", "parts", "pt_cu1", thickness_mm=2.5)
    assert _sheet(laser, oid) == {"nesting_Copper_2.5mm.dxf": 20}
    put_file("f_dxf_ring", dxf_bytes(RING))
    _change("documents.json", "documents", "pt_cu1", file_id="f_dxf_ring")
    assert _sheet(laser, oid) == {"nesting_Copper_2.5mm.dxf": 40}                              # a ring has two contours
    # the settings window and "make again" work from the current drawing too
    put_file("f_dxf_back", dxf_bytes(RECT(80, 20)))
    _change("documents.json", "documents", "pt_cu1", file_id="f_dxf_back")
    n = laser["client"].post(f"{URL}/orders/{oid}/nesting/run", headers=laser["engineer"]).json()["nesting"]
    assert n["status"] == "ready" and n["blocked"] == [] and _sheet(laser, oid) == {"nesting_Copper_2.5mm.dxf": 20}
    # a part that lost its thickness has no cut file: the old one does not stay
    _change("parts.json", "parts", "pt_cu1", thickness_mm=None)
    assert _sheet(laser, oid) == {} and detail(laser, oid)["nesting"]["status"] == "blocked"


def test_a_placed_order_keeps_its_nesting(laser):
    oid = order(laser, ["pt_cu1"]).json()["order"]["id"]
    assert laser["client"].post(f"{URL}/orders/{oid}/ordered", headers=laser["engineer"], json={}).status_code == 200
    _change("bom.json", "rows", "pt_cu1", qty_per_motor=2)
    assert detail(laser, oid)["lines"][0]["qty"] == 30 and _sheet(laser, oid) == {"nesting_Copper_2mm.dxf": 30}


def test_a_result_that_comes_after_the_order_changed_is_dropped(laser, monkeypatch):
    oid = order(laser, ["pt_cu1"]).json()["order"]["id"]
    late = []
    monkeypatch.setattr(NS, "RUN_INLINE", False)
    monkeypatch.setattr(NS, "_executor", type("Later", (), {"submit": lambda self, fn, *a: late.append((fn, a))})())
    for qty in (4, 6):                                                                          # the second edit comes before the first result
        assert laser["client"].patch(f"{URL}/orders/{oid}", headers=laser["engineer"], json={"items": [{"part_id": "pt_cu1", "qty": qty}]}).status_code == 200
    assert len(late) == 2 and detail(laser, oid)["nesting"]["status"] == "queued" and _sheet(laser, oid) == {} and len(late) == 2      # reading starts nothing twice
    late[1][0](*late[1][1])
    late[0][0](*late[0][1])                                                                      # the result of the older quantities comes last
    assert detail(laser, oid)["nesting"]["groups"][0]["parts"] == 6 and _sheet(laser, oid) == {"nesting_Copper_2mm.dxf": 6}
