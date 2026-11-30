"""The help assistant's knowledge of production orders: one document next to the code, button names equal to the locales, rights from the server."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from motor_ai_sim.production import help_agent as HA

ROOT = Path(HA.__file__).resolve().parents[3]
DOCS = Path(HA.__file__).resolve().parents[1] / "help_docs"


def _flat(o, p=""):
    out = {}
    for k, v in o.items():
        if isinstance(v, dict):
            out.update(_flat(v, p + k + "."))
        else:
            out[p + k] = v
    return out


@pytest.mark.parametrize("lang", ["en", "zh-CN"])
def test_every_bold_label_in_the_document_is_a_label_of_the_screen(lang):
    loc = set(map(str, _flat(json.loads((ROOT / "web/src/locales" / lang / "production.json").read_text(encoding="utf-8"))).values()))
    text = (DOCS / f"production.orders.{lang}.md").read_text(encoding="utf-8")
    labels = re.findall(r"\*\*([^*]+)\*\*", text)
    assert len(labels) > 15
    for lab in labels:
        if lab.endswith((".", "。")) and lab not in loc:      # a section title of the document, not a button
            continue
        assert lab in loc, f"{lang}: '{lab}' is not a label in production.json"


def test_price_and_edit_parts_are_cut_for_those_who_may_not_use_them():
    full = HA.orders_doc("en", prices=True, edit=True)
    view = HA.orders_doc("en", prices=False, edit=False)
    assert "Price history" in full and "Fill from invoice" in full
    assert "Price history" not in view and "Fill from invoice" not in view and "Apply prices" not in view
    assert "Mark as ordered" in view and "<!--" not in full + view
    assert "Price history" in HA.orders_doc("en", prices=True, edit=False) and "Fill from invoice" not in HA.orders_doc("en", prices=True, edit=False)
    assert "价格历史" in HA.orders_doc("zh-CN", prices=True, edit=True) or "Price history" not in HA.orders_doc("zh-CN", prices=False, edit=False)


def test_the_block_states_the_rights_and_keeps_prices_from_those_who_cannot_see_them():
    holder = HA.render({"role": "oem", "orders": True, "prices": True})
    assert "may create, change, place, pay, cancel and delete orders and edit prices: YES" in holder and "Price history" in holder
    eng = HA.render({"role": "engineer", "orders": False, "prices": True})
    assert "orders and edit prices: NO" in eng and "may NOT change orders" in eng and "Fill from invoice" not in eng
    blind = HA.render({"role": "oem", "orders": False, "prices": False})
    assert "Never state or discuss a price" in blind and "Price history" not in blind and "Apply prices" not in blind


def test_rights_follow_the_access_functions(monkeypatch):
    from motor_ai_sim.production import access
    prod = {"members": []}
    monkeypatch.setattr(access, "is_admin", lambda u: u.get("role") == "admin")
    monkeypatch.setattr(access, "is_member", lambda e, p: {"o@x": "owner", "e@x": "engineer", "m@x": "oem"}.get(e))
    monkeypatch.setattr(access, "can_order_and_price", lambda u, p: u["email"] in ("o@x", "m@x"))
    monkeypatch.setattr(access, "can_see_order_prices", lambda u, p: u["email"] != "z@x")
    assert HA.rights_of({"email": "m@x"}, prod) == {"role": "oem", "orders": True, "prices": True}
    assert HA.rights_of({"email": "e@x"}, prod) == {"role": "engineer", "orders": False, "prices": True}
    assert HA.rights_of({"email": "a@x", "role": "admin"}, prod)["role"] == "admin"


def test_a_non_member_gets_no_block_and_no_names_reach_the_prompt(monkeypatch):
    from fastapi import HTTPException
    from motor_ai_sim.production import access

    def deny(*a, **k):
        raise HTTPException(404, "Production not found.")
    monkeypatch.setattr(access, "require_member_with_full_view", deny)
    assert HA.block_for(object(), "SomeDie 1", "L1", "en") == ""
    monkeypatch.setattr(access, "require_member_with_full_view", lambda r, d, c: ({"email": "m@x"}, {}))
    monkeypatch.setattr(access, "is_admin", lambda u: False)
    monkeypatch.setattr(access, "is_member", lambda e, p: "oem")
    monkeypatch.setattr(access, "can_order_and_price", lambda u, p: True)
    monkeypatch.setattr(access, "can_see_order_prices", lambda u, p: True)
    out = HA.block_for(object(), "SomeDie 1", "L1", "en")
    assert "SomeDie" not in out and "m@x" not in out and "role oem" in out
