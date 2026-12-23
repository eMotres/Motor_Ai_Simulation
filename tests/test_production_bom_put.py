"""PUT /bom keeps what it is not sent, and the order quantity has a route (2026-12-17: a PUT with part_id + qty_per_motor + note set every
order total to 0 and dropped the note; no call changed order_quantity).  Synthetic data only."""
from __future__ import annotations

from motor_ai_sim.production import store

from tests.test_production_access import CONFIG, DIE, OEM_NDA, prod_env  # noqa: F401 - the fixture

URL = f"/api/production/{DIE}/{CONFIG}"


def _setup(prod_env):  # noqa: F811
    body = {"title": {"en": "T", "zh": "T", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}}, "order_quantity": 5,
            "members": [{"email": OEM_NDA, "role": "oem"}]}
    assert prod_env["client"].post(f"/api/admin/production/{DIE}/{CONFIG}", headers=prod_env["admin"], json=body).status_code == 200
    store.save_file(DIE, CONFIG, "parts.json", {"parts": [{"id": p, "name": {"en": p, "zh": p}, "kind": "made"} for p in ("pt_a", "pt_b")]})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"part_id": "pt_a", "qty_per_motor": 2, "order_total": 10},
                                                     {"part_id": "pt_b", "qty_per_motor": 0, "order_total": 7, "per_order": True, "fixed_qty": 7}]})


def _rows():
    return {r["part_id"]: r for r in store.load_file(DIE, CONFIG, "bom.json")["rows"]}


def test_an_omitted_order_total_is_computed_and_unknown_keys_are_reported(prod_env):  # noqa: F811
    _setup(prod_env)
    r = prod_env["client"].put(f"{URL}/bom", headers=prod_env["admin"], json={"rows": [
        {"part_id": "pt_a", "qty_per_motor": 3, "note": "spare housings"},
        {"part_id": "pt_b", "per_order": True}]})
    assert r.status_code == 200 and r.json()["ignored_fields"] == ["note"]
    rows = _rows()
    assert rows["pt_a"]["order_total"] == 15 and "note" not in rows["pt_a"]           # 3 per motor x 5 motors, never 0
    assert rows["pt_b"]["per_order"] is True and rows["pt_b"]["fixed_qty"] == 7       # the stored fixed quantity is kept


def test_a_sent_order_total_still_wins_and_per_order_off_still_turns_it_off(prod_env):  # noqa: F811
    _setup(prod_env)
    r = prod_env["client"].put(f"{URL}/bom", headers=prod_env["admin"], json={"rows": [
        {"part_id": "pt_a", "qty_per_motor": 2, "order_total": 12}, {"part_id": "pt_b", "qty_per_motor": 1}]})
    assert r.status_code == 200 and "ignored_fields" not in r.json()
    rows = _rows()
    assert rows["pt_a"]["order_total"] == 12
    assert not rows["pt_b"].get("per_order") and rows["pt_b"]["order_total"] == 5     # per_order left out = off, as the web sends it


def test_the_order_quantity_is_set_by_an_editor_and_the_totals_follow(prod_env):  # noqa: F811
    _setup(prod_env)
    c = prod_env["client"]
    r = c.patch(f"{URL}/order-quantity", headers=prod_env["admin"], json={"order_quantity": 3})
    assert r.status_code == 200 and r.json() == {"order_quantity": 3, "previous": 5}
    assert store.load_file(DIE, CONFIG, "production.json")["order_quantity"] == 3
    rows = _rows()
    assert rows["pt_a"]["order_total"] == 6 and rows["pt_b"]["order_total"] == 7      # per-order rows keep their fixed quantity
    for bad in (-1, 2.5, "3", True, None):
        assert c.patch(f"{URL}/order-quantity", headers=prod_env["admin"], json={"order_quantity": bad}).status_code == 422, bad
    assert c.patch(f"{URL}/order-quantity", headers=prod_env["oem_nda"], json={"order_quantity": 9}).status_code in (403, 404)
    assert store.load_file(DIE, CONFIG, "production.json")["order_quantity"] == 3


def test_rows_sent_back_as_get_gave_them_report_nothing(prod_env):  # noqa: F811
    _setup(prod_env)
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"part_id": "pt_a", "unit_price": 2.5, "currency": "USD", "note": "from the quote"}]})
    c = prod_env["client"]
    got = c.get(f"{URL}/bom", headers=prod_env["admin"]).json()["rows"]
    assert {"unit_price", "line_total", "currency", "note"} <= set(got[0])
    r = c.put(f"{URL}/bom", headers=prod_env["admin"], json={"rows": got})
    assert r.status_code == 200 and "ignored_fields" not in r.json(), r.json()
    got[0]["note"] = "a new note"                                                     # a change that is NOT saved here
    r = c.put(f"{URL}/bom", headers=prod_env["admin"], json={"rows": got})
    assert r.json()["ignored_fields"] == ["note"] and "PUT /costs" in r.json()["ignored_hint"]
    assert store.load_file(DIE, CONFIG, "costs.json")["rows"][0]["note"] == "from the quote"
