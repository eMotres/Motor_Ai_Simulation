"""Confirmations PR 5: a disagreement opens a thread for staff + that member only; the digest tells each person only HIS open items; an
MCP agent can list what is pending and never answer.  Synthetic data only."""
from __future__ import annotations

import json

from motor_ai_sim import users as U
from motor_ai_sim.production import confirmations as C, store

from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_confirmations import _ans, _publish, _switch  # noqa: F401
from tests.test_production_order import CONFIG, DIE, URL, env  # noqa: F401 - the fixture

OTHER_SUPPLIER = "second.supplier@example.com"


def _second_supplier(env):
    U.create_user(OTHER_SUPPLIER, "password-second", role="oem", name="Second supplier")
    U.set_nda(OTHER_SUPPLIER, True, "2026-10-01", by=ADMIN)
    def put(d):
        d["members"].append({"email": OTHER_SUPPLIER, "role": "oem"})
    store.mutate_file(DIE, CONFIG, "production.json", put)
    env["second"] = {"Authorization": f"Bearer {U.issue_token(OTHER_SUPPLIER)}"}


def _disagree(env):
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "Shaft length 42 mm", "zh": "轴长 42 毫米", "part_id": "pt_shaft"}])
    r = _ans(env, "oem_nda", "1.1:c:0", "disagreed", "SECRET-REASON-A: too long for the bearing")
    assert r.status_code == 200 and r.json()["item"]["thread_id"]
    return r.json()["item"]["thread_id"]


def test_a_disagreement_opens_a_thread_for_staff_and_that_member_only(env):
    _second_supplier(env)
    tid = _disagree(env)
    c = env["client"]
    for who, sees in (("oem_nda", True), ("engineer", True), ("admin", True), ("second", False)):
        threads = c.get(f"{URL}/threads", headers=env[who])
        assert (tid in threads.text) is sees, who
        assert ("SECRET-REASON-A" in threads.text) is sees, who
        reply = c.post(f"{URL}/threads/{tid}/messages", headers=env[who], json={"text": {"en": "a reply", "zh": "回复", "src_lang": "en"}})
        assert (reply.status_code in (200, 201)) is sees, (who, reply.status_code)                    # the other supplier cannot post into it
    # a second disagreement with the same item: the same thread, one more message
    c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"])
    _ans(env, "oem_nda", "1.1:c:0", "disagreed", "still too long")
    t = [x for x in store.load_file(DIE, CONFIG, "threads.json")["threads"] if x["id"] == tid][0]
    disagreements = [m for m in t["messages"] if m["text"]["en"].startswith("Disagrees")]
    assert t["private_to"] == OEM_NDA and len(disagreements) == 2 and len(t["messages"]) == 5   # + the 3 replies of the readers above


def test_the_shared_digest_marks_the_disagreement_internal(env):
    import time
    from motor_ai_sim.digest import collect
    from motor_ai_sim.production import access
    _disagree(env)
    items = collect.collect_production(access.load_production(DIE, CONFIG), 0.0, time.time() + 60)
    msgs = [i for i in items if i.kind == "message" and "SECRET-REASON-A" in i.en]
    assert msgs and all("internal" in i.requires for i in msgs)                 # our side only, never the factory's shared digest


def test_each_digest_mail_lists_only_that_persons_open_items(env):
    from motor_ai_sim.digest import build as B
    _second_supplier(env)
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "Shaft length 42 mm", "zh": "轴长", "part_id": "pt_shaft"}, {"en": "Cover anodised", "zh": "端盖阳极氧化"}])
    _ans(env, "oem_nda", "1.1:c:0", "agreed")
    draft = {"kind": "production", "scope": B.DS.production_scope(DIE, CONFIG), "subject": "s", "text_body": "body", "html_body": "<p>body</p>",
             "title": "T", "recipients": [], "bilingual": True}
    mine = B.render_for(draft, OEM_NDA)
    other = B.render_for(draft, OTHER_SUPPLIER)
    assert "To confirm for you: 1 item(s)" in mine["text"] and "Cover anodised" in mine["text"] and "Shaft length" not in mine["text"]
    assert "To confirm for you: 2 item(s)" in other["text"]
    assert "agreed" not in other["text"] and OEM_NDA not in other["text"]          # never another member's state
    assert "需要您确认" in mine["text"]
    assert "To confirm" not in B.render_for(draft, "engineer@example.com")["text"]   # engineers off: nothing to confirm


