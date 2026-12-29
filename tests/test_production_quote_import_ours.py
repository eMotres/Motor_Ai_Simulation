"""Our side uploads a supplier's quotation file on an order (owner 2026-12-16: «и мы и поставщик может загружать цены»).  Who confirms after our
upload is the owner's open answer: ``quote_import.OUR_UPLOAD_NEXT`` (None = stored for our side only; "supplier" = his check and submit;
"ours" = our person enters it into the order).  The model is stubbed; synthetic data only.

Pinned: who may upload (the price right, no factory member, no agent account), a placed order only, the same caps as his own uploads
(counted together); the proposal stored against the order and marked as ours; with the switch off nothing goes further (the supplier sees
nothing, confirm is 409); with "supplier" he sees it, saves and submits; with "ours" our person enters it (history row, one mail) and his
own quotes are not touched."""
from __future__ import annotations

import json

import pytest

from test_production_category_scope import ADMIN, C, D, ENG, OEM, P, SUP, env as _scope_env  # noqa: F401

ADMIN_P = f"/api/admin/production/{D}/{C}"
MAILS: list = []
ANSWER = {"quote_date": "2026-12-16", "currency": "CNY", "valid_until": "2099-01-31", "lines": [
    {"line_no": 1, "description": "HS-01 Housing", "part_id": "pt_cnc1", "match_basis": "part_number", "breaks": [{"qty": 10, "unit_price": 33.0}]},
]}


@pytest.fixture()
def env(_scope_env, tmp_path, monkeypatch):
    from motor_ai_sim import auth_email
    from motor_ai_sim.directory import service
    from motor_ai_sim.production import invoice, order_quotes, quote_import
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")   # the letter itself; the queue of the day is tested in test_production_quote_import.py
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    MAILS.clear()
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: MAILS.append(msg) or "sent")
    monkeypatch.setattr(invoice, "_post", lambda payload, timeout: {"content": [{"type": "text", "text": json.dumps(ANSWER)}]})
    monkeypatch.setattr(quote_import, "OUR_UPLOAD_NEXT", None)
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "roles": ["supplier"]})
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]}).status_code == 200
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": "pt_cnc1"}]})
    oid = r.json()["order"]["id"]
    assert client.post(P + f"/orders/{oid}/ordered", headers=h[ADMIN], json={}).status_code == 200
    return client, h, a, oid


def _ours(client, h, oid, who=ADMIN):
    return client.post(P + f"/orders/{oid}/quotations", headers=h[who], files={"file": ("mailed.pdf", b"%PDF-1.4 mailed quote", "application/pdf")})


def _price(client, h, oid):
    return next(ln for ln in client.get(P + f"/orders/{oid}", headers=h[ADMIN]).json()["lines"] if ln["part_id"] == "pt_cnc1")["price"]


