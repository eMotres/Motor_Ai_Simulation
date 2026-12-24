"""Send an order with its documents to the manufacturer by e-mail (owner 2026-12-04): the preview shows exactly what would go, Send is disabled with a reason,
the package is attached or (over the limit) linked, the send is recorded with the order, and nothing leaves a server without SMTP.  A fake mailer replaces SEND: no real
mail, generic addresses only."""
from __future__ import annotations

import hashlib
import json
import time

import pytest

from motor_ai_sim import auth_email
from motor_ai_sim.production import order_send as OS, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401

TO = "orders@maker.example"


class FakeMail:
    def __init__(self, result="sent"):
        self.msgs, self.result = [], result

    def __call__(self, msg):
        self.msgs.append(msg)
        return self.result


@pytest.fixture()
def smtp(monkeypatch):
    mail = FakeMail()
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    monkeypatch.setattr(OS, "SEND", mail)
    return mail


def _draft(env, ids=("pt_shaft", "pt_cover"), email=TO):
    from motor_ai_sim.directory import service
    if email:
        service.update_company(env["supplier"], {"email": email})
    r = order(env, list(ids))
    assert r.status_code == 200, r.text
    return r.json()["order"]["id"]


def _preview(env, oid, who="engineer"):
    return env["client"].get(f"{URL}/orders/{oid}/send/preview", headers=env[who])


def _send(env, oid, who="engineer", **body):
    return env["client"].post(f"{URL}/orders/{oid}/send", headers=env[who], json=body)


def test_the_preview_shows_what_would_go_and_sends_nothing(env, smtp):
    oid = _draft(env)
    p = _preview(env, oid).json()
    assert p["to"] == TO and p["can_send"] is True and p["disabled"] == []
    assert p["reply_to"] in p["cc"] and p["subject"].endswith("- 10 motors") and DIE in p["subject"] and CONFIG in p["subject"]
    assert [f["kind"] for f in p["files"]] == ["order_sheet", "package"] and all(f["bytes"] > 0 for f in p["files"])
    assert p["files"][1]["sha256"] and any(name.endswith(".pdf") for name in p["files"][1]["contains"])
    assert p["mode"] == "attachment" and p["prices"]["included"] is False and "No prices" in p["prices"]["line_en"] and p["prices"]["line_zh"]
    assert "Rotor shaft" in p["body"] and "转子轴" in p["body"] and p["previous_sends"] == []         # English and Chinese, the lines with quantities
    assert smtp.msgs == []                                                                           # a preview never sends


def test_send_needs_a_typed_address_when_the_record_has_none_and_is_disabled_without_smtp(env, monkeypatch):
    no_mail = _draft(env, email=None)
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    pv = _preview(env, no_mail).json()
    assert pv["to"] is None and pv["to_missing"] is True and pv["disabled"] == []                    # no address: the person types one in To (the dialog asks for it)
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: False)
    with_mail = _draft(env, ids=("pt_bolt",))
    assert _preview(env, with_mail).json()["disabled"] == ["not_configured"]
    mail = FakeMail()
    monkeypatch.setattr(OS, "SEND", mail)
    r = _send(env, with_mail)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "cannot_send" and mail.msgs == []      # no SMTP: nothing is handed to the mailer


def test_the_package_is_attached_under_the_limit_and_the_send_is_recorded_with_the_order(env, smtp):
    oid = _draft(env)
    r = _send(env, oid, cc=["boss@maker.example", "not an address"], subject="My subject", body="My own text")
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["result"] == "sent" and rec["mode"] == "attachment" and rec["to"] == TO and rec["subject"] == "My subject" and rec["body"] == "My own text"
    assert rec["cc"] == ["boss@maker.example"] and rec["sha256"] and rec["files"][0].endswith(".xlsx")
    msg = smtp.msgs[0]
    assert msg["To"] == TO and msg["Cc"] == "boss@maker.example" and msg["Reply-To"] == rec["by"] and msg["Subject"] == "My subject"
    names = [part_.get_filename() for part_ in msg.iter_attachments()]
    assert names[0].endswith(".xlsx") and names[1].endswith("_package.zip")
    zip_bytes = [part_ for part_ in msg.iter_attachments()][1].get_content()
    assert hashlib.sha256(zip_bytes).hexdigest() == rec["sha256"]                                       # the attachment is the package the record names
    o = next(x for x in store.load_file(DIE, CONFIG, "orders.json")["orders"] if x["id"] == oid)
    assert o["status"] == "draft" and o["sends"][0]["body"] == "My own text"                             # the state does not change by itself; the text is kept
    assert o["history"][-1]["status"] == "sent_to_supplier" and o["history"][-1]["to"] == TO and o["history"][-1]["result"] == "sent" and o["history"][-1]["sha256"] == rec["sha256"]


