"""Two people, two clicks or two server processes on one order (production/order.py ``one_at_a_time``, ``version_of``; order_send.py ``_claim``, ``digest``): an order is placed
once, an edit never lands in an order that was placed meanwhile, two receipts never exceed the ordered quantity, a save made on an old view is refused instead of undoing
somebody else's, and one mail goes to the supplier, with the quantities of the sheet attached to it.  Generic fixtures only; no real mail."""
from __future__ import annotations

import threading
import time

from motor_ai_sim.production import order as O, order_bom, order_flow as F, order_send as OS, store
from tests.test_production_access import ADMIN, ENGINEER
from tests.test_production_order import CONFIG, DIE, URL, env, order  # noqa: F401
from tests.test_production_order_send import _draft, _preview, _send, smtp  # noqa: F401
from tests.test_production_access import prod_env  # noqa: F401


def _meet(seconds: float = 1.5):
    """Both threads wait here for each other; alone, a thread goes on after ``seconds``."""
    barrier = threading.Barrier(2, timeout=seconds)

    def wait():
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
    return wait


def _both(*steps):
    out: list = []

    def run(step):
        try:
            step()
            out.append("done")
        except (O.OrderError, OS.SendError) as exc:
            out.append(exc.code)
    threads = [threading.Thread(target=run, args=(s,)) for s in steps]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return sorted(out)


def _row(part_id: str) -> dict:
    return next(r for r in store.load_file(DIE, CONFIG, "procurement.json")["rows"] if r["part_id"] == part_id)


def test_two_clicks_on_ordered_place_the_order_once(env, monkeypatch):
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]
    before = dict(_row("pt_shaft"))
    wait, real = _meet(), order_bom.received_total
    monkeypatch.setattr(order_bom, "received_total", lambda *a, **k: (wait(), real(*a, **k))[1])
    place = lambda who: lambda: O.mark_placed(DIE, CONFIG, oid, who, None)                      # noqa: E731
    assert _both(place(ENGINEER), place(ADMIN)) == ["already_placed", "done"]
    assert [h["status"] for h in O.get_order(DIE, CONFIG, oid)["history"]] == ["draft", "ordered"]
    F.revert_to_draft(DIE, CONFIG, oid, ENGINEER, "a mistake")                                  # and the undo still knows what was there before
    assert _row("pt_shaft") == before


def test_an_edit_never_lands_in_an_order_that_was_placed_meanwhile(env, monkeypatch):
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]
    real, clicks = O.build_lines, []

    def slow(*a, **k):                                                                         # the edit has checked "still a draft"; now somebody presses Ordered
        if not clicks:
            clicks.append(threading.Thread(target=O.mark_placed, args=(DIE, CONFIG, oid, ADMIN, None)))
            clicks[0].start()
            clicks[0].join(1.5)
        return real(*a, **k)
    monkeypatch.setattr(O, "build_lines", slow)
    F.update_order(DIE, CONFIG, oid, ENGINEER, {"motors": 30}, "", "bom.json", 10, None)
    clicks[0].join(30)
    o = O.get_order(DIE, CONFIG, oid)
    assert o["status"] == "ordered" and o["lines"][0]["qty"] == 60 and _row("pt_shaft")["qty_ordered"] == 60


def test_two_receipts_at_once_never_exceed_the_ordered_quantity(env, monkeypatch):
    oid = order(env, ["pt_shaft"]).json()["order"]["id"]
    O.mark_placed(DIE, CONFIG, oid, ENGINEER, None)
    wait, real = _meet(), F.received_here
    monkeypatch.setattr(F, "received_here", lambda *a, **k: (wait(), real(*a, **k))[1])
    take = lambda: F.receive(DIE, CONFIG, oid, ENGINEER, {"part_id": "pt_shaft", "qty": 20})    # noqa: E731
    assert _both(take, take) == ["done", "over_received"]
    assert real(DIE, CONFIG, O.get_order(DIE, CONFIG, oid)) == {"pt_shaft": 20.0}