def test_our_upload_is_stored_and_goes_nowhere_until_the_owner_decides(env):
    client, h, _a, oid = env
    r = _ours(client, h, oid)
    assert r.status_code == 200, r.text
    imp = r.json()
    assert imp["status"] == "ready" and imp["uploaded_by"] == ADMIN and imp["uploaded_by_us"] is True and imp["next"] is None
    listed = client.get(P + f"/orders/{oid}/quotations", headers=h[ADMIN]).json()
    assert listed["imports"][0]["uploaded_by"] == ADMIN and listed["next"] is None and listed["can_upload"] is True
    assert client.get(P + f"/offers/orders/{oid}/quotation", headers=h[SUP]).json()["import"] is None             # the supplier sees nothing yet
    assert client.get(P + f"/offers/orders/{oid}/quotation/{imp['id']}/file", headers=h[SUP]).status_code == 404
    r = client.post(P + f"/orders/{oid}/quotations/{imp['id']}/confirm", headers=h[ADMIN], json={"lines": {"pt_cnc1": None}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "waiting_for_decision"
    assert _price(client, h, oid) is None and MAILS == []


def test_who_may_upload_and_on_which_order(env, monkeypatch):
    from motor_ai_sim import users as U
    from motor_ai_sim.production import store
    client, h, a, oid = env

    def grant(d):
        for m in d["members"]:
            if m["email"] == OEM:
                m["rights"] = ["orders_prices"]
    store.mutate_file(D, C, "production.json", grant)
    assert _ours(client, h, oid, OEM).status_code == 404                     # a factory member with the price right: no
    assert _ours(client, h, oid, SUP).status_code == 404                     # the supplier uses his own route
    assert _ours(client, h, oid, ENG).status_code == 200                     # an engineer with the price right (legacy mode)
    monkeypatch.setattr(U, "is_agent", lambda email: email == ADMIN)
    assert _ours(client, h, oid, ADMIN).status_code == 404                   # an agent account: no
    monkeypatch.setattr(U, "is_agent", lambda email: False)
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": "pt_cnc2"}]})
    assert _ours(client, h, r.json()["order"]["id"]).status_code == 409      # a draft order


def test_our_uploads_count_with_the_suppliers_reads(env, monkeypatch):
    from motor_ai_sim.production import quote_import as QI
    client, h, _a, oid = env
    monkeypatch.setattr(QI, "MAX_READS_PER_SUPPLIER_PER_DAY", 1)
    assert _ours(client, h, oid).status_code == 200
    r = client.post(P + f"/offers/orders/{oid}/quotation", headers=h[SUP], files={"file": ("q.pdf", b"%PDF-1.4 q", "application/pdf")})
    assert r.status_code == 429


def test_when_the_supplier_confirms_he_saves_and_submits_our_upload(env, monkeypatch):
    from motor_ai_sim.production import offers, quote_import as QI
    client, h, _a, oid = env
    imp = _ours(client, h, oid).json()
    monkeypatch.setattr(QI, "OUR_UPLOAD_NEXT", "supplier")
    seen = client.get(P + f"/offers/orders/{oid}/quotation", headers=h[SUP]).json()["import"]
    assert seen["id"] == imp["id"] and seen["uploaded_by_us"] is True and "uploaded_by" not in seen      # no address of ours
    assert client.get(P + f"/offers/orders/{oid}/quotation/{imp['id']}/file", headers=h[SUP]).content == b"%PDF-1.4 mailed quote"
    vals = seen["lines"][0]["values"]
    r = client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_cnc1": vals}, "submit": True})
    assert r.status_code == 200, r.text
    assert [o["part_id"] for o in offers.mine(D, C, offers.supplier_key(SUP))] == ["pt_cnc1"]           # it became HIS quote, by his click
    assert _price(client, h, oid)["unit_price"] == 33.0 and _price(client, h, oid)["source"] == "quote" and len(MAILS) == 1
    assert client.post(P + f"/orders/{oid}/quotations/{imp['id']}/confirm", headers=h[ADMIN], json={"lines": {"pt_cnc1": vals}}).json()["detail"]["code"] == "supplier_confirms"


def test_when_our_side_confirms_it_enters_the_prices_itself(env, monkeypatch):
    from motor_ai_sim.production import offers, quote_import as QI
    client, h, _a, oid = env
    client.put(P + f"/orders/{oid}/prices", headers=h[ADMIN], json={"lines": {"pt_cnc1": {"unit_price": 50.0, "currency": "CNY"}}, "reason": "phone"})
    imp = _ours(client, h, oid).json()
    monkeypatch.setattr(QI, "OUR_UPLOAD_NEXT", "ours")
    assert client.get(P + f"/offers/orders/{oid}/quotation", headers=h[SUP]).json()["import"] is None            # not his step
    vals = imp["lines"][0]["values"]
    assert client.post(P + f"/orders/{oid}/quotations/{imp['id']}/confirm", headers=h[OEM], json={"lines": {"pt_cnc1": vals}}).status_code == 404
    r = client.post(P + f"/orders/{oid}/quotations/{imp['id']}/confirm", headers=h[ADMIN], json={"lines": {"pt_cnc1": vals}})
    assert r.status_code == 200, r.text
    p = _price(client, h, oid)
    assert p["unit_price"] == 33.0 and p["source"] == "supplier_file" and p["replaced"]["unit_price"] == 50.0
    assert p["history"][-1]["reason"].startswith("entered by us from the supplier's file")
    assert len(MAILS) == 1 and MAILS[0]["Subject"].startswith("Supplier prices entered from his file")
    assert offers.mine(D, C, offers.supplier_key(SUP)) == []                                              # his own quotes untouched