def test_sending_twice_asks_to_confirm_and_shows_the_previous_send(env, smtp):
    oid = _draft(env)
    assert _send(env, oid).status_code == 200
    again = _send(env, oid)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "already_sent" and len(smtp.msgs) == 1
    assert len(_preview(env, oid).json()["previous_sends"]) == 1
    assert _send(env, oid, confirm_resend=True).status_code == 200 and len(smtp.msgs) == 2


def test_over_the_limit_the_mail_carries_a_link_to_the_same_zip_that_expires_and_is_logged(env, smtp, monkeypatch):
    monkeypatch.setattr(OS, "ATTACH_MAX_BYTES", 100)
    oid = _draft(env)
    assert _preview(env, oid).json()["mode"] == "link"
    rec = _send(env, oid).json()
    assert rec["mode"] == "link" and rec["link_expires"]
    msg = smtp.msgs[0]
    assert [p_.get_filename() for p_ in msg.iter_attachments()] == [rec["files"][0]]                  # the order sheet only
    body = msg.get_body().get_content()
    token = body.split("/api/order-links/")[1].split()[0].strip()
    got = env["client"].get(f"/api/order-links/{token}")                                                # no login header
    assert got.status_code == 200 and hashlib.sha256(got.content).hexdigest() == rec["sha256"]
    meta_path = next(store.path_for(DIE, CONFIG).glob("order_links/*.json"))
    assert len(json.loads(meta_path.read_text())["downloads"]) == 1                                     # logged
    assert env["client"].get("/api/order-links/" + "x" * 43).status_code == 404
    meta = json.loads(meta_path.read_text())
    meta["expires"] = time.time() - 1
    meta_path.write_text(json.dumps(meta))
    assert env["client"].get(f"/api/order-links/{token}").status_code == 404                           # expired
    assert not list(store.path_for(DIE, CONFIG).glob("order_links/*.zip"))                              # and the copy is removed


def test_only_who_may_place_the_order_can_preview_or_send(env, smtp):
    oid = _draft(env)
    for who in ("oem_nda", "non_member"):
        assert _preview(env, oid, who).status_code in (403, 404)
        assert _send(env, oid, who).status_code in (403, 404)
    assert smtp.msgs == []


def test_a_failed_send_is_recorded_as_failed(env, monkeypatch):
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    monkeypatch.setattr(OS, "SEND", FakeMail(result="failed"))
    oid = _draft(env)
    rec = _send(env, oid).json()
    assert rec["result"] == "failed"
    assert _preview(env, oid).json()["previous_sends"] == []                                            # only a real send counts as sent
    assert _send(env, oid).status_code == 200                                                           # so a failed one may simply be repeated


def test_a_typed_address_sends_and_can_be_saved_to_the_supplier_record(env, smtp):
    from motor_ai_sim.directory import service
    oid = _draft(env, email=None)
    r = _send(env, oid)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_recipient" and smtp.msgs == []
    assert _send(env, oid, to="not an address").json()["detail"]["code"] == "bad_address"
    ok = _send(env, oid, to="Typed@Maker.example", save_address=True)
    assert ok.status_code == 200, ok.text
    rec = ok.json()
    assert rec["to"] == "typed@maker.example" and smtp.msgs[0]["To"] == "typed@maker.example" and rec["address_saved"] in (True, False)
    if rec["address_saved"]:
        assert service.get_company(env["supplier"])["email"] == "typed@maker.example"
    # a one-off address that is not saved leaves the record as it was
    oid2 = _draft(env, ids=("pt_bolt",), email="record@maker.example")
    r2 = _send(env, oid2, to="other@maker.example")
    assert r2.status_code == 200 and r2.json()["to"] == "other@maker.example" and r2.json()["address_saved"] is False
    assert service.get_company(env["supplier"])["email"] != "other@maker.example"


