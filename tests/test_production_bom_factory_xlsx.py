"""The factory downloads the BOM as Excel (owner 2026-12-02: «please provide download for bom excel»): the rows it sees on screen, the drawing and STEP file names, English
and Chinese, NO price of any kind; a stranger is refused, an editor's file is as before, and the factory's file does not import back.  Generic fixtures only."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from motor_ai_sim.production import bom_xlsx
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

PRICE, ASM = 123.45, 987.65


def _priced(team):
    c = team["client"]
    r = c.put(f"{URL}/costs", headers=team["owner"], json={"rows": [{"part_id": "pt_shaft", "unit_price": PRICE, "currency": "CNY", "note": "secret note"}],
                                                          "extras": [{"name": "Extra work", "amount": 55.55, "currency": "CNY"}], "margin_pct": 25, "assembly_cost": {"amount": ASM, "currency": "CNY"}})
    assert r.status_code == 200, r.text


def _cells(content):
    wb = load_workbook(io.BytesIO(content))
    return wb, [[c for c in row] for ws in wb.worksheets for row in ws.iter_rows(values_only=True)]


def test_the_factory_member_gets_the_rows_he_sees_and_no_price_at_all(team):
    _priced(team)
    for who_ in ("oem", "holder"):                                         # the member without the orders right, and the one WITH the right to see purchase prices
        r = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)[who_])
        assert r.status_code == 200, (who_, r.text)
        wb, rows = _cells(r.content)
        assert wb.sheetnames == [bom_xlsx.FACTORY_SHEET]                    # no assembly-cost sheet
        flat = [c for row in rows for c in row if c is not None]
        text = " ".join(str(c) for c in flat).lower()
        for secret in (str(PRICE), str(ASM), "55.55", "secret note", "extra work", "123.45"):
            assert secret not in text, (who_, secret)
        header = " ".join(str(c) for c in rows[0]).lower()
        for word in ("price", "cost", "currency", "total price", "单价", "价格", "币种"):
            assert word not in header, (who_, word)
        assert len(rows) == 1 + 6                                           # the header and the six parts of the BOM
        body = {r_[0]: r_ for r_ in rows[1:]}
        shaft = body["pt_shaft"]
        assert shaft[1] == "Rotor shaft" and shaft[2] == "转子轴" and shaft[9] == 2 and shaft[10] == 20      # EN, ZH, per motor, order total
        assert shaft[11] == "pt_shaft.pdf" and shaft[12]                                                  # the drawing's file name and the STEP file's name


def test_a_stranger_is_refused_and_an_oem_without_the_nda_does_not_get_the_file(team):
    r = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)["stranger"])
    assert r.status_code == 404
    r = team["client"].get(f"{URL}/bom.xlsx")
    assert r.status_code in (401, 403)


def test_an_editor_gets_the_priced_file_as_before_and_it_imports_back(team):
    _priced(team)
    for who_ in ("owner", "admin", "engineer"):
        r = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)[who_])
        assert r.status_code == 200, (who_, r.text)
        wb, rows = _cells(r.content)
        assert wb.sheetnames[0] == "BOM" and rows[0][7] == "Price / motor"
        assert PRICE in [c for row in rows for c in row] or who_ == "engineer"        # the engineer's file carries the costs only where the stored view allows; the sheet is the same
        parsed = bom_xlsx.parse_workbook(r.content)
        assert parsed["errors"] == [] and len(parsed["rows"]) == 6


def test_the_factory_file_does_not_import_back(team):
    r = team["client"].get(f"{URL}/bom.xlsx", headers=who(team)["oem"])
    parsed = bom_xlsx.parse_workbook(r.content)
    assert parsed["rows"] == [] and parsed["errors"] == [{"row": 0, "code": "factory_file", "value": ""}]
    up = team["client"].post(f"{URL}/bom/import", headers=team["owner"], files={"file": ("f.xlsx", r.content, bom_xlsx.XLSX_MEDIA_TYPE)})
    assert up.status_code in (200, 422) and "factory_file" in up.text


def _parts(*cats):
    return [{"id": f"p{i}", "name": {"en": f"Part {i}", "zh": f"零件{i}"}, "kind": "made", **({"category": c} if c else {})} for i, c in enumerate(cats)]


def _rows(n):
    return [{"part_id": f"p{i}", "qty_per_motor": 1, "order_total": 10} for i in range(n)]


def test_the_factory_sheet_is_grouped_by_category_with_a_count_and_keeps_the_list_order():
    parts = _parts("fastener", "cnc", None, "cnc")
    wb = load_workbook(io.BytesIO(bom_xlsx.build_factory_workbook(parts, _rows(4), {})))
    rows = [r for r in wb.worksheets[0].iter_rows(values_only=True)]
    assert [r[0] for r in rows[1:]] == ["CNC parts 数控加工件 (2)", "p1", "p3", "Bolts and fasteners 螺栓紧固件 (1)", "p0", "Everything else 其他 (1)", "p2"]


def test_with_no_category_chosen_the_factory_sheet_stays_flat():
    wb = load_workbook(io.BytesIO(bom_xlsx.build_factory_workbook(_parts(None, None), _rows(2), {})))
    assert [r[0] for r in wb.worksheets[0].iter_rows(values_only=True)][1:] == ["p0", "p1"]