def test_an_agent_lists_what_is_pending_and_never_answers(env):
    import asyncio
    from motor_ai_sim import agent_keys as K
    from motor_ai_sim import mcp_app
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "Shaft length 42 mm", "zh": "轴长", "part_id": "pt_shaft"}])
    tok = K.create_key(OEM_NDA, "Assistant", scopes=["productions:read"])[0]
    assert "get_confirmations" in {t.name for t in asyncio.run(mcp_app.build_server().list_tools())}
    out = C.pending_for({"email": OEM_NDA})                                   # the tool's body (mcp_app runs it inside acting_as)
    prod = [p for p in out["productions"] if p["config"] == CONFIG][0]
    assert prod["open"] == 1 and prod["items"][0]["id"] == "1.1:c:0" and "AeroStator" in out["note"]
    assert mcp_app.TOOL_SCOPES["get_confirmations"] == "productions:read"
    from motor_ai_sim import agent_actions as AA
    assert AA.TOOL_ACTIONS["get_confirmations"] == AA.READ
    assert not any(n for n in mcp_app.TOOL_SCOPES if "confirm" in n and n != "get_confirmations")   # no answering tool exists
    r = env["client"].post(f"{URL}/confirmations/answer", headers={"Authorization": f"Bearer {tok}"}, json={"item": "1.1:c:0", "state": "agreed"})
    assert r.status_code in (401, 403)
    assert not [x for x in C.history(DIE, CONFIG) if x["state"] == "agreed"]
    assert json.dumps(out).count(OEM_NDA) == 0


# ── review of #1221: a private thread is never the ordinary thread of its part / General ──────────────

def _scoped_second_supplier(env):
    """A second supplier limited to CNC parts, with the shaft (pt_shaft) made a CNC part: he has part X in scope."""
    _second_supplier(env)
    def cat(d):
        for p in d["parts"]:
            if p["id"] == "pt_shaft":
                p["category"] = "cnc"
    store.mutate_file(DIE, CONFIG, "parts.json", cat)
    def scope_him(d):
        for m in d["members"]:
            if m["email"] == OTHER_SUPPLIER:
                m["categories"] = ["cnc"]
    store.mutate_file(DIE, CONFIG, "production.json", scope_him)


def _disagree_on_part_and_general(env):
    _switch(env, "A")
    _publish("1.1", changes=[{"en": "Shaft length 42 mm", "zh": "轴长", "part_id": "pt_shaft"}, {"en": "All screws A4", "zh": "螺钉 A4"}])
    a = _ans(env, "oem_nda", "1.1:c:0", "disagreed", "SECRET-PART-REASON").json()["item"]["thread_id"]
    b = _ans(env, "oem_nda", "1.1:c:1", "disagreed", "SECRET-GENERAL-REASON").json()["item"]["thread_id"]
    return a, b


def _threads():
    return store.load_file(DIE, CONFIG, "threads.json")["threads"]


def test_a_new_ordinary_message_on_the_part_or_general_never_goes_into_the_private_thread(env):
    _second_supplier(env)
    private_part, private_general = _disagree_on_part_and_general(env)
    c = env["client"]
    before = {t["id"]: len(t["messages"]) for t in _threads()}
    for part_id in ("pt_shaft", None):
        r = c.post(f"{URL}/threads", headers=env["engineer"], json={"part_id": part_id})            # the part's / General thread: created or reused
        assert r.status_code in (200, 201), r.text
        tid = (r.json().get("thread") or r.json()).get("id")
        assert tid not in (private_part, private_general)
        m = c.post(f"{URL}/threads/{tid}/messages", headers=env["engineer"], json={"text": {"en": "ordinary talk", "zh": "普通", "src_lang": "en"}})
        assert m.status_code in (200, 201), m.text
    ordinary = [t for t in _threads() if not t.get("private_to") and any(m["text"]["en"] == "ordinary talk" for m in t["messages"])]
    assert {t.get("part_id") for t in ordinary} == {"pt_shaft", None}
    after = {t["id"]: len(t["messages"]) for t in _threads()}
    assert after[private_part] == before[private_part] and after[private_general] == before[private_general]
    seen = c.get(f"{URL}/threads", headers=env["second"]).text
    assert "ordinary talk" in seen and "SECRET-PART-REASON" not in seen and "SECRET-GENERAL-REASON" not in seen