def test_the_default_text_has_a_greeting_and_a_signature_in_both_languages_and_only_the_supplier_note(env, smtp):
    from motor_ai_sim.directory import service
    service.update_company(env["supplier"], {"contact_person": "Ms Example"})
    oid = _draft(env)
    r = env["client"].patch(f"{URL}/orders/{oid}", headers=env["engineer"], json={"notes": "INTERNAL ONLY", "supplier_note": "Pack the plates flat."})
    assert r.status_code == 200, r.text
    p = _preview(env, oid).json()
    assert p["body"].startswith("Dear Ms Example,") and "Ms Example 您好：" in p["body"]                 # the name when the record has one, in both languages
    assert "Best regards" not in p["body"] and "confirm this order" not in p["body"]                  # the rest of the template is as it was: no extra sentence, no signature
    assert "Pack the plates flat." in p["body"] and "INTERNAL ONLY" not in p["body"]
    no_contact = _draft(env, ids=("pt_bolt",))
    service.update_company(env["supplier"], {"contact_person": ""})
    nb = _preview(env, no_contact).json()["body"]
    assert nb.startswith("Hello,") and "\n您好：" in nb and "Dear" not in nb
    from motor_ai_sim.production import order as O
    sheet = O.build_xlsx(O.get_order(DIE, CONFIG, oid))
    from openpyxl import load_workbook
    import io
    cells = [str(c.value) for row in load_workbook(io.BytesIO(sheet)).active.iter_rows() for c in row if c.value]
    assert "Pack the plates flat." in cells and "INTERNAL ONLY" not in cells


def test_a_manufacturer_added_without_an_address_never_gets_the_address_of_our_own_person(env, smtp):
    """The note of a company added from the order form names who of our side added it: that address is not the supplier's."""
    from motor_ai_sim.directory import service
    r = env["client"].post(f"{URL}/order/suppliers", headers=env["engineer"], json={"legal_name": "No Mail Machining Ltd", "country": "CN", "role": "supplier"})
    assert r.status_code == 200, r.text
    sid = r.json()["supplier"]["id"]
    assert "engineer@example.com" in service.get_company(sid)["notes"]                                  # who added it stays in the record
    oid = order(env, ["pt_shaft"], supplier=sid).json()["order"]["id"]
    p = _preview(env, oid).json()
    assert p["to"] is None and p["to_missing"] is True
    assert _send(env, oid).json()["detail"]["code"] == "no_recipient" and smtp.msgs == []
    # an older record without the e-mail field: the contact line of the note is still found
    service.update_company(sid, {"notes": "Added from the order of production A / B by us@ours.example. Contact: Ms Lin, sales@maker.example"})
    assert _preview(env, oid).json()["to"] == "sales@maker.example"


def new_drawing(pid="pt_shaft", file_id="f_pdf_shaft2", data=b"%PDF-1.4 the corrected drawing", per_motor=None):
    """The part gets a corrected drawing (revision C) and, when given, another quantity per motor, after the draft was made."""
    put_file(file_id, data)

    def part_now(d):
        for p in d["parts"]:
            if p["id"] == pid:
                p["drawing_files"], p["revision"] = [{"file_id": file_id, "kind": "pdf", "name": "%s new.pdf" % pid}], "C"

    def row_now(d):
        for r in d["rows"]:
            if r["part_id"] == pid and per_motor is not None:
                r["qty_per_motor"] = per_motor
    store.mutate_file(DIE, CONFIG, "parts.json", part_now)
    store.mutate_file(DIE, CONFIG, "bom.json", row_now)
    return data


def test_a_draft_is_sent_with_the_drawing_and_the_quantity_of_today(env, smtp):
    """What the mail carries is what the order's own downloads give: the current drawing, never the one recorded when the draft was made."""
    import io
    import zipfile
    from openpyxl import load_workbook
    from motor_ai_sim.directory import service
    oid = _draft(env, ids=("pt_shaft",))
    data = new_drawing(per_motor=3)
    pv = _preview(env, oid).json()
    assert any(n.endswith("_drawing_revC.pdf") for n in pv["files"][1]["contains"]) and "x 30" in pv["body"]
    assert _send(env, oid).status_code == 200
    sheet, package = [p_.get_content() for p_ in smtp.msgs[0].iter_attachments()]
    z = zipfile.ZipFile(io.BytesIO(package))
    assert [z.read(n) for n in z.namelist() if n.endswith(".pdf")] == [data]
    assert any(30 in [c.value for c in row] for row in load_workbook(io.BytesIO(sheet)).active.iter_rows())
    got = env["client"].get(f"{URL}/orders/{oid}/package.zip", headers=env["engineer"]).content
    assert hashlib.sha256(got).hexdigest() == hashlib.sha256(package).hexdigest()                            # the download and the mail: the same bytes
    line = next(x for x in store.load_file(DIE, CONFIG, "orders.json")["orders"] if x["id"] == oid)["lines"][0]
    assert line["qty"] == 30 and line["files"]["pdf"][0]["file_id"] == "f_pdf_shaft2" and line["revision"] == "C"
    assert [ln["qty"] for ln in service.get_company(env["supplier"])["documents"][-1]["lines"]] == [30]       # the PO draft in the Directory follows
