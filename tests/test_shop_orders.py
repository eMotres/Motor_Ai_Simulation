"""Shop orders (Orders design PR 2): purchases on an outside shop, recorded to match the ERP.  Their own file, one global number series,
money only for who sees order prices, created by the orders-and-prices writers, and NEVER reachable by a supplier.  Synthetic data only."""
from __future__ import annotations

import datetime
import json

import pytest

from motor_ai_sim.production import shop_orders as S, store

from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401 - the fixture

Y = datetime.datetime.now(datetime.timezone.utc).year
SHOP = f"{URL}/shop-orders"
BODY = {"shop": "DigiKey", "shop_order_number": "DK-88412", "ordered_on": f"{Y}-12-10", "currency": "USD",
        "lines": [{"code": "296-1395-5-ND", "mpn": "SN74HC595N", "description": "Shift register", "qty": 10, "unit_price": "0.553"},
                  {"code": "ED2580-ND", "description": "Terminal block", "qty": 3, "unit_price": 1.1, "part_id": "pt_bolt"}],
        "fees": [{"label": "Shipping", "amount": 12.5}]}


def test_a_shop_order_takes_the_global_number_and_its_total_is_the_purchase_to_the_cent(env):
    c = env["client"]
    first = order(env, ["pt_shaft"]).json()["order"]
    r = c.post(SHOP, headers=env["admin"], json=BODY)
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert o["kind"] == "shop" and o["number"] == f"PO-{Y}-002" and first["number"] == f"PO-{Y}-001"
    assert o["total"] == round(10 * 0.553 + 3 * 1.1 + 12.5, 2) == 21.33
    stored = store.load_file(DIE, CONFIG, "shop_orders.json")["orders"][0]
    assert stored["shop_order_number"] == "DK-88412" and stored["lines"][1]["part_id"] == "pt_bolt"
    assert not [x for x in store.load_file(DIE, CONFIG, "orders.json").get("orders", []) if x.get("kind") == "shop"]   # never in orders.json
    # its own audit, never the production's audit.jsonl (read by the Changes tab, the digest e-mails, the owner report)
    own = [json.loads(x) for x in (store.path_for(DIE, CONFIG) / S.AUDIT_FILE).read_text().splitlines()]
    assert any(a.get("entity") == "shop_order" and a["snapshot"]["total"] == 21.33 for a in own)
    prod_audit = store.audit_path(DIE, CONFIG).read_text() if store.audit_path(DIE, CONFIG).is_file() else ""
    assert "shop_order" not in prod_audit and "DK-88412" not in prod_audit and o["number"] not in prod_audit


def test_only_the_orders_and_prices_writers_create_or_edit(env):
    c = env["client"]
    assert c.post(SHOP, headers=env["oem_nda"], json=BODY).status_code == 403
    assert c.post(SHOP, headers=env["non_member"], json=BODY).status_code == 404
    o = c.post(SHOP, headers=env["engineer"], json=BODY).json()["order"]          # legacy mode: the production's engineers hold the right
    r = c.patch(f"{SHOP}/{o['id']}", headers=env["admin"], json={"status": "received", "received_on": f"{Y}-12-16"})
    assert r.status_code == 200 and r.json()["order"]["status"] == "received" and r.json()["order"]["lines"][0]["line_id"] == o["lines"][0]["line_id"]
    assert [h["status"] for h in r.json()["order"]["history"]] == ["ordered", "received"]
    assert c.patch(f"{SHOP}/{o['id']}", headers=env["oem_nda"], json={"status": "shipped"}).status_code == 403


@pytest.mark.parametrize("bad, code", [({"currency": "XYZ"}, "bad_currency"), ({"shop": ""}, "shop_required"), ({"lines": []}, "lines_required"),
                                       ({"lines": [{"code": "a", "qty": 0, "unit_price": 1}]}, "bad_qty"),
                                       ({"lines": [{"code": "a", "qty": 1, "unit_price": -1}]}, "bad_money"),
                                       ({"lines": [{"code": "a", "qty": 1, "unit_price": 1, "part_id": "pt_nope"}]}, "unknown_part"),
                                       ({"ordered_on": "17.12.2026"}, "bad_date")])
def test_bad_shop_orders_are_refused(env, bad, code):
    r = env["client"].post(SHOP, headers=env["admin"], json={**BODY, **bad})
    assert r.status_code == 422 and r.json()["detail"]["code"] == code


