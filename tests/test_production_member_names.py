"""The Discussion shows real names (owner 2026-12-03): the name set for the member in the production, else the display name of the account, else nothing (the page
falls back to the address).  The threads answer carries the names of the authors it returns - only those.  Fictional names only."""
from __future__ import annotations

from motor_ai_sim import users as U
from motor_ai_sim.production import models, routes, store
from tests.test_production_order import CONFIG, DIE, ENGINEER, URL, env, order, part, put_file  # noqa: F401
from tests.test_production_access import ADMIN, OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order_rights import ADMIN_URL, OWNER, mode, prod, rights  # noqa: F401
from tests.test_production_oem_orders import OEM2, STRANGER, team, who  # noqa: F401

TEXT = {"en": "Hello", "zh": "你好", "src_lang": "en"}


def _post(team, who_, thread_id):
    return team["client"].post(f"{URL}/threads/{thread_id}/messages", headers=who(team)[who_], json={"text": TEXT, "src_lang": "en"})


def _names(team, who_):
    th = team["client"].get(f"{URL}/threads", headers=who(team)[who_]).json()["threads"]
    return th[0]["names"] if th else {}


def test_the_member_name_is_stored_and_beats_the_account_name(team):
    c = team["client"]
    th = c.post(f"{URL}/threads", headers=who(team)["owner"], json={}).json()
    _post(team, "oem", th["id"])
    assert _names(team, "owner")[OEM2] == {"name": "Other factory member"}                  # the account's display name
    r = c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["owner"], json={"name": "Wang Lei", "name_zh": "王磊"})
    assert r.status_code == 200
    assert _names(team, "oem")[OEM2] == {"name": "Wang Lei", "name_zh": "王磊"}              # the member's own name wins, EN and ZH
    assert next(m for m in store.load_file(DIE, CONFIG, "production.json")["members"] if m["email"] == OEM2)["name"] == "Wang Lei"
    c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["owner"], json={"name": "", "name_zh": ""})
    assert _names(team, "owner")[OEM2] == {"name": "Other factory member"}                  # cleared: back to the account


def test_only_editors_set_a_name_and_only_for_a_member(team):
    c = team["client"]
    assert c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["oem"], json={"name": "X"}).status_code == 403
    assert c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["owner"], json={"name": "contact@example.com"}).json()["name"] == ""      # an address is not a name
    assert c.put(f"{URL}/members/{STRANGER}/name", headers=who(team)["owner"], json={"name": "X"}).status_code == 404


def test_the_answer_names_only_the_authors_of_the_thread_and_never_adds_addresses(team):
    c = team["client"]
    th = c.post(f"{URL}/threads", headers=who(team)["owner"], json={}).json()
    _post(team, "owner", th["id"])
    other = c.post(f"{URL}/threads", headers=who(team)["owner"], json={"part_id": "pt_shaft"}).json()
    _post(team, "oem", other["id"])
    listed = {t["id"]: t["names"] for t in c.get(f"{URL}/threads", headers=who(team)["owner"]).json()["threads"]}
    assert OEM2 not in listed[th["id"]] and OEM2 in listed[other["id"]]                      # each thread carries its own authors only
    assert set(models.normalize_members([{"email": "A@Example.com", "role": "oem", "name": "  Li   Na "}])[0]) == {"email", "role", "name"}


def test_the_names_survive_the_admin_member_list_saved_by_an_older_client(team):
    c = team["client"]
    c.put(f"{URL}/members/{OEM2}/name", headers=who(team)["owner"], json={"name": "Wang Lei"})
    members = [{"email": OWNER, "role": "owner"}, {"email": ENGINEER, "role": "engineer"}, {"email": OEM_NDA, "role": "oem", "rights": ["orders_prices"]}, {"email": OEM2, "role": "oem"}]
    assert c.put(f"{ADMIN_URL}/members", headers=team["admin"], json={"members": members}).status_code == 200
    assert next(m for m in store.load_file(DIE, CONFIG, "production.json")["members"] if m["email"] == OEM2)["name"] == "Wang Lei"


def test_author_names_follow_the_order_and_skip_an_address_used_as_a_name(monkeypatch):
    prod_ = {"members": [{"email": "a@example.com", "role": "oem", "name": "Zhang Wei"}, {"email": "b@example.com", "role": "oem"}, {"email": "c@example.com", "role": "oem"}]}
    accounts = {"a@example.com": {"name": "Account A"}, "b@example.com": {"name": "Account B"}, "c@example.com": {"name": "c@example.com"}}
    monkeypatch.setattr(routes.users, "get_user", lambda e: accounts.get(e))
    got = routes.author_names(prod_, ["a@example.com", "b@example.com", "c@example.com", "nobody@example.com", None])
    assert got == {"a@example.com": {"name": "Zhang Wei"}, "b@example.com": {"name": "Account B"}}          # member name, account name, else nothing
