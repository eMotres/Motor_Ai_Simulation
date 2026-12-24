"""BOM categories, coating and the Order mode (production/categories.py, order.py, order_routes.py), owner 2026-11-30.  Generic fixtures only."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from motor_ai_sim import users as U
from motor_ai_sim.production import categories, models, store
from tests.test_production_access import (ADMIN, CONFIG, DIE, ENGINEER, NON_MEMBER, OEM_NDA, OEM_NO_NDA, prod_env)  # noqa: F401

CUSTOMER_ENG = "customer_eng@example.com"
URL = f"/api/production/{DIE}/{CONFIG}"
PDF, STEP, DXF = b"%PDF-1.4 drawing", b"ISO-10303-21; step", b"0\nSECTION dxf"


def put_file(file_id: str, data: bytes):
    store.save_uploaded_file(DIE, CONFIG, file_id, data)


def part(pid, en, zh, kind="made", material="", spec="", **extra):
    return models.normalize_part({"name": {"en": en, "zh": zh, "src_lang": "en"}, "kind": kind, "qty_per_motor": 2, "material": material, "spec": spec,
                                  "revision": "B", **extra}, part_id=pid)


@pytest.fixture()
def env(prod_env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    from motor_ai_sim.directory import service
    sup = service.create_company({"legal_name": "Generic Machining Ltd", "roles": ["supplier"]})
    cust = service.create_company({"legal_name": "Generic Customer Ltd", "roles": ["customer"]})
    untied = service.create_company({"legal_name": "Untied Foundry Ltd", "roles": ["supplier"]})
    maker = service.create_company({"legal_name": "Generic Maker Ltd", "roles": ["oem_producer"]})
    person = service.create_person({"name": "Factory Contact", "emails": [OEM_NDA]})
    service.create_affiliation(maker["id"], person["id"], status="confirmed")
    U.create_user(CUSTOMER_ENG, "password-cust", role="user", name="Customer side")
    prod_env["customer_eng"] = {"Authorization": f"Bearer {U.issue_token(CUSTOMER_ENG)}"}
    prod_env["supplier"], prod_env["customer_company"], prod_env["untied"], prod_env["maker"] = sup["id"], cust["id"], untied["id"], maker["id"]
    c = prod_env["client"]
    members = [{"email": ENGINEER, "role": "engineer"}, {"email": CUSTOMER_ENG, "role": "engineer"}, {"email": OEM_NDA, "role": "oem"}, {"email": OEM_NO_NDA, "role": "oem"}]
    assert c.post(f"/api/admin/production/{DIE}/{CONFIG}", headers=prod_env["admin"],
                  json={"title": {"en": "Generic production", "zh": "通用生产", "src_lang": "en"}, "order_quantity": 10, "members": members}).status_code in (200, 201)
    parts = [part("pt_shaft", "Rotor shaft", "转子轴", material="40Cr"), part("pt_cover", "End cover", "端盖", material="6061"),
             part("pt_lam", "Stator lamination", "定子叠片", material="Silicon steel"),
             part("pt_mag", "Magnet", "磁钢", kind="purchased", material="N48SH", magnetisation="radial, alternating"),
             part("pt_bolt", "Hexagon screw M3 x 8", "六角螺钉", kind="purchased"),
             part("pt_misc", "Label", "标签", kind="consumable")]
    for p, (pdf, step) in zip(parts, (("f_pdf_shaft", "f_step_shaft"), ("f_pdf_cover", "f_step_cover"), ("f_pdf_lam", None), ("f_pdf_mag", None), (None, None), (None, None))):
        if pdf:
            put_file(pdf, PDF + p["id"].encode())
            p["drawing_files"] = [{"file_id": pdf, "kind": "pdf", "name": "%s.pdf" % p["id"]}]
        if step:
            put_file(step, STEP + p["id"].encode())
            p["optional_step"] = {"file_id": step}
    store.save_file(DIE, CONFIG, "parts.json", {"parts": parts})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"part_id": p["id"], "qty_per_motor": 2, "order_total": 20} for p in parts]})
    put_file("f_dxf_lam", DXF + b"lam")
    put_file("f_dxf_mag", DXF + b"mag")
    put_file("f_dxf_shaft", DXF + b"shaft")
    put_file("f_old_pdf", PDF + b"old")
    put_file("f_internal", PDF + b"int")
    docs = [{"id": "doc_dxf_lam", "file_id": "f_dxf_lam", "name": "lamination.dxf", "part_id": "pt_lam", "uploaded_at": "2026-11-01T00:00:00Z"},
            {"id": "doc_dxf_mag", "file_id": "f_dxf_mag", "name": "magnet.dxf", "part_id": "pt_mag", "uploaded_at": "2026-11-01T00:00:00Z"},
            {"id": "doc_dxf_shaft", "file_id": "f_dxf_shaft", "name": "shaft.dxf", "part_id": "pt_shaft", "uploaded_at": "2026-11-01T00:00:00Z"},
            {"id": "doc_old", "file_id": "f_old_pdf", "name": "[superseded] old.pdf", "part_id": "pt_cover", "status": "superseded", "uploaded_at": "2026-10-01T00:00:00Z"},
            {"id": "doc_int", "file_id": "f_internal", "name": "internal.pdf", "part_id": "pt_cover", "internal": True, "uploaded_at": "2026-11-02T00:00:00Z"}]
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    store.save_file(DIE, CONFIG, "procurement.json", {"rows": [{"part_id": "pt_shaft", "supplier": "Old Supplier", "lead_time_days": 9},
                                                                  {"part_id": "pt_cover", "supplier": "generic machining ltd", "lead_time_days": 5}]})
    return prod_env


def order(env, ids, who="engineer", supplier=None, qty=None):
    items = [{"part_id": i, **({"qty": qty[i]} if qty and i in qty else {})} for i in ids]
    return env["client"].post(f"{URL}/order", headers=env[who], json={"supplier_id": supplier or env["supplier"], "items": items})


def xlsx_cells(env, order_id):
    from openpyxl import load_workbook
    r = env["client"].get(f"{URL}/orders/{order_id}/order.xlsx", headers=env["engineer"])
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).active
    return [[c.value for c in row] for row in ws.iter_rows()]


# ── categories ──────────────────────────────────────────────────────────────

def test_proposals_come_from_name_material_and_kind_and_unsure_is_other():
    cases = {"Stator lamination": "lamination", "Magnet N48SH 20x4x2": "magnet", "Hexagon screw M3 x 8": "fastener", "Rotor shaft": "cnc",
             "FR4 insulation ring": "fr4_insulation", "Copper plate 2 mm": "copper_plate", "Coil 40_12": "coil", "Bearing 6001": "other", "Label": "other",
             "Magnet wire 0.5": "coil", "定子铁芯": "lamination"}
    for name, cat in cases.items():
        kind = "made" if cat in ("cnc", "fr4_insulation", "copper_plate", "coil") else "purchased"
        assert categories.proposal({"name": {"en": name}, "kind": kind})[0] == cat, name
    assert categories.proposal({"name": {"en": "Bearing 6001"}, "kind": "purchased"}) == ("other", None)
    d = categories.describe({"name": {"en": "Magnet"}, "kind": "purchased", "category": "cnc"})
    assert d["category"] == "cnc" and d["proposed"] == "magnet" and d["effective"] == "cnc" and d["source"] == "manual"
    assert categories.describe({"name": {"en": "Magnet"}})["coating_proposed"]["en"] == "Epoxy"
    assert categories.describe({"name": {"en": "Rotor shaft"}, "kind": "made"})["coating_proposed"]["en"] == "Anodizing, grey RAL 7033"
    assert categories.describe({"name": {"en": "Label"}})["coating_proposed"] is None
    assert categories.normalize("gone_category") is None and categories.wants_dxf("magnet") and not categories.wants_dxf("cnc")


def test_a_part_without_category_or_coating_stays_bit_identical():
    p = models.normalize_part({"name": {"en": "A"}, "kind": "made"}, part_id="x")
    assert not {"category", "coating", "magnetisation"} & set(p)
    q = models.normalize_part({"name": {"en": "A"}, "category": "magnet", "coating": "Epoxy", "magnetisation": "axial"}, part_id="x")
    assert q["category"] == "magnet" and q["coating"] == {"en": "Epoxy", "zh": ""} and q["magnetisation"] == "axial"
    assert "category" not in models.normalize_part({"name": {"en": "A"}, "category": "no_such"}, part_id="x")


def test_categories_route_and_the_editor_sets_a_category_coating_and_magnetisation(env):
    c, h = env["client"], env["engineer"]
    r = c.get(f"{URL}/categories", headers=h).json()
    assert [x["id"] for x in r["categories"]][-1] == "other" and len(r["categories"]) == 10 and "print3d" in [x["id"] for x in r["categories"]]
    assert r["parts"]["pt_lam"]["proposed"] == "lamination" and r["parts"]["pt_lam"]["category"] is None
    p = c.patch(f"{URL}/parts/pt_misc", headers=h, json={"category": "fastener", "coating": {"en": "Zinc", "zh": "镀锌"}, "magnetisation": ""})
    assert p.status_code == 200 and p.json()["category"] == "fastener" and p.json()["coating"] == {"en": "Zinc", "zh": "镀锌"}
    assert c.patch(f"{URL}/parts/pt_misc", headers=h, json={"category": "bogus"}).status_code == 422
    assert "category" not in c.patch(f"{URL}/parts/pt_misc", headers=h, json={"category": None, "coating": ""}).json()
    assert c.get(f"{URL}/categories", headers=env["oem_nda"]).status_code == 403


# ── orders ──────────────────────────────────────────────────────────────────

def test_a_cnc_order_gives_an_excel_and_a_zip_with_pdfs_and_steps_and_a_po_draft(env):
    r = order(env, ["pt_shaft", "pt_cover"])
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["has_package"] is True and o["files"] == 4 and o["status"] == "draft"
    zr = env["client"].get(f"{URL}/orders/{o['order']['id']}/package.zip", headers=env["engineer"])
    names = sorted(zipfile.ZipFile(io.BytesIO(zr.content)).namelist())
    assert names == ["01_Rotor-shaft/01_Rotor-shaft_drawing_revB.pdf".replace("Rotor-shaft", "Rotor shaft"),
                     "01_Rotor shaft/01_Rotor shaft_model.step", "02_End cover/02_End cover_drawing_revB.pdf", "02_End cover/02_End cover_model.step"]
    z = zipfile.ZipFile(io.BytesIO(zr.content))
    assert z.read("01_Rotor shaft/01_Rotor shaft_drawing_revB.pdf") == PDF + b"pt_shaft"
    assert not any(n.endswith(".dxf") for n in names)                                 # a CNC part is not laser cut: its DXF stays out
    assert not any("old" in n or "internal" in n for n in names)                      # superseded and internal files stay out
    rows = xlsx_cells(env, o["order"]["id"])
    flat = [str(x) for row in rows for x in row if x is not None]
    assert "Generic Machining Ltd" in flat and "CNC parts / 数控加工件" in flat and "Anodizing" not in " ".join(flat)    # a coating is only what was written
    assert any("rotor shaft" in x.lower() or "转子轴" in x for x in flat)
    # the PO draft: Directory, kind PO, open, the lines, no amounts
    from motor_ai_sim.directory import service
    doc = service.get_company(env["supplier"])["documents"][0]
    assert doc["kind"] == "PO" and doc["status"] == "open" and doc["total"] == 0 and [ln["qty"] for ln in doc["lines"]] == [20, 20]
    assert all(ln["unit_price"] == 0 and ln["amount"] == 0 for ln in doc["lines"]) and o["order"]["po"]["doc_id"] == doc["id"]
    # nothing is written to procurement until the order is placed
    assert store.load_file(DIE, CONFIG, "procurement.json")["rows"][0]["supplier"] == "Old Supplier"
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert [a for a in audit if a["entity"] == "order" and a["action"] == "create"]
    log = [json.loads(x) for x in __import__("motor_ai_sim.model3d", fromlist=["x"]).download_log_path().read_text().splitlines()]
    pk = [x for x in log if x.get("kind") == "order_package"]
    assert len(pk) == 4 and {x["supplier"]["name"] for x in pk} == {"Generic Machining Ltd"} and all(x["sha256"] and x["order_id"] == o["order"]["id"] for x in pk)
    assert any(a["entity"] == "order_package" for a in [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()])


def test_lamination_and_magnet_orders_carry_their_dxf_coating_and_magnetisation(env):
    c, h = env["client"], env["engineer"]
    c.patch(f"{URL}/parts/pt_mag", headers=h, json={"coating": {"en": "Epoxy", "zh": "环氧涂层"}})
    o = order(env, ["pt_lam", "pt_mag", "pt_shaft"]).json()
    names = zipfile.ZipFile(io.BytesIO(c.get(f"{URL}/orders/{o['order']['id']}/package.zip", headers=h).content)).namelist()
    assert any(n.endswith("_cut.dxf") and "lamination" not in n.lower() or n.endswith("_cut.dxf") for n in names)
    assert sorted(n.rsplit("_", 1)[-1] for n in names if n.endswith(".dxf")) == ["cut.dxf", "cut.dxf"]                    # lamination + magnet, not the shaft
    rows = xlsx_cells(env, o["order"]["id"])
    head = next(r for r in rows if r and r[0] and str(r[0]).startswith("No."))
    mag = next(r for r in rows if r and r[1] and "Magnet" in str(r[1]))
    assert "Coating 涂层" in head and "Magnetisation 充磁方向" in head
    assert mag[head.index("Coating 涂层")] == "Epoxy\n环氧涂层" and mag[head.index("Magnetisation 充磁方向")] == "radial, alternating"
    lam = next(r for r in rows if r and r[1] and "lamination" in str(r[1]).lower())
    assert lam[head.index("Magnetisation 充磁方向")] in (None, "")                                                           # not invented


def test_fasteners_only_give_an_excel_and_no_zip(env):
    o = order(env, ["pt_bolt", "pt_misc"]).json()
    assert o["has_package"] is False and o["files"] == 0
    c, h = env["client"], env["engineer"]
    assert c.get(f"{URL}/orders/{o['order']['id']}/order.xlsx", headers=h).status_code == 200
    assert c.get(f"{URL}/orders/{o['order']['id']}/package.zip", headers=h).status_code == 404


def test_the_excel_and_the_order_hold_no_price(env):
    o = order(env, ["pt_shaft", "pt_mag", "pt_bolt"]).json()
    words = ("price", "cost", "amount", "eur", "usd", "cny", "单价", "金额", "价格", "成本")
    cells = " ".join(str(x).lower() for row in xlsx_cells(env, o["order"]["id"]) for x in row if x is not None)
    assert not [w for w in words if w in cells]
    assert "price" not in json.dumps(o).lower() and "amount" not in json.dumps(o).lower()
    store_text = json.dumps(store.load_file(DIE, CONFIG, "orders.json")).lower()
    assert "price" not in store_text


def test_quantities_default_to_motors_times_quantity_and_can_be_edited(env):
    o = order(env, ["pt_shaft", "pt_cover"], qty={"pt_cover": 7}).json()["order"]
    assert {ln["part_id"]: ln["qty"] for ln in o["lines"]} == {"pt_shaft": 20, "pt_cover": 7}


def test_bad_orders_are_refused(env):
    c, h = env["client"], env["engineer"]
    assert order(env, ["pt_shaft"], supplier=env["customer_company"]).status_code == 422          # a customer is not a manufacturer
    assert order(env, ["pt_shaft"], supplier=env["untied"]).status_code == 422                     # not tied to this production
    assert order(env, ["pt_shaft"], supplier="nope").status_code == 422
    assert order(env, []).status_code == 422
    assert order(env, ["pt_missing"]).status_code == 422
    assert order(env, ["pt_shaft", "pt_shaft"]).status_code == 422
    for q in (0, -1, 1.5, "3", True, 10**9):
        assert order(env, ["pt_shaft"], qty={"pt_shaft": q}).status_code == 422, q
    assert c.post(f"{URL}/order", headers=h, json=[1]).status_code == 422
    assert not store.load_file(DIE, CONFIG, "orders.json")


def test_a_changed_file_refuses_the_package(env):
    o = order(env, ["pt_shaft"]).json()
    assert env["client"].post(f"{URL}/orders/{o['order']['id']}/ordered", headers=env["engineer"], json={}).status_code == 200      # a placed order keeps what was ordered
    put_file("f_pdf_shaft_new", b"x")
    path = store.read_uploaded_file(DIE, CONFIG, "f_pdf_shaft")
    path.write_bytes(path.read_bytes() + b"changed")
    r = env["client"].get(f"{URL}/orders/{o['order']['id']}/package.zip", headers=env["engineer"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "file_changed"


def test_placing_writes_procurement_once_and_only_then(env):
    c, h = env["client"], env["engineer"]
    o = order(env, ["pt_shaft", "pt_cover"]).json()["order"]
    r = c.post(f"{URL}/orders/{o['id']}/placed", headers=h, json={"ordered_on": "2026-12-01"})
    assert r.status_code == 200, r.text
    rows = {x["part_id"]: x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}
    assert rows["pt_shaft"]["supplier"] == "Generic Machining Ltd" and rows["pt_shaft"]["ordered_on"] == "2026-12-01" and rows["pt_shaft"]["lead_time_days"] == 9
    assert rows["pt_cover"]["qty_ordered"] == 20
    assert c.post(f"{URL}/orders/{o['id']}/placed", headers=h, json={}).status_code == 409
    assert c.get(f"{URL}/orders/{o['id']}", headers=h).json()["status"] == "ordered"
    assert c.post(f"{URL}/orders/{o['id']}/placed", headers=h, json={"ordered_on": "not a date"}).status_code in (409, 422)
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert len([a for a in audit if a["entity"] == "order_procurement"]) == 2


def test_role_matrix(env):
    c = env["client"]
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]

    def make(h):                                     # a position is in one active order only: the draft goes away again before the next role tries
        r = c.post(f"{URL}/order", headers=h, json={"supplier_id": env["supplier"], "items": [{"part_id": "pt_cover"}]})
        if r.status_code == 200:
            assert c.delete(f"{URL}/orders/{r.json()['order']['id']}", headers=env["admin"]).status_code == 200
        return r

    def codes(who):
        h = env[who]
        return [c.get(f"{URL}/categories", headers=h).status_code, c.get(f"{URL}/order/suppliers", headers=h).status_code,
                make(h).status_code,
                c.get(f"{URL}/orders", headers=h).status_code, c.get(f"{URL}/orders/{oid}", headers=h).status_code,
                c.get(f"{URL}/orders/{oid}/order.xlsx", headers=h).status_code, c.get(f"{URL}/orders/{oid}/package.zip", headers=h).status_code,
                c.post(f"{URL}/orders/{oid}/placed", headers=h, json={}).status_code]
    assert set(codes("oem_nda")) == {403} and set(codes("oem_no_nda")) == {403}          # the factory, with and without NDA
    assert set(codes("non_member")) == {404}
    ok = codes("admin")
    assert ok[:7] == [200] * 7 and ok[7] in (200, 409)
    # the production's engineer (global engineer) and a global "user" with the production role engineer pass the SAME check as every design edit
    assert codes("engineer")[:7] == [200] * 7 and codes("customer_eng")[:7] == [200] * 7


def test_a_non_admin_editor_sees_and_orders_from_the_tied_companies_only(env):
    c = env["client"]

    def names(who):
        return sorted(x["name"] for x in c.get(f"{URL}/order/suppliers", headers=env[who]).json()["suppliers"])
    assert names("admin") == ["Generic Machining Ltd", "Generic Maker Ltd", "Untied Foundry Ltd"]          # the whole list, as the Directory shows it
    assert names("engineer") == ["Generic Machining Ltd", "Generic Maker Ltd"]                              # a procurement name + an oem member's company
    assert names("customer_eng") == ["Generic Machining Ltd", "Generic Maker Ltd"]
    bad = order(env, ["pt_shaft"], supplier=env["untied"])
    unknown = order(env, ["pt_shaft"], supplier="no-such-company")
    assert bad.status_code == unknown.status_code == 422 and bad.json() == unknown.json()                   # no existence leak
    assert order(env, ["pt_shaft"], supplier=env["untied"], who="admin").status_code == 200                # an admin may order from any
    assert order(env, ["pt_cover"], supplier=env["maker"]).status_code == 200
    from motor_ai_sim.directory import service
    assert not service.get_company(env["untied"])["documents"] or len(service.get_company(env["untied"])["documents"]) == 1   # only the admin's order wrote there
    assert [d["number"] for d in service.get_company(env["maker"])["documents"]][0].startswith("PO-")
    assert c.get(f"{URL}/order/suppliers", headers=env["oem_nda"]).status_code == 403 and c.get(f"{URL}/order/suppliers", headers=env["non_member"]).status_code == 404


def test_a_draft_order_can_be_discarded_and_a_placed_one_cannot(env):
    c, h = env["client"], env["engineer"]
    o = order(env, ["pt_shaft"]).json()["order"]
    from motor_ai_sim.directory import service
    r = c.post(f"{URL}/orders/{o['id']}/discard", headers=h)
    assert r.status_code == 200 and r.json()["order"]["status"] == "cancelled"
    assert service.get_company(env["supplier"])["documents"][0]["status"] == "cancelled"                  # marked, not deleted
    assert c.post(f"{URL}/orders/{o['id']}/discard", headers=h).status_code == 409
    assert c.post(f"{URL}/orders/{o['id']}/placed", headers=h, json={}).status_code == 409
    p = order(env, ["pt_cover"]).json()["order"]
    assert c.post(f"{URL}/orders/{p['id']}/placed", headers=h, json={}).status_code == 200
    assert c.post(f"{URL}/orders/{p['id']}/discard", headers=h).json()["detail"]["code"] == "reason_required"          # an ordered order needs a reason
    assert c.post(f"{URL}/orders/{o['id']}/discard", headers=env["oem_nda"]).status_code == 403
    assert c.post(f"{URL}/orders/{o['id']}/discard", headers=env["non_member"]).status_code == 404
    assert [a for a in (json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()) if a["entity"] == "order" and a["snapshot"].get("status") == "cancelled"]


def _row(name, material="", kind="made", spec="", zh=""):
    return {"name": {"en": name, "zh": zh}, "material": material, "spec": spec, "kind": kind}


def test_the_proposals_of_real_data_regression_rows():
    """The first run on a real production (generic rows of it): machined aluminium parts were proposed as fasteners from their SPEC, a circuit
    board as a coil, and assemblies as fr4 / magnet / fastener."""
    cnc = [_row("Stator holder, up", "Al 6061-T6", spec="12 x countersunk Ø4 for M4×8"), _row("Stator holder, down", "Al 6061-T6", spec="M4 screws"),
           _row("Stator holder, back", "Al 6061-T6", spec="holds the magnet ring"), _row("Coolant fitting", "Al 6061-T6"), _row("Rotor shaft", "40Cr"),
           _row("End cover", "Stainless steel 304")]
    for part_row in cnc:
        assert categories.proposal(part_row)[0] == "cnc", part_row["name"]["en"]
    assert categories.proposal(_row("Phase board PCB 200 24s serial")) == ("other", None)                       # no coil: a board
    assert categories.proposal(_row("Coil board", kind="made")) [0] in ("other", "coil")
    for name in ("Stator assembly", "Rotor assembly", "Housing and holders"):
        assert categories.proposal(_row(name, kind="assembly", spec="magnet ring, 12 x M4 screws, insulation")) == ("other", None)
    assert categories.proposal(_row("Slot liner Nomex 0.2", kind="purchased"))[0] == "fr4_insulation"
    assert categories.proposal(_row("Hexagon socket screw DIN 912 M3 x 8", kind="purchased"))[0] == "fastener"
    assert categories.proposal(_row("Hexagon socket screw M3 x 8", kind="made")) [0] != "fastener"           # a fastener is a BOUGHT part
    assert categories.proposal(_row("Recoil spring", kind="purchased")) == ("other", None)                   # whole words: "coil" is not inside "recoil"
    assert categories.proposal(_row("Stator core", "Silicon steel 0.2"))[0] == "lamination"                   # electrical steel is no machined metal
    cat, why = categories.proposal(_row("Magnet coil", kind="purchased"))
    assert cat == "other" and why.startswith("ambiguous")
    assert categories.proposal(_row("Bracket", "", spec="coil, magnet and bolt"))[0] == "cnc"                 # the spec is never read
    d = categories.describe(_row("Stator assembly", kind="assembly"))
    assert d["assembly"] is True and d["source"] == "none" and d["reason"] is None


def test_an_assembly_is_not_ordered_as_a_part(env):
    parts = store.load_file(DIE, CONFIG, "parts.json")
    parts["parts"][5]["kind"] = "assembly"
    store.save_file(DIE, CONFIG, "parts.json", parts)
    r = order(env, ["pt_misc"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "assembly_part"
    assert env["client"].get(f"{URL}/categories", headers=env["engineer"]).json()["parts"]["pt_misc"]["assembly"] is True


# ── the editor adds the manufacturer she orders from ─────────────────────────

FORM = {"legal_name": "New Machining Co", "local_name": "新加工有限公司", "country": "CN", "city": "Shenzhen", "contact_person": "A. Contact",
        "email": "contact@example.com", "phone": "+86 0", "role": "supplier"}


def add(env, who="engineer", **over):
    return env["client"].post(f"{URL}/order/suppliers", headers=env[who], json={**FORM, **over})


def tied_names(env, who="engineer", url=URL):
    return sorted(x["name"] for x in env["client"].get(f"{url}/order/suppliers", headers=env[who]).json()["suppliers"])


def test_a_non_admin_editor_adds_a_manufacturer_tied_to_this_production_only(env):
    from motor_ai_sim.directory import service
    other = "L20"
    c = env["client"]
    assert c.post(f"/api/admin/production/{DIE}/{other}", headers=env["admin"], json={"title": {"en": "Other", "zh": "其他", "src_lang": "en"}, "order_quantity": 1,
                  "members": [{"email": ENGINEER, "role": "engineer"}]}).status_code in (200, 201)
    r = add(env)
    assert r.status_code == 200 and r.json()["created"] is True
    sup = r.json()["supplier"]
    assert set(sup) == {"id", "name", "roles"} and sup["name"] == "New Machining Co" and sup["roles"] == ["supplier"]
    assert "New Machining Co" in tied_names(env)
    assert "New Machining Co" not in tied_names(env, url=f"/api/production/{DIE}/{other}")           # tied to this production only
    company = next(x for x in service.list_companies() if x["id"] == sup["id"])
    assert company["needs_review"] is True and company["created_via"] == "production_order" and company["created_by"] == ENGINEER
    assert company["production"] == f"{DIE}/{CONFIG}" and company["roles"] == ["supplier"] and "Contact: A. Contact, contact@example.com" in company["notes"]
    assert order(env, ["pt_shaft"], supplier=sup["id"]).status_code == 200                              # she can order from it at once
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert [a for a in audit if a["entity"] == "order_supplier" and a["entity_id"] == sup["id"] and a["snapshot"]["created"]]
    assert [a for a in service.store.read_audit(limit=50) if a["action"] == "company.created" and a["target_id"] == sup["id"]]


def test_an_exact_duplicate_is_tied_not_copied_and_the_answer_is_minimal(env):
    from motor_ai_sim.directory import service
    before = len(service.list_companies())
    r = add(env, legal_name="  generic   MACHINING ltd ", local_name="")
    assert r.status_code == 200 and r.json() == {"supplier": {"id": env["supplier"], "name": "generic MACHINING ltd", "roles": ["supplier"]}, "created": False}
    assert set(r.json()["supplier"]) == {"id", "name", "roles"} and r.json()["created"] is False
    assert len(service.list_companies()) == before                                                      # no copy
    # a company tied to nothing yet becomes tied (the untied foundry), by the exact name only
    assert "Untied Foundry Ltd" not in tied_names(env)
    assert add(env, legal_name="untied foundry ltd").status_code == 200 and "Untied Foundry Ltd" in tied_names(env)
    # no fuzzy answers: a near name creates a new company, never a "did you mean"
    near = add(env, legal_name="Untied Foundry Ltd.")
    assert near.status_code == 200 and near.json()["created"] is True and "similar" not in json.dumps(near.json()).lower()


def test_an_existing_company_without_the_role_is_refused_generically_and_unchanged(env):
    from motor_ai_sim.directory import service
    r = add(env, legal_name="Generic Customer Ltd", local_name="")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "not_enabled"
    assert "administrator" in r.json()["detail"]["message"] and "Customer" not in r.json()["detail"]["message"]
    assert next(x for x in service.list_companies() if x["id"] == env["customer_company"])["roles"] == ["customer"]
    assert "Generic Customer Ltd" not in tied_names(env)


def test_the_form_is_validated_like_the_directory(env):
    for over in ({"legal_name": ""}, {"legal_name": "  "}, {"role": "customer"}, {"iban": "DE89370400440532013000"}, {"notes": "IBAN: DE89370400440532013000"},
                 {"contact_person": "bank account no: 123"}):
        assert add(env, **over).status_code == 422, over
    assert env["client"].post(f"{URL}/order/suppliers", headers=env["engineer"], json=[1]).status_code == 422
    long = add(env, legal_name="X" * 500).json()
    assert len(long["supplier"]["name"]) == 120                                                         # the length limit


def test_every_lookup_counts_against_the_cap_so_probing_is_not_free(env):
    from motor_ai_sim.directory import service
    for i in range(10):                                                    # tied, not enabled, repeated: all count
        name = ["generic machining ltd", "Generic Customer Ltd", "Untied Foundry Ltd"][i % 3]
        r = add(env, legal_name=name, local_name="")
        assert r.status_code in (200, 422), (i, r.text)
    r = add(env, legal_name="Brand New Co", local_name="")                     # a name that would be CREATED
    assert r.status_code == 429 and r.json()["detail"]["code"] == "daily_cap"
    assert not [x for x in service.list_companies() if x["legal_name"] == "Brand New Co"]
    assert add(env, who="admin", legal_name="Admin Co", local_name="").status_code == 200                 # admins are not capped
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    probes = [a for a in audit if a["entity"] == "order_supplier_attempt"]
    assert [p["snapshot"]["outcome"] for p in probes].count("not_enabled") >= 3 and probes[-1]["snapshot"] == {"name": "Brand New Co", "outcome": "daily_cap"}
    assert all("name" in p["snapshot"] for p in probes)
    assert [a for a in audit if a["entity"] == "order_supplier" and a["snapshot"].get("outcome") == "tied"]


def test_a_person_has_one_cap_across_productions(env):
    c = env["client"]
    for k in ("L21", "L22"):
        assert c.post(f"/api/admin/production/{DIE}/{k}", headers=env["admin"], json={"title": {"en": k, "zh": k, "src_lang": "en"}, "order_quantity": 1,
                      "members": [{"email": ENGINEER, "role": "engineer"}]}).status_code in (200, 201)
    seen = 0
    for k in (CONFIG, "L21", "L22"):
        for i in range(9):
            r = c.post(f"/api/production/{DIE}/{k}/order/suppliers", headers=env["engineer"], json={"legal_name": "Probe %s %d" % (k, i), "role": "supplier"})
            seen += r.status_code == 200
            if r.status_code == 429:
                break
    assert seen == 20                                                          # the 21st lookup of this person is refused, whichever production
    assert c.post(f"/api/production/{DIE}/{CONFIG}/order/suppliers", headers=env["customer_eng"], json={"legal_name": "Other Person Co", "role": "supplier"}).status_code == 200


def test_role_matrix_for_adding_and_the_admin_list_is_unchanged(env):
    c = env["client"]
    assert add(env, who="oem_nda").status_code == 403 and add(env, who="oem_no_nda").status_code == 403
    assert add(env, who="non_member").status_code == 404
    assert add(env, who="customer_eng", legal_name="Customer Side Co", local_name="").status_code == 200     # same check as the other order routes (owner question)
    assert "Customer Side Co" in tied_names(env, "admin")                                                  # the admin sees everything, including it
    assert c.delete(f"{URL}/order/suppliers/x", headers=env["oem_nda"]).status_code == 403


def test_an_editor_can_untie_a_company_and_an_order_made_keeps_its_supplier(env):
    from motor_ai_sim.directory import service
    c, h = env["client"], env["engineer"]
    sup = add(env).json()["supplier"]
    o = order(env, ["pt_shaft"], supplier=sup["id"]).json()["order"]
    r = c.delete(f"{URL}/order/suppliers/{sup['id']}", headers=h)
    assert r.status_code == 200 and "New Machining Co" not in [x["name"] for x in r.json()["suppliers"]]
    assert "New Machining Co" not in tied_names(env)
    assert any(x["id"] == sup["id"] for x in service.list_companies())                                       # the Directory record stays
    assert c.get(f"{URL}/orders/{o['id']}", headers=h).json()["supplier"]["id"] == sup["id"]               # the order keeps it
    assert c.delete(f"{URL}/order/suppliers/{sup['id']}", headers=h).status_code == 404
    assert c.delete(f"{URL}/order/suppliers/{env['supplier']}", headers=h).status_code == 404               # tied by procurement, not in the own list
    assert order(env, ["pt_shaft"], supplier=sup["id"]).status_code == 422


# ── the Orders tab: numbers, motors + spares, edit, delete, paid, received, cancel, prices ──

def mk(env, ids=("pt_shaft",), **extra):
    body = {"supplier_id": env["supplier"], "items": [{"part_id": i} for i in ids], **extra}
    r = env["client"].post(f"{URL}/order", headers=env["engineer"], json=body)
    assert r.status_code == 200, r.text
    return r.json()["order"]


def get(env, oid, who="engineer"):
    return env["client"].get(f"{URL}/orders/{oid}", headers=env[who]).json()


def test_numbers_are_readable_unique_and_never_reused(env):
    # 2026-12-17: one global series (production.order_numbers); a deleted draft's number is NOT given back any more - a number names one order
    c, h = env["client"], env["engineer"]
    a, b = mk(env), mk(env, ["pt_cover"])
    year = a["created_at"][:4]
    assert a["number"] == f"PO-{year}-001" and b["number"] == f"PO-{year}-002"
    assert c.delete(f"{URL}/orders/{b['id']}", headers=h).status_code == 200
    n = mk(env, ["pt_cover"])
    assert n["number"] == f"PO-{year}-003"                                                     # 002 stays spent
    doc = json.loads(json.dumps(store.load_file(DIE, CONFIG, "orders.json")))
    assert [(x["number"], bool(x.get("returned"))) for x in doc["deleted"]] == [(f"PO-{year}-002", False)]   # the deletion is on record


def test_motors_and_spares_total_and_the_excel_and_procurement_row(env):
    o = mk(env, ["pt_shaft", "pt_cover"], motors=3)
    # the BOM has 2 per motor: 3 motors -> 6; one spare of the shaft -> 7
    r = env["client"].patch(f"{URL}/orders/{o['id']}", headers=env["engineer"], json={"items": [{"part_id": "pt_shaft", "spares": 1}, {"part_id": "pt_cover"}]})
    assert r.status_code == 200, r.text
    lines = {ln["part_id"]: ln for ln in r.json()["lines"]}
    assert (lines["pt_shaft"]["qty_per_motor"], lines["pt_shaft"]["motors"], lines["pt_shaft"]["spares"], lines["pt_shaft"]["qty"]) == (2, 3, 1, 7)
    assert lines["pt_cover"]["qty"] == 6 and lines["pt_cover"]["production"] == {"die": DIE, "config": CONFIG}
    rows = xlsx_cells(env, o["id"])
    head = next(x for x in rows if x and x[0] and str(x[0]).startswith("No."))
    shaft = next(x for x in rows if x and x[1] and "shaft" in str(x[1]).lower())
    got = {k: shaft[head.index(k)] for k in ("Per motor 每台", "Motors 台数", "Spares 备品", "Total 合计")}
    assert got == {"Per motor 每台": 2, "Motors 台数": 3, "Spares 备品": 1, "Total 合计": 7}
    assert env["client"].post(f"{URL}/orders/{o['id']}/ordered", headers=env["engineer"], json={"ordered_on": "2026-12-02"}).status_code == 200
    prow = {x["part_id"]: x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}
    assert prow["pt_shaft"]["qty_ordered"] == 7 and prow["pt_cover"]["qty_ordered"] == 6 and prow["pt_shaft"]["po_number"] == o["number"]


def test_changing_the_motors_keeps_spares_and_marks_a_hand_edited_total(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"], motors=3)
    c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": [{"part_id": "pt_shaft", "spares": 1}, {"part_id": "pt_cover", "qty": 10}]})
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"motors": 4}).json()
    by = {ln["part_id"]: ln for ln in r["lines"]}
    assert by["pt_shaft"]["qty"] == 9 and by["pt_shaft"]["spares"] == 1 and by["pt_shaft"]["qty_edited"] is False        # 4 x 2 + 1
    assert by["pt_cover"]["qty"] == 10 and by["pt_cover"]["qty_edited"] is True and by["pt_cover"]["qty_computed"] == 8       # hand-edited stays, computed beside it
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"motors": 6}).json()
    cover = next(ln for ln in r["lines"] if ln["part_id"] == "pt_cover")
    assert cover["qty"] == 10 and cover["qty_edited"] is True and cover["qty_computed"] == 12
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"motors": 5}).json()                                            # computed now equals the typed total
    assert next(ln for ln in r["lines"] if ln["part_id"] == "pt_cover")["qty_edited"] is False
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"motors": 0}).status_code == 422


def test_a_draft_is_editable_and_a_placed_order_is_read_only_except_notes(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft"])
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": [{"part_id": "pt_cover"}, {"part_id": "pt_lam"}], "supplier_id": env["maker"], "notes": "rush"})
    assert r.status_code == 200 and [ln["part_id"] for ln in r.json()["lines"]] == ["pt_cover", "pt_lam"] and r.json()["supplier"]["id"] == env["maker"] and r.json()["notes"] == "rush"
    from motor_ai_sim.directory import service
    assert [d["status"] for d in service.get_company(env["supplier"])["documents"]] == ["cancelled"]            # the old PO draft is cancelled, a new one is open
    assert [d["status"] for d in service.get_company(env["maker"])["documents"]] == ["open"]
    assert c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={}).status_code == 200
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": [{"part_id": "pt_cover"}]}).status_code == 409
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"motors": 2}).status_code == 409
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"notes": "paid by wire, ref 7"}).json()["notes"] == "paid by wire, ref 7"


def test_a_draft_package_follows_the_current_files_an_ordered_one_does_not(env):
    c, h = env["client"], env["engineer"]
    o = mk(env)
    path = store.read_uploaded_file(DIE, CONFIG, "f_pdf_shaft")
    path.write_bytes(path.read_bytes() + b"-new")
    assert c.get(f"{URL}/orders/{o['id']}/package.zip", headers=h).status_code == 200                       # re-made from the current file, hash recorded again
    assert c.get(f"{URL}/orders/{o['id']}", headers=h).json()["lines"][0]["files"]["pdf"][0]["sha256"] == __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    path.write_bytes(path.read_bytes() + b"-again")
    assert c.get(f"{URL}/orders/{o['id']}/package.zip", headers=h).status_code == 409


def test_delete_only_a_draft(env):
    c, h = env["client"], env["engineer"]
    d, p = mk(env), mk(env, ["pt_cover"])
    c.post(f"{URL}/orders/{p['id']}/ordered", headers=h, json={})
    r = c.delete(f"{URL}/orders/{p['id']}", headers=h)
    assert r.status_code == 409 and "cancel" in r.json()["detail"]["message"].lower()
    assert c.delete(f"{URL}/orders/{d['id']}", headers=h).status_code == 200
    assert [x["id"] for x in c.get(f"{URL}/orders", headers=h).json()["orders"]] == [p["id"]]
    from motor_ai_sim.directory import service
    assert [x["status"] for x in service.get_company(env["supplier"])["documents"]] == ["cancelled", "open"]
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert [a for a in audit if a["action"] == "delete" and a["entity"] == "order" and a["entity_id"] == d["id"]]
    assert c.delete(f"{URL}/orders/{d['id']}", headers=h).status_code == 404


def test_paid_is_a_status_mark_with_the_price_right_and_no_bank_data(env, monkeypatch):
    c, h = env["client"], env["engineer"]
    o = mk(env)
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={}).status_code == 409                          # only from ordered
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={"reference": "IBAN: DE89370400440532013000"}).status_code == 422
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={"iban": "x"}).status_code == 422
    from motor_ai_sim.production import access
    real = access.can_edit_costs
    monkeypatch.setattr(access, "can_edit_costs", lambda user, production: user.get("email") != ENGINEER and real(user, production))
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={}).status_code == 403                           # an editor without the price right
    monkeypatch.setattr(access, "can_edit_costs", real)
    r = c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={"paid_on": "2026-12-05", "reference": "wire 123"})
    assert r.status_code == 200 and r.json()["status"] == "paid" and r.json()["paid_on"] == "2026-12-05" and r.json()["payment_reference"] == "wire 123"
    assert [x["status"] for x in r.json()["history"]] == ["draft", "ordered", "paid"] and r.json()["history"][-1]["by"] == ENGINEER
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={}).status_code == 409
    assert c.post(f"{URL}/orders/{o['id']}/paid", headers=env["oem_nda"], json={}).status_code == 403


def test_receipts_go_into_the_procurement_row_partly_then_fully(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft"], motors=5)                                                                           # 10 pieces
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 1}).status_code == 409        # not ordered yet
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={"ordered_on": "2026-12-01"})
    r = c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 4, "date": "2026-12-10", "note": "first lot"})
    assert r.status_code == 200 and r.json()["lines"][0]["received"] == 4
    prow = {x["part_id"]: x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}["pt_shaft"]
    assert [(x["qty"], x["date"]) for x in prow["receipts"]] == [(4.0, "2026-12-10")]                           # the procurement row's own receipts: one truth
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 7, "date": "2026-12-11"}).json()["detail"]["code"] == "over_received"
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 0}).status_code == 422
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_cover", "qty": 1}).status_code == 422
    assert c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 6, "date": "2026-11-01"}).status_code == 422   # before the order date
    r = c.post(f"{URL}/orders/{o['id']}/receive", headers=h, json={"part_id": "pt_shaft", "qty": 6, "date": "2026-12-12"})
    assert r.json()["lines"][0]["received"] == 10


def test_cancel_an_ordered_order_needs_a_reason_and_keeps_the_procurement_rows(env):
    c, h = env["client"], env["engineer"]
    o = mk(env)
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={"ordered_on": "2026-12-01"})
    assert c.post(f"{URL}/orders/{o['id']}/cancel", headers=h, json={}).json()["detail"]["code"] == "reason_required"
    r = c.post(f"{URL}/orders/{o['id']}/cancel", headers=h, json={"reason": "supplier cannot deliver"})
    assert r.status_code == 200 and r.json()["order"]["status"] == "cancelled" and r.json()["order"]["cancel_reason"] == "supplier cannot deliver"
    prow = {x["part_id"]: x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}["pt_shaft"]
    assert prow["supplier"] == "Generic Machining Ltd" and prow["ordered_on"] == "2026-12-01"                    # no silent rollback
    assert c.delete(f"{URL}/orders/{o['id']}", headers=h).status_code == 409
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"notes": "x"}).status_code == 409
    assert c.post(f"{URL}/orders/{o['id']}/cancel", headers=h, json={"reason": "again"}).status_code == 409


def test_prices_are_their_own_file_returned_only_with_the_price_right_and_never_in_the_downloads(env, monkeypatch):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"])
    r = c.put(f"{URL}/orders/{o['id']}/prices", headers=h, json={"lines": {"pt_shaft": {"unit_price": 12.5, "currency": "EUR"}, "pt_cover": {"unit_price": 3, "currency": "USD"}}})
    assert r.status_code == 200 and r.json()["totals"] == {"EUR": 250.0, "USD": 60.0}
    for bad in ({"pt_shaft": {"unit_price": -1, "currency": "EUR"}}, {"pt_shaft": {"unit_price": 1, "currency": "JPY"}}, {"pt_nope": {"unit_price": 1, "currency": "EUR"}}):
        assert c.put(f"{URL}/orders/{o['id']}/prices", headers=h, json={"lines": bad}).status_code == 422
    stored = json.dumps(store.load_file(DIE, CONFIG, "orders.json"))
    assert "12.5" not in stored and "unit_price" not in stored                                                       # not among the order's public fields
    assert "12.5" in json.dumps(store.load_file(DIE, CONFIG, "order_prices.json"))
    from motor_ai_sim.production import access
    real, real_see = access.can_edit_costs, access.can_see_order_prices
    monkeypatch.setattr(access, "can_edit_costs", lambda user, production: user.get("email") != ENGINEER and real(user, production))
    monkeypatch.setattr(access, "can_see_order_prices", lambda user, production: user.get("email") != ENGINEER and real_see(user, production))
    plain = c.get(f"{URL}/orders/{o['id']}", headers=h).json()                                                       # an editor who sees no prices at all
    assert "totals" not in plain and all("price" not in ln for ln in plain["lines"]) and "12.5" not in json.dumps(plain)
    assert c.put(f"{URL}/orders/{o['id']}/prices", headers=h, json={"lines": {}}).status_code == 403
    monkeypatch.setattr(access, "can_edit_costs", real)
    monkeypatch.setattr(access, "can_see_order_prices", real_see)
    cells = " ".join(str(x).lower() for row in xlsx_cells(env, o["id"]) for x in row if x is not None)
    assert "12.5" not in cells and "price" not in cells and "eur" not in cells
    z = c.get(f"{URL}/orders/{o['id']}/package.zip", headers=h)
    assert b"12.5" not in z.content
    assert c.get(f"{URL}/orders/{o['id']}/order.xlsx", headers=env["oem_nda"]).status_code == 403


def test_attachments_are_price_restricted_documents_and_fill_prices_from_an_invoice(env):
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft"])
    inv = c.post(f"{URL}/orders/{o['id']}/attachments", headers=h, data={"kind": "invoice"}, files={"file": ("pi.pdf", b"%PDF-1.4 pi")})
    assert inv.status_code == 200, inv.text
    doc_id = inv.json()["attachments"][0]["doc_id"]
    row = next(d for d in store.load_file(DIE, CONFIG, "documents.json")["documents"] if d["id"] == doc_id)
    assert row["internal"] is True and row["price_restricted"] is True and row["kind"] == "invoice" and row["order_id"] == o["id"]
    assert doc_id not in [d["id"] for d in c.get(f"{URL}/documents", headers=env["oem_nda"]).json()["documents"]]       # the factory never lists it
    store.save_file(DIE, CONFIG, "invoices.json", {"proposals": [{"id": "inv_x", "doc_id": doc_id, "status": "ready", "lines": [
        {"part_id": "pt_shaft", "piece_price": 7.5, "currency": "CNY"}, {"part_id": "pt_other", "piece_price": 1, "currency": "CNY"}]}]})
    r = c.post(f"{URL}/orders/{o['id']}/prices/from-invoice", headers=h, json={"doc_id": doc_id})
    assert r.status_code == 200 and r.json()["lines"][0]["price"]["unit_price"] == 7.5 and r.json()["lines"][0]["price"]["source"] == "invoice"
    assert c.post(f"{URL}/orders/{o['id']}/prices/from-invoice", headers=h, json={"doc_id": "doc_none"}).status_code == 422
    proof = c.post(f"{URL}/orders/{o['id']}/attachments", headers=h, data={"kind": "payment_proof"}, files={"file": ("proof.pdf", b"%PDF-1.4 proof")}).json()
    pid = [a for a in proof["attachments"] if a["kind"] == "payment_proof"][0]["doc_id"]
    c.post(f"{URL}/orders/{o['id']}/ordered", headers=h, json={})
    paid = c.post(f"{URL}/orders/{o['id']}/paid", headers=h, json={"proof_doc_id": pid}).json()
    assert paid["payment_proof"] == pid
    assert c.post(f"{URL}/orders/{o['id']}/attachments", headers=env["oem_nda"], data={"kind": "other"}, files={"file": ("x.pdf", b"x")}).status_code == 403
    assert c.post(f"{URL}/orders/{o['id']}/attachments", headers=h, data={"kind": "bogus"}, files={"file": ("x.pdf", b"x")}).status_code == 400


def test_the_orders_list_and_the_role_matrix(env):
    c, h = env["client"], env["engineer"]
    mk(env, ["pt_shaft", "pt_mag"], motors=2)
    rows = c.get(f"{URL}/orders", headers=h).json()["orders"]
    assert rows[0]["number"].startswith("PO-") and rows[0]["lines"] == 2 and rows[0]["motors"] == 2 and rows[0]["pieces"] == 8
    assert rows[0]["categories"] == {"cnc": 1, "magnet": 1} and rows[0]["supplier"]["name"] == "Generic Machining Ltd" and rows[0]["created_by"] == ENGINEER
    oid = rows[0]["id"]
    for who, code in (("oem_nda", 403), ("oem_no_nda", 403), ("non_member", 404)):
        for call in (lambda: c.get(f"{URL}/orders", headers=env[who]), lambda: c.get(f"{URL}/orders/{oid}", headers=env[who]),
                     lambda: c.patch(f"{URL}/orders/{oid}", headers=env[who], json={"notes": "x"}), lambda: c.delete(f"{URL}/orders/{oid}", headers=env[who]),
                     lambda: c.post(f"{URL}/orders/{oid}/ordered", headers=env[who], json={}), lambda: c.post(f"{URL}/orders/{oid}/receive", headers=env[who], json={}),
                     lambda: c.put(f"{URL}/orders/{oid}/prices", headers=env[who], json={})):
            assert call().status_code == code, who


def test_an_order_made_before_the_numbers_existed_is_read_as_before(env):
    legacy = {"id": "ord_old", "created_at": "2026-11-30T10:00:00Z", "created_by": ENGINEER, "list": "", "status": "placed", "supplier": {"id": env["supplier"], "name": "Generic Machining Ltd"},
              "lines": [{"part_id": "pt_shaft", "position": 1, "name": {"en": "Rotor shaft", "zh": ""}, "category": "cnc", "material": {"en": "", "zh": ""}, "spec": {"en": "", "zh": ""},
                         "coating": {"en": "", "zh": ""}, "magnetisation": "", "revision": "B", "qty": 20, "files": {"pdf": [], "step": [], "dxf": []}}],
              "po": None, "placed_at": None, "placed_by": None, "placed_on": "2026-12-01"}
    store.save_file(DIE, CONFIG, "orders.json", {"orders": [legacy]})
    o = env["client"].get(f"{URL}/orders/ord_old", headers=env["engineer"]).json()
    assert o["status"] == "ordered" and o["number"] == "PO-2026-001" and o["lines"][0]["qty"] == 20 and o["lines"][0]["qty_per_motor"] == 20
    assert env["client"].get(f"{URL}/orders/ord_old/order.xlsx", headers=env["engineer"]).status_code == 200
    assert mk(env, ["pt_cover"])["number"].startswith("PO-")


def test_a_directory_refusal_leaves_no_order_behind_and_answers_with_the_reason(env, monkeypatch):
    from motor_ai_sim.directory import service
    c = env["client"]

    def refuse(*a, **k):
        raise ValueError("Bank account or SWIFT details detected in text")
    with monkeypatch.context() as mp:
        mp.setattr(service, "add_document", refuse)
        r = order(env, ["pt_shaft"])
        assert r.status_code == 502 and r.json()["detail"]["code"] == "po_failed" and "Directory" in r.json()["detail"]["message"]
        assert c.get(f"{URL}/orders", headers=env["engineer"]).json()["orders"] == []
    ok = order(env, ["pt_shaft"])
    assert ok.status_code == 200 and ok.json()["order"]["number"].endswith("-002")                         # the failed order's number stays spent (2026-12-17)


def test_create_conditions_that_do_not_stop_an_order(env):
    # a part with no files, a production with an order quantity of 1, a tooling-like single piece: none of them blocks "Make order"
    parts = store.load_file(DIE, CONFIG, "parts.json")
    parts["parts"][4]["drawing_files"] = []
    store.save_file(DIE, CONFIG, "parts.json", parts)
    r = order(env, ["pt_bolt"])
    assert r.status_code == 200 and r.json()["has_package"] is False
    prod = store.load_file(DIE, CONFIG, "production.json")
    prod["order_quantity"] = 1
    store.save_file(DIE, CONFIG, "production.json", prod)
    r = env["client"].post(f"{URL}/order", headers=env["engineer"], json={"supplier_id": env["supplier"], "items": [{"part_id": "pt_shaft"}]})
    assert r.status_code == 200 and r.json()["order"]["motors"] == 1 and r.json()["order"]["lines"][0]["qty"] == 2


def test_part_names_become_safe_zip_stems_without_losing_the_text(env):
    from motor_ai_sim.production import order as O
    assert O.zip_label("Shaft / rotor hub, one piece") == "Shaft - rotor hub, one piece"
    assert O.zip_label("Shaft/hub") == "Shaft - hub"
    assert O.zip_label("A\\B") == "A - B"
    assert O.zip_label("Cover: 6061 <top> \"x\" |y|?*") == "Cover 6061 top x y"
    assert O.zip_label("Plate 3 mm. .  ") == "Plate 3 mm"
    assert O.zip_label("..") == "part" and O.zip_label("") == "part"
    assert "/" not in O.zip_label("../../etc/passwd") and "\\" not in O.zip_label("..\\..\\x")           # no path component survives
    assert "/" not in O.zip_label("a/b/c") and "\\" not in O.zip_label("a\\b\\c")
    # in a real package
    parts = store.load_file(DIE, CONFIG, "parts.json")
    parts["parts"][0]["name"] = {"en": "Shaft / rotor hub, one piece", "zh": "", "src_lang": "en"}
    store.save_file(DIE, CONFIG, "parts.json", parts)
    o = order(env, ["pt_shaft"]).json()["order"]
    names = zipfile.ZipFile(io.BytesIO(env["client"].get(f"{URL}/orders/{o['id']}/package.zip", headers=env["engineer"]).content)).namelist()
    assert all(n.startswith("01_Shaft - rotor hub, one piece/") for n in names), names


def test_one_save_adds_removes_and_changes_quantities_motors_and_the_manufacturer(env):
    """The body the Orders screen's *Save changes* sends (owner 2026-11-30): add positions, remove one, spares, motors and the manufacturer in ONE patch of a draft."""
    c, h = env["client"], env["engineer"]
    o = mk(env, ["pt_shaft", "pt_cover"], motors=3)
    body = {"motors": 4, "supplier_id": env["maker"], "items": [{"part_id": "pt_cover", "spares": 1}, {"part_id": "pt_lam", "spares": 0}, {"part_id": "pt_mag", "spares": 2}]}
    r = c.patch(f"{URL}/orders/{o['id']}", headers=h, json=body)
    assert r.status_code == 200, r.text
    by = {ln["part_id"]: ln for ln in r.json()["lines"]}
    assert list(by) == ["pt_cover", "pt_lam", "pt_mag"] and r.json()["motors"] == 4 and r.json()["supplier"]["id"] == env["maker"]
    assert (by["pt_cover"]["qty"], by["pt_lam"]["qty"], by["pt_mag"]["qty"]) == (9, 8, 10)                 # 4 x 2 + spares
    from motor_ai_sim.directory import service
    assert [d["status"] for d in service.get_company(env["maker"])["documents"]] == ["open"]                 # the new PO draft carries the new set
    # the last position cannot go: an empty set is refused (the screen says "delete the draft instead"), nothing changes
    bad = c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": []})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "no_items"
    assert [ln["part_id"] for ln in get(env, o["id"])["lines"]] == ["pt_cover", "pt_lam", "pt_mag"]
    # a part that is not in the BOM list, and a part chosen twice, are refused
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": [{"part_id": "pt_nope"}]}).status_code == 422
    assert c.patch(f"{URL}/orders/{o['id']}", headers=h, json={"items": [{"part_id": "pt_lam"}, {"part_id": "pt_lam"}]}).status_code == 422


