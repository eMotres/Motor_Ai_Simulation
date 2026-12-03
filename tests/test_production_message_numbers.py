"""Every remark has a permanent number in its production, through all its threads (owner 2026-12-03): written under the lock when the message is stored, never
changed or reused; older remarks are numbered once by their time; answers are #7.1, #7.2; notices have none; the digest links the exact remark.  Generic fixtures only."""
from __future__ import annotations

import threading

from motor_ai_sim.production import remarks, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

TEXT = {"en": "Please check the radius", "zh": "请检查半径", "src_lang": "en"}


def _thread(team, part_id=None):
    return team["client"].post(f"{URL}/threads", headers=who(team)["owner"], json={"part_id": part_id} if part_id else {}).json()["id"]


def _post(team, who_, tid, **extra):
    r = team["client"].post(f"{URL}/threads/{tid}/messages", headers=who(team)[who_], json={"text": TEXT, "src_lang": "en", **extra})
    assert r.status_code == 200, r.text
    return r.json()["messages"][-1]


def test_numbers_run_through_all_threads_and_answers_and_notices_have_none(team):
    general, shaft = _thread(team), _thread(team, "pt_shaft")
    a = _post(team, "oem", general)
    b = _post(team, "oem", shaft)
    c = _post(team, "owner", general)
    assert [a["number"], b["number"], c["number"]] == [1, 2, 3]                       # one sequence for the whole production
    answer = _post(team, "owner", general, reply_to=a["id"])
    assert "number" not in answer
    team["client"].put(f"{URL}/threads/{general}/messages/{a['id']}/state", headers=who(team)["owner"], json={"state": "accepted"})
    msgs = next(t for t in team["client"].get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"] if t["id"] == general)["messages"]
    assert all("number" not in m for m in msgs if m.get("system") or m.get("reply_to"))
    assert remarks.item_label(msgs, a["id"]) == "1" and remarks.item_label(msgs, answer["id"]) == "1.1"
    second = _post(team, "oem", general, reply_to=a["id"])
    assert remarks.item_label(next(t for t in store.load_file(DIE, CONFIG, "threads.json")["threads"] if t["id"] == general)["messages"], second["id"]) == "1.2"


def test_concurrent_writes_never_share_a_number(team):
    tid = _thread(team)
    results, errors = [], []

    def go():
        try:
            team["client"].post(f"{URL}/threads/{tid}/messages", headers=who(team)["oem"], json={"text": TEXT, "src_lang": "en"})
        except Exception as e:                                  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    stored = next(t for t in store.load_file(DIE, CONFIG, "threads.json")["threads"] if t["id"] == tid)["messages"]
    assert not errors and sorted(m["number"] for m in stored) == list(range(1, 9))          # the reply of a request shows the thread, not its own message: read the file


def _old(i, at, **kw):
    return {"id": f"msg_old_{i:04d}", "author_email": "x@example.com", "src_lang": "en", "created_at": at, "attachments": [], "text": TEXT, **kw}


def test_older_remarks_are_numbered_once_by_time_and_a_second_pass_changes_nothing(team):
    notice = _old(0, "2026-11-30T00:00:00Z", text={"en": "Revision 1.1 was published - action required", "zh": "x", "src_lang": "en"})
    store.save_file(DIE, CONFIG, "threads.json", {"threads": [
        {"id": "th_a", "part_id": None, "created_at": "2026-11-01T00:00:00Z", "messages": [notice, _old(3, "2026-12-03T03:00:00Z"), _old(1, "2026-12-03T01:00:00Z")]},
        {"id": "th_b", "part_id": "pt_shaft", "created_at": "2026-11-01T00:00:00Z", "messages": [_old(2, "2026-12-03T02:00:00Z"), _old(9, "2026-12-03T04:00:00Z", reply_to="msg_old_0001")]}]})
    got = team["client"].get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"]
    nums = {m["id"]: m.get("number") for t in got for m in t["messages"]}
    assert nums == {"msg_old_0000": None, "msg_old_0001": 1, "msg_old_0002": 2, "msg_old_0003": 3, "msg_old_0009": None}      # by created_at, notice and answer unnumbered
    stored = store.load_file(DIE, CONFIG, "threads.json")
    assert {m["id"]: m.get("number") for t in stored["threads"] for m in t["messages"]}["msg_old_0003"] == 3         # saved, not just shown
    assert remarks.assign_numbers(stored) is False                                                            # a second pass writes nothing
    again = team["client"].get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"]
    assert {m["id"]: m.get("number") for t in again for m in t["messages"]} == nums
    new = _post(team, "oem", "th_a")
    assert new["number"] == 4                                                                                 # carries on after the highest


def test_the_digest_line_names_the_remark_and_links_it(team):
    from motor_ai_sim.digest import collect
    tid = _thread(team)
    first = _post(team, "oem", tid)
    _post(team, "owner", tid, reply_to=first["id"])
    prod_rec = store.load_file(DIE, CONFIG, "production.json")
    items = collect.collect_production({**prod_rec, "die": DIE, "config": CONFIG}, 0.0, 4e9)
    msgs = [i for i in items if i.kind == "message"]
    assert msgs and all("#1" in i.en for i in msgs)
    assert any((i.link or "").endswith("item=1") for i in msgs) and any((i.link or "").endswith("item=1.1") for i in msgs)
