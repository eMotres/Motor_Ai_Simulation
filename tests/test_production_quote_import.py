"""A supplier's quotation file for one order: the site agent reads it into a proposal per order line, he checks, saves and submits (owner
2026-12-16).  The model is stubbed (``invoice._post``); synthetic data only.

Pinned: nothing is saved before his click; a line matched only by name, or twice, is flagged; a line outside the order is listed as
unmatched; "save" writes HIS quotes only (a draft, nothing in the order), "save and submit" runs the submit (one mail); his edits are
checked like any quote; reads are capped per order and per production (failed reads count); the file is a quotation file (404 on every
production file path, served by the offers routes to him and to who sees order prices); another supplier, a draft order and an unscoped
member get 404."""
from __future__ import annotations

import json

import pytest

from test_production_category_scope import ADMIN, C, D, ENG, OEM, P, SUP, SUP2, env as _scope_env  # noqa: F401

ADMIN_P = f"/api/admin/production/{D}/{C}"
MAILS: list = []
ANSWER = {"quote_date": "2026-12-16", "currency": "CNY", "valid_until": "2099-01-31", "lines": [
    {"line_no": 1, "description": "HS-01 Housing 6061", "part_id": "pt_cnc1", "match_basis": "part_number",
     "breaks": [{"qty": 10, "unit_price": 31.5}, {"qty": 100, "unit_price": 25}], "lead_time_days": 20},
    {"line_no": 2, "description": "Bearing 6002 2RS", "part_id": "pt_mag", "match_basis": "name", "breaks": [{"qty": 20, "unit_price": 4.2}]},
    {"line_no": 3, "description": "Freight", "part_id": None, "match_basis": "none", "breaks": []},
]}
CALLS: list = []


@pytest.fixture()
def env(_scope_env, tmp_path, monkeypatch):
    from motor_ai_sim import auth_email
    from motor_ai_sim.directory import service
    from motor_ai_sim.production import invoice, order_quotes
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    MAILS.clear()
    CALLS.clear()
    monkeypatch.setattr(order_quotes, "SEND", lambda msg: MAILS.append(msg) or "sent")

    def fake_post(payload, timeout):
        CALLS.append(payload)
        return {"content": [{"type": "text", "text": json.dumps(ANSWER)}]}
    monkeypatch.setattr(invoice, "_post", fake_post)
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "roles": ["supplier"]})
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]}).status_code == 200
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": "pt_cnc1"}, {"part_id": "pt_mag"}]})
    oid = r.json()["order"]["id"]
    assert client.post(P + f"/orders/{oid}/ordered", headers=h[ADMIN], json={}).status_code == 200
    return client, h, a, oid


def _upload(client, h, oid, who=SUP, name="quote.pdf", data=b"%PDF-1.4 quotation"):
    return client.post(P + f"/offers/orders/{oid}/quotation", headers=h[who], files={"file": (name, data, "application/pdf")})


def _line(client, h, oid, pid):
    return next(ln for ln in client.get(P + f"/orders/{oid}", headers=h[ADMIN]).json()["lines"] if ln["part_id"] == pid)


def test_the_proposal_saves_nothing_by_itself(env):
    from motor_ai_sim.production import offers
    client, h, _a, oid = env
    r = _upload(client, h, oid)
    assert r.status_code == 200, r.text
    imp = r.json()
    lines = {x["part_id"]: x for x in imp["lines"]}
    assert imp["status"] == "ready" and set(lines) == {"pt_cnc1", "pt_mag"} and imp["unmatched"] == ["Freight"]
    assert lines["pt_cnc1"]["flags"] == [] and lines["pt_cnc1"]["values"]["breaks"] == [{"qty": 10, "unit_price": 31.5}, {"qty": 100, "unit_price": 25.0}]
    assert lines["pt_cnc1"]["values"]["currency"] == "CNY" and lines["pt_cnc1"]["values"]["lead_time_days"] == 20
    assert lines["pt_mag"]["flags"] == ["review"]                                             # matched by name only
    assert offers.mine(D, C, offers.supplier_key(SUP)) == [] and _line(client, h, oid, "pt_cnc1")["price"] is None and MAILS == []
    # the model saw only this order's lines, never a price of ours
    sent = json.dumps(CALLS[0]["messages"][0]["content"][0])
    assert "pt_cnc1" in sent and "pt_cnc2" not in sent and "12.5" not in sent
    assert client.get(P + f"/offers/orders/{oid}/quotation", headers=h[SUP]).json()["import"]["id"] == imp["id"]


