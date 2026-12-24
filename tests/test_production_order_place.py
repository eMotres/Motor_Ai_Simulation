"""Placing an order tells the supplier in the same confirmation (owner 2026-12-16): the mail and a message in the order's own thread.

Pinned, on the synthetic production of ``test_production_category_scope`` with a Directory company "Alpha" linked to the CNC supplier SUP:

* the preview shows the mail as Send would send it, the message (EN + ZH, every line, no price) and who of the supplier reads it; nothing
  changes or leaves on a preview;
* ONE place step moves the draft to ordered, posts the message in a new order thread and sends the mail; without ``mail.send`` it places and
  posts only; a stale digest, an agent account and a mail that cannot go are refused BEFORE anything changes; a mail failing at the server
  leaves the order placed and the message posted;
* ``POST …/ordered`` alone stays silent (no thread, no mail);
* the order thread is read by our side and by the supplier's members only: SUP sees and answers it, SUP2 (no company) and an unscoped factory
  member of another company do not, a project viewer never; it is never the General thread and is never opened to the customer; an
  attachment in it is SUP's file; its unread messages count only for who may read it; the digest line of its messages is for our side;
* an assembly line of his order can be priced by him (review of #1181), and our side lists that quote.
Synthetic data only."""
from __future__ import annotations

import json

import pytest

from test_production_category_scope import ADMIN, C, D, ENG, F, OEM, P, SUP, SUP2, env as _scope_env  # noqa: F401

ADMIN_P = f"/api/admin/production/{D}/{C}"
SENT: list = []


def _line(pid: str, pos: int, name: str, qty: int) -> dict:
    return {"part_id": pid, "position": pos, "name": {"en": name, "zh": name}, "category": "cnc", "material": {"en": "", "zh": ""},
            "spec": {"en": "", "zh": ""}, "coating": {"en": "", "zh": ""}, "revision": "A", "qty": qty, "qty_per_motor": 1, "files": {}}


@pytest.fixture()
def env(_scope_env, tmp_path, monkeypatch):
    from motor_ai_sim import auth_email
    from motor_ai_sim.directory import service
    from motor_ai_sim.production import order_send, store
    monkeypatch.setenv("MOTRES_DIRECTORY_ROOT", str(tmp_path / "directory"))
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    SENT.clear()
    monkeypatch.setattr(order_send, "SEND", lambda msg: SENT.append(msg) or "sent")
    client, h = _scope_env
    a = service.create_company({"legal_name": "Alpha Machining Ltd", "country": "CN", "notes": "Contact: Wang, sales@alpha.example.com"})
    b = service.create_company({"legal_name": "Beta Works Ltd", "country": "CN"})
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": SUP, "role": "oem", "company_id": a["id"]}).status_code == 200
    assert client.post(ADMIN_P + "/members", headers=h[ADMIN], json={"email": OEM, "role": "oem", "company_id": b["id"]}).status_code == 200
    store.save_file(D, C, "parts.json", {"parts": store.load_file(D, C, "parts.json")["parts"] + [
        {"id": "pt_asm", "name": {"en": "Rotor assembly", "zh": "转子组件"}, "kind": "assembly", "category": "cnc"}]})
    store.save_file(D, C, "orders.json", {"orders": [
        {"id": "or_1", "number": "PO-2026-001", "status": "draft", "supplier": {"id": a["id"], "name": "Alpha Machining Ltd"}, "motors": 10,
         "notes": "internal: margin is thin", "supplier_note": "anodise grey", "created_by": ENG, "created_at": "2026-12-16T08:00:00Z", "history": [],
         "lines": [_line("pt_cnc1", 1, "Housing", 10), _line("pt_mag", 2, "Bearing 6002", 20), _line("pt_asm", 3, "Rotor assembly", 10)]},
    ]})
    store.save_file(D, C, "order_prices.json", {"orders": {"or_1": {"pt_cnc1": {"unit_price": 77.7, "currency": "CNY"}}}})
    return client, h, a, b


