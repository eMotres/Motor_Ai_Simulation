"""The BOM price follows the placed order (owner 2026-12-22: «да, согласен со всеми пятью пунктами»): written when the order is placed and at every later change
of its price, not editable outside the order, in the order's currency, one active order per position.  Generic fixtures only."""
from __future__ import annotations

import io
import json

import pytest
from openpyxl import Workbook

from motor_ai_sim.production import costs_write, invoice, order_bom, store
from tests.test_production_access import prod_env  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env, mk  # noqa: F401


def call(env, method, path, body=None, who="engineer", ok=200):
    r = getattr(env["client"], method)(f"{URL}{path}", headers=env[who], **({"json": body} if body is not None else {}))
    assert r.status_code == ok, r.text
    return r.json()


def price(env, oid, pid, value, currency="CNY", reason="agreed"):
    return call(env, "put", f"/orders/{oid}/prices", {"lines": {pid: {"unit_price": value, "currency": currency}}, "reason": reason})


def place(env, oid, day=None):
    return call(env, "post", f"/orders/{oid}/ordered", {"ordered_on": day} if day else {})


def receive(env, oid, pid, qty, day=None):
    return call(env, "post", f"/orders/{oid}/receive", {"part_id": pid, "qty": qty, **({"date": day} if day else {})})


def cost(pid, tooling=False):
    return next((r for r in (store.load_file(DIE, CONFIG, costs_write.cost_file(tooling)) or {}).get("rows", []) if r.get("part_id") == pid), None)


def money(pid, tooling=False):
    r = cost(pid, tooling)
    return r and (r["unit_price"], r["currency"])


def shown(env, pid, who="engineer"):
    return next(r for r in call(env, "get", "/costs", who=who)["rows"] if r["part_id"] == pid)


def code(r):
    return r.status_code, r.json()["detail"]["code"]


def raw(env, method, path, body, who="engineer"):
    return getattr(env["client"], method)(f"{URL}{path}", headers=env[who], json=body)


def second(env, pid="pt_shaft", **extra):
    return raw(env, "post", "/order", {"supplier_id": env["supplier"], "items": [{"part_id": pid}], **extra})


def audits():
    rows = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if r.get("entity") == "order_to_bom"]


def per_order(pid="pt_cover", qty=3):
    row = {"part_id": pid, "qty_per_motor": 0, "order_total": qty, "per_order": True, "fixed_qty": qty}
    store.mutate_file(DIE, CONFIG, "bom.json", lambda d: d.update(rows=[dict(row) if r["part_id"] == pid else r for r in d["rows"]]))


# ── the price goes into the BOM ──────────────────────────────────────────────

def test_a_draft_writes_nothing_and_placing_writes_the_price(env):
    o = mk(env, ["pt_shaft", "pt_cover"])
    price(env, o["id"], "pt_shaft", 12.5, "EUR")
    assert cost("pt_shaft") is None and "order_lock" not in shown(env, "pt_shaft")
    call(env, "put", "/costs", {"rows": [{"part_id": "pt_shaft", "unit_price": 9.0, "currency": "CNY"}], "extras": [], "margin_pct": 0})     # a planned price
    place(env, o["id"])
    assert money("pt_shaft") == (25.0, "EUR") and cost("pt_cover") is None                    # 2 per motor; the order's currency, the planned CNY price is replaced
    row = shown(env, "pt_shaft")
    assert row["price_source"]["number"] == o["number"] and row["order_lock"] == {"id": o["id"], "number": o["number"], "status": "ordered"}
    assert shown(env, "pt_cover")["order_lock"]["id"] == o["id"]                               # locked too: its price will come from the order
    ch = audits()[-1]["snapshot"]["changes"][0] if "snapshot" in audits()[-1] else None
    text = json.dumps(audits()[-1])
    assert o["number"] in text and '"unit_price": 9.0' in text and '"unit_price": 25.0' in text, ch


