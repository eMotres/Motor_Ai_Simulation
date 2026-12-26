"""A sign-in token for a script on the server, together with its session.

    python -m motor_ai_sim.server_token <e-mail> [--minutes 60]     the token on stdout, the session id on stderr
    python -m motor_ai_sim.server_token --end <session id>

The session stands in Admin > Sessions like every other one: it can be seen, it can be ended, and it ends by itself.  It carries no more
rights than the account has, it is not a sign-in of the person, and it opens no other application (``oidc._live_session``).  An agent
account has no such token: agents use their keys.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import List, Optional, Tuple

from motor_ai_sim import sessions, users

MINUTES = 60
MAX_MINUTES = 24 * 60


def open_session(email: str, minutes: float = MINUTES) -> Tuple[str, str]:
    """``(token, session id)``.  ``ValueError`` for an account that cannot have one; ``StoreUnavailable`` when the session could not be
    recorded: then there is no token either."""
    email = users._norm(email)
    if not 0 < minutes <= MAX_MINUTES:
        raise ValueError(f"minutes: more than 0, at most {MAX_MINUTES}")
    account = users._load().get(email)
    if not isinstance(account, dict):
        raise ValueError("no such account")
    if account.get("kind") == "agent":
        raise ValueError("agent accounts authenticate only with agent keys")
    if account.get("disabled"):
        raise ValueError("the account is disabled")
    ttl = int(minutes * 60)
    sid = sessions.create(email, expires=time.time() + ttl, login_method=sessions.SERVER, user_agent="server command")
    if sessions.get(sid) is None:                           # create() lets a sign-in go on without a record; a script gets no such token
        raise sessions.StoreUnavailable("the session could not be recorded")
    sessions.record_event("server_token", email=email, sid=sid, reason=sessions.SERVER, minutes=round(ttl / 60, 1))
    return users.issue_token(email, sid=sid, ttl_s=ttl), sid


def open_token(email: str, minutes: float = MINUTES) -> str:
    return open_session(email, minutes)[0]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m motor_ai_sim.server_token", description="A sign-in token with its session, for a script on the server.")
    ap.add_argument("email", nargs="?")
    ap.add_argument("--minutes", type=float, default=MINUTES)
    ap.add_argument("--end", metavar="SESSION", help="end a session")
    a = ap.parse_args(argv)
    if bool(a.email) == bool(a.end):
        ap.error("give an e-mail, or --end with a session id")
    try:
        if a.end:
            rec = sessions.revoke(a.end)
            if rec is None:
                raise ValueError("no such session")
            sessions.record_event("revoke", email=str(rec.get("email") or ""), sid=a.end, reason=sessions.SERVER)
            return 0
        token, sid = open_session(a.email, a.minutes)
    except (ValueError, users.StoreUnavailable, sessions.StoreUnavailable) as e:
        print(f"no token: {e}" if a.email else f"not ended: {e}", file=sys.stderr)
        return 1
    print(f"session {sid}, {a.minutes:g} minutes", file=sys.stderr)
    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
