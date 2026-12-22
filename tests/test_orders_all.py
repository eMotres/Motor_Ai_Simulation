"""GET /api/orders: every order the caller may see across productions, decided on the server per role (owner 2026-12-17: the Orders menu).
Synthetic data only."""
from __future__ import annotations

from tests.test_production_access import prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401 - the fixture

ALL = "/api/orders"


def _setup(env):
    c = env["client"]
    a = order(env, ["pt_shaft"]).json()["order"]                                               # our supplier, a draft
    b = order(env, ["pt_cover"], who="admin", supplier=env["maker"])
    assert b.status_code == 200, b.text
    b = b.json()["order"]
    assert c.post(f"{URL}/orders/{b['id']}/placed", headers=env["admin"], json={}).status_code == 200     # placed with the factory's company
    return a, b


def test_admin_and_an_engineer_with_the_right_see_every_order_with_totals(env):
    a, b = _setup(env)
    for who in ("admin", "engineer"):                                       # legacy mode: every engineer still holds the right
        rows = env["client"].get(ALL, headers=env[who]).json()["orders"]
        assert {r["number"] for r in rows} == {a["number"], b["number"]}
        assert all("totals" in r and r["die"] == DIE and r["config"] == CONFIG for r in rows), who


def test_money_follows_the_production_orders_tab_for_every_role(env):
    # the same rule as GET /{die}/{config}/orders (access.can_see_order_prices): the list never shows more money than the production does
    _setup(env)
    c = env["client"]
    assert c.put(f"/api/admin/production/{DIE}/{CONFIG}/order-rights", headers=env["admin"], json={"mode": "explicit"}).status_code == 200
    for who in ("admin", "engineer", "customer_eng"):
        per_production = c.get(f"{URL}/orders", headers=env[who]).json()["orders"]
        rows = c.get(ALL, headers=env[who]).json()["orders"]
        assert {r["number"]: "totals" in r for r in rows} == {r["number"]: "totals" in r for r in per_production}, who


def test_a_factory_member_sees_only_his_companys_placed_orders_without_money_or_project(env):
    a, b = _setup(env)
    rows = env["client"].get(ALL, headers=env["oem_nda"]).json()["orders"]
    assert [r["number"] for r in rows] == [b["number"]]
    assert rows[0]["project"] is None and "totals" not in rows[0]
    assert env["client"].get(ALL, headers=env["oem_no_nda"]).status_code == 403          # no NDA: the production gives him nothing


def test_customers_and_strangers_get_nothing(env):
    _setup(env)
    for who in ("customer", "non_member"):
        if who in env:
            assert env["client"].get(ALL, headers=env[who]).status_code == 403, who
    assert env["client"].get(ALL).status_code == 401


def test_the_eur_rates_need_a_sign_in_and_carry_no_order_data(env, monkeypatch):
    from motor_ai_sim.development import cost_estimate_fx as FX
    doc = {"date": "2026-12-21", "rates": {"CNY": 8.0, "USD": 1.2}}
    monkeypatch.setattr(FX, "live_rates", lambda now=None: (doc, {"state": "ok"}))
    assert env["client"].get(f"{ALL}/eur-rates").status_code == 401
    assert env["client"].get(f"{ALL}/eur-rates", headers=env["admin"]).json() == {"base": "EUR", "state": "ok", **doc}
    monkeypatch.setattr(FX, "live_rates", lambda now=None: (None, {"state": "none"}))
    assert env["client"].get(f"{ALL}/eur-rates", headers=env["admin"]).json() == {"base": "EUR", "date": None, "rates": None, "state": "none"}