def test_a_later_price_change_follows_and_the_same_price_again_writes_nothing(env):
    o = mk(env, ["pt_shaft"])
    place(env, o["id"])
    assert cost("pt_shaft") is None                                                            # placed without a price
    price(env, o["id"], "pt_shaft", 10.0, "USD")
    assert money("pt_shaft") == (20.0, "USD")
    price(env, o["id"], "pt_shaft", 11.0, "EUR")                                               # another currency than the BOM had: as it is, no conversion
    assert money("pt_shaft") == (22.0, "EUR")
    n = len(audits())
    price(env, o["id"], "pt_shaft", 11.0, "EUR")
    assert len(audits()) == n


def test_the_motor_bom_quantity_changes_and_the_piece_price_of_the_order_stays(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    rows = [{**r, **({"qty_per_motor": 3, "order_total": 30} if r["part_id"] == "pt_shaft" else {})} for r in store.load_file(DIE, CONFIG, "bom.json")["rows"]]
    out = call(env, "put", "/bom", {"rows": rows})
    assert money("pt_shaft") == (37.5, "CNY") and out["rescaled"][0]["new"]["unit_price"] == 37.5
    assert cost("pt_shaft")["price_source"]["order_id"] == o["id"]


def test_a_per_order_line_takes_the_line_total_and_follows_the_quantity_of_the_order(env):
    per_order()
    o = mk(env, ["pt_cover"])
    price(env, o["id"], "pt_cover", 100.0)
    place(env, o["id"])
    assert money("pt_cover") == (300.0, "CNY")
    s = call(env, "get", "/costs")["summary"]
    assert s["order_parts_total"] == 300.0                                                     # the motors come in exactly once
    r = call(env, "patch", f"/orders/{o['id']}", {"quantities": {"pt_cover": 5}})
    assert next(ln for ln in r["order"]["lines"] if ln["part_id"] == "pt_cover")["qty"] == 5 if "order" in r else True
    assert money("pt_cover") == (500.0, "CNY")
    proc = next(x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"] if x["part_id"] == "pt_cover")
    assert proc["qty_ordered"] == 5
    receive(env, o["id"], "pt_cover", 4)
    assert code(raw(env, "patch", f"/orders/{o['id']}", {"quantities": {"pt_cover": 3}})) == (409, "below_received")
    call(env, "patch", f"/orders/{o['id']}", {"quantities": {"pt_cover": 4}})
    assert money("pt_cover") == (400.0, "CNY")


def test_a_quantity_change_of_a_per_motor_line_leaves_the_bom_price(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    call(env, "patch", f"/orders/{o['id']}", {"quantities": {"pt_shaft": 40}})
    assert money("pt_shaft") == (25.0, "CNY")
    for bad in ({"pt_shaft": 0}, {"pt_shaft": "x"}, {"pt_bolt": 3}, {}):
        assert raw(env, "patch", f"/orders/{o['id']}", {"quantities": bad}).status_code == 422, bad


def test_the_tooling_list_has_its_own_orders_prices_and_lock(env):
    store.save_file(DIE, CONFIG, "bom_tooling.json", {"rows": [{"part_id": "pt_shaft", "qty_per_motor": 3, "order_total": 3}]})
    r = env["client"].post(f"{URL}/order?list=tooling", headers=env["engineer"], json={"supplier_id": env["supplier"], "items": [{"part_id": "pt_shaft"}]})
    o = r.json()["order"]
    price(env, o["id"], "pt_shaft", 12.5, "EUR")
    place(env, o["id"])
    assert money("pt_shaft", True) == (12.5, "EUR") and cost("pt_shaft") is None               # per piece; the motor list untouched
    assert raw(env, "put", "/costs?list=tooling", {"rows": [{"part_id": "pt_shaft", "unit_price": 1.0, "currency": "EUR"}]}).status_code == 409
    call(env, "put", "/costs", {"rows": [{"part_id": "pt_shaft", "unit_price": 1.0, "currency": "EUR"}], "extras": [], "margin_pct": 0})     # the motor row is free
    assert second(env).status_code == 200                                                      # and so is its order


# ── the lock ─────────────────────────────────────────────────────────────────

def test_the_bom_price_of_a_placed_order_is_changed_only_in_the_order(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    save = lambda row, **k: raw(env, "put", "/costs", {"rows": [row, *k.get("more", [])], "extras": [], "margin_pct": 0})     # noqa: E731
    for bad in ({"unit_price": 30.0, "currency": "CNY"}, {"unit_price": 25.0, "currency": "EUR"}, {"unit_price": None, "currency": "CNY"}, {"piece_price": 9.0, "currency": "CNY"}):
        r = save({"part_id": "pt_shaft", **bad})
        assert code(r) == (409, "price_from_order") and o["number"] in r.json()["detail"]["message"], bad
    assert money("pt_shaft") == (25.0, "CNY")
    assert save({"part_id": "pt_shaft", "unit_price": 25.0, "currency": "CNY", "note": "n1"}).status_code == 200      # unchanged price: the note is saved
    assert save({"part_id": "pt_shaft", "note": "n2"}, more=[{"part_id": "pt_cover", "unit_price": 4.0, "currency": "CNY"}]).status_code == 200
    assert money("pt_shaft") == (25.0, "CNY") and cost("pt_shaft")["note"] == "n2" and money("pt_cover") == (4.0, "CNY")
    assert raw(env, "put", "/costs", {"rows": [], "extras": [], "margin_pct": 0}).status_code == 200                   # a missing row does not drop it either
    assert money("pt_shaft") == (25.0, "CNY") and cost("pt_shaft")["price_source"]["order_id"] == o["id"]


def test_who_sees_no_order_prices_sees_no_order_in_the_cost_rows(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    r = env["client"].get(f"{URL}/costs", headers=env["oem_nda"])
    assert r.status_code == 403 or o["number"] not in r.text
    assert raw(env, "patch", f"/orders/{o['id']}", {"quantities": {"pt_shaft": 30}}, who="oem_nda").status_code == 403


def test_an_excel_import_does_not_take_a_price_the_order_holds(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    wb = Workbook()
    for row in (["Part ID", "Name", "Qty", "Unit price", "Currency", "Note"], ["pt_shaft", "", 4, 99.0, "EUR", "from excel"], ["pt_cover", "", 2, 5.0, "EUR", ""]):
        wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    send = lambda **d: env["client"].post(f"{URL}/bom/import", headers=env["engineer"], files={"file": ("bom.xlsx", buf.getvalue())}, data=d).json()     # noqa: E731
    plan = send()
    rows = {r["part_id"]: r for r in plan["rows"]}
    assert rows["pt_shaft"]["price_from_order"] == o["number"] and "price_from_order" not in rows["pt_cover"]
    assert not {c["field"] for c in rows["pt_shaft"]["changes"]} & {"unit_price", "currency"}
    assert send(plan_id=plan["plan_id"])["applied"] is True
    assert money("pt_shaft") == (50.0, "CNY") and cost("pt_shaft")["note"] == "from excel"      # the new quantity per motor with the order's piece price
    assert money("pt_cover") == (10.0, "EUR")


# ── one active order per position ────────────────────────────────────────────

def test_a_second_order_of_a_position_is_refused_until_everything_is_received(env):
    o = mk(env, ["pt_shaft"])
    r = second(env)
    assert code(r) == (409, "already_ordered") and o["number"] in r.json()["detail"]["message"]      # a draft holds the position
    price(env, o["id"], "pt_shaft", 10.0)
    place(env, o["id"], "2026-11-01")
    receive(env, o["id"], "pt_shaft", 19, "2026-11-05")
    assert code(second(env)) == (409, "already_ordered")                                        # 19 of 20
    receive(env, o["id"], "pt_shaft", 1, "2026-11-06")
    again = second(env)
    assert again.status_code == 200, again.text
    o2 = again.json()["order"]
    price(env, o2["id"], "pt_shaft", 13.0, "USD")
    assert money("pt_shaft") == (20.0, "CNY") and shown(env, "pt_shaft")["order_lock"]["id"] == o["id"]      # the new one is a draft: the first still governs
    place(env, o2["id"], "2026-12-01")
    assert money("pt_shaft") == (26.0, "USD") and shown(env, "pt_shaft")["order_lock"]["id"] == o2["id"]     # the newest placed order
    got = lambda oid: next(ln for ln in call(env, "get", f"/orders/{oid}")["lines"] if ln["part_id"] == "pt_shaft")     # noqa: E731
    assert got(o["id"])["received"] == 20 and got(o2["id"])["received"] == 0
    assert code(second(env)) == (409, "already_ordered")
    receive(env, o2["id"], "pt_shaft", 5, "2026-12-05")
    assert got(o["id"])["received"] == 20 and got(o2["id"])["received"] == 5
    assert code(raw(env, "post", f"/orders/{o2['id']}/receive", {"part_id": "pt_shaft", "qty": 16})) == (422, "over_received")
    proc = next(x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"] if x["part_id"] == "pt_shaft")
    assert proc["qty_ordered"] == 40 and len(proc["receipts"]) == 3
    price(env, o["id"], "pt_shaft", 1.0)                                                       # the old order's price no longer moves the BOM
    assert money("pt_shaft") == (26.0, "USD")


def test_a_position_is_free_after_delete_and_after_cancel(env):
    o = mk(env, ["pt_shaft"])
    call(env, "delete", f"/orders/{o['id']}")
    o = mk(env, ["pt_shaft"])
    place(env, o["id"])
    call(env, "post", f"/orders/{o['id']}/cancel", {"reason": "wrong supplier"})
    mk(env, ["pt_shaft"])


def test_a_draft_cannot_gain_a_position_another_order_holds(env):
    first, other = mk(env, ["pt_shaft"]), mk(env, ["pt_cover"])
    r = raw(env, "patch", f"/orders/{other['id']}", {"items": [{"part_id": "pt_cover"}, {"part_id": "pt_shaft"}]})
    assert code(r) == (409, "already_ordered") and first["number"] in r.text
    assert raw(env, "patch", f"/orders/{other['id']}", {"items": [{"part_id": "pt_cover", "spares": 2}]}).status_code == 200


# ── revert and cancel (proposed; the owner decides) ──────────────────────────

@pytest.mark.parametrize("step", ["revert", "cancel"])
def test_after_a_revert_or_a_cancel_the_last_price_stays_and_can_be_edited(env, step):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    call(env, "post", f"/orders/{o['id']}/{step}", {"reason": "mistake"})
    row = shown(env, "pt_shaft")
    assert (row["unit_price"], row["currency"]) == (25.0, "CNY") and "order_lock" not in row and row["price_source"]["released"]
    call(env, "put", "/costs", {"rows": [{"part_id": "pt_shaft", "unit_price": 30.0, "currency": "CNY"}], "extras": [], "margin_pct": 0})
    assert money("pt_shaft") == (30.0, "CNY")
    if step == "revert":
        assert code(second(env)) == (409, "already_ordered")                                   # a draft again: it holds the position
        place(env, o["id"])
        assert money("pt_shaft") == (25.0, "CNY") and "released" not in cost("pt_shaft")["price_source"]


def test_cancelling_the_second_order_gives_the_price_back_to_the_first(env):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 10.0)
    place(env, o["id"], "2026-11-01")
    receive(env, o["id"], "pt_shaft", 20, "2026-11-05")
    o2 = mk(env, ["pt_shaft"])
    price(env, o2["id"], "pt_shaft", 13.0)
    place(env, o2["id"], "2026-12-01")
    call(env, "post", f"/orders/{o2['id']}/cancel", {"reason": "not needed"})
    assert money("pt_shaft") == (20.0, "CNY") and shown(env, "pt_shaft")["order_lock"]["id"] == o["id"]


# ── the two gaps on per-order rows ───────────────────────────────────────────

def _invoice(env, monkeypatch, *lines):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-never-sent")
    text = json.dumps({"invoice_date": "2026-11-20", "lines": [{"line_no": n, "match_basis": "part_number", **x} for n, x in enumerate(lines, 1)]})
    monkeypatch.setattr(invoice, "_post", lambda p, t: {"content": [{"type": "text", "text": text}]})
    from tests.test_production_invoice import make_xlsx
    r = env["client"].post(f"{URL}/documents", headers=env["engineer"], data={"kind": "invoice"}, files={"file": ("invoice.xlsx", make_xlsx())})
    return call(env, "post", f"/invoices/{r.json()['id']}/read")


def test_an_invoice_price_of_a_per_order_line_is_the_price_of_its_whole_quantity(env, monkeypatch):
    per_order()
    line = {"description": "cover", "part_id": "pt_cover", "qty": 3, "unit_price": 100.0, "currency": "CNY", "lead_time_days": 7}
    prop = _invoice(env, monkeypatch, line)
    ln = prop["lines"][0]
    assert (ln["unit_price"], ln["price_basis"], ln["flags"]) == (300.0, "per_order", [])
    call(env, "post", f"/invoices/{prop['id']}/confirm", {"lines": [{"line_id": ln["line_id"], "piece_price": 110.0}]})
    assert money("pt_cover") == (330.0, "CNY")


def test_an_invoice_leaves_the_price_a_placed_order_holds_and_takes_the_lead_time(env, monkeypatch):
    o = mk(env, ["pt_shaft"])
    price(env, o["id"], "pt_shaft", 12.5)
    place(env, o["id"])
    prop = _invoice(env, monkeypatch, {"description": "shaft", "part_id": "pt_shaft", "qty": 20, "unit_price": 14.0, "currency": "CNY", "lead_time_days": 9},
                    {"description": "cover", "part_id": "pt_cover", "qty": 20, "unit_price": 2.0, "currency": "CNY"})
    done = call(env, "post", f"/invoices/{prop['id']}/confirm", {"all": True})
    assert done["skipped"] == [{"part_id": "pt_shaft", "reason": "price_from_order", "order": o["number"]}]
    assert money("pt_shaft") == (25.0, "CNY") and money("pt_cover") == (4.0, "CNY")
    assert next(x for x in store.load_file(DIE, CONFIG, "procurement.json")["rows"] if x["part_id"] == "pt_shaft")["lead_time_days"] == 9


# ── the one-time fill of orders placed before the link ───────────────────────

def test_the_plan_lists_the_prices_of_orders_placed_before_the_link(env):
    o = mk(env, ["pt_shaft", "pt_cover"])
    price(env, o["id"], "pt_shaft", 12.5, "USD")
    price(env, o["id"], "pt_cover", 3.0, "USD")
    place(env, o["id"])
    store.save_file(DIE, CONFIG, "costs.json", {"rows": [{"part_id": "pt_cover", "unit_price": 7.0, "currency": "CNY", "note": None}], "extras": [], "margin_pct": 0})
    entries = {e["part_id"]: e for e in order_bom.plan(DIE, CONFIG, False)["entries"]}
    assert entries["pt_shaft"]["old"]["unit_price"] is None and entries["pt_cover"]["old"]["unit_price"] == 7.0
    empty = [e for e in entries.values() if e["old"]["unit_price"] is None]
    order_bom.write(DIE, CONFIG, False, empty, "admin", "backfill")
    assert money("pt_shaft") == (25.0, "USD") and money("pt_cover") == (7.0, "CNY")
