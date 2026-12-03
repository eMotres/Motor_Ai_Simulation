"""The Discussion shows the name of the ACCOUNT (owner 2026-12-03: the name the person registered with, or Google's profile name) and nothing else: no name is stored
on a production member.  The threads answer carries the names of the authors it returns - only those.  Fictional names only."""
from __future__ import annotations

from motor_ai_sim.production import models, routes, store
from tests.test_production_order import CONFIG, DIE, ENGINEER, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

TEXT = {"en": "Hello", "zh": "你好", "src_lang": "en"}


def _post(team, who_, thread_id):
    return team["client"].post(f"{URL}/threads/{thread_id}/messages", headers=who(team)[who_], json={"text": TEXT, "src_lang": "en"})


def test_the_thread_answer_carries_the_account_name_of_its_authors_only(team):
    c = team["client"]
    th = c.post(f"{URL}/threads", headers=who(team)["owner"], json={}).json()
    _post(team, "owner", th["id"])
    other = c.post(f"{URL}/threads", headers=who(team)["owner"], json={"part_id": "pt_shaft"}).json()
    _post(team, "oem", other["id"])
    listed = {t["id"]: t["names"] for t in c.get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"]}
    assert listed[other["id"]][OEM2] == {"name": "Other factory member"}                    # the account's display name, one field
    assert OEM2 not in listed[th["id"]]                                                     # each thread carries its own authors only


def test_a_member_has_no_name_of_its_own_and_the_old_route_is_gone(team):
    c = team["client"]
    assert models.normalize_members([{"email": "a@example.com", "role": "oem", "name": "Li Na", "name_zh": "李娜"}])[0] == {"email": "a@example.com", "role": "oem"}
    assert c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["owner"], json={"name": "X"}).status_code in (404, 405)
    members = [{"email": OWNER, "role": "owner", "name": "Not stored"}, {"email": OEM2, "role": "oem"}]
    assert c.put(f"{ADMIN_URL}/members", headers=team["admin"], json={"members": members}).status_code == 200
    assert all("name" not in m for m in store.load_file(DIE, CONFIG, "production.json")["members"])


def test_author_names_use_the_account_name_and_skip_an_address_agents_and_unknowns(monkeypatch):
    accounts = {"a@example.com": {"name": "Account A"}, "b@example.com": {"name": "b@example.com"}, "c@example.com": {"name": ""},
                "d@example.com": {"name": "Robot", "kind": "agent"}}
    monkeypatch.setattr(routes.users, "get_user", lambda e: accounts.get(e))
    got = routes.author_names(["A@example.com", "b@example.com", "c@example.com", "d@example.com", "nobody@example.com", None])
    assert got == {"a@example.com": {"name": "Account A"}}
