"""A Google credential signs a person in once.

Google's ID token is valid for an hour.  The first sign-in made with it is written down (SHA-256 of its signed part, never the token)
until it expires, in ``google_credentials_used.json`` beside ``users.json``, so every API worker sees it.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Optional

from motor_ai_sim.file_lock import store_lock

#: ``auth._verify_google_token`` accepts a token this long after its expiry; kept a little longer than that
LEEWAY_S = 120
#: for a token without a readable expiry
DEFAULT_LIFE_S = 3600


class StoreUnavailable(Exception):
    """The list cannot be read or written: the sign-in has to be tried again."""


def used_path() -> Path:
    from motor_ai_sim import users as U
    return Path(U._USERS_FILE).parent / "google_credentials_used.json"


_LOCK = store_lock(lambda: used_path())


def spend(credential: str, exp: Optional[float], *, now: Optional[float] = None) -> bool:
    """True for the first use of ``credential``, False for every later one."""
    from motor_ai_sim.private_files import chmod_private, ensure_private_dir, open_private
    now = time.time() if now is None else now
    key = hashlib.sha256(credential.rsplit(".", 1)[0].encode("utf-8")).hexdigest()        # header.payload
    p = used_path()
    try:
        with _LOCK:
            try:
                used = json.loads(p.read_text(encoding="utf-8"))
            except FileNotFoundError:
                used = {}
            if not isinstance(used, dict):
                raise ValueError("not a table")
            used = {k: v for k, v in used.items() if isinstance(v, (int, float)) and v >= now}
            if key in used:
                return False
            used[key] = float(exp if isinstance(exp, (int, float)) else now + DEFAULT_LIFE_S) + LEEWAY_S
            ensure_private_dir(p.parent)
            tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
            with open_private(tmp, "w") as f:
                json.dump(used, f)
            os.replace(tmp, p)
            chmod_private(p)
            return True
    except (OSError, ValueError) as e:                      # a list that cannot be read would forget every use
        raise StoreUnavailable(type(e).__name__) from e
