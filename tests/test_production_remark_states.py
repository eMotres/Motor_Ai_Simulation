"""A top-level Discussion message is a remark with a state (owner 2026-12-03): open (the default, so every older message), fixed (optionally in a revision),
rejected (the reason is required), answered.  Editors set any state, the author may reopen, others and viewers change nothing; an answer and its state change are one
write; every change is a system line and an audit row.  Generic fixtures only."""
from __future__ import annotations

import json

from motor_ai_sim.production import remarks, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

TEXT = {"en": "Please check the radius", "zh": "请检查半径", "src_lang": "en"}
REASON = {"en": "The radius is by design", "zh": "半径是设计值", "src_lang": "en"}


def _remark(team, who_="oem"):
    th = team["client"].post(f"{URL}/threads", headers=who(team)["owner"], json={}).json()
    r = team["client"].post(f"{URL}/threads/{th['id']}/messages", headers=who(team)[who_], json={"text": TEXT, "src_lang": "en"})
    return th["id"], r.json()["messages"][-1]["id"]


def _msgs(team, tid):
    return next(t for t in team["client"].get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"] if t["id"] == tid)["messages"]


def _state(team, tid, mid, who_, state, **extra):
    return team["client"].put(f"{URL}/threads/{tid}/messages/{mid}/state", headers=who(team)[who_], json={"state": state, **extra})


def test_an_older_message_is_an_open_remark_and_counts_as_open(team):
    tid, mid = _remark(team)
    m = _msgs(team, tid)[0]
    assert "state" not in m and remarks.state_of(m) == "open"
    assert remarks.open_count(store.load_file(DIE, CONFIG, "threads.json")["threads"]) == 1


def test_editors_set_any_state_and_every_change_is_a_system_line_and_an_audit_row(team):
    tid, mid = _remark(team)
    assert _state(team, tid, mid, "owner", "fixed").status_code == 200
    r = _state(team, tid, mid, "engineer", "answered")
    assert r.status_code == 200
    msgs = _msgs(team, tid)
    assert msgs[0]["state"] == "answered" and msgs[0]["state_by"]
    lines = [m for m in msgs if m.get("system")]
    assert [(m["state_change"]["from"], m["state_change"]["to"], m["reply_to"]) for m in lines] == [("open", "fixed", mid), ("fixed", "answered", mid)]
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines()]
    assert sum(1 for a in audit if a.get("entity") == "remark_state") == 2
    assert _state(team, tid, mid, "owner", "answered").status_code == 200 and len([m for m in _msgs(team, tid) if m.get("system")]) == 2      # no change, no line


def test_fixed_may_name_a_revision_of_this_production_only(team):
    tid, mid = _remark(team)
    store.save_file(DIE, CONFIG, "revisions.json", {"revisions": [{"number": "1.3", "date": "2026-12-01T00:00:00Z"}]})
    assert _state(team, tid, mid, "owner", "fixed", fixed_in="9.9").status_code == 422
    assert _state(team, tid, mid, "owner", "answered", fixed_in="1.3").status_code == 422
    assert _state(team, tid, mid, "owner", "fixed", fixed_in="1.3").status_code == 200
    m = _msgs(team, tid)[0]
    assert m["state"] == "fixed" and m["fixed_in"] == "1.3"
    assert _state(team, tid, mid, "owner", "open").status_code == 200 and "fixed_in" not in _msgs(team, tid)[0]


def test_rejected_needs_the_reason_and_the_answer_with_the_state_is_one_write(team):
    tid, mid = _remark(team)
    c = team["client"]
    assert _state(team, tid, mid, "owner", "rejected").status_code == 422                                  # no reason in a bare state change
    empty = {"en": "", "zh": "", "src_lang": "en"}
    assert c.post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": empty, "src_lang": "en", "reply_to": mid, "state": "rejected"}).status_code == 422
    assert [m["id"] for m in _msgs(team, tid)] == [mid]                                                    # nothing was written by the refused calls
    r = c.post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": REASON, "src_lang": "en", "reply_to": mid, "state": "rejected"})
    assert r.status_code == 200
    msgs = _msgs(team, tid)
    assert msgs[0]["state"] == "rejected" and msgs[1]["reply_to"] == mid and msgs[2]["state_change"]["to"] == "rejected"
    assert c.post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": REASON, "src_lang": "en", "state": "answered"}).status_code == 422      # a state needs reply_to