def test_save_writes_his_quotes_and_save_and_submit_puts_them_in_the_order(env, monkeypatch):
    client, h, _a, oid = env
    monkeypatch.setenv("MOTRES_DAILY_ONE_LETTER", "off")
    imp = _upload(client, h, oid).json()
    vals = {x["part_id"]: x["values"] for x in imp["lines"]}
    r = client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_cnc1": vals["pt_cnc1"]}})
    assert r.status_code == 200 and r.json()["saved"] == ["pt_cnc1"]
    assert _line(client, h, oid, "pt_cnc1")["price"] is None and MAILS == []                # a draft: nothing in the order
    mine = next(o for o in r.json()["orders"] if o["id"] == oid)
    assert mine["pending"] == 1
    edited = {**vals["pt_mag"], "breaks": [{"qty": 10, "unit_price": 4.0}]}                # his correction: the break the order needs
    r = client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_mag": edited}, "submit": True})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["pt_cnc1", "pt_mag"] and len(MAILS) == 1
    assert _line(client, h, oid, "pt_cnc1")["price"]["unit_price"] == 31.5 and _line(client, h, oid, "pt_mag")["price"]["unit_price"] == 4.0
    bad = {**vals["pt_cnc1"], "currency": "GBP"}
    assert client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_cnc1": bad}}).status_code == 422
    assert client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_cnc2": vals["pt_cnc1"]}}).status_code == 422


def test_save_and_submit_queues_the_original_price_audience_by_default(env, monkeypatch, tmp_path):
    from motor_ai_sim.digest import notices
    from motor_ai_sim.production import order_quotes, store
    monkeypatch.delenv("MOTRES_DAILY_ONE_LETTER", raising=False)
    monkeypatch.setenv("MOTRES_DIGEST_ROOT", str(tmp_path / "digests"))
    sent = []
    monkeypatch.setattr(order_quotes, "SEND", lambda *a, **k: sent.append((a, k)) or "sent")
    client, h, _a, oid = env
    imp = _upload(client, h, oid).json()
    vals = {x["part_id"]: x["values"] for x in imp["lines"]}
    r = client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP], json={"lines": {"pt_cnc1": vals["pt_cnc1"], "pt_mag": vals["pt_mag"]}, "submit": True})
    assert r.status_code == 200, r.text
    expected = set(order_quotes.recipients(store.load_file(D, C, "production.json")))
    rows = notices.pending()
    assert expected and len(rows) == len(expected)
    assert {row["email"] for row in rows} == expected
    assert all(row["kind"] == "price-change" and row["valid"]["order_id"] == oid for row in rows)
    assert all(row["status"] == "pending" for row in rows)
    assert MAILS == [] and sent == []


def test_reads_are_capped_and_a_failed_read_counts(env, monkeypatch):
    from motor_ai_sim.production import invoice, quote_import as QI
    client, h, _a, oid = env
    monkeypatch.setattr(invoice, "_post", lambda payload, timeout: {"content": [{"type": "text", "text": "not json"}]})
    r = _upload(client, h, oid)
    assert r.status_code == 200 and r.json()["status"] == "failed" and r.json()["error"] == "bad_answer"
    for _ in range(QI.MAX_READS_PER_ORDER_PER_DAY - 1):
        assert _upload(client, h, oid).status_code == 200
    assert _upload(client, h, oid).status_code == 429


def test_a_file_the_reader_cannot_take(env):
    client, h, _a, oid = env
    r = _upload(client, h, oid, name="quote.docx", data=b"PK\x03\x04 not a pdf")
    assert r.status_code in (200, 415)
    if r.status_code == 200:
        assert r.json()["status"] == "failed" and r.json()["error"] == "unsupported_type"


def test_who_reaches_the_import_and_its_file(env):
    from motor_ai_sim.production import quote_import as QI
    client, h, _a, oid = env
    imp = _upload(client, h, oid).json()
    fid = QI.get(D, C, imp["id"])["file_id"]
    assert client.get(P + f"/offers/orders/{oid}/quotation/{imp['id']}/file", headers=h[SUP]).content == b"%PDF-1.4 quotation"
    for who in (OEM, ENG, SUP):                                                            # never a production file
        assert client.get(P + "/files/" + fid, headers=h[who]).status_code == 404
    assert _upload(client, h, oid, who=SUP2).status_code == 404
    assert client.get(P + f"/offers/orders/{oid}/quotation", headers=h[SUP2]).status_code == 404      # not his company's order
    assert client.post(P + f"/offers/orders/{oid}/quotation/{imp['id']}/accept", headers=h[SUP2], json={"lines": {}}).status_code == 404
    assert _upload(client, h, oid, who=OEM).status_code == 404
    # our side
    ours = client.get(P + f"/orders/{oid}/quotations", headers=h[ADMIN]).json()["imports"]
    assert ours[0]["id"] == imp["id"] and ours[0]["supplier"] == SUP
    assert client.get(P + f"/orders/{oid}/quotations/{imp['id']}/file", headers=h[ADMIN]).content == b"%PDF-1.4 quotation"
    assert client.get(P + f"/orders/{oid}/quotations", headers=h[SUP]).status_code == 404
    assert client.get(P + f"/orders/{oid}/quotations", headers=h[OEM]).status_code == 404