def _bom_and_drawing_move(pid="pt_shaft", per_motor=3):
    """After the draft was made the list says another quantity per motor and the part has a corrected drawing."""
    put_file("f_pdf_new", PDF + b"corrected")
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: [r.update(qty_per_motor=per_motor) for r in d["rows"] if r["part_id"] == pid] and None)
    store.mutate_file(DIE, CONFIG, "parts.json", lambda d: [p.update(drawing_files=[{"file_id": "f_pdf_new", "kind": "pdf", "name": "new.pdf"}]) for p in d["parts"] if p["id"] == pid] and None)


def stored(oid):
    return next(o for o in store.load_file(DIE, CONFIG, "orders.json")["orders"] if o["id"] == oid)


def test_the_page_of_a_draft_shows_what_its_order_sheet_says(env):
    o = order(env, ["pt_shaft", "pt_cover"], qty={"pt_cover": 25}).json()["order"]
    _bom_and_drawing_move()
    _bom_and_drawing_move("pt_cover")
    page = {ln["part_id"]: ln for ln in env["client"].get(f"{URL}/orders/{o['id']}", headers=env["engineer"]).json()["lines"]}
    assert (page["pt_shaft"]["qty"], page["pt_shaft"]["files"]["pdf"][0]["file_id"]) == (30, "f_pdf_new")
    assert (page["pt_cover"]["qty"], page["pt_cover"]["qty_edited"], page["pt_cover"]["qty_computed"]) == (25, True, 30)       # a total typed by hand stays
    rows = xlsx_cells(env, o["id"])
    head = next(r for r in rows if r and r[0] and str(r[0]).startswith("No."))
    assert [r[head.index("Total 合计")] for r in rows[rows.index(head) + 1:]] == [30, 25]


