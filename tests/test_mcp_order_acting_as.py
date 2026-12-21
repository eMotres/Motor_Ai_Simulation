"""The MCP order tools run inside ``acting_as`` (security fix 2026-12-17).

``mcp_app._order`` called the ``development.spec_order`` bodies with ``auth._AGENT_USER`` unset, so the agent guards of
development.access (``sees_prices``, ``is_staff``, ``can_manage_prices``: "an MCP agent: NEVER") did not apply, and an agent
holding an admin's or a project owner's credential acted with that account's rights.  Pinned here for every order tool:
the agent flag is set while the body runs, and for an admin's and an owner's credential the three guards answer False; every
answer passes the no-price guard; a normal customer's agent still completes the whole flow.  Synthetic data only."""
from __future__ import annotations

import pytest

from motor_ai_sim import auth
from motor_ai_sim import mcp_tools as T
from motor_ai_sim import users as U
from motor_ai_sim.development import access, spec_order as SO

from tests.test_mcp_spec_order import A, FULL, _call, _key, _order, _payload, env  # noqa: F401 - the fixture

BOSS = "boss@example.com"           # in the fixture's _ADMIN_EMAILS


@pytest.fixture()
def seen(monkeypatch):
    """What the order bodies saw while they ran: the agent flag and the three guards for the account they act for."""
    rows = []
    real_membership = access.membership

    def _membership(email, project):
        user = auth.agent_user_for(email) or {"email": email}
        rows.append({"tool": "project", "agent": auth._AGENT_USER.get() is not None,
                     "sees_prices": access.sees_prices(user, project), "is_staff": access.is_staff(user),
                     "can_manage_prices": access.can_manage_prices(user, project)})
        return real_membership(email, project)
    monkeypatch.setattr(access, "membership", _membership)
    real_form = SO.spec_form

    def _form(lang="en"):
        rows.append({"tool": "get_spec_form", "agent": auth._AGENT_USER.get() is not None})
        return real_form(lang)
    monkeypatch.setattr(SO, "spec_form", _form)
    return rows


def _all_tools(env, tok):
    """Every order tool once; returns the answers."""
    c = env["c"]
    outs = [_payload(_call(c, tok, "get_spec_form", {}))]
    created = _order(env, tok, answers={"1_1": "Drone propulsion"})
    outs.append(created)
    pid, rev = created["project_id"], created["revision"]
    up = _payload(_call(c, tok, "update_spec", {"project_id": pid, "revision": rev, "answers": FULL}))
    outs.append(up)
    outs.append(_payload(_call(c, tok, "submit_spec", {"project_id": pid, "revision": up.get("revision", rev)})))
    outs.append(_payload(_call(c, tok, "get_order_status", {"project_id": pid})))
    outs.append(_payload(_call(c, tok, "get_order_status", {})))
    return outs


@pytest.mark.parametrize("who", ["admin", "owner"])
def test_an_agent_never_gets_the_accounts_staff_or_price_rights(env, seen, who):
    email = A
    if who == "admin":
        U.create_user(BOSS, "password-boss", role="admin")
        email = BOSS
    outs = _all_tools(env, _key(email))
    assert {r["tool"] for r in seen} == {"get_spec_form", "project"}, seen
    assert all(r["agent"] for r in seen), seen                       # every body ran as an agent
    for r in (r for r in seen if r["tool"] == "project"):
        assert r["sees_prices"] is False and r["is_staff"] is False and r["can_manage_prices"] is False, r
    for out in outs:
        T.assert_no_commercial(out)                                   # no price / cost / quote key in any answer


def test_outside_a_tool_the_same_accounts_keep_their_rights(env):
    """The guard is the agent flag, not a change to the accounts: the web keeps the admin's and the owner's rights."""
    U.create_user(BOSS, "password-boss", role="admin")
    boss = auth.agent_user_for(BOSS)
    assert access.is_staff(boss) is True and auth._AGENT_USER.get() is None


def test_a_customers_agent_still_completes_the_whole_flow(env):
    tok = _key(A)
    c = env["c"]
    form = _payload(_call(c, tok, "get_spec_form", {}))
    assert "__error__" not in form
    created = _order(env, tok, answers=FULL)
    pid = created["project_id"]
    rev = created["revision"]
    sub = _payload(_call(c, tok, "submit_spec", {"project_id": pid, "revision": rev}))
    assert sub.get("status") == "awaiting_person", sub              # agents fill, people submit (agent_actions)
    from motor_ai_sim.development import agent_pending
    sub = {"spec_version": agent_pending.confirm(pid, sub["pending_id"], {"email": A, "role": "user", "uid": A})["result"]["spec_version"]}
    st = _payload(_call(c, tok, "get_order_status", {"project_id": pid}))
    assert st["project"]["project_id"] == pid and st["project"]["spec"]["submitted_version"] == sub["spec_version"]
