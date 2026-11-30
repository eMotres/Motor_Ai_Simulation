"""A wrongly uploaded document is archived (reason, who, when), not deleted; an undone invoice proposal says so in the list."""
from __future__ import annotations

from motor_ai_sim.production import invoice
from tests.test_invoice_assist import _lines  # noqa: F401
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_invoice import URL, answer, env, upload  # noqa: F401


def _docs(env, headers=None, q=""):
    r = env["client"].get(f"{URL}/documents{q}", headers=headers or env["engineer"])
    assert r.status_code == 200, r.text
    return [d["id"] for d in r.json()["documents"]]


def test_archive_needs_a_reason_and_keeps_the_file_and_the_row(env):
    doc = upload(env).json()
    c = env["client"]
    assert c.post(f"{URL}/documents/{doc['id']}/archive", headers=env["engineer"], json={}).status_code == 422
    r = c.post(f"{URL}/documents/{doc['id']}/archive", headers=env["engineer"], json={"reason": "trial invoice"})
    assert r.status_code == 200, r.text
    assert r.json()["archived"] is True and r.json()["archive_reason"] == "trial invoice" and r.json()["archived_by"]
    assert _docs(env) == [] and _docs(env, q="?archived=1") == [doc["id"]]
    assert c.get(f"{URL}/files/{doc['file_id']}", headers=env["engineer"]).status_code == 200      # the file stays
    back = c.post(f"{URL}/documents/{doc['id']}/archive", headers=env["engineer"], json={"restore": True})
    assert back.status_code == 200 and _docs(env) == [doc["id"]]


def test_an_archived_invoice_cannot_be_read_and_the_right_is_the_invoice_right(env, monkeypatch):
    doc = upload(env).json()
    c = env["client"]
    assert c.post(f"{URL}/documents/{doc['id']}/archive", headers=env["oem_nda"], json={"reason": "no right"}).status_code == 403
    assert c.post(f"{URL}/documents/{doc['id']}/archive", headers=env["engineer"], json={"reason": "wrong file"}).status_code == 200
    assert c.post(f"{URL}/invoices/{doc['id']}/read", headers=env["engineer"]).status_code == 404
    assert c.post(f"{URL}/documents/nope/archive", headers=env["engineer"], json={"reason": "wrong file"}).status_code == 404


def test_the_proposal_list_shows_when_it_was_undone(env, monkeypatch):
    ids = env["ids"]
    monkeypatch.setattr(invoice, "_post", lambda payload, timeout: answer(_lines(ids)))
    doc = upload(env).json()
    c = env["client"]
    rep = c.post(f"{URL}/invoices/{doc['id']}/assist", headers=env["engineer"]).json()
    assert c.get(f"{URL}/invoices", headers=env["engineer"]).json()["proposals"][0]["undone_at"] is None
    assert c.post(f"{URL}/invoices/{rep['proposal_id']}/undo", headers=env["engineer"]).status_code == 200
    row = c.get(f"{URL}/invoices", headers=env["engineer"]).json()["proposals"][0]
    assert row["undone_at"] and row["undone_by"]