def test_the_plain_ordered_step_keeps_the_shown_quantity_and_records_the_current_drawing(env):
    o = order(env, ["pt_shaft"]).json()["order"]
    _bom_and_drawing_move()
    assert env["client"].post(f"{URL}/orders/{o['id']}/ordered", headers=env["engineer"], json={}).status_code == 200
    line = stored(o["id"])["lines"][0]
    assert line["files"]["pdf"][0]["file_id"] == "f_pdf_new" and (line["qty"], line["qty_per_motor"]) == (20, 2)
    assert next(r for r in store.load_file(DIE, CONFIG, "procurement.json")["rows"] if r["part_id"] == "pt_shaft")["qty_ordered"] == 20
    # an order that was placed keeps what was ordered, whatever changes later
    store.mutate_file(DIE, CONFIG, "parts.json", lambda d: [p.update(drawing_files=[]) for p in d["parts"] if p["id"] == "pt_shaft"] and None)
    before = stored(o["id"])
    assert env["client"].get(f"{URL}/orders/{o['id']}", headers=env["engineer"]).status_code == 200 and stored(o["id"]) == before


def test_a_part_that_left_the_list_does_not_hold_back_the_drawings_of_the_others(env):
    o = order(env, ["pt_shaft", "pt_cover"]).json()["order"]
    _bom_and_drawing_move()
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: d.update(rows=[r for r in d["rows"] if r["part_id"] != "pt_cover"]))
    got = env["client"].get(f"{URL}/orders/{o['id']}/package.zip", headers=env["engineer"])
    z = zipfile.ZipFile(io.BytesIO(got.content))
    pdfs = {n.split("/")[0]: z.read(n) for n in z.namelist() if n.endswith(".pdf")}
    assert pdfs == {"01_Rotor shaft": PDF + b"corrected", "02_End cover": PDF + b"pt_cover"}
    assert [ln["qty"] for ln in stored(o["id"])["lines"]] == [20, 20]                                      # the quantities stay as recorded