def _preview(client, h):
    r = client.get(P + "/orders/or_1/place/preview", headers=h[ADMIN])
    assert r.status_code == 200, r.text
    return r.json()


def _place(client, h, pv, send=True, **mail):
    m = {"send": send, "cc": [], "subject": pv["mail"]["subject"], "body": pv["mail"]["body"], **mail} if send else {"send": False}
    return client.post(P + "/orders/or_1/place", headers=h[ADMIN], json={"digest": pv["digest"], "ordered_on": "2026-12-16", "mail": m})


def _order_thread():
    from motor_ai_sim.production import store
    return next((t for t in store.load_file(D, C, "threads.json")["threads"] if t.get("order_id") == "or_1"), None)


def test_preview_changes_nothing_and_shows_both_texts(env):
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    pv = _preview(client, h)
    assert pv["can_place"] is True and pv["readers"] == [SUP] and pv["readers_missing"] is False
    assert pv["mail"]["to"] == "sales@alpha.example.com" and pv["mail"]["can_send"] is True
    msg = pv["message"]["mail"]
    assert "sent to you by e-mail" in msg["en"] and "电子邮件发送给您" in msg["zh"]
    assert "e-mail" not in pv["message"]["no_mail"]["en"] and "电子邮件" not in pv["message"]["no_mail"]["zh"]
    assert "PO-2026-001" in msg["en"] and "Bearing 6002" in msg["en"] and "Rotor assembly" in msg["en"] and "anodise grey" in msg["en"]
    assert "PO-2026-001" in msg["zh"] and "清单" in msg["zh"]
    assert "77.7" not in json.dumps(pv) and "margin" not in json.dumps(msg)
    assert store.load_file(D, C, "orders.json")["orders"][0]["status"] == "draft" and _order_thread() is None and SENT == []