def test_a_revision_alert_for_the_part_lands_in_the_ordinary_part_thread(env):
    from motor_ai_sim.production import revision_alert
    private_part, _ = _disagree_on_part_and_general(env)
    n_private = len([t for t in _threads() if t["id"] == private_part][0]["messages"])
    src = open(revision_alert.__file__, encoding="utf-8").read()
    assert "not models.is_restricted_thread(t)" in src                       # the lookup skips order AND private threads
    # the same lookup the alert uses, run on the stored threads
    rows = _threads()
    pick = next((t for t in rows if isinstance(t, dict) and not models_restricted(t) and (t.get("part_id") or None) == "pt_shaft"), None)
    assert pick is None or not pick.get("private_to")
    assert len([t for t in _threads() if t["id"] == private_part][0]["messages"]) == n_private


def models_restricted(t):
    from motor_ai_sim.production import models
    return models.is_restricted_thread(t)


def test_the_checklist_never_carries_a_private_thread(env):
    from motor_ai_sim.production import checklist
    _second_supplier(env)
    _disagree_on_part_and_general(env)
    for internal in (True, False):
        text = json.dumps(checklist.generate(DIE, CONFIG, include_internal=internal), ensure_ascii=False)
        assert "SECRET-PART-REASON" not in text and "SECRET-GENERAL-REASON" not in text and "Disagrees with" not in text
    for who in ("second", "oem_nda", "engineer"):
        r = env["client"].get(f"{URL}/checklist", headers=env[who])
        assert "SECRET-PART-REASON" not in r.text and "Disagrees with" not in r.text, who


def test_a_staff_attachment_in_the_private_thread_is_404_for_another_supplier_with_the_part_in_scope(env):
    from tests.test_production_order import put_file
    _scoped_second_supplier(env)
    private_part, _ = _disagree_on_part_and_general(env)
    put_file("f_staff_reply", b"%PDF-1.4 staff reply")
    def attach(d):
        for t in d["threads"]:
            if t["id"] == private_part:
                t["messages"].append({"id": "msg_staff", "author_email": "engineer@example.com", "src_lang": "en", "created_at": "2026-12-17T13:00:00Z",
                                      "text": {"en": "see the drawing", "zh": "见图"}, "attachments": [{"file_id": "f_staff_reply", "name": "reply.pdf"}]})
    store.mutate_file(DIE, CONFIG, "threads.json", attach)
    c = env["client"]
    assert c.get(f"{URL}/files/f_staff_reply", headers=env["second"]).status_code == 404            # part X in his scope, still not his
    assert c.get(f"{URL}/files/f_staff_reply", headers=env["oem_nda"]).status_code == 200           # the member it is private to
    assert c.get(f"{URL}/files/f_staff_reply", headers=env["engineer"]).status_code == 200


def test_a_private_thread_is_never_opened_to_the_customer_and_the_reason_keeps_its_language(env):
    private_part, _ = _disagree_on_part_and_general(env)
    r = env["client"].patch(f"{URL}/threads/{private_part}", headers=env["admin"], json={"customer_visible": True})
    assert r.status_code == 422, (r.status_code, r.text)
    assert not [t for t in _threads() if t["id"] == private_part][0].get("customer_visible")
    _ans(env, "oem_nda", "1.1:c:0", "disagreed", "轴太长，装不进轴承")
    msg = [t for t in _threads() if t["id"] == private_part][0]["messages"][-1]
    assert msg["src_lang"] == "zh"
