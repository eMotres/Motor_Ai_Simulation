"""The account name is mandatory (owner 2026-12-03): sign-up refuses an empty name or an address, Google fills the name from the profile, an admin may still create or invite one without, an existing account without a name is flagged ``needsName`` and sets it itself; an agent account is never asked.  Fictional
names only."""
from __future__ import annotations

import json
import secrets

from tests.test_email_password_auth import ADMIN, NEW, PW, _admin_h, _register, client, env  # noqa: F401

PERSON = "unnamed.person@example.com"


def _bearer(env, email):
    return {"Authorization": "Bearer " + env["U"].issue_token(email)}


def test_sign_up_refuses_an_empty_name_and_an_address_used_as_a_name(env):
    assert _register(name="   ").status_code == 422
    assert _register(name=NEW).status_code == 422                                       # the address itself
    assert _register(name="someone@example.com").status_code == 422                     # anything with an @
    assert _register(name="Mei Tan").status_code == 202
    assert json.loads((env["tmp"] / "users.json").read_text())[NEW]["name"] == "Mei Tan"


def _google(env, email, name):
    A = env["A"]
    env["mp"].setattr(A, "GOOGLE_CLIENT_ID", "test-client")
    claims = {"email": email, "email_verified": True, "sub": "g-1"}
    if name is not None:
        claims["name"] = name
    env["mp"].setattr(A, "_verify_google_token", lambda cred: claims)
    return client.post("/api/auth/google", json={"credential": secrets.token_hex(8)})


def test_google_fills_the_name_of_a_new_account_and_of_an_old_one_without_a_name_only(env):
    U = env["U"]
    assert _google(env, "g.new@example.com", "Ola Berg").status_code == 200
    assert U.get_user("g.new@example.com")["name"] == "Ola Berg"
    U.create_user(PERSON, "password-person", role="user")                               # an old account with no name
    assert U.public_user(PERSON)["needs_name"] is True
    assert _google(env, PERSON, "Ida Holm").status_code == 200
    assert U.get_user(PERSON)["name"] == "Ida Holm" and U.public_user(PERSON)["needs_name"] is False
    assert _google(env, PERSON, "Someone Else").status_code == 200
    assert U.get_user(PERSON)["name"] == "Ida Holm"                                     # a name already set is kept
    assert _google(env, "g.noname@example.com", None).status_code == 200
    assert U.public_user("g.noname@example.com")["needs_name"] is True                  # Google gave none: the window asks


def test_an_account_without_a_name_is_flagged_and_sets_it_itself(env):
    U = env["U"]
    U.create_user(PERSON, "password-person", role="user", name=PERSON)                  # the name is the address: no name
    h = _bearer(env, PERSON)
    me = client.get("/api/me", headers=h).json()
    assert me["needsName"] is True
    assert client.patch("/api/me/name", headers=h, json={"name": ""}).status_code == 422
    assert client.patch("/api/me/name", headers=h, json={"name": PERSON}).status_code == 422
    r = client.patch("/api/me/name", headers=h, json={"name": "  Ida   Holm "})
    assert r.status_code == 200 and r.json()["name"] == "Ida Holm"
    me = client.get("/api/me", headers=h).json()
    assert me["needsName"] is False and me["name"] == "Ida Holm"
    assert client.patch("/api/me/name", json={"name": "X"}).status_code == 401           # not signed in


def test_an_agent_account_is_never_asked_for_a_name(env):
    import pytest
    U = env["U"]
    U.create_agent_user("agent.one@example.com")
    assert U.public_user("agent.one@example.com")["needs_name"] is False
    assert U.needs_name(U.get_user("agent.one@example.com"), "agent.one@example.com") is False
    with pytest.raises(PermissionError):
        U.set_own_name("agent.one@example.com", "Robot")                                  # the route answers 403
    assert U.fill_name_if_missing("agent.one@example.com", "Robot") is False


def test_an_admin_may_create_or_invite_an_account_without_a_name(env):
    h = _admin_h()
    base = {"email": "made.by.admin@example.com", "password": "password-made", "role": "user"}
    assert client.post("/api/auth/users", headers=h, json={**base, "name": ""}).status_code == 200      # optional again (owner 2026-12-03)
    assert env["U"].public_user("made.by.admin@example.com")["needs_name"] is True                      # flagged, never blocked
    inv = {"email": "invited@example.com", "role": "user", "motors": []}
    assert client.post("/api/admin/invite", headers=h, json=inv).status_code == 200
    assert client.post("/api/admin/invite", headers=h, json={**inv, "email": "invited2@example.com", "name": "Kai Moen"}).status_code == 200
    assert env["U"].get_user("invited2@example.com")["name"] == "Kai Moen"
    assert client.post("/api/admin/invite", headers=h, json=inv).status_code == 200                      # a re-invite keeps what is stored


def test_one_rule_cleans_a_person_name():
    from motor_ai_sim.users import clean_person_name
    assert clean_person_name("  Li   Na ") == "Li Na" and clean_person_name("a@b.example") == "" and clean_person_name("Li", "li") == ""
    assert clean_person_name("Same.Name", "same.name") == "" and clean_person_name("x" * 200) == "x" * 80
