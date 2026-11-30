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
    assert [x["id"] for x in r["categories"]][-1] == "other" and len(r["categories"]) == 8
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
    assert c.get(f"{URL}/orders/{o['id']}", headers=h).json()["status"] == "placed"
    assert c.post(f"{URL}/orders/{o['id']}/placed", headers=h, json={"ordered_on": "not a date"}).status_code in (409, 422)
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert len([a for a in audit if a["entity"] == "order_procurement"]) == 2


def test_role_matrix(env):
    c = env["client"]
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]

    def codes(who):
        h = env[who]
        return [c.get(f"{URL}/categories", headers=h).status_code, c.get(f"{URL}/order/suppliers", headers=h).status_code,
                c.post(f"{URL}/order", headers=h, json={"supplier_id": env["supplier"], "items": [{"part_id": "pt_shaft"}]}).status_code,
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
    assert order(env, ["pt_shaft"], supplier=env["maker"]).status_code == 200
    from motor_ai_sim.directory import service
    assert not service.get_company(env["untied"])["documents"] or len(service.get_company(env["untied"])["documents"]) == 1   # only the admin's order wrote there
    assert [d["number"] for d in service.get_company(env["maker"])["documents"]][0].startswith("DRAFT-")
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
    assert c.post(f"{URL}/orders/{p['id']}/discard", headers=h).status_code == 409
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
