"""Production help is authorized by production access rules and filtered before prompt construction."""
from __future__ import annotations

import json
import re
from pathlib import Path

from motor_ai_sim.production import help_agent as HA

ROOT = Path(HA.__file__).resolve().parents[3]
DOCS = Path(HA.__file__).resolve().parents[1] / "help_docs"


def _flat(value, prefix=""):
    out = {}
    for key, item in value.items():
        if isinstance(item, dict):
            out.update(_flat(item, prefix + key + "."))
        else:
            out[prefix + key] = item
    return out


def test_help_agent_source_does_not_import_fastapi():
    source = Path(HA.__file__).read_text(encoding="utf-8").lower()
    assert "import fastapi" not in source and "from fastapi" not in source


def test_fixed_documents_have_bilingual_mirrors_and_english_screen_labels():
    labels = set(map(str, _flat(json.loads((ROOT / "web/src/locales/en/production.json").read_text(encoding="utf-8"))).values()))
    labels |= set(map(str, _flat(json.loads((ROOT / "web/src/locales/en/support.json").read_text(encoding="utf-8"))["operation"]).values()))   # the assistant's card
    source_only = {"#", "-", "−"}
    for doc_id in HA._DOC_IDS:
        en_path = DOCS / f"{doc_id}.en.md"
        zh_path = DOCS / f"{doc_id}.zh-CN.md"
        assert en_path.is_file(), f"missing {en_path.name}"
        assert zh_path.is_file(), f"missing {zh_path.name}"
        en_labels = re.findall(r"\*\*([^*]+)\*\*", en_path.read_text(encoding="utf-8"))
        zh_labels = re.findall(r"\*\*([^*]+)\*\*", zh_path.read_text(encoding="utf-8"))
        en_ui = [label for label in en_labels if not (label.endswith((".", "。")) and label not in labels)]
        zh_ui = [label for label in zh_labels if not (label.endswith((".", "。")) and label not in labels)]
        assert zh_ui == en_ui, f"{zh_path.name}: UI labels in bold must remain English"
        for label in en_ui:
            assert label in labels or label in source_only, f"{en_path.name}: '{label}' is not an exact UI label"


def test_prices_edit_and_scope_sections_are_independently_filtered(tmp_path, monkeypatch):
    monkeypatch.setattr(HA, "_DIR", tmp_path)
    doc = ("Whole production intro\n<!-- prices -->\nOrder price secret\n<!-- /prices -->\n"
           "<!-- edit -->\nOrder editing action\n<!-- /edit -->\n"
           "<!-- scope:parts -->\nScoped part guidance\n<!-- /scope:parts -->\nWhole production tail")
    (tmp_path / "production.orders.en.md").write_text(doc, encoding="utf-8")
    holder = HA.orders_doc("en", prices=True, edit=True)
    viewer = HA.orders_doc("en", prices=False, edit=False)
    scoped = HA._doc("production.orders", "en", prices=False, edit=False, scoped=True)
    assert "Order price secret" in holder and "Order editing action" in holder
    assert "Order price secret" not in viewer and "Order editing action" not in viewer
    assert "Scoped part guidance" in viewer and "<!--" not in holder + viewer
    assert scoped == "Scoped part guidance"


def test_all_rights_markers_cut_controls_costs_receipts_and_own_quotes():
    text = ("<!-- scope:parts -->ordinary\n<!-- editor -->editor instructions<!-- /editor -->\n"
            "<!-- order_reader -->order list<!-- /order_reader -->\n"
            "<!-- bom_prices -->BOM purchase-price details<!-- /bom_prices -->\n"
            "<!-- goods_receipt -->record receipt<!-- /goods_receipt -->\n"
            "<!-- own_quotes -->own supplier quote prices<!-- /own_quotes -->\n"
            "<!-- admin -->global stock menu<!-- /admin -->\n<!-- /scope:parts -->")
    visible = HA._render_doc(text, prices=False, edit=False, scoped=True, own_quotes=True)
    assert "ordinary" in visible and "own supplier quote prices" in visible
    for hidden in ("editor instructions", "order list", "BOM purchase-price details", "record receipt", "global stock menu"):
        assert hidden not in visible


def test_malformed_markers_unknown_ids_and_unregistered_docs_fail_closed():
    assert HA._render_doc("public\n<!-- prices -->secret", prices=True, edit=True, scoped=False) == ""
    assert HA._render_doc("<!-- unknown -->secret<!-- /unknown -->", prices=True, edit=True, scoped=False) == ""
    assert HA._doc("production.unknown", "en", prices=True, edit=True, scoped=False) == ""


