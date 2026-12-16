"""The assistant's invoice step: safe lines written through confirm, doubtful ones asked, undo in one command, same right as the screen."""
from __future__ import annotations

import pytest

from motor_ai_sim.production import invoice, store
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_invoice import URL, answer, env, upload  # noqa: F401


def _lines(ids, **over):
    base = [{"line_no": 1, "description": "Stator core SPEC-00", "part_id": ids[0], "match_basis": "part_number", "qty": 20,
             "unit_price": 7.5, "currency": "CNY", "lead_time_days": 21},
            {"line_no": 2, "description": "Magnet SPEC-01", "part_id": ids[1], "match_basis": "name", "qty": 20, "unit_price": 1.25, "currency": "CNY",
             "lead_time_days": 30},
            {"line_no": 3, "description": "Shaft SPEC-02", "part_id": ids[2], "match_basis": "part_number", "qty": 20, "unit_price": 2.0, "currency": "CNY",
             "lead_time_days": 7},
            {"line_no": 4, "description": "Something else", "part_id": None, "qty": 1, "unit_price": 3.0, "currency": "CNY"}]
    return base


def _assist(env, monkeypatch, lines, headers=None):
    monkeypatch.setattr(invoice, "_post", lambda payload, timeout: answer(lines))
    doc = upload(env).json()
    return env["client"].post(f"{URL}/invoices/{doc['id']}/assist", headers=headers or env["engineer"])


def _cost(part):
    rows = (store.load_file(DIE, CONFIG, "costs.json") or {}).get("rows", [])
    return next((r for r in rows if r.get("part_id") == part), None)


def test_safe_lines_are_written_and_doubtful_ones_are_asked(env, monkeypatch):
    ids = env["ids"]
    r = _assist(env, monkeypatch, _lines(ids))
    assert r.status_code == 200, r.text
    rep = r.json()
    assert sorted(a["part_id"] for a in rep["applied"]) == [ids[0], ids[2]]
    assert [q["part_id"] for q in rep["questions"]] == [ids[1]] and rep["questions"][0]["reason"] == "review"
    assert rep["questions"][0]["match"] == "name" and rep["questions"][0]["part"]["name"] == "Magnet" and rep["questions"][0]["source_text"]
    assert len(rep["unmatched"]) == 1 and rep["payment_date_stored"] is False
    assert _cost(ids[0])["unit_price"] == 15.0 and _cost(ids[0])["price_source"]["kind"] == "invoice"        # 7.5 x 2 per motor
    assert _cost(ids[1]) is None                                                                            # asked, not written
    proc = {r["part_id"]: r for r in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}
    assert proc[ids[0]]["lead_time_days"] == 21 and proc[ids[0]]["ordered_on"] == "2026-11-20" and ids[1] not in proc


def test_a_price_jump_and_a_currency_change_are_asked_not_written(env, monkeypatch):
    ids = env["ids"]                                                         # ids[0] holds 5.0 CNY per motor = 2.5 per piece
    lines = _lines(ids)[:1]
    lines[0]["unit_price"] = 30.0
    rep = _assist(env, monkeypatch, lines).json()
    assert rep["applied"] == [] and rep["questions"][0]["reason"] == "price_jump" and rep["questions"][0]["old_piece_price"] == 2.5
    assert _cost(ids[0])["unit_price"] == 5.0
    lines[0].update(unit_price=2.6, currency="USD")
    rep = _assist(env, monkeypatch, lines).json()
    assert rep["questions"][0]["reason"] == "currency_differs" and _cost(ids[0])["currency"] == "CNY"


def test_the_same_right_as_the_screen(env, monkeypatch):
    r = _assist(env, monkeypatch, _lines(env["ids"]), headers=env["oem_nda"])
    assert r.status_code == 403 and r.json()["detail"]["code"] == "order_right_required"
    assert _cost(env["ids"][2]) is None


def test_undo_gives_the_old_values_back_and_leaves_an_edited_row(env, monkeypatch):
    ids = env["ids"]
    rep = _assist(env, monkeypatch, _lines(ids)).json()
    c = env["client"]
    rows = store.load_file(DIE, CONFIG, "costs.json")
    for r in rows["rows"]:                                                   # somebody types over the shaft price after the invoice
        if r["part_id"] == ids[2]:
            r["unit_price"] = 99.0
    store.save_file(DIE, CONFIG, "costs.json", rows)
    u = c.post(f"{URL}/invoices/{rep['proposal_id']}/undo", headers=env["engineer"])
    assert u.status_code == 200, u.text
    out = u.json()
    assert {x["part_id"] for x in out["restored"] if x["what"] == "price"} == {ids[0]}
    assert [s["part_id"] for s in out["skipped"] if s["what"] == "price"] == [ids[2]]
    assert _cost(ids[0])["unit_price"] == 5.0 and "price_source" not in _cost(ids[0]) and _cost(ids[2])["unit_price"] == 99.0
    proc = {r["part_id"]: r for r in store.load_file(DIE, CONFIG, "procurement.json")["rows"]}
    assert proc[ids[0]]["lead_time_days"] == 3 and not proc[ids[0]].get("ordered_on")
    assert c.post(f"{URL}/invoices/{rep['proposal_id']}/undo", headers=env["oem_nda"]).status_code == 403
    again = c.post(f"{URL}/invoices/{rep['proposal_id']}/undo", headers=env["engineer"]).json()
    assert again["restored"] == []


def test_a_doubtful_line_is_applied_by_the_person_with_the_existing_confirm(env, monkeypatch):
    ids = env["ids"]
    rep = _assist(env, monkeypatch, _lines(ids)).json()
    q = rep["questions"][0]
    r = env["client"].post(f"{URL}/invoices/{rep['proposal_id']}/confirm", headers=env["engineer"], json={"lines": [{"line_id": q["line_id"]}]})
    assert r.status_code == 200, r.text
    assert _cost(ids[1])["unit_price"] == 2.5
    assert env["client"].post(f"{URL}/invoices/{rep['proposal_id']}/undo", headers=env["engineer"]).json()["restored"]
    assert _cost(ids[1])["unit_price"] is None