def test_a_reader_without_the_price_view_gets_no_money():
    o = {"id": "shp_1", "number": "PO-2026-009", "shop": "MISUMI", "currency": "EUR", "lines": [{"line_id": "sl_1", "code": "x", "qty": 2, "unit_price": 3.0}],
         "fees": [{"label": "Shipping", "amount": 5.0}]}
    out = S.project(o, False)
    assert "total" not in out and "unit_price" not in out["lines"][0] and "amount" not in out["fees"][0]
    assert S.project(o, True)["total"] == 11.0 and o["lines"][0]["unit_price"] == 3.0                  # the record itself is untouched


def test_a_shop_order_never_reaches_a_supplier_even_one_whose_company_is_named_like_the_shop(env):
    c = env["client"]
    from motor_ai_sim.directory import service
    name = service.get_company(env["maker"])["legal_name"]                    # the factory member's own company
    o = c.post(SHOP, headers=env["admin"], json={**BODY, "shop": name}).json()["order"]
    assert c.get(SHOP, headers=env["oem_nda"]).status_code == 403
    assert c.get(f"{SHOP}/{o['id']}", headers=env["oem_nda"]).status_code == 403
    mine = c.get(f"{URL}/offers/orders", headers=env["oem_nda"])
    assert mine.status_code in (200, 403, 404) and o["number"] not in mine.text
    rows = c.get("/api/orders", headers=env["oem_nda"])
    assert o["number"] not in rows.text
    admin_rows = c.get("/api/orders", headers=env["admin"]).json()["orders"]
    shop = [r for r in admin_rows if r["number"] == o["number"]][0]
    assert shop["kind"] == "shop" and shop["shop_order_number"] == "DK-88412" and shop["totals"] == {"USD": 21.33} and shop["received"] is False


def test_paste_and_digikey_csv_import():
    dk = ("Index,Quantity,Digi-Key Part Number,Manufacturer Part Number,Description,Customer Reference,Backorder,Unit Price,Extended Price\n"
          "1,10,296-1395-5-ND,SN74HC595N,IC 8-BIT SHIFT REGISTER,,0,0.55300,5.53\n"
          "2,3,ED2580-ND,OSTTE020161,TERM BLK 2POS,,0,1.10000,3.30\n")
    got = S.parse_lines(dk)
    assert [(ln["code"], ln["mpn"], ln["qty"], ln["unit_price"]) for ln in got["lines"]] == [("296-1395-5-ND", "SN74HC595N", 10, 0.553), ("ED2580-ND", "OSTTE020161", 3, 1.1)]
    paste = "M3-NUT\tHex nut M3\t100\t0,02\nbad row\n"
    got = S.parse_lines(paste)
    assert got["lines"] == [{"code": "M3-NUT", "mpn": "", "description": "Hex nut M3", "qty": 100, "unit_price": 0.02}]
    assert got["skipped"] and got["skipped"][0]["row"] == 2


def test_no_digest_line_and_no_changes_entry_ever_names_a_shop_order(env):
    c = env["client"]
    o = c.post(SHOP, headers=env["admin"], json=BODY).json()["order"]
    import time
    from motor_ai_sim.digest import collect
    from motor_ai_sim.production import access
    items = collect.collect_production(access.load_production(DIE, CONFIG), 0.0, time.time() + 60)     # the e-mail digest of this production
    text = json.dumps(items, default=lambda x: getattr(x, "__dict__", str(x)))
    assert o["number"] not in text and "DK-88412" not in text and "DigiKey" not in text
    for who in ("admin", "engineer", "oem_nda"):
        for path in (f"{URL}/audit", f"{URL}/changes", f"{URL}/timeline"):
            r = c.get(path, headers=env[who])
            assert o["number"] not in r.text and "DK-88412" not in r.text, (who, path)


def test_prices_with_thousands_separators_and_lines_without_a_price_are_flagged():
    assert [S.price_text(x) for x in ("1,234.56", "1.234,56", "0,553", "$0.553", "1,234,567", "€ 12", "")] == \
        ["1234.56", "1234.56", "0.553", "0.553", "1234567", "12", ""]
    got = S.parse_lines("Description;Quantity;Unit Price\nNut;10;1.234,50\nWasher;5;\n")
    assert [(ln["description"], ln["unit_price"]) for ln in got["lines"]] == [("Nut", 1234.5), ("Washer", 0.0)] and got["no_price"] == 1