def test_real_access_matrix_covers_legacy_explicit_scoped_and_named_oem_rights():
    from motor_ai_sim.production import access
    production = {"order_rights": "explicit", "share_costs_with_oem": True, "members": [
        {"email": "owner", "role": "owner"},
        {"email": "engineer", "role": "engineer"},
        {"email": "named", "role": "oem", "rights": ["orders_prices"]},
        {"email": "factory", "role": "oem"},
        {"email": "scoped", "role": "oem", "rights": ["orders_prices"], "categories": ["cnc"]},
    ]}
    assert access.can_order_and_price({"email": "owner"}, production)
    assert not access.can_order_and_price({"email": "engineer"}, production)
    assert access.can_order_and_price({"email": "named"}, production)
    assert not access.can_order_and_price({"email": "factory"}, production)
    assert not access.can_order_and_price({"email": "scoped"}, production)
    assert not access.can_see_order_prices({"email": "factory"}, production)
    assert access.can_view_costs({"email": "factory"}, production)  # shared BOM costs, not order prices
    assert HA.rights_of({"email": "scoped"}, production)["own_quotes"] is True
    legacy = {**production, "order_rights": "legacy"}
    assert access.can_order_and_price({"email": "engineer"}, legacy)
    assert HA.rights_of({"email": "engineer"}, legacy)["editor"] is True


def test_render_uses_actual_rights_for_orders_and_scoped_quote_exceptions(tmp_path, monkeypatch):
    monkeypatch.setattr(HA, "_DIR", tmp_path)
    bodies = {
        "production.orders": "<!-- order_reader -->Orders help<!-- /order_reader --><!-- prices -->Order price<!-- /prices -->",
        "production.bom": "<!-- scope:parts -->Scoped BOM<!-- own_quotes -->Own quote price<!-- /own_quotes --><!-- /scope:parts --><!-- bom_prices -->Shared BOM price<!-- /bom_prices -->",
        "production.tabs": "General tabs<!-- scope:parts -->Scoped tabs<!-- /scope:parts -->",
        "production.changes": "<!-- scope:parts -->Scoped change ack<!-- /scope:parts -->Full change confirmations",
        "production.warehouse": "<!-- goods_receipt -->Receipt workflow<!-- /goods_receipt -->",
        "production.menu": "Orders menu",
    }
    for doc_id, body in bodies.items():
        (tmp_path / f"{doc_id}.en.md").write_text(body, encoding="utf-8")
    from motor_ai_sim.production import access
    production = {"order_rights": "explicit", "share_costs_with_oem": True, "members": [
        {"email": "owner", "role": "owner"},
        {"email": "factory", "role": "oem"},
        {"email": "scoped", "role": "oem", "categories": ["cnc"]},
    ]}
    owner = HA.render(HA.rights_of({"email": "owner"}, production))
    factory = HA.render(HA.rights_of({"email": "factory"}, production))
    scoped = HA.render(HA.rights_of({"email": "scoped"}, production))
    assert "Orders help" in owner and "Order price" in owner and "Full change confirmations" in owner
    assert "Orders help" not in factory and "Order price" not in factory
    assert "Shared BOM price" in factory and "Orders help" not in scoped
    assert "Scoped BOM" in scoped and "Own quote price" in scoped and "Full change confirmations" not in scoped
    assert "Receipt workflow" in owner and "Receipt workflow" not in factory


def test_real_production_docs_obey_member_rights_at_each_content_boundary():
    from motor_ai_sim.production import access
    production = {"order_rights": "explicit", "share_costs_with_oem": True, "members": [
        {"email": "owner", "role": "owner"},
        {"email": "engineer", "role": "engineer"},
        {"email": "factory", "role": "oem"},
        {"email": "named", "role": "oem", "rights": ["orders_prices"]},
        {"email": "scoped", "role": "oem", "categories": ["cnc"]},
    ]}
    def prompt(email):
        return HA.render(HA.rights_of({"email": email}, production), "en")
    owner, engineer, factory, named, scoped = (prompt(x) for x in ("owner", "engineer", "factory", "named", "scoped"))
    assert "Create and place an order" in owner and "Receive goods" in owner
    assert "Create and place an order" not in engineer and "Receive goods" in engineer
    assert "Orders are associated" in engineer
    assert "Orders are associated" not in factory and "Receive goods" not in factory
    assert "Order states" in named and "Create and place an order" in named
    assert "To confirm" in owner and "revision status" in owner
    assert "revision status" not in scoped and "To confirm" not in scoped
    assert "your own offer" in scoped.lower() or "supplier can enter" in scoped.lower()
    assert "Order price" not in factory and "Price history" not in factory
    assert "Price / motor" in factory  # shared BOM cost view, distinct from order prices
    assert "Price history" in named and "Price history" in engineer
    assert "Create and place an order" not in engineer
    assert "Download all (ZIP)" in factory and "Download all (ZIP)" in owner
    for email, english in zip(("owner", "engineer", "factory", "named", "scoped"),
                              (owner, engineer, factory, named, scoped)):
        localized = HA.render(HA.rights_of({"email": email}, production), "zh-CN")
        assert "<!--" not in localized
        for prompt, edit_text in ((english, "its prices are the BOM prices"), (localized, "订单价格即为 BOM 价格")):
            if email in ("owner", "named"):
                assert edit_text in prompt and "Copy to cost" in prompt
            else:
                assert edit_text not in prompt and "Copy to cost" not in prompt
            if email in ("owner", "engineer", "named"):
                assert "**Receive**" in prompt
            else:
                assert "**Receive**" not in prompt
            if email == "scoped":
                assert "Show in 3D" not in prompt
                assert "Import quotation file" in prompt and "Submit prices" in prompt
            else:
                assert "Import quotation file" not in prompt and "Submit prices" not in prompt
        if email in ("factory", "scoped"):
            assert "Price history" not in localized
        if email == "scoped":
            assert "To confirm" not in localized and "revision status" not in localized

    private_costs = {**production, "share_costs_with_oem": False}
    for lang in ("en", "zh-CN"):
        no_cost_factory = HA.render(HA.rights_of({"email": "factory"}, private_costs), lang)
        assert "Price / motor" not in no_cost_factory