def test_the_refresh_of_a_draft_never_overwrites_a_step_made_meanwhile(env, monkeypatch):
    """Two people: one downloads the sheet while the other places the order.  The placed order keeps the lines it was placed with."""
    from motor_ai_sim.production import order as O
    o = order(env, ["pt_shaft"]).json()["order"]
    _bom_and_drawing_move()
    real = O.build_lines

    def meanwhile(*a, **k):
        lines = real(*a, **k)
        store.mutate_file(DIE, CONFIG, "orders.json", lambda d: [x.update(status="ordered") for x in d["orders"] if x["id"] == o["id"]] and None)
        return lines
    monkeypatch.setattr(O, "build_lines", meanwhile)
    assert env["client"].get(f"{URL}/orders/{o['id']}/order.xlsx", headers=env["engineer"]).status_code == 200
    assert (stored(o["id"])["status"], stored(o["id"])["lines"][0]["qty"]) == ("ordered", 20)


def test_a_file_for_a_cancelled_order_is_refused_before_it_is_stored(env):
    c, h = env["client"], env["admin"]
    o = mk(env, ["pt_shaft"])
    store.mutate_file(DIE, CONFIG, "orders.json", lambda d: next(x for x in d["orders"] if x["id"] == o["id"]).update(status="cancelled"))
    before = len(store.load_file(DIE, CONFIG, "documents.json")["documents"])
    r = c.post(f"{URL}/orders/{o['id']}/attachments", headers=h, data={"kind": "other"}, files={"file": ("x.pdf", b"%PDF-1.4 x")})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "cancelled"
    assert len(store.load_file(DIE, CONFIG, "documents.json")["documents"]) == before
