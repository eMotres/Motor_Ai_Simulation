"""Order numbers are unique across ALL productions (owner 2026-12-17: three productions each had a PO-2026-001).  One yearly counter for the
store, seeded from the highest number anywhere, allocated under a lock, never reused; the old duplicates are listed and a draft no supplier
has seen can be renumbered by an admin (audited).  Synthetic data only."""
from __future__ import annotations

import datetime
import json
import threading

from motor_ai_sim.production import order_numbers as N, store

from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401 - the fixture

Y = datetime.datetime.now(datetime.timezone.utc).year
OTHER = "Other module"


def _other_orders(*numbers, status="draft"):
    store.save_file(DIE, OTHER, "production.json", {"die": DIE, "config": OTHER})
    store.save_file(DIE, OTHER, "orders.json", {"orders": [{"id": f"ord_o{i}", "number": n, "status": status, "history": [], "attachments": []}
                                                          for i, n in enumerate(numbers)]})


def test_a_new_order_continues_above_the_highest_number_of_every_production(env):
    _other_orders(f"PO-{Y}-001", f"PO-{Y}-007")
    o = order(env, ["pt_shaft"]).json()["order"]
    assert o["number"] == f"PO-{Y}-008"
    assert order(env, ["pt_cover"]).json()["order"]["number"] == f"PO-{Y}-009"
    doc = json.loads((store.production_root() / N.COUNTER_FILE).read_text())
    assert doc["years"][str(Y)]["last"] == 9 and doc["years"][str(Y)]["seeded_from"] == 7


def test_two_productions_allocating_at_once_never_get_the_same_number(env):
    got, errors = [], []

    def run():
        try:
            for _ in range(15):
                got.append(N.allocate())
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(got) == 60 and len(set(got)) == 60
    assert sorted(int(x.rsplit("-", 1)[1]) for x in got) == list(range(1, 61))


def test_a_deleted_number_is_never_reused(env):
    c, h = env["client"], env["engineer"]
    first = order(env, ["pt_shaft"]).json()["order"]
    assert c.delete(f"{URL}/orders/{first['id']}", headers=h).status_code == 200
    again = order(env, ["pt_cover"]).json()["order"]
    assert again["number"] != first["number"] and again["number"] == f"PO-{Y}-002"


def test_duplicates_are_listed_and_only_an_unseen_draft_is_renumbered(env):
    c, adm = env["client"], env["admin"]
    mine = order(env, ["pt_shaft"]).json()["order"]                            # PO-Y-001 here
    _other_orders(mine["number"], status="ordered")                             # the same number elsewhere, seen by a supplier
    dup = c.get("/api/admin/production/order-numbers/duplicates", headers=adm).json()["duplicates"]
    assert [d["number"] for d in dup] == [mine["number"]]
    seen = {(r["config"], r["supplier_may_have_seen"]) for r in dup[0]["orders"]}
    assert seen == {(CONFIG, False), (OTHER, True)}
    assert all("price" not in json.dumps(r).lower() for r in dup[0]["orders"])
    assert c.get("/api/admin/production/order-numbers/duplicates", headers=env["engineer"]).status_code in (401, 403)
    r = c.post("/api/admin/production/order-numbers/renumber", headers=adm, json={"die": DIE, "config": OTHER, "order_id": "ord_o0", "dry_run": False})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "supplier_seen"
    dry = c.post("/api/admin/production/order-numbers/renumber", headers=adm, json={"die": DIE, "config": CONFIG, "order_id": mine["id"]})
    assert dry.status_code == 200 and dry.json()["dry_run"] is True
    assert store.load_file(DIE, CONFIG, "orders.json")["orders"][0]["number"] == mine["number"]          # a dry run writes nothing
    r = c.post("/api/admin/production/order-numbers/renumber", headers=adm, json={"die": DIE, "config": CONFIG, "order_id": mine["id"], "dry_run": False})
    assert r.status_code == 200 and r.json()["old"] == mine["number"] and r.json()["number"] != mine["number"]
    stored = store.load_file(DIE, CONFIG, "orders.json")["orders"][0]
    assert stored["number"] == r.json()["number"] and stored["number_was"] == [mine["number"]]
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text().splitlines()]
    assert any((a.get("snapshot") or {}).get("renumber") == {"old": mine["number"], "new": stored["number"]} for a in audit)
    assert c.get("/api/admin/production/order-numbers/duplicates", headers=adm).json()["duplicates"] == []