def test_a_save_made_on_an_old_view_is_refused_instead_of_undoing_somebody_elses(env):
    c, h, oid = env["client"], env["engineer"], order(env, ["pt_shaft", "pt_cover"]).json()["order"]["id"]
    url = f"{URL}/orders/{oid}"
    hers = c.get(url, headers=h).json()
    his = c.get(url, headers=env["admin"]).json()
    assert hers.get("version") == his.get("version")
    items = lambda qty: [{"part_id": "pt_shaft", "spares": 0, "qty": qty}, {"part_id": "pt_cover", "spares": 0}]      # noqa: E731
    saved = c.patch(url, headers=h, json={"items": items(25), "version": hers.get("version")})
    assert saved.status_code == 200 and saved.json()["lines"][0]["qty"] == 25
    late = c.patch(url, headers=env["admin"], json={"items": items(21), "version": his.get("version")})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "changed_meanwhile"
    now = c.get(url, headers=h).json()
    assert now["lines"][0]["qty"] == 25 and now["version"] == saved.json()["version"]
    assert c.patch(url, headers=env["admin"], json={"items": items(21), "version": now["version"]}).status_code == 200
    assert c.patch(url, headers=h, json={"items": items(22)}).status_code == 200                # a caller that names no version saves as before


def test_one_order_is_sent_by_one_person_at_a_time(env, smtp, monkeypatch):
    oid = _draft(env)
    production = store.load_file(DIE, CONFIG, "production.json")
    wait = _meet()

    def slow(msg):
        smtp.msgs.append(msg)
        wait()
        return "sent"
    monkeypatch.setattr(OS, "SEND", slow)
    send = lambda who: lambda: OS.send(DIE, CONFIG, O.get_order(DIE, CONFIG, oid), {"email": who}, production, cc=[], subject="", body="")      # noqa: E731
    out = _both(send(ENGINEER), send(ADMIN))
    assert len(smtp.msgs) == 1 and out[0] in ("already_sent", "done") and "done" in out and out != ["done", "done"]
    stored = O.get_order(DIE, CONFIG, oid)
    assert len(stored["sends"]) == 1 and "sending" not in stored


def test_a_mail_that_failed_or_never_came_back_does_not_block_the_next_one(env, smtp, monkeypatch):
    oid = _draft(env)

    def broken(msg):
        raise RuntimeError("the mail server hung up")
    monkeypatch.setattr(OS, "SEND", broken)
    try:
        OS.send(DIE, CONFIG, O.get_order(DIE, CONFIG, oid), {"email": ENGINEER}, store.load_file(DIE, CONFIG, "production.json"), cc=[], subject="", body="")
    except RuntimeError:
        pass
    monkeypatch.setattr(OS, "SEND", smtp)

    def left(seconds):
        store.mutate_file(DIE, CONFIG, "orders.json", lambda d: d["orders"][0].update(sending={"token": "x", "by": ADMIN, "t": time.time() - seconds}))
    left(1)
    refused = _send(env, oid)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "sending" and smtp.msgs == []
    assert "sending" not in env["client"].get(f"{URL}/orders/{oid}", headers=env["engineer"]).json()
    left(3600)                                                                                  # a restart in the middle of a send an hour ago
    assert _send(env, oid).status_code == 200 and len(smtp.msgs) == 1


def test_the_mail_is_not_sent_when_the_order_changed_since_the_preview(env, smtp):
    oid = _draft(env)
    pv = _preview(env, oid).json()
    assert "x 20" in pv["body"]
    c, h = env["client"], env["engineer"]
    assert c.patch(f"{URL}/orders/{oid}", headers=env["admin"], json={"motors": 15}).status_code == 200
    text = {"subject": pv["subject"], "body": pv["body"], "digest": pv.get("digest")}
    late = _send(env, oid, **text)                                                              # the text says 20, the sheet attached to it would say 30
    assert late.status_code == 409 and late.json()["detail"]["code"] == "stale_preview" and smtp.msgs == []
    now = _preview(env, oid).json()
    assert "x 30" in now["body"]
    assert _send(env, oid, subject=now["subject"], body=now["body"], digest=now["digest"]).status_code == 200 and len(smtp.msgs) == 1
    assert c.get(f"{URL}/orders/{oid}", headers=h).json()["status"] == "draft"
