"""Who has signed in to which of our applications, and from when on earlier sign-ins and keys of that person no longer count.

One row per person in the table ``oidc_people`` of the OAuth store, keyed by the permanent id (``users.ensure_account_id``)::

    {"clients": {"chat": first sign-in}, "sessions_since": s | null, "keys_since": s | null, "gone": "deleted" | "moved"}

``sessions_since`` moves whenever everything the account is signed in to ends: password changed or reset, signed out everywhere, disabled.
``keys_since`` moves only when somebody SAYS that the account was taken over; nothing is concluded from other events.  A row holds no
address and stays after the account is gone, so an application can still be told.  Times are whole seconds of this server's clock, the
one ``auth_time`` is taken from.
"""
from __future__ import annotations

import time
from typing import Any, Dict, Iterable, Optional

from motor_ai_sim import oauth as _o

TABLE = "oidc_people"


def seen(d: Dict[str, Any], sub: str, client_id: str, now: float) -> None:
    """A person signed in to an application; called inside the store's own mutation."""
    row = d.setdefault(TABLE, {}).setdefault(sub, {"clients": {}, "sessions_since": None, "keys_since": None})
    row["clients"].setdefault(client_id, int(now))


def _change(sub: Optional[str], fn) -> None:
    if not sub or sub not in (_o._load().get(TABLE) or {}):
        return

    def _fn(d):
        row = (d.get(TABLE) or {}).get(sub)
        if row is not None:
            fn(row)
    _o._mutate(_fn)


def account_id(email: str) -> Optional[str]:
    from motor_ai_sim import users as U
    return (U.get_user(email) or {}).get("account_id")


def ended(email: str, *, taken_over: bool = False, at: Optional[float] = None) -> None:
    """Everything the account was signed in to ended at ``at`` (now)."""
    t = int(time.time() if at is None else at)

    def _fn(row):
        for k in ("sessions_since", "keys_since") if taken_over else ("sessions_since",):
            row[k] = max(t, row.get(k) or 0)
    _change(account_id(email), _fn)


def gone(sub: Optional[str], *, moved: bool) -> int:
    """The account's record is being removed here: its home is the other region now, or it is deleted."""
    hit = {"n": 0}

    def _fn(row):
        row["gone"] = "moved" if moved else "deleted"
        hit["n"] = 1
    _change(sub, _fn)
    return hit["n"]


def status(client_id: str, subs: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """One entry for every id asked.  ``unknown`` = never signed in to this application, whether or not there is such an account.
    ``moved`` = its home is the other region.  An account both regions claim cannot sign on until that is settled: ``disabled``.
    Without the table there is no answer (``oidc.Unavailable``): a store that cannot be read must not look like people who are gone."""
    from motor_ai_sim import oidc, users as U
    from motor_ai_sim.regions import config as RC, store as RS
    table = _o._load().get(TABLE)
    if table is None:
        raise oidc.Unavailable()
    mine = {s for s in subs if client_id in ((table.get(s) or {}).get("clients") or {})}
    accounts = {rec["account_id"]: (e, rec) for e, rec in U._load().items()
                if isinstance(rec, dict) and rec.get("account_id") in mine} if mine else {}
    out: Dict[str, Dict[str, Any]] = {}
    for s in subs:
        if s not in mine:
            out[s] = {"state": "unknown", "sessions_since": None, "keys_since": None}
            continue
        row = table[s]
        email, rec = accounts.get(s) or ("", None)
        if rec is None:
            state = row.get("gone") or "deleted"
        elif RS.effective_region(rec) != RC.local_region():
            state = "moved"
        elif rec.get("disabled") or not U.is_verified(rec) or not oidc._here(email, rec):
            state = "disabled"
        else:
            state = "active"
        out[s] = {"state": state, "sessions_since": row.get("sessions_since"), "keys_since": row.get("keys_since")}
    return out
