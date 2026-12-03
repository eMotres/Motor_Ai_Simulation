"""Discussion as a group chat: a message may answer another one (``reply_to``), the application's own notices are marked ``system``, and messages stored before
either field existed are read unchanged.  Generic fixtures only."""
from __future__ import annotations

from motor_ai_sim.production import models, store
from tests.test_production_order import CONFIG, DIE, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

TEXT = {"en": "Hello", "zh": "你好", "src_lang": "en"}


def _post(team, who_, thread_id, **extra):
    return team["client"].post(f"{URL}/threads/{thread_id}/messages", headers=who(team)[who_], json={"text": TEXT, "src_lang": "en", **extra})


def _thread(team, who_="owner"):
    return team["client"].post(f"{URL}/threads", headers=who(team)[who_], json={}).json()


def test_a_reply_keeps_the_id_of_the_message_it_answers_and_old_messages_have_no_field(team):
    th = _thread(team)
    first = _post(team, "owner", th["id"]).json()["messages"][-1]
    assert "reply_to" not in first and "system" not in first                       # a plain message is stored as before
    second = _post(team, "oem", th["id"], reply_to=first["id"]).json()["messages"][-1]
    assert second["reply_to"] == first["id"]
    listed = team["client"].get(f"{URL}/threads", headers=who(team)["oem"]).json()["threads"]
    msgs = next(t for t in listed if t["id"] == th["id"])["messages"]
    assert [m.get("reply_to") for m in msgs] == [None, first["id"]]


def test_a_reply_to_a_message_of_another_thread_or_a_missing_one_is_refused(team):
    th = _thread(team)
    other = team["client"].post(f"{URL}/threads", headers=who(team)["owner"], json={"part_id": "pt_shaft"}).json()
    foreign = _post(team, "owner", other["id"]).json()["messages"][-1]
    assert _post(team, "owner", th["id"], reply_to=foreign["id"]).status_code == 422
    assert _post(team, "owner", th["id"], reply_to="msg_nope").status_code == 422
    assert len(_post(team, "owner", th["id"]).json()["messages"]) == 1               # nothing was stored by the refused posts


def test_a_message_stored_without_the_new_fields_is_read_and_answerable(team):
    store.save_file(DIE, CONFIG, "threads.json", {"threads": [{"id": "th_old_0001", "part_id": None, "created_at": "2026-11-01T00:00:00Z", "messages": [
        {"id": "msg_old_0001", "author_email": "x@example.com", "src_lang": "en", "text": TEXT, "attachments": [], "created_at": "2026-11-01T00:00:00Z"}]}]})
    r = _post(team, "owner", "th_old_0001", reply_to="msg_old_0001")
    assert r.status_code == 200 and r.json()["messages"][-1]["reply_to"] == "msg_old_0001"
    assert "reply_to" not in r.json()["messages"][0]


def test_the_normalizer_marks_only_a_true_system_flag():
    assert models.normalize_message({"text": TEXT, "system": True})["system"] is True
    assert "system" not in models.normalize_message({"text": TEXT, "system": "yes"})
    assert models.normalize_message({"text": TEXT, "reply_to": "m1"})["reply_to"] == "m1"


def _multipart(team, who_, thread_id, files):
    import json as _json
    return team["client"].post(f"{URL}/threads/{thread_id}/messages", headers=who(team)[who_],
                               data={"text": _json.dumps(TEXT), "src_lang": "en"}, files=[("files", f) for f in files])


def test_every_picked_file_is_attached_once_and_in_order(team):
    th = _thread(team)
    r = _multipart(team, "owner", th["id"], [("a.png", b"\x89PNG-one", "image/png"), ("b.png", b"\x89PNG-two", "image/png"), ("c.pdf", b"%PDF-three", "application/pdf")])
    assert r.status_code == 200, r.text
    att = r.json()["messages"][-1]["attachments"]
    assert [a["name"] for a in att] == ["a.png", "b.png", "c.pdf"]
    assert len({a["file_id"] for a in att}) == 3


def test_a_failed_file_is_named_and_nothing_is_posted(team):
    th = _thread(team)
    r = _multipart(team, "owner", th["id"], [("good.png", b"\x89PNG-one", "image/png"), ("empty.png", b"", "image/png")])
    assert r.status_code == 400 and "empty.png" in r.json()["detail"]
    listed = team["client"].get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"]
    assert next(t for t in listed if t["id"] == th["id"])["messages"] == []
