"""Order sheet and mail wording for a non-motor production (owner 2026-12-05: a controller order said "Motors 台数" / "10 motors"), the width of the sheet's first column, and
the link mode of the order mail with a REAL package above the relay limit, downloaded through the public route with the auth door CLOSED."""
from __future__ import annotations

import hashlib
import io
import os

import pytest
from openpyxl import load_workbook

from motor_ai_sim import auth, auth_email
from motor_ai_sim.production import order as O, order_send as OS, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_send import FakeMail, TO, _draft, _send  # noqa: F401


def _sheet(order_doc, product_type="motor"):
    return load_workbook(io.BytesIO(O.build_xlsx(order_doc, "T", product_type))).active


def _order_doc(env):
    oid = _draft(env)
    return O.get_order(DIE, CONFIG, oid)


def test_the_sheet_and_the_words_follow_the_product_kind_and_column_a_fits_its_labels(env):
    o = _order_doc(env)
    motor, ctrl = _sheet(o, "motor"), _sheet(o, "electronics")
    assert "Motors" in str(motor["E3"].value) or any("Motors" in str(c.value) for c in motor[3])
    flat = " ".join(str(c.value) for row in ctrl.iter_rows() for c in row if c.value)
    assert "Units 套数" in flat and "Per unit 每套" in flat and "Motors" not in flat and "Per motor" not in flat
    assert ctrl.column_dimensions["A"].width >= len("Manufacturer 制造商")                       # the label is not cut
    sub_motor, sub_ctrl = OS.default_subject(o, DIE, CONFIG), OS.default_subject(o, DIE, CONFIG, "electronics")
    assert sub_motor.endswith("motors") and sub_ctrl == "%s - %s / %s" % (o["number"], DIE, CONFIG)       # a count of motors only for a motor: nothing but PO + production otherwise
    body = OS.default_body(o, DIE, CONFIG, "me@x.example", "attachment", product_type="electronics")
    assert "motors" not in body and "台电机" not in body and " units" not in body
    assert "motors" in OS.default_body(o, DIE, CONFIG, "me@x.example", "attachment")


def test_the_mail_of_a_controller_production_says_units(env, monkeypatch):
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    monkeypatch.setattr(OS, "SEND", FakeMail())
    prod = store.load_file(DIE, CONFIG, "production.json")
    prod["product_type"] = "electronics"
    store.save_file(DIE, CONFIG, "production.json", prod)
    oid = _draft(env)
    p = env["client"].get(f"{URL}/orders/{oid}/send/preview", headers=env["engineer"]).json()
    assert p["subject"] == "%s - %s / %s" % (O.get_order(DIE, CONFIG, oid)["number"], DIE, CONFIG) and "motors" not in p["body"] and "units" not in p["body"]


def test_link_mode_with_a_real_package_over_the_relay_limit_downloads_through_the_closed_door(env, monkeypatch):
    monkeypatch.setattr(auth_email, "smtp_configured", lambda: True)
    monkeypatch.setattr(auth_email, "_relay", lambda: True)                                   # a server that sends through the EU relay: 1.3 MB per message
    mail = FakeMail()
    monkeypatch.setattr(OS, "SEND", mail)
    big = os.urandom(2 * 1024 * 1024)                                                         # incompressible: the zip stays above the limit
    put_file("f_pdf_shaft", b"%PDF-1.4 " + big)
    oid = _draft(env, ids=("pt_shaft",))
    assert env["client"].get(f"{URL}/orders/{oid}/send/preview", headers=env["engineer"]).json()["mode"] == "link"
    rec = _send(env, oid).json()
    assert rec["mode"] == "link" and rec["result"] == "sent"
    msg = mail.msgs[0]
    assert [a.get_filename() for a in msg.iter_attachments()] == [rec["files"][0]]            # only the small order sheet is attached
    token = msg.get_body().get_content().split("/api/order-links/")[1].split()[0].strip()
    monkeypatch.setenv("PUBLIC_EXHIBIT", "0")                                                  # the door closed, as on the internet-facing server
    monkeypatch.setattr(auth, "AUTH_ENFORCE", True)
    got = env["client"].get(f"/api/order-links/{token}")                                       # no credentials
    assert got.status_code == 200 and hashlib.sha256(got.content).hexdigest() == rec["sha256"] and len(got.content) > 1_300_000
    assert env["client"].get("/api/order-links/" + "z" * 43).status_code == 404