def test_a_draft_order_is_not_his_to_import(env):
    client, h, a, _oid = env
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": "pt_cnc2"}]})
    draft = r.json()["order"]["id"]
    assert _upload(client, h, draft).status_code == 404


def test_one_supplier_cannot_use_up_the_production_reads(env, monkeypatch):
    from motor_ai_sim.production import quote_import as QI
    client, h, a, oid = env
    monkeypatch.setattr(QI, "MAX_READS_PER_SUPPLIER_PER_DAY", 2)
    r = client.post(P + "/order", headers=h[ADMIN], json={"supplier_id": a["id"], "items": [{"part_id": "pt_cnc2"}]})
    other = r.json()["order"]["id"]
    assert client.post(P + f"/orders/{other}/ordered", headers=h[ADMIN], json={}).status_code == 200
    assert _upload(client, h, oid).status_code == 200 and _upload(client, h, other).status_code == 200
    r = _upload(client, h, oid)
    assert r.status_code == 429 and "company" in r.json()["detail"]["message"]


def test_a_workbook_is_named_as_a_quotation_and_may_declare_no_document_type(env):
    import io
    import zipfile
    from openpyxl import Workbook
    from motor_ai_sim.production import invoice
    client, h, _a, oid = env
    wb = Workbook()
    wb.active.append(["HS-01", "Housing", 10, 31.5])
    buf = io.BytesIO()
    wb.save(buf)
    block = invoice.file_content(buf.getvalue(), "quote.xlsx", "QUOTATION")
    assert block["text"].startswith("QUOTATION (workbook cells):") and "Housing" in block["text"]
    assert invoice.file_content(buf.getvalue(), "inv.xlsx")["text"].startswith("INVOICE (workbook cells):")      # the invoice reader as before
    r = client.post(P + f"/offers/orders/{oid}/quotation", headers=h[SUP], files={"file": ("quote.xlsx", buf.getvalue(), "application/vnd.ms-excel")})
    assert r.status_code == 200 and r.json()["status"] == "ready"
    assert "QUOTATION (workbook cells)" in json.dumps(CALLS[-1]["messages"][0]["content"][1])
    # a part with a document type (an entity bomb or an external entity would need one) is refused before parsing
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w") as z:
        z.writestr("xl/sharedStrings.xml", '<?xml version="1.0"?><!DOCTYPE sst [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
                                            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>&b;</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>')
    with pytest.raises(invoice.InvoiceError) as e:
        invoice.xlsx_to_text(bomb.getvalue())
    assert e.value.code == "unreadable"


def test_the_workbook_reader_reads_shared_strings_and_inline_cells():
    """Review of #1185 found ``iter("{*}row")`` matched nothing: every workbook (invoices too) was read as empty sheets."""
    import io
    import zipfile
    from motor_ai_sim.production import invoice
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", '<sst %s><si><t>Housing</t></si><si><r><t>Bear</t></r><r><t>ing</t></r></si></sst>' % ns)
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet %s><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>31.5</v></c>'
                                                '<c r="C1" t="inlineStr"><is><t>CNY</t></is></c></row><row r="2"><c r="A2" t="s"><v>1</v></c></row>'
                                                '</sheetData></worksheet>' % ns)
    text = invoice.xlsx_to_text(buf.getvalue())
    assert "Housing\t31.5\tCNY" in text and "Bearing" in text


def test_a_price_printed_without_a_quantity_is_the_price_for_the_quantity_of_the_order_line():
    """The reader is told so; the line used to come out empty.  Among several prices one without a quantity cannot be placed: the line is marked for his check."""
    from motor_ai_sim.production import quote_import as Q
    cat = [{"part_id": "pt_a", "qty": 20}, {"part_id": "pt_b", "qty": 5}]
    answer = {"currency": "CNY", "lines": [
        {"description": "A", "part_id": "pt_a", "match_basis": "part_number", "breaks": [{"qty": None, "unit_price": 4.2}]},
        {"description": "B", "part_id": "pt_b", "match_basis": "part_number", "breaks": [{"unit_price": 9}, {"qty": 100, "unit_price": 7}]}]}
    got = {x["part_id"]: x for x in Q.parse_answer(json.dumps(answer), cat)["lines"]}
    assert got["pt_a"]["values"]["breaks"] == [{"qty": 20, "unit_price": 4.2}] and got["pt_a"]["flags"] == []
    assert got["pt_b"]["values"]["breaks"] == [{"qty": 100, "unit_price": 7.0}] and got["pt_b"]["flags"] == ["review"]