def test_admin_menu_includes_real_stock_help_but_regular_member_does_not(monkeypatch):
    from motor_ai_sim.production import access
    user = {"role": "engineer"}
    monkeypatch.setattr(access, "require_signed_in", lambda request: user)
    for lang in ("en", "zh-CN"):
        regular = HA.menu_block_for(object(), lang)
        assert "Orders" in regular and "Stock" not in regular and "Correct" not in regular
    user["role"] = "admin"
    for lang in ("en", "zh-CN"):
        admin = HA.menu_block_for(object(), lang)
        assert "Stock" in admin and "Correct" in admin


def test_menu_help_requires_allowed_signed_in_role_and_never_grants_commercial_rights(monkeypatch, tmp_path):
    from motor_ai_sim.production import access
    monkeypatch.setattr(HA, "_DIR", tmp_path)
    (tmp_path / "production.menu.en.md").write_text("Orders navigation\n<!-- prices -->secret<!-- /prices -->\n<!-- admin -->Admin item<!-- /admin -->", encoding="utf-8")
    user = {"role": "oem"}
    monkeypatch.setattr(access, "require_signed_in", lambda request: user)
    assert "Orders navigation" in HA.menu_block_for(object())
    assert "secret" not in HA.menu_block_for(object()) and "Admin item" not in HA.menu_block_for(object())
    user["role"] = "admin"
    assert "Admin item" in HA.menu_block_for(object())
    user["role"] = "user"
    assert HA.menu_block_for(object()) == ""


def test_chat_authorizes_members_and_nda_without_scoped_route_gate(monkeypatch):
    from motor_ai_sim.production import access
    user = {"email": "scoped"}
    production = {"members": [{"email": "scoped", "role": "oem", "categories": ["cnc"]}]}
    checked = []
    monkeypatch.setattr(access, "require_signed_in", lambda request: user)
    monkeypatch.setattr(access, "load_production", lambda die, config: production)
    monkeypatch.setattr(access, "full_view_denial", lambda *a: checked.append("nda") or None)
    class Request:
        scope = {"route": object()}
        headers = {}
    output = HA.block_for(Request(), "die", "config")
    assert output and "category-scoped production member" in output and "BOM" in output
    assert checked == ["nda"]


def test_block_for_does_not_forward_production_or_member_identifiers(tmp_path, monkeypatch):
    from motor_ai_sim.production import access
    monkeypatch.setattr(HA, "_DIR", tmp_path)
    (tmp_path / "production.tabs.en.md").write_text("How to use a production tab", encoding="utf-8")
    user = {"email": "member-private@example.invalid"}
    production = {"members": [{"email": user["email"], "role": "owner"}]}
    monkeypatch.setattr(access, "require_signed_in", lambda request: user)
    monkeypatch.setattr(access, "load_production", lambda die, config: production)
    monkeypatch.setattr(access, "full_view_denial", lambda *a: None)
    output = HA.block_for(object(), "private-die-name", "private-config", "en")
    assert "How to use a production tab" in output
    assert "private-die-name" not in output and "private-config" not in output
    assert user["email"] not in output


def test_nonmember_missing_production_and_nda_denial_receive_no_block(monkeypatch):
    from motor_ai_sim.production import access
    monkeypatch.setattr(access, "require_signed_in", lambda request: {"email": "outsider"})
    monkeypatch.setattr(access, "load_production", lambda die, config: {"members": []})
    assert HA.block_for(object(), "die", "config") == ""
    monkeypatch.setattr(access, "load_production", lambda die, config: None)
    assert HA.block_for(object(), "die", "config") == ""
    user = {"email": "oem"}
    monkeypatch.setattr(access, "require_signed_in", lambda request: user)
    monkeypatch.setattr(access, "load_production", lambda die, config: {"members": [{"email": "oem", "role": "oem"}]})
    monkeypatch.setattr(access, "full_view_denial", lambda *a: {"code": "nda_required"})
    assert HA.block_for(object(), "die", "config") == ""