def test_one_step_places_posts_and_mails(env):
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    r = _place(client, h, _preview(client, h))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["order"]["status"] == "ordered" and out["mail"]["result"] == "sent" and out["message"]["new_thread"] is True
    assert len(SENT) == 1 and SENT[0]["To"] == "sales@alpha.example.com"
    th = _order_thread()
    assert th["supplier_company"] == _a["id"] and th["order_number"] == "PO-2026-001" and th["part_id"] is None
    assert len(th["messages"]) == 1 and "Bearing 6002" in th["messages"][0]["text"]["en"]
    assert "sent to you by e-mail" in th["messages"][0]["text"]["en"] and out["message"]["mailed_text"] is True
    audit = [json.loads(x) for x in store.audit_path(D, C).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert {(e["action"], e["entity"]) for e in audit} >= {("update", "order"), ("create", "thread_message"), ("send", "order_mail")}
    # a second place is refused (no longer a draft), nothing more is sent
    assert _place(client, h, _preview(client, h)).status_code == 409 and len(SENT) == 1


def test_without_the_mail_and_refusals_before_anything_changes(env, monkeypatch):
    from motor_ai_sim import users as U
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    pv = _preview(client, h)
    # a stale preview: the order changed since
    store.mutate_file(D, C, "orders.json", lambda d: d["orders"][0]["lines"][0].update(qty=11))
    assert _place(client, h, pv).json()["detail"]["code"] == "stale_preview"
    # an agent account
    monkeypatch.setattr(U, "is_agent", lambda email: email == ADMIN)
    pv = _preview(client, h)
    assert pv["can_place"] is False and "agent" in pv["disabled"]
    assert _place(client, h, pv).status_code in (403, 409)
    monkeypatch.setattr(U, "is_agent", lambda email: False)
    # a mail that cannot go: no address anywhere
    from motor_ai_sim.directory import service
    service.update_company(_a["id"], {"notes": "", "email": ""})
    pv = _preview(client, h)
    assert pv["mail"]["to"] is None
    assert _place(client, h, pv, send=True).json()["detail"]["code"] == "no_recipient"
    assert store.load_file(D, C, "orders.json")["orders"][0]["status"] == "draft" and _order_thread() is None and SENT == []
    # place and post without the mail
    r = _place(client, h, pv, send=False)
    assert r.status_code == 200 and r.json()["mail"]["result"] == "skipped" and SENT == [] and _order_thread() is not None
    assert "e-mail" not in _order_thread()["messages"][0]["text"]["en"]                    # no false statement: nothing was mailed


def test_a_failing_mail_leaves_the_order_placed_and_the_message_posted(env, monkeypatch):
    from motor_ai_sim.production import order_send
    client, h, _a, _b = env
    monkeypatch.setattr(order_send, "SEND", lambda msg: "failed")
    r = _place(client, h, _preview(client, h))
    assert r.status_code == 200 and r.json()["mail"]["result"] == "failed" and r.json()["order"]["status"] == "ordered" and _order_thread()
    assert "e-mail" not in _order_thread()["messages"][0]["text"]["en"] and r.json()["message"]["mailed_text"] is False


def test_the_plain_ordered_step_stays_silent(env):
    client, h, _a, _b = env
    assert client.post(P + "/orders/or_1/ordered", headers=h[ADMIN], json={"ordered_on": "2026-12-16"}).status_code == 200
    assert _order_thread() is None and SENT == []


def test_who_reads_the_order_thread(env):
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    tid = _order_thread()["id"]
    ids = lambda who: {t["id"] for t in client.get(P + "/threads", headers=h[who]).json()["threads"]}        # noqa: E731
    assert tid in ids(ADMIN) and tid in ids(ENG) and tid in ids(SUP)
    assert tid not in ids(SUP2) and tid not in ids(OEM)                    # no company / another company
    r = client.post(P + f"/threads/{tid}/messages", headers=h[SUP], json={"text": {"en": "confirmed, prices tomorrow"}})
    assert r.status_code == 200, r.text
    assert client.post(P + f"/threads/{tid}/messages", headers=h[SUP2], json={"text": {"en": "x"}}).status_code == 404
    assert client.post(P + f"/threads/{tid}/messages", headers=h[OEM], json={"text": {"en": "x"}}).status_code == 404
    assert client.post(P + f"/threads/{tid}/read", headers=h[OEM], json={}).status_code == 404
    # never General, never opened to the customer
    general = client.post(P + "/threads", headers=h[ENG], json={"part_id": None}).json()
    assert general["id"] != tid and not general.get("order_id")
    assert client.patch(P + f"/threads/{tid}", headers=h[ADMIN], json={"customer_visible": True}).status_code == 422
    # SUP's answer is unread for our side, not counted for the other factory member
    from motor_ai_sim.production import store, unread
    prod = store.load_file(D, C, "production.json")
    before = unread.counts_for(OEM, [prod], lambda rec: True, {"email": OEM, "role": "oem"}).get(f"{D}/{C}", 0)
    client.post(P + f"/threads/{tid}/messages", headers=h[ENG], json={"text": {"en": "thanks"}})
    assert unread.counts_for(OEM, [prod], lambda rec: True, {"email": OEM, "role": "oem"}).get(f"{D}/{C}", 0) == before
    assert unread.counts_for(SUP, [prod], lambda rec: True, {"email": SUP, "role": "oem"}).get(f"{D}/{C}", 0) >= 1


def test_an_attachment_in_the_order_thread_is_the_suppliers_file(env):
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    tid = _order_thread()["id"]
    r = client.post(P + f"/threads/{tid}/messages", headers=h[SUP], data={"text": json.dumps({"en": "my quotation"})},
                    files={"files": ("quote.pdf", b"%PDF-1.4 quotation", "application/pdf")})
    assert r.status_code == 200, r.text
    fid = r.json()["messages"][-1]["attachments"][0]["file_id"]
    assert client.get(P + "/files/" + fid, headers=h[SUP]).status_code == 200
    assert client.get(P + "/files/" + fid, headers=h[SUP2]).status_code == 404


def test_the_digest_line_of_an_order_thread_message_is_for_our_side(env):
    from motor_ai_sim.digest import collect
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    items = [i for i in collect.collect_production(store.load_file(D, C, "production.json"), 0, 4e9) if i.kind == "message"]
    assert items and all(collect.INTERNAL in i.requires for i in items)


def test_an_assembly_line_of_his_order_is_priced_by_him(env):
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    q = {"breaks": [{"qty": 10, "unit_price": 120.0}], "currency": "CNY", "valid_until": "2099-01-31"}
    assert client.put(P + "/offers/mine/pt_asm", headers=h[SUP], json=q).status_code == 200
    mine = {p["id"]: p for p in client.get(P + "/offers/mine", headers=h[SUP]).json()["parts"]}
    assert mine["pt_asm"]["from_order"] is True and mine["pt_asm"]["state"] == "quoted"
    assert next(o for o in client.get(P + "/offers/orders", headers=h[SUP]).json()["orders"])["lines"][2]["state"] == "quoted"
    assert "pt_asm" in {p["part_id"] for p in client.get(P + "/offers", headers=h[ADMIN]).json()["parts"]}


def test_an_order_thread_attachment_does_not_exist_for_an_unscoped_factory_member_of_another_company(env):
    """Review of #1182: the supplier answers in his order thread with his quotation or invoice; for the other factory member (no categories,
    another company) that file answers 404, is in no listing and in no zip; our side and the supplier read it."""
    import io
    import zipfile
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    tid = _order_thread()["id"]
    r = client.post(P + f"/threads/{tid}/messages", headers=h[SUP], data={"text": json.dumps({"en": "invoice attached"})},
                    files={"files": ("invoice.pdf", b"%PDF-1.4 invoice 99.50", "application/pdf")})
    assert r.status_code == 200, r.text
    fid = r.json()["messages"][-1]["attachments"][0]["file_id"]
    assert client.get(P + "/files/" + fid, headers=h[OEM]).status_code == 404
    assert client.get(P + "/files/" + fid, headers=h[ENG]).status_code == 200 and client.get(P + "/files/" + fid, headers=h[ADMIN]).status_code == 200
    assert client.get(P + "/files/" + fid, headers=h[SUP]).status_code == 200
    assert fid not in json.dumps(client.get(P + "/documents", headers=h[OEM]).json())
    assert fid not in json.dumps(client.get(P + "/threads", headers=h[OEM]).json())

    def zipped(who):
        z = client.get(P + "/documents.zip", headers=h[who])
        if z.status_code != 200:
            return b""
        zf = zipfile.ZipFile(io.BytesIO(z.content))
        return b"".join(zf.read(n) for n in zf.namelist())
    assert b"invoice 99.50" not in zipped(OEM)
    assert b"invoice 99.50" in zipped(ENG)
    assert b"invoice 99.50" in zipped(SUP)                                    # his own order thread's attachment is his (his_thread)


def test_other_thread_readers_follow_the_rule(env):
    from motor_ai_sim.production import checklist
    client, h, _a, _b = env
    _place(client, h, _preview(client, h))
    th = _order_thread()
    # translate / confirm on a message of an order thread he may not read: 404, the text unchanged
    ref = {"entity": "thread", "entity_id": th["id"], "message_id": th["messages"][0]["id"], "field": "text", "lang": "zh", "text": "x"}
    assert client.post(P + "/translate/confirm", headers=h[OEM], json=ref).status_code == 404
    assert client.post(P + "/translate/retry", headers=h[OEM], json=ref).status_code == 404
    assert _order_thread()["messages"][0]["text"]["zh"] != "x"
    # an order thread is no factory checklist item
    assert not [i for i in checklist.build(D, C)["items"] if th["id"] in json.dumps(i)]


def test_the_order_sheet_made_again_at_the_click_does_not_refuse_the_place_step(env, monkeypatch):
    """The workbook carries the time it was made, so the sheet of the preview and the sheet of the click differ in bytes; that is no change
    of the order (seen as a refused place step that came and went with the clock)."""
    from motor_ai_sim.production import order as O
    client, h, _a, _b = env
    real, calls = O.build_xlsx, []

    def stamped(*a, **k):
        calls.append(1)
        return real(*a, **k) + b"x" * len(calls)                      # another size every time it is made
    monkeypatch.setattr(O, "build_xlsx", stamped)
    pv = _preview(client, h)
    r = _place(client, h, pv)
    assert r.status_code == 200, r.text
    assert r.json()["order"]["status"] == "ordered" and len(calls) >= 2


def test_one_motor_is_singular(env):
    from motor_ai_sim.production import order as O, store
    client, h, _a, _b = env
    store.mutate_file(D, C, "orders.json", lambda d: d["orders"][0].update(motors=1))
    pv = _preview(client, h)
    assert "1 motor." in pv["message"]["mail"]["en"] and "1 motors" not in json.dumps(pv)
    assert pv["mail"]["subject"].endswith("1 motor")
    assert O.count_text(10)["en"] == "10 motors" and O.count_text(1, "controller")["en"] == "1 unit" and O.count_text(3)["zh"] == "3 台电机"


def test_a_drawing_replaced_after_the_preview_refuses_the_click_and_the_next_one_carries_the_new_drawing(env):
    from motor_ai_sim.production import store
    client, h, _a, _b = env
    pv = _preview(client, h)
    data = b"%PDF-1.4 the corrected housing"
    store.save_uploaded_file(D, C, "fileCncDrwNew00000", data)
    with store.revision_scope(D, C):                                                                         # what the publish of the next revision does
        store.mutate_file(D, C, "parts.json", lambda d: d["parts"][0].update(drawing_files=[{"file_id": "fileCncDrwNew00000", "name": "Housing_M1_drawing_revB.pdf", "kind": "pdf"}], revision="B"))
    r = _place(client, h, pv)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_preview" and SENT == []
    assert _place(client, h, _preview(client, h)).status_code == 200 and len(SENT) == 1
    import io
    import zipfile
    package = [a.get_content() for a in SENT[0].iter_attachments()][1]
    z = zipfile.ZipFile(io.BytesIO(package))
    assert data in [z.read(n) for n in z.namelist()]
    line = store.load_file(D, C, "orders.json")["orders"][0]["lines"][0]
    assert line["files"]["pdf"][0]["file_id"] == "fileCncDrwNew00000" and line["revision"] == "B"               # what was ordered is on record


def test_a_package_that_breaks_after_the_order_moved_still_answers_and_posts_the_message(env, monkeypatch):
    """The order is placed at that moment: the person gets the answer "placed, the mail did not go" and the supplier his message without the e-mail sentence, not an error page."""
    from motor_ai_sim.production import order as O, order_send
    client, h, _a, _b = env
    pv = _preview(client, h)

    def gone(*a, **k):
        raise O.OrderError("file_changed", "A file of this order changed or is gone since the order was made; make a new order.", status=409)
    monkeypatch.setattr(order_send, "send", gone)
    r = _place(client, h, pv)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["order"]["status"] == "ordered" and out["mail"]["result"] == "failed" and out["mail"]["code"] == "file_changed" and SENT == []
    th = _order_thread()
    assert len(th["messages"]) == 1 and "e-mail" not in th["messages"][0]["text"]["en"] and out["message"]["mailed_text"] is False


def test_what_somebody_saves_between_the_check_and_the_placing_is_not_placed_unseen(env, monkeypatch):
    from motor_ai_sim.production import order_place, store
    client, h, _a, _b = env
    pv = _preview(client, h)
    real = order_place.preview

    def preview_then_edit(*a, **k):                                         # the digest is checked on this answer; right after it another person saves
        out = real(*a, **k)
        store.mutate_file(D, C, "orders.json", lambda d: d["orders"][0]["lines"][0].update(qty=11, qty_edited=True))
        return out
    monkeypatch.setattr(order_place, "preview", preview_then_edit)
    r = _place(client, h, pv)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_preview" and SENT == [] and _order_thread() is None
    assert store.load_file(D, C, "orders.json")["orders"][0]["status"] == "draft"
