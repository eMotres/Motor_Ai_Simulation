"""The feed of placed orders for the ERP (erp_export.orders_export, docs/ERP_ORDERS_FEED.md).  Generic fixtures only."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import erp_export as X, users as U
from motor_ai_sim.production import order as O, order_flow as F, store
from tests.test_production_access import ADMIN, CONFIG, DIE, NON_MEMBER, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order import CUSTOMER_ENG, URL, env, order  # noqa: F401
from tests.test_production_access import ENGINEER

FEED = "/api/erp-export/orders"
TOKEN = "erp-orders-test-token-0123456789"


@pytest.fixture()
def clock(monkeypatch):
    """The time of the feed, one minute later with every read."""
    now = {"n": 0}

    def tick():
        return "2027-01-01T%02d:%02d:00Z" % divmod(now["n"], 60)
    monkeypatch.setattr(X, "_now", tick)
    return now


@pytest.fixture()
def feed(env, clock, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ERP_SYNC_TOKEN", TOKEN)

    def read(since=None, later=1):
        clock["n"] += later
        r = env["client"].get(FEED, params={"changed_since": since} if since else {}, headers={"Authorization": "Bearer " + TOKEN})
        assert r.status_code == 200, r.text
        return r.json()
    return read


def made(env, ids, **kw):  # noqa: F811
    r = order(env, ids, **kw)
    assert r.status_code == 200, r.text
    return r.json()["order"]


def step(env, oid, what, body=None, method="post"):  # noqa: F811
    r = env["client"].request(method, f"{URL}/orders/{oid}{what}", headers=env["engineer"], json=body or {})
    assert r.status_code == 200, r.text
    return r.json()


def placed(env, ids, **kw):  # noqa: F811
    o = made(env, ids, **kw)
    step(env, o["id"], "/ordered", {"ordered_on": "2026-12-20"})
    return o


def test_only_the_service_token_or_an_admin_reads_it(env, feed):  # noqa: F811
    c = env["client"]
    assert c.get(FEED).status_code == 401
    assert c.get(FEED, headers={"Authorization": "Bearer wrong"}).status_code == 401
    for who in ("engineer", "customer_eng", "oem_nda", "non_member"):
        assert c.get(FEED, headers=env[who]).status_code == 403, who
    assert c.get(FEED, headers=env["admin"]).status_code == 200
    # who may not read hears that first, whatever the question looks like
    assert c.get(FEED, params={"changed_since": "yesterday"}).status_code == 401


def test_a_placed_order_with_everything_the_erp_needs_and_nothing_else(env, feed):  # noqa: F811
    draft = made(env, ["pt_bolt"])
    o = made(env, ["pt_shaft", "pt_cover"], qty={"pt_shaft": 7})
    step(env, o["id"], "", {"notes": "INTERNAL-NOTE", "supplier_note": "NOTE-TO-THEM"}, "patch")
    step(env, o["id"], "/prices", {"lines": {"pt_shaft": {"unit_price": 12.5, "currency": "EUR"}}}, "put")
    assert feed()["orders"] == []                                              # two drafts: neither is in the feed
    step(env, o["id"], "/ordered", {"ordered_on": "2026-12-20"})
    d = feed()
    assert d["schema"] == X.SCHEMA and [x["id"] for x in d["orders"]] == [o["id"]] and draft["id"] not in json.dumps(d)
    row = d["orders"][0]
    at = store.load_file(DIE, CONFIG, "orders.json")["orders"][1]["placed_at"]
    lines = row.pop("lines")
    assert row == {"id": o["id"], "number": o["number"], "production": {"id": f"{DIE}/{CONFIG}", "die": DIE, "config": CONFIG}, "status": "ordered",
                   "supplier_company_id": env["supplier"], "first_placed_at": at, "status_dates": [{"status": "ordered", "at": at, "on": "2026-12-20"}],
                   "placed_by": "us", "list": "parts", "revision": None, "motors": 10, "seller_order_no": None, "seller_order_date": None, "currency": "EUR", "changed_at": d["as_of"]}
    assert lines[0] == {"part_id": "pt_shaft", "name": {"en": "Rotor shaft", "zh": "转子轴"}, "category": "cnc", "revision": "B", "qty": 7, "qty_received": 0,
                        "unit_price": 12.5, "currency": "EUR"}
    assert lines[1]["part_id"] == "pt_cover" and lines[1]["unit_price"] is None and lines[1]["currency"] is None
    text = json.dumps(d)
    for never in ("INTERNAL-NOTE", "NOTE-TO-THEM", "@", "Generic Machining", "sha256", "file_id"):
        assert never not in text, never


def _write(env, o, d, name):  # noqa: F811
    """One write of an order, the way the application does it."""
    oid = o["id"]
    if name == "price":
        step(env, oid, "/prices", {"lines": {"pt_shaft": {"unit_price": 3.5, "currency": "USD"}}, "reason": "agreed"}, "put")
    elif name == "price of an invoice":
        F.set_prices(DIE, CONFIG, oid, ENGINEER, {"lines": {"pt_cover": {"unit_price": 8, "currency": "USD"}}}, source="invoice", doc_id="doc_1")
    elif name == "quantity":
        step(env, oid, "", {"quantities": {"pt_shaft": 31}}, "patch")
    elif name == "receipt":
        step(env, oid, "/receive", {"part_id": "pt_shaft", "qty": 2})
    elif name == "paid":
        step(env, oid, "/paid", {"paid_on": "2026-12-22", "reference": "BANK-REFERENCE"})
    elif name == "cancelled":
        step(env, oid, "/cancel", {"reason": "SPOKEN-REASON"})


def test_a_long_text_of_a_part_is_cut_to_what_the_erp_takes(env, feed):  # noqa: F811
    r = env["client"].patch(f"{URL}/parts/pt_shaft", headers=env["engineer"], json={"name": {"en": "Shaft " * 100, "zh": "轴" * 400}, "revision": "B" * 80})
    assert r.status_code == 200, r.text
    placed(env, ["pt_shaft", "pt_cover"])
    lines = {ln["part_id"]: ln for ln in feed()["orders"][0]["lines"]}
    long, short = lines["pt_shaft"], lines["pt_cover"]
    assert {k: len(long["name"][k]) for k in ("en", "zh")} == {"en": 300, "zh": 300} and long["name"]["en"].startswith("Shaft Shaft") and long["name"]["en"].endswith("…")
    assert len(long["revision"] or "") <= 60 and not short["name"]["en"].endswith("…")


def test_every_write_of_a_placed_order_moves_its_time_and_only_its(env, feed):  # noqa: F811
    o, other = placed(env, ["pt_shaft", "pt_cover"]), placed(env, ["pt_lam"])
    d = feed()
    assert len(d["orders"]) == 2
    expect = {"price": lambda r: r["lines"][0]["unit_price"] == 3.5 and r["currency"] == "USD",
              "price of an invoice": lambda r: r["lines"][1]["unit_price"] == 8,
              "quantity": lambda r: r["lines"][0]["qty"] == 31 and len(r["status_dates"]) == 1,
              "receipt": lambda r: r["lines"][0]["qty_received"] == 2,
              "paid": lambda r: r["status"] == "paid" and r["status_dates"][-1]["on"] == "2026-12-22",
              "cancelled": lambda r: r["status"] == "cancelled" and [x["status"] for x in r["status_dates"]] == ["ordered", "paid", "cancelled"] and len(r["lines"]) == 2}
    for name, ok in expect.items():
        _write(env, o, d, name)
        since = d["as_of"]
        d = feed(since)
        rows = [x for x in d["orders"] if x["changed_at"] == d["as_of"]]
        assert [x["id"] for x in rows] == [o["id"]] and ok(rows[0]), (name, d)
        assert "BANK-REFERENCE" not in json.dumps(d) and "SPOKEN-REASON" not in json.dumps(d)
        again = feed(feed(d["as_of"])["as_of"])
        assert again["orders"] == [], name                                    # nothing changed: nothing is given
    whole = {x["id"]: x for x in feed()["orders"]}
    assert set(whole) == {o["id"], other["id"]} and whole[other["id"]]["changed_at"] < whole[o["id"]]["changed_at"]


def test_the_order_number_of_the_seller(env, feed):  # noqa: F811
    o, tooling = placed(env, ["pt_shaft"]), placed(env, ["pt_cover"])
    store.save_file(DIE, CONFIG, "orders.json", {"orders": [{**x, **({"list": "tooling", "motors": None} if x["id"] == tooling["id"] else {})}
                                                            for x in store.load_file(DIE, CONFIG, "orders.json")["orders"]]})
    d = feed()
    for oid in (o["id"], tooling["id"]):
        for body, want in (({"number": "W 2026-1", "on": "2026-12-24"}, ("W 2026-1", "2026-12-24")), ({"number": ""}, (None, None)), ({"number": "W 2026-2", "on": "2026-12-25"}, ("W 2026-2", "2026-12-25"))):
            step(env, oid, "/shop-number", body)
            d = feed(d["as_of"])
            row, = [x for x in d["orders"] if x["changed_at"] == d["as_of"]]
            assert (row["id"], row["seller_order_no"], row["seller_order_date"]) == (oid, *want) and ENGINEER not in json.dumps(row)
    assert {x["list"] for x in feed()["orders"]} == {"parts", "tooling"}
    step(env, o["id"], "/revert", {"reason": "a wrong line"})
    row, = [x for x in feed()["orders"] if x["id"] == o["id"]]
    assert row["status"] == "withdrawn" and "seller_order_no" not in row and "W 2026-2" not in json.dumps(row)


def test_a_write_that_is_no_business_of_the_erp_does_not_move_the_time(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    step(env, o["id"], "", {"notes": "a new internal note"}, "patch")
    made(env, ["pt_bolt"])
    assert feed()["orders"] == d["orders"]


def test_a_change_the_application_did_not_make_is_seen_too(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    doc = store.load_file(DIE, CONFIG, "orders.json")
    doc["orders"][0]["supplier"] = {"id": env["untied"], "name": "Untied Foundry Ltd"}
    store.save_file(DIE, CONFIG, "orders.json", doc)
    got = feed(d["as_of"])
    assert [(x["id"], x["supplier_company_id"], x["changed_at"]) for x in got["orders"]] == [(o["id"], env["untied"], got["as_of"])]


def test_an_order_taken_back_is_withdrawn_and_says_nothing_of_the_new_draft(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    step(env, o["id"], "/revert", {"reason": "SPOKEN-REASON"})
    got = feed(d["as_of"])
    row = got["orders"][0]
    assert row["status"] == "withdrawn" and [x["status"] for x in row["status_dates"]] == ["ordered", "withdrawn"] and row["supplier_company_id"] == env["supplier"]
    assert not {"lines", "currency", "motors", "revision", "placed_by"} & set(row) and "SPOKEN-REASON" not in json.dumps(got)
    # the draft is edited, gets another manufacturer, is deleted: for the ERP it stays the same withdrawn order
    step(env, o["id"], "", {"supplier_id": "none"}, "patch")
    assert feed()["orders"] == [row]
    step(env, o["id"], "", method="delete")
    assert feed()["orders"] == [row] and feed(feed()["as_of"])["orders"] == []


def test_an_order_placed_again_after_it_was_taken_back(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    first = feed()["orders"][0]["first_placed_at"]
    step(env, o["id"], "/revert", {"reason": "mistake"})
    assert feed()["orders"][0]["status"] == "withdrawn"
    step(env, o["id"], "/ordered", {"ordered_on": "2026-12-23"})
    row = feed()["orders"][0]
    assert row["status"] == "ordered" and [x["status"] for x in row["status_dates"]] == ["ordered", "withdrawn", "ordered"] and row["first_placed_at"] == first
    assert row["number"] == o["number"] and row["lines"]


def test_taken_back_and_deleted_or_cancelled_between_two_reads(env, feed):  # noqa: F811
    a, b, c = placed(env, ["pt_shaft"]), placed(env, ["pt_cover"]), made(env, ["pt_lam"])
    for o in (a, b):
        step(env, o["id"], "/revert", {"reason": "mistake"})
    step(env, a["id"], "", method="delete")
    step(env, b["id"], "/cancel", {"reason": "not needed"})
    step(env, c["id"], "/cancel", {"reason": "never placed"})
    got = {x["id"]: x for x in feed()["orders"]}
    assert {k: v["status"] for k, v in got.items()} == {a["id"]: "withdrawn", b["id"]: "withdrawn"}
    assert got[a["id"]]["supplier_company_id"] == env["supplier"] and got[a["id"]]["number"] == a["number"]


def test_a_draft_deleted_leaves_the_record_it_always_left(env, feed):  # noqa: F811
    o = made(env, ["pt_shaft"])
    step(env, o["id"], "", method="delete")
    assert set(store.load_file(DIE, CONFIG, "orders.json")["deleted"][0]) == {"id", "number", "at", "by", "lines"}
    assert feed()["orders"] == []


def test_a_renamed_motor_keeps_its_orders(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    old = store.path_for(DIE, CONFIG)
    away = old.parent.parent / "elsewhere"
    old.rename(away)                                                           # the moment between the two names
    mid = feed(d["as_of"])
    assert mid["orders"] == []
    new = store.path_for("NEW DIE", CONFIG)
    new.parent.mkdir(parents=True)
    away.rename(new)
    doc = json.loads((new / "production.json").read_text())
    (new / "production.json").write_text(json.dumps({**doc, "die": "NEW DIE"}))
    got = feed(mid["as_of"])
    assert [(x["id"], x["status"], x["production"]["die"], x["number"]) for x in got["orders"]] == [(o["id"], "ordered", "NEW DIE", o["number"])]


def test_an_order_whose_production_is_gone_is_withdrawn_after_an_hour(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    assert env["client"].delete(f"/api/admin/production/{DIE}/{CONFIG}", headers=env["admin"]).status_code == 200
    assert feed()["orders"] == [] and feed(later=30)["orders"] == []
    got = feed(d["as_of"], later=40)
    row = got["orders"][0]
    assert (row["id"], row["status"], row["number"], row["supplier_company_id"]) == (o["id"], "withdrawn", o["number"], env["supplier"])
    assert feed()["orders"] == [row] and feed(feed()["as_of"])["orders"] == []


def test_a_file_that_cannot_be_read_stops_the_feed_and_withdraws_nothing(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    d = feed()
    for name in ("orders.json", "order_prices.json", "procurement.json", "production.json"):
        f = store.path_for(DIE, CONFIG) / name
        was = f.read_text() if f.exists() else None
        f.write_text("{ broken")
        assert env["client"].get(FEED, headers={"Authorization": "Bearer " + TOKEN}).status_code == 503, name
        f.unlink() if was is None else f.write_text(was)
    assert feed()["orders"] == d["orders"] and d["orders"][0]["id"] == o["id"]


def test_a_copy_of_the_folder_does_not_double_an_order(env, feed):  # noqa: F811
    import shutil
    o = placed(env, ["pt_shaft"])
    here = store.path_for(DIE, CONFIG)
    shutil.copytree(here, here.parent / "zz_copy")
    shutil.copytree(here, here.parent / "AA_copy")
    step(env, o["id"], "/paid", {})
    assert [(x["id"], x["status"]) for x in feed()["orders"]] == [(o["id"], "paid")]


def test_an_order_from_before_the_history_and_the_numbers(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    doc = store.load_file(DIE, CONFIG, "orders.json")
    old = doc["orders"][0]
    old["status"], old["number"] = "placed", ""
    old.pop("history")
    store.save_file(DIE, CONFIG, "orders.json", doc)
    row = feed()["orders"][0]
    assert row["id"] == o["id"] and row["status"] == "ordered" and row["number"].startswith("PO-") and row["first_placed_at"] == old["placed_at"]


def test_the_revision_is_the_one_released_when_the_order_was_placed(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    at = feed()["orders"][0]["first_placed_at"]
    store.save_file(DIE, CONFIG, "revisions.json", {"revisions": [{"number": "1.0", "date": "2026-01-01T00:00:00Z"}, {"number": "1.1", "date": at},
                                                                  {"number": "1.2", "date": "2099-01-01T00:00:00Z"}]})
    assert feed()["orders"][0]["revision"] == "1.1" and o


def test_changed_since_is_a_time_with_its_zone(env, feed):  # noqa: F811
    placed(env, ["pt_shaft"])
    d = feed()
    h = {"Authorization": "Bearer " + TOKEN}
    for bad in ("yesterday", "2026-12-25", "2026-12-25T10:00:00", "", "0001-01-01T00:00:00+05:00"):
        r = env["client"].get(FEED, params={"changed_since": bad}, headers=h)
        assert r.status_code == 422 and "changed_since" in r.text, bad
    assert X.parse_since("2027-01-01T03:00:00+02:00") == "2027-01-01T01:00:00Z" == X.parse_since(" 2027-01-01T01:00:00.700Z ")
    assert len(feed(d["as_of"])["orders"]) == 1                               # the second of the last read is given again, never skipped
    assert feed("2027-06-01T00:00:00Z")["orders"] == []


def test_the_time_never_goes_back_with_the_clock(env, feed, clock):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    clock["n"] = 100
    d = feed()
    clock["n"] = 10
    step(env, o["id"], "/paid", {})
    got = feed(d["as_of"])
    assert got["as_of"] == d["as_of"] and [x["status"] for x in got["orders"]] == ["paid"]


def test_the_feed_keeps_no_price_and_writes_only_when_something_changed(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    step(env, o["id"], "/prices", {"lines": {"pt_shaft": {"unit_price": 98765, "currency": "EUR"}}, "reason": "agreed"}, "put")
    feed()
    f = store.production_root() / X.FEED_STATE_FILE
    before = f.stat().st_mtime_ns
    assert "98765" not in f.read_text() and "EUR" not in f.read_text()
    assert feed()["orders"][0]["lines"][0]["unit_price"] == 98765 and f.stat().st_mtime_ns == before


def test_the_orders_themselves_are_not_touched_by_a_read(env, feed):  # noqa: F811
    placed(env, ["pt_shaft"])
    here = store.path_for(DIE, CONFIG)
    before = {p.name: p.read_bytes() for p in here.iterdir() if p.is_file() and not p.name.endswith(".lock")}
    feed()
    assert {p.name: p.read_bytes() for p in here.iterdir() if p.is_file() and not p.name.endswith(".lock")} == before


def test_a_production_without_orders_and_no_production_at_all(env, feed, monkeypatch, tmp_path):  # noqa: F811
    assert feed()["orders"] == []
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "nothing"))
    assert feed()["orders"] == []


# ── whose order it is ────────────────────────────────────────────────────────

AGENT = "agent-orders@example.com"


def _members(change):
    doc = store.load_file(DIE, CONFIG, "production.json")
    doc["members"] = change(doc["members"])
    store.save_file(DIE, CONFIG, "production.json", doc)


@pytest.fixture()
def people(env):  # noqa: F811
    """One account of every kind; the staff account and the agent are entered as a producer in this production, which must not count."""
    U.create_agent_user(AGENT)
    U.create_user("plain-producer@example.com", "password-plain", role="user")
    _members(lambda ms: [m for m in ms if m["email"] != ENGINEER] + [{"email": e, "role": "oem"} for e in (ENGINEER, AGENT, "plain-producer@example.com")])
    return {ENGINEER: "us", ADMIN: "us", AGENT: "us", OEM_NDA: "factory", NON_MEMBER: "factory", "plain-producer@example.com": "factory", CUSTOMER_ENG: None,
            "gone@example.com": None}


def _by(env, ids, who):  # noqa: F811
    o = made(env, ids, who="admin")
    O.mark_placed(DIE, CONFIG, o["id"], who, "2026-12-20")
    return o["id"]


def _take_back(oid):
    F.revert_to_draft(DIE, CONFIG, oid, ADMIN, "the next account")


def _row(feed, oid):
    row, = [x for x in feed()["orders"] if x["id"] == oid]
    return row


def test_whose_order_it_is(env, feed, people):  # noqa: F811
    oid = made(env, ["pt_shaft"], who="admin")["id"]
    for who, side in people.items():
        O.mark_placed(DIE, CONFIG, oid, who, "2026-12-20")
        row = _row(feed, oid)
        assert "placed_by" in row and row["placed_by"] == side, who
        assert "@" not in json.dumps(row) and "placed_side" not in json.dumps(row), who
        _take_back(oid)
        assert _row(feed, oid)["status"] == "withdrawn" and "placed_by" not in _row(feed, oid)


def test_a_role_that_changes_later_does_not_turn_the_order_round(env, feed, people):  # noqa: F811
    ours, theirs = _by(env, ["pt_shaft"], ENGINEER), _by(env, ["pt_cover"], OEM_NDA)
    d = feed()
    U.update_user(ENGINEER, role="oem")
    U.delete_user(OEM_NDA)
    _members(lambda ms: [])
    assert feed()["orders"] == d["orders"] and _row(feed, ours)["placed_by"] == "us" and _row(feed, theirs)["placed_by"] == "factory"


def test_an_order_placed_again_belongs_to_whoever_placed_it_last(env, feed, people):  # noqa: F811
    oid = _by(env, ["pt_shaft"], OEM_NDA)
    assert _row(feed, oid)["placed_by"] == "factory"
    _take_back(oid)
    assert "placed_side" not in store.load_file(DIE, CONFIG, "orders.json")["orders"][0]
    O.mark_placed(DIE, CONFIG, oid, ENGINEER, "2026-12-21")
    assert _row(feed, oid)["placed_by"] == "us"


def test_an_order_from_before_the_field_gets_it_once(env, feed, people):  # noqa: F811
    want = {_by(env, [p], who): side for p, (who, side) in zip(("pt_shaft", "pt_cover", "pt_lam", "pt_mag", "pt_bolt"),
                                                                 ((ENGINEER, "us"), (OEM_NDA, "factory"), (AGENT, "us"), (CUSTOMER_ENG, None), ("gone@example.com", None)))}
    draft = made(env, ["pt_misc"], who="admin")["id"]
    doc = store.load_file(DIE, CONFIG, "orders.json")
    for o in doc["orders"]:
        o.pop("placed_side", None)
    store.save_file(DIE, CONFIG, "orders.json", doc)
    got = {x["id"]: x["placed_by"] for x in feed()["orders"]}
    assert got == want
    kept = store.load_file(DIE, CONFIG, "orders.json")["orders"]
    assert [{k: v for k, v in o.items() if k != "placed_side"} for o in kept] == doc["orders"]      # nothing else of an order is touched
    assert [o["id"] for o in kept if "placed_side" not in o] == [draft]
    U.update_user(ENGINEER, role="user")
    assert {x["id"]: x["placed_by"] for x in feed()["orders"]} == want


def test_accounts_that_cannot_be_read_stop_the_feed_and_decide_nothing(env, feed, people):  # noqa: F811
    _by(env, ["pt_shaft"], ENGINEER)
    doc = store.load_file(DIE, CONFIG, "orders.json")
    doc["orders"][0].pop("placed_side")
    store.save_file(DIE, CONFIG, "orders.json", doc)
    was = U._USERS_FILE.read_text()
    U._USERS_FILE.write_text("{ broken")
    assert env["client"].get(FEED, headers={"Authorization": "Bearer " + TOKEN}).status_code == 503
    assert store.load_file(DIE, CONFIG, "orders.json") == doc
    U._USERS_FILE.write_text(was)
    assert feed()["orders"][0]["placed_by"] == "us"


def test_the_orders_tab_does_not_show_the_mark_of_the_feed(env, feed):  # noqa: F811
    o = placed(env, ["pt_shaft"])
    r = env["client"].get(f"{URL}/orders/{o['id']}", headers=env["engineer"])
    assert r.status_code == 200 and "placed_side" not in r.text