def test_the_author_may_reopen_but_nobody_else_and_not_a_viewer_state(team):
    tid, mid = _remark(team, "oem")
    _state(team, tid, mid, "owner", "fixed")
    assert _state(team, tid, mid, "oem", "answered").status_code == 403                                    # the author cannot close their own remark
    assert _state(team, tid, mid, "holder", "open").status_code == 403                                     # another factory member cannot reopen it
    assert _state(team, tid, mid, "stranger", "open").status_code == 404                                   # not a member at all
    assert _state(team, tid, mid, "oem", "open").status_code == 200
    assert _msgs(team, tid)[0]["state"] == "open"
    r = team["client"].post(f"{URL}/threads/{tid}/messages", headers=who(team)["oem"], json={"text": TEXT, "src_lang": "en", "reply_to": mid, "state": "fixed"})
    assert r.status_code == 403                                                                            # the answer route follows the same rights


def test_an_answer_to_an_answer_changes_the_state_of_its_remark_and_a_system_line_is_no_remark(team):
    tid, mid = _remark(team)
    c = team["client"]
    first = c.post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": REASON, "src_lang": "en", "reply_to": mid}).json()["messages"][-1]["id"]
    assert c.post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": TEXT, "src_lang": "en", "reply_to": first, "state": "answered"}).status_code == 200
    assert _msgs(team, tid)[0]["state"] == "answered"
    line = next(m for m in _msgs(team, tid) if m.get("system"))
    assert _state(team, tid, line["id"], "owner", "fixed").status_code == 404                              # only a remark has a state


def test_an_old_revision_notice_without_the_flag_is_no_remark(team):
    store.save_file(DIE, CONFIG, "threads.json", {"threads": [{"id": "th_old_0001", "part_id": None, "created_at": "2026-11-30T00:00:00Z", "messages": [
        {"id": "msg_old_0001", "author_email": "x@example.com", "src_lang": "en", "created_at": "2026-11-30T00:00:00Z", "attachments": [],
         "text": {"en": "Revision 1.1 was published - action required: acknowledge it in the Changes tab.", "zh": "版本 1.1 已发布", "src_lang": "en"}},
        {"id": "msg_old_0002", "author_email": "y@example.com", "src_lang": "en", "created_at": "2026-12-01T00:00:00Z", "attachments": [], "text": TEXT}]}]})
    assert remarks.open_count(store.load_file(DIE, CONFIG, "threads.json")["threads"]) == 1                 # the person's message only
    assert _state(team, "th_old_0001", "msg_old_0001", "owner", "fixed").status_code == 404                  # a notice has no state
    assert _state(team, "th_old_0001", "msg_old_0002", "owner", "fixed").status_code == 200


def test_accepted_is_gone_and_a_stored_one_reads_as_open(team):
    tid, mid = _remark(team)
    assert "accepted" not in remarks.STATES
    assert _state(team, tid, mid, "owner", "accepted").status_code == 422
    r = team["client"].post(f"{URL}/threads/{tid}/messages", headers=who(team)["owner"], json={"text": TEXT, "src_lang": "en", "reply_to": mid, "state": "accepted"})
    assert r.status_code == 422 and [m["id"] for m in _msgs(team, tid)] == [mid]
    store.mutate_file(DIE, CONFIG, "threads.json", lambda d: [m.update(state="accepted") for t in d["threads"] for m in t["messages"] if m["id"] == mid] and None)
    assert remarks.state_of(_msgs(team, tid)[0]) == "open"
    assert remarks.open_count(store.load_file(DIE, CONFIG, "threads.json")["threads"]) == 1
