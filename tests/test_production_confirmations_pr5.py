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
