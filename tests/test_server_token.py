"""A token for a script comes with its session (server_token.py); a token without a session is refused only where the setting is on."""
from __future__ import annotations

import time

import pytest

from tests.test_auth_sessions import ADMIN, CLIENT, _bearer, _events, _login, client, env  # noqa: F401  (fixture)

from motor_ai_sim import oidc, server_token
from motor_ai_sim.regions import guard

SETTING = "MOTRES_TOKEN_NEEDS_SESSION"


def me(token):
    return client.get("/api/me", headers=_bearer(token)).json()


def test_the_token_has_a_session_that_can_be_seen_and_ended(env, capsys):
    assert server_token.main([ADMIN, "--minutes", "30"]) == 0
    said = capsys.readouterr()
    token, sid = said.out.strip(), said.err.split()[1].rstrip(",")
    assert token not in said.err and "\n" not in token
    rec = env["S"].get(sid)
    assert rec["email"] == ADMIN and rec["login_method"] == "server" and 1700 < rec["expires"] - time.time() <= 1800
    assert abs(env["U"].token_exp(token) - rec["expires"]) <= 2
    assert me(token)["email"] == ADMIN
    listed = client.get("/api/admin/sessions", headers=_bearer(token)).json()["sessions"]
    assert [(s["sid"], s["loginMethod"]) for s in listed] == [(sid, "server")]
    assert [e["event"] for e in _events(env)] == ["server_token"]                          # no "login": nobody signed in; no "sidless"
    assert server_token.main(["--end", sid]) == 0
    assert me(token)["authError"] == "revoked"


def test_it_ends_when_it_was_told_to(env):
    token = server_token.open_token(CLIENT, 5)
    assert "renewedToken" not in me(token)                                                 # not made longer like the session of a person
    assert env["U"].verify_token(token, renew=True).renewed_token is None
    person = _login(CLIENT, "password-client")["token"]
    soon = env["U"].issue_token(CLIENT, sid=env["U"].verify_token(person).sid, ttl_s=300)
    assert env["U"].verify_token(soon, renew=True).renewed_token


def test_who_gets_none(env, monkeypatch, capsys):
    U, S = env["U"], env["S"]
    for who, minutes in (("nobody@example.com", 60), (CLIENT, 0), (CLIENT, 24 * 60 + 1)):
        with pytest.raises(ValueError):
            server_token.open_token(who, minutes)
    U.update_user(CLIENT, disabled=True)
    with pytest.raises(ValueError):
        server_token.open_token(CLIENT)
    with pytest.raises(SystemExit):
        server_token.main([])
    assert server_token.main(["--end", "unknown"]) == 1

    def broken(_d):
        raise OSError("disk")
    monkeypatch.setattr(S, "_save", broken)
    capsys.readouterr()
    assert server_token.main([ADMIN]) == 1 and capsys.readouterr().out == ""               # no record, no token


def test_it_signs_nobody_on_to_another_application(env):
    _token, sid = server_token.open_session(CLIENT)
    assert oidc._live_session(sid) is None
    own = env["U"].verify_token(_login(CLIENT, "password-client")["token"]).sid
    assert oidc._live_session(own)


@pytest.mark.parametrize("value, refused", [(None, False), ("off", False), ("", False), ("on", True), ("1", True)])
def test_a_token_without_a_session(env, monkeypatch, value, refused):
    monkeypatch.delenv(SETTING, raising=False)
    if value is not None:
        monkeypatch.setenv(SETTING, value)
    A, U = env["A"], env["U"]
    google = []
    monkeypatch.setattr(A, "_verify_google_token", lambda t: google.append(t))
    old = U.issue_token(ADMIN)
    got = A.resolve_user_detail("Bearer " + old, ip="203.0.113.7")
    assert got["reason"] == ("no_session" if refused else "ok") and bool(got["user"]) is not refused
    assert (guard._account(old) is None) is refused and google == []                       # ours: Google is not asked
    answer = me(old)
    assert answer["tokenRejected"] is refused and answer["authError"] == ("no_session" if refused else None)
    assert [(e["event"], e["reason"]) for e in _events(env)][0] == (("reject", "no_session") if refused else ("sidless", "no_session_id"))


def test_everything_with_a_session_goes_on_with_the_setting(env, monkeypatch):
    monkeypatch.setenv(SETTING, "on")
    for token in (_login(ADMIN, "password-admin")["token"], server_token.open_token(ADMIN)):
        assert env["A"].resolve_user_detail("Bearer " + token)["reason"] == "ok"
    monkeypatch.setattr(env["A"], "_verify_google_token", lambda t: {"email": ADMIN, "email_verified": True, "sub": "g"})
    assert env["A"].resolve_user_detail("Bearer google-credential")["reason"] == "ok"      # Google sign-in is not touched
