"""Self-hosted user accounts: file store + PBKDF2 passwords + HS256 JWTs.

Replaces Firebase Auth (project deleted 2026-08-20).  Design constraints:

- ZERO new dependencies: hashing is hashlib.pbkdf2_hmac (600k iterations,
  per-user random salt), tokens are pyjwt HS256 (pyjwt was already a
  dependency of the old Firebase verification).
- The store is one JSON file, config/users.json — the same file-backed
  philosophy as the family catalog: readable, diffable, backed up with the
  repo's config directory.  Writes are atomic (tmp + replace) under a lock.
- Tokens carry {sub=email, tier, exp}; the tier is ALSO re-read from the
  store on every resolve, so demoting or disabling an account takes effect
  on the next request, not at token expiry.
- The signing secret lives in config/.auth_secret (created on first use,
  0600 not enforceable on Windows — the config dir is already the trust
  boundary here).  AUTH_SECRET env overrides it for multi-node deploys.
  An EXISTING secret file is never overwritten: silently minting a new secret
  because a read came back empty would invalidate every live session at once,
  which is one of the ways "everybody got logged out" can happen and leave no
  trace.  A secret that cannot be read fails closed (store_unavailable).
- Every issued token carries a `sid` — a server-side session id recorded in
  sessions.py, so a session can be listed, aged, and revoked, and so a
  rejection can be logged with something more useful than an email.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Optional

import jwt

from motor_ai_sim.config import DEFAULT_CONFIG_PATH
from motor_ai_sim.file_lock import store_lock
from motor_ai_sim.sessions import StoreUnavailable

log = logging.getLogger(__name__)

_USERS_FILE = Path(DEFAULT_CONFIG_PATH).parent / "users.json"
_SECRET_FILE = Path(DEFAULT_CONFIG_PATH).parent / ".auth_secret"
# Cross-process (deploy stage 2): two API instances and the worker may all write users.json - see file_lock.py.
_LOCK = store_lock(lambda: _USERS_FILE)

_PBKDF2_ITERS = 600_000
_TOKEN_TTL_S = 30 * 24 * 3600          # 30 days
#: Inside this window before `exp`, /api/me hands back a renewed token with the
#: SAME sid — a session that is actively used never expires under the user.
RENEW_WINDOW_S = 7 * 24 * 3600         # 7 days
#: "user" = Configure only (Motors + Configure); "engineer" = the whole simulation UI on the account's OWN workspace and the dies it
#: is granted (no admin sections, no user management, no shared stores); "admin" = everything.  (Owner 2026-10-14.)
#: "oem" (owner 2026-10-17) = an OEM producer: sees only the productions it is a member of (motor_ai_sim.production); never the simulation UI.
ROLES = ("user", "oem", "engineer", "admin")

#: Optional per-account CPU-hour allowance per month (owner 2026-10-14).  PREPARATION ONLY: stored and shown in Admin; no job is
#: blocked by it.  ``None`` = not set.
QUOTA_MAX_CPU_H = 1_000_000.0


class RoleProtected(ValueError):
    """A role change the registry refuses: the owner's own account, or the last admin."""


def normalize_quota(raw) -> Optional[float]:
    """``sim_quota_cpu_h_month`` as stored: None for empty / unset, else a float >= 0.  Anything else raises ValueError."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise ValueError("CPU quota must be a number of hours")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ValueError("CPU quota must be a number of hours")
    if v != v or v < 0 or v > QUOTA_MAX_CPU_H:
        raise ValueError("CPU quota must be between 0 and %d hours" % int(QUOTA_MAX_CPU_H))
    return round(v, 3)


def _check_role_change(users: dict, email: str, new_role: str) -> None:
    """Refuse to take admin away from the owner's own account (``ADMIN_EMAILS``) or from the last admin.  Called under the lock
    with the loaded registry, by every writer of a role."""
    if new_role == "admin" or (users.get(email) or {}).get("role") == new_role:
        return
    from motor_ai_sim import auth as _auth
    if email in _auth._ADMIN_EMAILS:
        raise RoleProtected("the owner's account is always admin and cannot be changed")
    if (users.get(email) or {}).get("role") != "admin":
        return
    others = [e for e, r in users.items() if e != email and r.get("role") == "admin" and not r.get("disabled")]
    # an allowlisted address is a backup admin only while its loaded record is neither disabled nor a factory (oem) identity
    # (the registry snapshot under the lock; a listed address without a record counts, as before)
    others += [e for e in _auth._ADMIN_EMAILS if e != email and e not in others
               and not (users.get(e) or {}).get("disabled") and (users.get(e) or {}).get("role") != "oem"
               and (users.get(e) or {}).get("kind") != "agent"]
    if not others:
        raise RoleProtected("this is the last admin; make another account admin first")


def _migrate_role(rec: dict) -> str:
    """Old free/pro/team/internal/etc. tiers collapse to user; admin stays admin."""
    if rec.get("kind") == "agent":
        value = rec.get("role") or "user"
        return str(value) if str(value) in ("user", "engineer") else "user"
    v = rec.get("role") or rec.get("tier") or "user"
    return str(v) if str(v) in ("admin", "engineer", "oem") else "user"

#: Every possible outcome of verifying a bearer token.  Only the first is a
#: success; only `store_unavailable` is NOT the client's fault and must never
#: cost the user their session.
REASONS = ("ok", "expired", "bad_signature", "malformed", "unknown_user",
           "disabled", "revoked", "idle_timeout", "no_session", "store_unavailable")

#: ``on``: a token that names no session is refused (``no_session``).  Default off: it works until it runs out, as before.
NEEDS_SESSION_ENV = "MOTRES_TOKEN_NEEDS_SESSION"


def token_needs_session() -> bool:
    return os.environ.get(NEEDS_SESSION_ENV, "").strip().lower() in ("on", "1", "true", "yes")


@dataclasses.dataclass
class TokenResult:
    """The structured answer verification owes its caller.

    `None` was never enough: "expired", "the account is gone" and "users.json
    was locked for 40 ms by an antivirus scan" all collapsed into it, and the
    frontend treated all three as a logout.
    """
    reason: str                              # one of REASONS
    user: Optional[dict] = None              # {uid,email,tier} when reason=='ok'
    email: str = ""                          # decodable even on failure
    sid: str = ""
    exp: float = 0.0
    renewed_token: Optional[str] = None      # set when inside RENEW_WINDOW_S

    @property
    def ok(self) -> bool:
        return self.reason == "ok" and self.user is not None

    @property
    def store_unavailable(self) -> bool:
        return self.reason == "store_unavailable"


# ── secret ───────────────────────────────────────────────────────────────────

#: The signing secret read from `_SECRET_FILE`, cached for the life of the process as ``(path, secret)``.  It never changes
#: at runtime (a changed file is a restart, or `AUTH_SECRET` in the environment, which is read first on every call), and
#: reading it used to take the cross-process `users.json` lock on EVERY authenticated request, inside the async
#: middleware, behind whatever holds that lock (an argon2 hash takes ~100 ms under it).
_SECRET_CACHE: "Optional[tuple]" = None


def _secret() -> str:
    """The HS256 signing secret.  Raises StoreUnavailable rather than rotate.

    Created once on first use.  If the file EXISTS but reads back empty or
    raises, that is a filesystem problem, not a missing secret — generating a
    replacement would sign out every session on the deployment, so we refuse
    and say so.

    `AUTH_SECRET` in the environment wins and is not required.  Otherwise the file's value is read ONCE per process and
    kept in memory: only that first read takes the store lock (it may also have to create the file).
    """
    env = os.environ.get("AUTH_SECRET", "").strip()
    if env:
        return env
    cached = _SECRET_CACHE
    if cached is not None and cached[0] == str(_SECRET_FILE):
        return cached[1]
    with _LOCK:
        return _read_or_create_secret()


def _read_or_create_secret() -> str:
    """The file branch of :func:`_secret`; the caller holds `_LOCK`."""
    global _SECRET_CACHE
    cached = _SECRET_CACHE
    if cached is not None and cached[0] == str(_SECRET_FILE):        # another thread filled it while we waited
        return cached[1]
    if _SECRET_FILE.exists():
        try:
            s = _SECRET_FILE.read_text(encoding="utf-8").strip()
        except Exception as e:
            log.error("auth: %s exists but could not be read (%s: %s) — "
                      "REFUSING to mint a new secret (that would sign out "
                      "every session); auth is unavailable until this is "
                      "fixed", _SECRET_FILE, type(e).__name__, e)
            raise StoreUnavailable(f"secret unreadable: {e}") from e
        if s:
            _SECRET_CACHE = (str(_SECRET_FILE), s)
            return s
        log.error("auth: %s exists but is EMPTY — refusing to overwrite it. "
                  "Restore the secret from a backup, or delete the file "
                  "deliberately to start fresh (everyone signs in again).",
                  _SECRET_FILE)
        raise StoreUnavailable("secret file is empty")
    s = secrets.token_hex(32)
    from motor_ai_sim.private_files import ensure_private_dir, write_private_text
    ensure_private_dir(_SECRET_FILE.parent)
    write_private_text(_SECRET_FILE, s)
    log.warning("auth: generated a new signing secret at %s (first run)",
                _SECRET_FILE)
    _SECRET_CACHE = (str(_SECRET_FILE), s)
    return s


# ── store ────────────────────────────────────────────────────────────────────

def _load() -> dict:
    """The registry.  Raises StoreUnavailable when the file is there but
    unreadable — a caller that cannot tell that apart from an empty registry
    will either sign everyone out or, if it then writes, DELETE every account.
    A missing file is genuinely empty and returns {}."""
    try:
        with open(_USERS_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        log.error("auth: %s is unreadable (%s: %s) — this is transient/"
                  "environmental, sessions are NOT being rejected for it",
                  _USERS_FILE, type(e).__name__, e)
        raise StoreUnavailable(str(e)) from e
    d = d if isinstance(d, dict) else {}
    for rec in d.values():
        if isinstance(rec, dict):
            rec["role"] = _migrate_role(rec)
    return d


def _load_soft() -> dict:
    """`_load` for read-only lookups that must degrade rather than raise."""
    try:
        return _load()
    except StoreUnavailable:
        return {}


def _save(d: dict) -> None:
    from motor_ai_sim.private_files import chmod_private, ensure_private_dir, open_private
    ensure_private_dir(_USERS_FILE.parent)
    # unique per call (pid + thread + random): two API colours / the worker never write the same temp file
    tmp = _USERS_FILE.with_name("%s.%d.%d.%s.tmp" % (_USERS_FILE.name, os.getpid(), threading.get_ident(),
                                                     secrets.token_hex(4)))
    try:
        with open_private(tmp, "w") as f:       # 0600 — audit 2026-09-29 #9
            json.dump(d, f, indent=1, ensure_ascii=False, sort_keys=True)
        tmp.replace(_USERS_FILE)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    chmod_private(_USERS_FILE)


def _norm(email: str) -> str:
    return (email or "").strip().lower()


# ── passwords ────────────────────────────────────────────────────────────────
# New hashes are argon2id (argon2-cffi, library defaults: m=64 MiB, t=3, p=4),
# stored as the self-describing "$argon2id$..." string with `pw_algo:
# "argon2id"` and NO pw_salt.  Records written before 2026-09-28 carry
# `pw_salt` + `pw_iters` + a hex PBKDF2-SHA256 `pw_hash`; they keep verifying
# and are re-hashed to argon2id on the next successful login.  The schema
# change is read-compatible: a record without `pw_algo` is PBKDF2, a record
# without `email_verified` is verified (every pre-existing account was created
# by an admin, an invite or Google — all of which prove the address).

from argon2 import PasswordHasher as _PasswordHasher
from argon2 import exceptions as _argon2_exc

_PH = _PasswordHasher()                    # argon2id by default
_DUMMY_HASH: Optional[str] = None          # burned for unknown accounts

PASSWORD_MIN_LEN = 10
PASSWORD_MAX_LEN = 256

#: A deliberately small list of the passwords that survive a 10-character
#: minimum and still top every breach corpus.  Not a substitute for a breach
#: API; enough to refuse the obvious.
COMMON_PASSWORDS = frozenset("""
password12 password123 password1234 password12345 password123456 passw0rd123
1234567890 12345678910 0123456789 0987654321 9876543210 1111111111 0000000000
1234512345 1234554321 1q2w3e4r5t 1qaz2wsx3edc qwertyuiop qwerty1234 qwerty12345
qwerty123456 asdfghjkl1 asdfghjkl; zxcvbnm123 abcdefghij abcd123456 abc1234567
iloveyou12 iloveyou123 letmein123 welcome123 welcome1234 administrator admin12345
admin123456 changeme123 football123 baseball123 monkey12345 dragon12345
sunshine123 princess123 superman123 starwars123 trustno1234 michael123
computer123 internet123 whatever123 master12345 shadow12345 jordan23123
p@ssw0rd123 p@ssword123 password!123 motorsim123 aerostator1 aerostator123
""".split())


class PasswordPolicyError(ValueError):
    """A password that the policy refuses; the message is safe to show."""


def check_password_policy(password: str, email: str = "") -> None:
    """Raise PasswordPolicyError with a human reason, or return None."""
    pw = password or ""
    if len(pw) < PASSWORD_MIN_LEN:
        raise PasswordPolicyError(
            f"password must be at least {PASSWORD_MIN_LEN} characters")
    if len(pw) > PASSWORD_MAX_LEN:
        raise PasswordPolicyError(
            f"password must be at most {PASSWORD_MAX_LEN} characters")
    low = pw.lower()
    if low in COMMON_PASSWORDS or len(set(pw)) <= 2:
        raise PasswordPolicyError("this password is too common — choose another")
    local = _norm(email).split("@", 1)[0]
    if local and len(local) >= 4 and (low == local or low == _norm(email)):
        raise PasswordPolicyError("password must not be your e-mail address")


def _argon2(password: str) -> str:
    return _PH.hash(password or "")


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = _argon2(secrets.token_urlsafe(24))
    return _DUMMY_HASH


def _hash_pw(password: str, salt_hex: str) -> str:
    """Legacy PBKDF2-SHA256 — verification of pre-argon2 records only."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex),
        _PBKDF2_ITERS).hex()


def _pw_fields(password: str) -> dict:
    """The record fields for a fresh argon2id hash (legacy fields cleared)."""
    return {"pw_algo": "argon2id", "pw_hash": _argon2(password),
            "pw_salt": None, "pw_iters": None,
            "pw_changed": time.strftime("%Y-%m-%dT%H:%M:%S")}


def _apply_pw(rec: dict, password: str) -> None:
    rec.update(_pw_fields(password))
    rec.pop("pw_salt", None)
    rec.pop("pw_iters", None)


def _verify_pw(rec: Optional[dict], password: str) -> bool:
    """Constant-time check of `password` against a record (or a dummy hash
    when `rec` is None, so unknown accounts cost the same time)."""
    pw = password or ""
    if rec is None or rec.get("pw_algo") == "argon2id" or not rec.get("pw_salt"):
        h = (rec or {}).get("pw_hash") if rec is not None else None
        if not isinstance(h, str) or not h.startswith("$argon2"):
            try:
                _PH.verify(_dummy_hash(), pw)
            except Exception:
                pass
            return False
        try:
            return bool(_PH.verify(h, pw))
        except (_argon2_exc.VerifyMismatchError, _argon2_exc.VerificationError,
                _argon2_exc.InvalidHashError):
            return False
    try:
        iters = int(rec.get("pw_iters") or _PBKDF2_ITERS)
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"),
                                   bytes.fromhex(rec["pw_salt"]), iters).hex()
    except Exception:
        return False
    return hmac.compare_digest(calc, str(rec.get("pw_hash") or ""))


def clean_person_name(raw, email: str = "") -> str:
    """A person's name for display, one rule everywhere (accounts, production members): trimmed, one line, at most 80 characters; an address is not a name
    (anything with ``@``, or the account's own address)."""
    s = " ".join(str(raw or "").split())[:80]
    if "@" in s or (email and s.lower() == str(email).strip().lower()):
        return ""
    return s


def needs_name(rec: Optional[dict], email: str = "") -> bool:
    """True for a person's account (not an agent) that has no usable name: empty, or the address itself."""
    if not rec or rec.get("kind") == "agent":
        return False
    return not clean_person_name(rec.get("name"), email)


def is_verified(rec: Optional[dict]) -> bool:
    """Absent key = a pre-2026-09-28 account = verified (read-compatible)."""
    return bool(rec) and rec.get("email_verified", True) is not False


def address_proven(rec: Optional[dict]) -> bool:
    """Did the person show that the mailbox is theirs: a mailed link, a password reset or Google?  Stricter than ``is_verified``,
    which also lets in an account that an administrator approved or that is older than the field."""
    return bool(rec) and rec.get("email_verified") is True and rec.get("verified_by") in ("link", "reset", "google")


def needs_own_password(rec: Optional[dict]) -> bool:
    """The password was chosen by an administrator and the person has not replaced it through a mailed link yet."""
    return bool(rec) and bool(rec.get("password_set_by_admin"))


def create_user(email: str, password: Optional[str], role: str = "user",
                name: str = "", *, signup: bool = False) -> dict:
    """``signup``: the person opens the account (first Google sign-in), so this server is its home."""
    email = _norm(email)
    if not email or "@" not in email:
        raise ValueError(f"'{email}' is not an email address")
    agent = password is None
    if agent and role not in ("user", "engineer"):
        raise ValueError("agent role must be user or engineer")
    if not agent:
        check_password_policy(password or "", email)
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    with _LOCK:
        users = _load()
        if email in users:
            raise ValueError(f"user '{email}' already exists")
        rec = {
            "role": role,
            "name": name or "",
            "disabled": False,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if agent:
            rec.update({"kind": "agent", "email_verified": True})
        else:
            _apply_pw(rec, password)
        if signup:
            rec.update(_home_here())
        users[email] = rec
        _save(users)
    return public_user(email)


def create_agent_user(email: str, role: str = "user", name: str = "") -> dict:
    """Create an agent account without any password material."""
    return create_user(email, None, role=role, name=name)


def is_agent(email: str) -> bool:
    return (_load().get(_norm(email)) or {}).get("kind") == "agent"


def agent_accounts() -> dict:
    """``{address: name}`` of every agent account, disabled ones too: what they calculated stays theirs."""
    return {e: str(r.get("name") or "").strip() or e.split("@")[0] for e, r in _load().items() if isinstance(r, dict) and r.get("kind") == "agent"}


def contains_agent_recipient(message) -> bool:
    """Fail closed before delivery when any visible or resent recipient is an agent."""
    from email.utils import getaddresses
    names = ("To", "Cc", "Bcc", "Resent-To", "Resent-Cc", "Resent-Bcc")
    addresses = [addr.strip().lower() for _, addr in getaddresses(
        [str(v) for name in names for v in message.get_all(name, [])]) if addr]
    if not addresses:
        return False
    records = _load()  # unreadable registry raises; caller must suppress delivery
    return any((records.get(addr) or {}).get("kind") == "agent" for addr in addresses)


def set_password(email: str, password: str, *, by_admin: bool = False) -> None:
    """``by_admin``: somebody else knows this password; the mark stays until the person sets one through a mailed link."""
    email = _norm(email)
    check_password_policy(password, email)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        if users[email].get("kind") == "agent":
            raise ValueError("password sign-in is unavailable")
        _apply_pw(users[email], password)
        users[email]["has_password"] = True
        if by_admin:
            users[email]["password_set_by_admin"] = True
        _save(users)


# ── self-service registration / verification / reset ─────────────────────────
# Single-use links: the signed token carries a random nonce whose SHA-256 is
# stored on the record under `link_nonces[purpose]`.  Using the link deletes
# it; asking for a new one replaces it.  Tokens are signed with a key DERIVED
# from the session secret (HMAC "email-link-v1"), and carry their own issuer,
# so a link can never be presented as a session token or vice versa.

LINK_TTL_S = 24 * 3600
_LINK_ISS = "motor-ai-sim-link"
LINK_PURPOSES = ("verify", "reset")


def _link_key() -> bytes:
    return hmac.new(_secret().encode("utf-8"), b"email-link-v1",
                    hashlib.sha256).digest()


def _nonce_digest(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def issue_link_token(email: str, purpose: str,
                     ttl_s: int = LINK_TTL_S) -> str:
    """Mint a single-use link token and remember its nonce on the record."""
    if purpose not in LINK_PURPOSES:
        raise ValueError(purpose)
    email = _norm(email)
    nonce = secrets.token_urlsafe(24)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        ln = users[email].get("link_nonces")
        ln = dict(ln) if isinstance(ln, dict) else {}
        ln[purpose] = _nonce_digest(nonce)
        users[email]["link_nonces"] = ln
        _save(users)
    now = int(time.time())
    return jwt.encode({"sub": email, "purpose": purpose, "nonce": nonce,
                       "iat": now, "exp": now + int(ttl_s), "iss": _LINK_ISS},
                      _link_key(), algorithm="HS256")


def consume_link_token(token: str, purpose: str) -> Optional[str]:
    """Verify + burn a link token.  Returns the email, or None for ANY
    failure (expired, forged, reused, wrong purpose, unknown account)."""
    try:
        claims = jwt.decode(token or "", _link_key(), algorithms=["HS256"],
                            issuer=_LINK_ISS,
                            options={"require": ["exp", "sub", "nonce"]})
    except Exception:
        return None
    if claims.get("purpose") != purpose:
        return None
    email = _norm(claims.get("sub") or "")
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            return None
        ln = rec.get("link_nonces") if isinstance(rec.get("link_nonces"), dict) else {}
        want = ln.get(purpose) or ""
        got = _nonce_digest(str(claims.get("nonce") or ""))
        if not want or not hmac.compare_digest(want, got):
            return None
        ln = dict(ln)
        ln.pop(purpose, None)
        rec["link_nonces"] = ln
        _save(users)
    return email


# ── short links (the mailed URL is ~55 characters and needs no JavaScript) ────
# The mail carries `/api/auth/link/v/<id>` (confirm) or `/link/r/<id>` (reset): a 16-character opaque id.  Only its SHA-256 is
# stored on the account record, under `short_links` (up to three live ones per purpose, so a resend does not kill the first
# mail), with its expiry and, for a sign-up started in an AI app's authorization window, the consent-page path to go back to.
# A spent id is remembered in `short_used`, so a second click (or a mail scanner that opened the link first) can say "already
# confirmed" instead of "invalid".  The old long JWT links keep working (`consume_link_token`).

SHORT_LINK_LIVE = 3
_SHORT_USED_KEEP = 8


def _sid_digest(sid: str) -> str:
    return hashlib.sha256(("short-link|" + str(sid)).encode("utf-8")).hexdigest()


def issue_short_link(email: str, purpose: str, ttl_s: int = LINK_TTL_S, return_path: str = "", next_path: str = "") -> str:
    """Mint a short single-use link id for `email` / `purpose`; KeyError for an unknown account.

    ``next_path``: an app page the "confirmed" page leads on to (already validated by ``return_path.safe_app_path``; it
    confers no access, it is only where the visitor lands once signed in)."""
    if purpose not in LINK_PURPOSES:
        raise ValueError(purpose)
    email = _norm(email)
    sid = secrets.token_urlsafe(12)                      # 16 URL-safe characters, 96 bits
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        now = int(time.time())
        live = [r for r in (users[email].get("short_links") or []) if isinstance(r, dict) and r.get("exp", 0) > now]
        same = [r for r in live if r.get("p") == purpose][-(SHORT_LINK_LIVE - 1):]
        live = [r for r in live if r.get("p") != purpose] + same
        row = {"p": purpose, "d": _sid_digest(sid), "exp": now + int(ttl_s)}
        if return_path:
            row["rp"] = str(return_path)[:300]
        if next_path:
            row["nx"] = str(next_path)[:300]
        live.append(row)
        users[email]["short_links"] = live
        _save(users)
    return sid


def find_short_link(sid: str, purpose: str) -> Optional[dict]:
    """Look a short id up WITHOUT burning it.  -> {email, state, return_path} with state "valid" | "used" | "expired", or None when
    the id is unknown (never issued, or long forgotten)."""
    if not isinstance(sid, str) or not (8 <= len(sid) <= 64):
        return None
    d = _sid_digest(sid)
    now = int(time.time())
    for email, rec in _load_soft().items():
        if not isinstance(rec, dict):
            continue
        for r in rec.get("short_links") or []:
            if isinstance(r, dict) and r.get("p") == purpose and hmac.compare_digest(str(r.get("d") or ""), d):
                return {"email": email, "state": "valid" if r.get("exp", 0) > now else "expired", "return_path": r.get("rp", ""),
                        "next_path": r.get("nx", "")}
        if (rec.get("short_used") or {}).get(d) == purpose:
            # a mail scanner may open the link first: the person's own click still finds the page it leads to
            return {"email": email, "state": "used", "return_path": "", "next_path": (rec.get("short_next") or {}).get(d, "")}
    return None


def spend_short_links(email: str, purpose: str, sid: str = "", next_path: str = "") -> None:
    """After the link was used: forget every live id of this purpose and remember the spent one(s).

    ``next_path`` stays attached to the spent id so a second click (or the person after a mail scanner) still finds the page."""
    email = _norm(email)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            return
        used = dict(rec.get("short_used") or {})
        nexts = dict(rec.get("short_next") or {})
        keep = []
        for r in rec.get("short_links") or []:
            if isinstance(r, dict) and r.get("p") == purpose:
                used[str(r.get("d"))] = purpose
                if r.get("nx"):
                    nexts[str(r.get("d"))] = str(r.get("nx"))
            else:
                keep.append(r)
        if sid:
            used[_sid_digest(sid)] = purpose
            if next_path:
                nexts[_sid_digest(sid)] = str(next_path)[:300]
        for k in list(used)[:-_SHORT_USED_KEEP]:
            used.pop(k, None)
        nexts = {k: v for k, v in nexts.items() if k in used}
        rec["short_links"] = keep
        rec["short_used"] = used
        if nexts:
            rec["short_next"] = nexts
        else:
            rec.pop("short_next", None)
        _save(users)


def consume_short_link(sid: str, purpose: str) -> Optional[str]:
    """Spend a short id: the address when it was valid (and is now burnt with its siblings), else None.  For the JSON endpoints
    (``/api/auth/verify``, ``/api/auth/reset/confirm``), which take either a long token or a short id."""
    info = find_short_link(sid, purpose)
    if info is None or info["state"] != "valid":
        return None
    spend_short_links(info["email"], purpose, sid)
    return info["email"]


def peek_link_token(token: str, purpose: str) -> Optional[str]:
    """The address of a long (JWT) link that is still valid, WITHOUT burning it (the reset form checks it before the new password
    is accepted); None for anything `consume_link_token` would refuse."""
    try:
        claims = jwt.decode(token or "", _link_key(), algorithms=["HS256"], issuer=_LINK_ISS,
                            options={"require": ["exp", "sub", "nonce"]})
    except Exception:
        return None
    if claims.get("purpose") != purpose:
        return None
    email = _norm(claims.get("sub") or "")
    rec = _load_soft().get(email)
    if rec is None:
        return None
    ln = rec.get("link_nonces") if isinstance(rec.get("link_nonces"), dict) else {}
    want, got = ln.get(purpose) or "", _nonce_digest(str(claims.get("nonce") or ""))
    return email if want and hmac.compare_digest(want, got) else None


def link_token_subject(token: str) -> str:
    """The address named by a long link whose SIGNATURE is genuine, even if it expired or was used ('' otherwise).  Only for
    saying "already confirmed" and prefilling the resend form; it proves nothing."""
    try:
        claims = jwt.decode(token or "", _link_key(), algorithms=["HS256"], issuer=_LINK_ISS,
                            options={"verify_exp": False, "require": ["sub"]})
    except Exception:
        return ""
    return _norm(claims.get("sub") or "")


def set_lang(email: str, lang: str) -> None:
    """Remember the language an account signed up in ('en' | 'zh-CN'); drives the language of its mails and link pages."""
    email = _norm(email)
    lang = "zh-CN" if str(lang or "").lower().replace("_", "-").startswith("zh") else "en"
    with _LOCK:
        users = _load()
        if email in users:
            users[email]["lang"] = lang
            _save(users)


def register_self(email: str, password: str, name: str = "") -> str:
    """Create an UNVERIFIED password account.

    Returns what happened, for the route to decide on mail — never for the
    client: "created" | "exists_unverified" | "exists_verified".  An existing
    account is never modified (in particular its password is NOT replaced:
    that would let anybody reset a pending registration)."""
    email = _norm(email)
    check_password_policy(password, email)
    fields = _pw_fields(password)          # hash first: same cost every branch
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is not None:
            if rec.get("kind") == "agent":
                return "exists_verified"
            return "exists_verified" if is_verified(rec) else "exists_unverified"
        rec = {"role": "user", "name": clean_person_name(name, email),
               "disabled": False,
               "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "email_verified": False, "has_password": True,
               "signup": "email", **_home_here()}
        rec.update(fields)
        rec.pop("pw_salt", None)
        rec.pop("pw_iters", None)
        users[email] = rec
        _save(users)
    return "created"


def set_pending_password(email: str, password: str) -> None:
    """The reader of a confirmation mail chose the password of a still unconfirmed account: it replaces the one the account was
    registered with.  The outstanding links stay valid (the confirmation burns them).  KeyError: no such account."""
    email = _norm(email)
    check_password_policy(password, email)
    fields = _pw_fields(password)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None or is_verified(rec):
            raise KeyError(email)
        rec.update(fields)
        rec.pop("pw_salt", None)
        rec.pop("pw_iters", None)
        rec["has_password"] = True
        _save(users)


def mark_verified(email: str, *, by: str = "link") -> bool:
    """Activate an account (link clicked, admin approval, Google proof)."""
    email = _norm(email)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            return False
        rec["email_verified"] = True
        rec["verified_by"] = by
        rec["verified_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        rec.pop("pending_approval", None)
        ln = rec.get("link_nonces")
        if isinstance(ln, dict):
            ln = dict(ln)
            ln.pop("verify", None)
            rec["link_nonces"] = ln
        rec["short_links"] = [r for r in (rec.get("short_links") or []) if not (isinstance(r, dict) and r.get("p") == "verify")]
        _save(users)
    try:
        from motor_ai_sim.directory.service import on_user_confirmed
        on_user_confirmed(email)
    except Exception as e:                                   # noqa: BLE001
        log.warning("directory: on_user_confirmed failed for %s (%s)", email, e)
    return True


def mark_pending_approval(email: str, reason: str = "smtp_not_configured") -> None:
    email = _norm(email)
    with _LOCK:
        users = _load()
        if email in users and not is_verified(users[email]):
            users[email]["pending_approval"] = reason
            _save(users)


def record_mail(email: str, kind: str, ok: bool, error: str = "") -> None:
    """Remember the last auth mail handed to the SMTP server for an account ({kind: verify|reset, ts, ok}); shown to the admin.
    ``ok`` means the server ACCEPTED the message: a later bounce is not knowable here.  Never raises."""
    email = _norm(email)
    try:
        with _LOCK:
            users = _load()
            if email in users:
                users[email]["last_mail"] = {"kind": kind, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": bool(ok),
                                             **({"error": error[:80]} if error else {})}
                _save(users)
    except Exception:                                        # noqa: BLE001 - a log line must not break the sign-up
        log.warning("users: could not record the last mail of an account")


def change_unverified_email(old: str, new: str) -> str:
    """Move an UNVERIFIED password account to another address (a typo at sign-up).  -> the new normalised address.

    KeyError: no such account.  ValueError: the account is verified (its address is proven, never edited here), the new address
    is invalid or already registered.  Outstanding links die with the old address (they name it); the signup consent
    (communication preferences) follows the account."""
    old, new = _norm(old), _norm(new)
    if not new or "@" not in new or any(c.isspace() for c in new) or len(new) > 254:
        raise ValueError(f"'{new}' is not an email address")
    with _LOCK:
        users = _load()
        if old not in users:
            raise KeyError(old)
        if is_verified(users[old]):
            raise ValueError("only an account whose address is not yet confirmed can change it")
        if new == old:
            return new
        if new in users:
            raise ValueError("this address is already registered")
        rec = users.pop(old)
        rec.pop("link_nonces", None)
        rec.pop("short_links", None)
        rec.pop("pending_approval", None)
        rec.pop("last_mail", None)
        users[new] = rec
        _save(users)
    return new


def list_pending() -> list[dict]:
    """Every account that cannot sign in yet because its e-mail is unproven."""
    out = []
    for email, rec in _load_soft().items():
        if is_verified(rec):
            continue
        out.append({**public_user(email),
                    "reason": rec.get("pending_approval") or "awaiting_link"})
    out.sort(key=lambda r: r.get("created") or "", reverse=True)
    return out


def link_google(email: str) -> None:
    """Google just proved `email` belongs to the caller.

    If an UNVERIFIED password account with that address exists, it was created
    by someone who never proved the mailbox — possibly an attacker squatting
    the address in advance.  Google's proof wins: the account is verified and
    its unproven password is DISCARDED (the owner can set one via reset).  An
    account already in use keeps its password: both doors open; when its record
    does not say who proved the address, it now says Google."""
    email = _norm(email)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec and rec.get("kind") == "agent":
            raise ValueError("passwordless agent account")
        if rec is None or address_proven(rec):
            return
        if not is_verified(rec):
            _apply_pw(rec, secrets.token_urlsafe(32))
            rec["has_password"] = False
            rec["link_nonces"] = {}
        rec["email_verified"] = True
        rec["verified_by"] = "google"
        rec["verified_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        rec.pop("pending_approval", None)
        _save(users)


def reset_password(email: str, password: str) -> None:
    """Set a new password after a reset link: argon2id, proves the mailbox
    (so the account becomes verified), and burns every outstanding link."""
    email = _norm(email)
    check_password_policy(password, email)
    fields = _pw_fields(password)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            raise KeyError(email)
        if rec.get("kind") == "agent":
            raise ValueError("password reset unavailable")
        rec.update(fields)
        rec.pop("pw_salt", None)
        rec.pop("pw_iters", None)
        rec["has_password"] = True
        rec.pop("password_set_by_admin", None)
        if not address_proven(rec):
            rec["email_verified"] = True
            rec["verified_by"] = "reset"
            rec["verified_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            rec.pop("pending_approval", None)
        rec["link_nonces"] = {}
        rec["short_links"] = []
        _save(users)


_UNSET = object()


def update_user(email: str, *, role: Optional[str] = None,
                disabled: Optional[bool] = None,
                name: Optional[str] = None,
                sim_quota_cpu_h_month=_UNSET) -> dict:
    email = _norm(email)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        if users[email].get("kind") == "agent" and role is not None and role not in ("user", "engineer"):
            raise ValueError("agent role must be user or engineer")
        if role is not None:
            if role not in ROLES:
                raise ValueError(f"role must be one of {ROLES}")
            if users[email].get("kind") != "agent":
                _check_role_change(users, email, role)
            users[email]["role"] = role
        if sim_quota_cpu_h_month is not _UNSET:
            q = normalize_quota(sim_quota_cpu_h_month)
            if q is None:
                users[email].pop("sim_quota_cpu_h_month", None)
            else:
                users[email]["sim_quota_cpu_h_month"] = q
        if disabled is not None:
            users[email]["disabled"] = bool(disabled)
        if name is not None:
            users[email]["name"] = str(name)
        _save(users)
    return public_user(email)


def delete_user(email: str) -> None:
    email = _norm(email)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        del users[email]
        _save(users)


def get_user(email: str) -> Optional[dict]:
    return _load_soft().get(_norm(email))


def list_users() -> list[dict]:
    return [public_user(e) for e in sorted(_load_soft().keys())]


def _quota_of(u: dict) -> Optional[float]:
    try:
        return normalize_quota(u.get("sim_quota_cpu_h_month"))
    except ValueError:
        return None


def public_user(email: str) -> dict:
    u = _load_soft().get(_norm(email)) or {}
    role = u.get("role", "user")
    if u.get("kind") == "agent" and role not in ("user", "engineer"):
        role = "user"
    return {"email": _norm(email), "role": role,
            "kind": "agent" if u.get("kind") == "agent" else "user",
            "name": u.get("name", ""), "disabled": bool(u.get("disabled")),
            "needs_name": needs_name(u, _norm(email)),
            "created": u.get("created"),
            # monthly CPU-hour allowance (None = not set); stored only, no job is blocked by it
            "sim_quota_cpu_h_month": _quota_of(u),
            # False only for a self-registered account whose link was never
            # used (absent on older records = verified).
            "email_verified": is_verified(u) if u else True,
            # last auth mail handed to SMTP ({kind, ts, ok}); None when none was recorded
            "last_mail": u.get("last_mail") if isinstance(u.get("last_mail"), dict) else None,
            # Which catalog motors this account may open (see below).  Shipped
            # with the record so the admin table draws the count without a
            # second round trip per user.
            "motors": normalize_grants(u.get("motors")),
            # NDA state (3D model menu): an account without it is served the simplified envelope only.
            "nda": normalize_nda(u.get("nda")),
            # consent to share my own data with the engineering dataset (motor_ai_sim.data_sharing); default False
            "data_sharing": normalize_data_sharing(u.get("data_sharing")),
            # two regions (docs/regions/DESIGN.md): the home region (eu when not set) and who set it (admin | classifier | signup | default)
            "home_region": _home_region(u), "home_region_source": _home_region_source(u)}


def _home_here() -> dict:
    from motor_ai_sim.regions import store as _RS
    return _RS.signup_fields()


def _home_region(u: dict) -> str:
    from motor_ai_sim.regions import store as _RS
    return _RS.effective_region(u)


def _home_region_source(u: dict) -> str:
    from motor_ai_sim.regions import store as _RS
    return _RS.region_source(u)


# ── NDA flag (3D model menu) ─────────────────────────────────────────────────
# `nda: {"signed": bool, "date": "YYYY-MM-DD", "by": admin email | "online"}` on the user record: set by an admin (Admin -> Users)
# or by the account itself through the online click-through (motor_ai_sim.nda), which also stores `version`, `company` and
# `record_id` (the line in legal/nda_signatures.jsonl).  Signed = the STEP download of the 3D model menu is open.
# Revoking keeps `version` / `company` / `record_id` of an online signature (the record itself is never touched) with signed False.

def normalize_nda(raw) -> dict:
    if not isinstance(raw, dict):
        return {"signed": False, "date": "", "by": ""}
    signed = bool(raw.get("signed"))
    date = str(raw.get("date") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date = ""
    out = {"signed": signed, "date": date if signed else "", "by": str(raw.get("by") or "")[:200] if signed else ""}
    for k in ("version", "company", "record_id", "revoked"):
        v = str(raw.get(k) or "").strip()[:300]
        if v:
            out[k] = v
    return out


def get_nda(email: str) -> dict:
    rec = _load_soft().get(_norm(email))
    return normalize_nda(rec.get("nda") if isinstance(rec, dict) else None)


def set_nda(email: str, signed: bool, date: Optional[str] = None, by: str = "", *, version: str = "", company: str = "",
            record_id: str = "") -> dict:
    """Mark the NDA of an account as signed (on `date`, default today UTC) or not signed.  Admin routes, and the online signing
    (``by="online"`` with version / company / record_id).  An admin editing the date of an online signature keeps its source."""
    email = _norm(email)
    if date is not None and date != "" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date)):
        raise ValueError("date must be YYYY-MM-DD")
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        old = normalize_nda(users[email].get("nda"))
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if signed:
            day = str(date) if date else today
            if old["signed"] and by != "online" and old.get("record_id"):
                users[email]["nda"] = dict(users[email]["nda"], date=day)          # keep the online source and its record
            else:
                nda = {"signed": True, "date": day, "by": str(by or "")}
                if version or company or record_id:
                    nda.update(version=version, company=company, record_id=record_id)
                users[email]["nda"] = nda
        elif old.get("record_id"):
            users[email]["nda"] = {"signed": False, "version": old.get("version", ""), "company": old.get("company", ""),
                                   "record_id": old["record_id"], "revoked": today}
        else:
            users[email].pop("nda", None)
        _save(users)
    return get_nda(email)


# ── data-sharing consent (engineering dataset) ───────────────────────────────
# `data_sharing: {"consent": bool, "version": "data_sharing_consent_v1", "time": ISO UTC}` on the user record, SEPARATE from the NDA
# (set_nda never touches it).  Only the account itself changes it (NDA dialog, account menu), through motor_ai_sim.data_sharing,
# which appends the audit line.  Absent = no consent.

def normalize_data_sharing(raw) -> dict:
    if not isinstance(raw, dict):
        return {"consent": False, "version": "", "time": ""}
    return {"consent": raw.get("consent") is True, "version": str(raw.get("version") or "")[:80],
            "time": str(raw.get("time") or "")[:40]}


def get_data_sharing(email: str) -> dict:
    rec = _load_soft().get(_norm(email))
    return normalize_data_sharing(rec.get("data_sharing") if isinstance(rec, dict) else None)


def set_data_sharing(email: str, consent: bool, version: str, time_iso: str) -> dict:
    email = _norm(email)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        users[email]["data_sharing"] = {"consent": bool(consent), "version": str(version), "time": str(time_iso)}
        _save(users)
    return get_data_sharing(email)


# ── per-user motor grants ────────────────────────────────────────────────────
# WHICH motors of the shared catalog an account may see is registry data, not a
# property of the machines: `motors: {"all": bool, "dies": [die names]}` on the
# user record. Enabled registered accounts also receive a read-time baseline
# for the shared CIANO14 40 new motor when its canonical files are installed.
# Admins (tier admin / ADMIN_EMAILS) bypass this entirely.

def _norm_default(raw) -> Optional[dict]:
    """Any stored shape -> `{"die": str, "config": str}` or None."""
    if not isinstance(raw, dict):
        return None
    die = str(raw.get("die") or "").strip()
    cfg = str(raw.get("config") or "").strip()
    return {"die": die, "config": cfg} if die and cfg else None


def _default_allowed(all_motors: bool, dies: list, default: Optional[dict]) -> bool:
    """A default motor must be one the account may open: any die for an
    ``all`` grant, otherwise a die named in the grant list."""
    return bool(default) and (all_motors or default["die"] in dies)


def normalize_grants(raw) -> dict:
    """Any stored shape -> `{"all": bool, "dies": [str]}` (never None), plus a
    `"default": {die, config}` key ONLY when an admin set one.  The default
    motor is dropped here whenever it is not covered by the grant, so a stale
    default can never outlive the grant it rode on."""
    if not isinstance(raw, dict):
        return {"all": False, "dies": []}
    dies = raw.get("dies")
    if not isinstance(dies, (list, tuple, set)):
        dies = []
    dies = sorted({str(d).strip() for d in dies if str(d).strip()})
    all_motors = bool(raw.get("all"))
    default = _norm_default(raw.get("default"))
    out = {"all": all_motors, "dies": dies}
    # CONFIGURATION grants (owner 2026-10-15): "<die>/<config>" entries that open
    # one configuration to the account - a PRIVATE one ("selected clients" in
    # Admin · Motors access), even when the die itself is not open to it.  Key present
    # ONLY when an admin set one, so every pre-existing record round-trips
    # byte-identical.
    cfgs = normalize_config_grants(raw.get("configs"))
    if cfgs:
        out["configs"] = cfgs
        # WHO made a configuration grant (owner 2026-10-27, project grants follow the project):
        # ``{"<die>/<config>": ["project:<id>", ...]}``.  Only the grants a development project added by
        # itself carry an entry; one an admin gave stays without.  Kept only for a key that is still granted,
        # so removing a grant (an admin un-ticking it) also forgets its origin and a later re-issue by
        # hand is an independent grant.  Key present ONLY when non-empty -> older records round-trip byte-identical.
        sources = normalize_grant_sources(raw.get("sources"), cfgs)
        if sources:
            out["sources"] = sources
    if _default_allowed(all_motors, dies, default):
        out["default"] = default
    return out


def normalize_config_grants(raw) -> list:
    """Any stored shape -> sorted unique ``["<die>/<config>", ...]``.  An entry
    must name both parts; a malformed one is dropped (never guessed)."""
    if not isinstance(raw, (list, tuple, set)):
        return []
    out = set()
    for item in raw:
        s = str(item or "").strip()
        die, sep, cfg = s.rpartition("/")
        die, cfg = die.strip(), cfg.strip()
        if sep and die and cfg:
            out.add(f"{die}/{cfg}")
    return sorted(out)


def normalize_grant_sources(raw, cfgs) -> dict:
    """Any stored shape -> ``{"<die>/<config>": ["project:<id>", ...]}`` for the keys in ``cfgs`` only."""
    if not isinstance(raw, dict):
        return {}
    keep = set(cfgs or [])
    out: dict = {}
    for key, value in raw.items():
        key = str(key or "").strip()
        if key not in keep or not isinstance(value, (list, tuple, set)):
            continue
        names = sorted({str(v).strip() for v in value if str(v or "").strip()})
        if names:
            out[key] = names
    return out


_BASELINE_DIE = "CIANO14 40 new"
_BASELINE_CONFIG = "L12"


def _shared_baseline_available() -> bool:
    """The default applies only to an installed shared L12 motor."""
    try:
        from motor_ai_sim.workspace import shared_root
        die = Path(str(shared_root())) / "dies" / _BASELINE_DIE
        return (die / "die.yaml").is_file() and (die / f"{_BASELINE_CONFIG}.yaml").is_file()
    except (OSError, RuntimeError, ValueError):
        return False


def _effective_motor_grants(email: str) -> dict:
    """Read-time grants for an existing, enabled account, without persistence."""
    registry = _load_soft()
    rec = registry.get(_norm(email))
    grants = normalize_grants(rec.get("motors") if isinstance(rec, dict) else None)
    if not isinstance(rec, dict) or bool(rec.get("disabled")):
        return grants
    if not _shared_baseline_available():
        return grants
    effective = dict(grants)
    if not effective["all"]:
        effective["dies"] = sorted(set(grants["dies"]) | {_BASELINE_DIE})
    if "default" not in effective:
        effective["default"] = {"die": _BASELINE_DIE, "config": _BASELINE_CONFIG}
    return effective


def get_motor_grants(email: str) -> dict:
    """What the account may open NOW: the stored grant plus the read-time
    shared baseline.  An admin-set default always wins over the baseline."""
    return _effective_motor_grants(email)


def get_stored_motor_grants(email: str) -> dict:
    """Only what an admin stored (Admin -> Users -> Motors), without the
    read-time baseline — what the admin dialog edits and saves back, so the
    baseline is never persisted as if an admin had chosen it."""
    rec = _load_soft().get(_norm(email))
    return normalize_grants(rec.get("motors") if isinstance(rec, dict) else None)


def get_default_motor(email: str) -> Optional[dict]:
    """Configured or shared-baseline starting motor, returned as fresh data."""
    default = _effective_motor_grants(email).get("default")
    return dict(default) if isinstance(default, dict) else None


_KEEP = object()


def set_motor_grants(email: str, *, all_motors: bool,
                     dies: Optional[list] = None, default=_KEEP,
                     configs=_KEEP) -> dict:
    """Replace an account's grants.  Written through the same atomic _save as
    every other registry change — never a second writer on users.json.

    `default` (`{"die", "config"}` or None) is the motor Configure opens on.
    Left out, the stored default is kept when the NEW grant still covers its
    die and cleared when it does not; None clears it.  The route validates
    that the die/configuration exist; this layer guarantees default ⊆ grants.
    """
    email = _norm(email)
    with _LOCK:
        users = _load()
        if email not in users:
            raise KeyError(email)
        if default is _KEEP:
            default = _norm_default((users[email].get("motors") or {}).get("default")
                                    if isinstance(users[email].get("motors"), dict) else None)
        else:
            default = _norm_default(default)
        previous = users[email].get("motors") if isinstance(users[email].get("motors"), dict) else {}
        if configs is _KEEP:
            configs = previous.get("configs")
        # the origin of a grant that stays granted stays with it (``normalize_grants`` drops the origin of a
        # grant that is gone)
        users[email]["motors"] = normalize_grants(
            {"all": all_motors, "dies": list(dies or []), "default": default,
             "configs": configs, "sources": previous.get("sources")})
        _save(users)
    return get_stored_motor_grants(email)


def rename_die_in_grants(old: str, new: str, *, dry_run: bool = False):
    """A die was renamed: carry every account's grants to the new name.

    Touches, in each stored ``motors`` record, the ``dies`` list, the
    ``"<die>/<config>"`` entries of ``configs`` and ``default.die``.  One load,
    one atomic save under the registry lock.  Returns ``(hits, undo)``:
    ``hits`` is ``[(email, what), ...]`` (what the rename changes - or would, in a
    ``dry_run``), ``undo`` restores the touched records (``None`` when nothing
    was written)."""
    import copy
    old, new = str(old), str(new)
    with _LOCK:
        users = _load()
        before: dict = {}
        hits: list = []
        for email, rec in users.items():
            m = rec.get("motors") if isinstance(rec, dict) else None
            if not isinstance(m, dict):
                continue
            what = []
            nm = copy.deepcopy(m)
            if old in (nm.get("dies") or []):
                nm["dies"] = sorted({new if d == old else d for d in nm["dies"]})
                what.append("die grant")
            cfgs = []
            for key in nm.get("configs") or []:
                die, sep, cfg = str(key).rpartition("/")
                cfgs.append(f"{new}/{cfg}" if sep and die == old else key)
            if cfgs != list(nm.get("configs") or []):
                nm["configs"] = sorted(set(cfgs))
                what.append("configuration grants")
                if isinstance(nm.get("sources"), dict):
                    renamed = {}
                    for key, value in nm["sources"].items():
                        die_part, sep, cfg_part = str(key).rpartition("/")
                        renamed[f"{new}/{cfg_part}" if sep and die_part == old else key] = value
                    nm["sources"] = renamed
            default = nm.get("default")
            if isinstance(default, dict) and default.get("die") == old:
                default["die"] = new
                what.append("default motor")
            if what:
                before[email] = copy.deepcopy(m)
                hits.append((email, ", ".join(what)))
                rec["motors"] = nm
        if dry_run or not hits:
            return hits, None
        _save(users)

    def undo() -> None:
        with _LOCK:
            cur = _load()
            for email, motors in before.items():
                if isinstance(cur.get(email), dict):
                    cur[email]["motors"] = motors
            _save(cur)
    return hits, undo


def move_config_in_grants(die: str, cfg: str, new_die: str, *, add_for=(), dry_run: bool = False,
                          new_cfg: str = ""):
    """A configuration moved to another die or renamed (``config_move.py``): every account's grants follow.

    In each stored ``motors`` record: the ``"<die>/<cfg>"`` entry of ``configs`` and its
    ``sources`` key become ``"<new_die>/<new_cfg>"`` (``new_cfg`` defaults to ``cfg``: a move);
    a ``default`` motor on it follows when the new die is still covered by the grant (else it
    is left out and reported) - a rename keeps the die, so its default always follows.  ``add_for``:
    accounts that saw the configuration through the OLD die (its grant, or its selected-client
    list) and would not see it on the new one - they get the ``"<new_die>/<cfg>"`` grant, so a
    move never takes a customer's access away.  One load, one atomic save under the registry
    lock.  Returns ``(hits, undo)`` like :func:`rename_die_in_grants`."""
    import copy
    die, cfg, new_die = str(die), str(cfg), str(new_die)
    new_cfg = str(new_cfg or cfg)
    old_key, new_key = f"{die}/{cfg}", f"{new_die}/{new_cfg}"
    add_for = {_norm(e) for e in (add_for or ())}
    with _LOCK:
        users = _load()
        before: dict = {}
        hits: list = []
        for email, rec in users.items():
            if not isinstance(rec, dict):
                continue
            m = rec.get("motors") if isinstance(rec.get("motors"), dict) else {}
            nm = copy.deepcopy(m)
            what = []
            cfgs = [str(k) for k in (nm.get("configs") or [])]
            if old_key in cfgs:
                cfgs = [new_key if k == old_key else k for k in cfgs]
                what.append(f"configuration grant {old_key} -> {new_key}")
                if isinstance(nm.get("sources"), dict) and old_key in nm["sources"]:
                    nm["sources"][new_key] = nm["sources"].pop(old_key)
            if _norm(email) in add_for and new_key not in cfgs:
                cfgs.append(new_key)
                what.append(f"configuration grant {new_key} added (saw it through die '{die}')")
            if cfgs != [str(k) for k in (nm.get("configs") or [])]:
                nm["configs"] = sorted(set(cfgs))
            default = nm.get("default")
            if isinstance(default, dict) and default.get("die") == die and default.get("config") == cfg:
                if new_die == die or bool(nm.get("all")) or new_die in (nm.get("dies") or []):
                    default["die"], default["config"] = new_die, new_cfg
                    what.append("default motor")
                else:
                    # a default must be covered by a WHOLE-die grant (_default_allowed); a dangling one would point at
                    # a configuration that is no longer there
                    nm.pop("default", None)
                    what.append(f"default motor {old_key} cleared: '{new_die}' is not granted as a whole")
            if what:
                before[email] = copy.deepcopy(rec.get("motors"))
                hits.append((email, "; ".join(what)))
                rec["motors"] = nm
        if dry_run or not hits:
            return hits, None
        _save(users)

    def undo() -> None:
        with _LOCK:
            cur = _load()
            for email, motors in before.items():
                if isinstance(cur.get(email), dict):
                    if motors is None:
                        cur[email].pop("motors", None)
                    else:
                        cur[email]["motors"] = motors
            _save(cur)
    return hits, undo


def config_grant_index() -> dict:
    """``{"<die>/<config>": [emails]}`` over every account's STORED grants (one
    registry read) - the "selected clients" of each private configuration.
    The grants ARE the client list; there is no second store."""
    out: dict = {}
    for email, rec in _load_soft().items():
        if not isinstance(rec, dict):
            continue
        g = rec.get("motors") if isinstance(rec.get("motors"), dict) else {}
        for key in normalize_config_grants(g.get("configs")):
            out.setdefault(key, []).append(_norm(email))
    return {k: sorted(v) for k, v in out.items()}


def config_grant_holders(key: str) -> list:
    """Every account whose STORED grants hold the configuration grant ``key``
    (``"<die>/<config>"``), sorted."""
    return config_grant_index().get(str(key or "").strip(), [])


def set_config_grant_holders(key: str, emails) -> list:
    """Make EXACTLY ``emails`` hold the configuration grant ``key``: added to
    those accounts, removed from every other one.  One load, one atomic save;
    every other part of each record (die grants, default motor) is untouched.
    Unknown e-mails raise ``KeyError`` before anything is written."""
    key = str(key or "").strip()
    want = {_norm(e) for e in (emails or []) if _norm(e)}
    with _LOCK:
        users = _load()
        unknown = sorted(want - set(users))
        if unknown:
            raise KeyError(", ".join(unknown))
        changed = False
        for email, rec in users.items():
            if not isinstance(rec, dict):
                continue
            stored = rec.get("motors") if isinstance(rec.get("motors"), dict) else None
            have = set(normalize_config_grants((stored or {}).get("configs")))
            if (key in have) == (email in want):
                continue
            if email in want:
                have.add(key)
            else:
                have.discard(key)
            g = dict(stored or {"all": False, "dies": []})
            g["configs"] = sorted(have)
            rec["motors"] = normalize_grants(g)
            changed = True
        if changed:
            _save(users)
    return config_grant_holders(key)


#: ``release_config_grant`` outcomes
GRANT_REMOVED = "removed"
GRANT_KEPT_OTHER_SOURCE = "kept_other_source"
GRANT_KEPT_INDEPENDENT = "kept_independent"
GRANT_ABSENT = "absent"
GRANT_NO_ACCOUNT = "no_account"
GRANT_STAFF = "staff"


def get_grant_sources(email: str) -> dict:
    """``{"<die>/<config>": ["project:<id>", ...]}`` - who made the account's stored configuration grants."""
    return dict(get_stored_motor_grants(email).get("sources") or {})


def add_grant_source(email: str, key: str, source: str) -> bool:
    """Record that ``source`` (``"project:<id>"``) made - or, when another source did, also vouches for - the
    configuration grant ``key``.  Never adds the grant itself.  False when the account or the grant is missing."""
    email, key, source = _norm(email), str(key or "").strip(), str(source or "").strip()
    if not source:
        return False
    with _LOCK:
        users = _load()
        rec = users.get(email)
        stored = rec.get("motors") if isinstance(rec, dict) and isinstance(rec.get("motors"), dict) else None
        if stored is None or key not in normalize_config_grants(stored.get("configs")):
            return False
        merged = dict(stored.get("sources") or {}) if isinstance(stored.get("sources"), dict) else {}
        current = normalize_grant_sources(merged, [key]).get(key, [])
        if source in current:
            return True
        merged[key] = sorted(set(current) | {source})
        rec["motors"] = normalize_grants({**stored, "sources": merged})
        _save(users)
    return True


def release_config_grant(email: str, key: str, source: str, *, legacy: bool = False, keep: bool = False) -> str:
    """Take back the configuration grant ``key`` for ``source`` (``"project:<id>"``).

    * ``source`` is among the grant's origins and the only one -> the grant is removed (``removed``);
    * other origins remain (another project) -> only this origin is dropped, the grant stays (``kept_other_source``);
    * the grant has no origin at all: an admin gave it (``kept_independent``) - unless ``legacy`` says the caller
      holds other proof that the project made it (a grant stored before origins were recorded), then it is removed;
    * the grant has origins but not ``source`` -> somebody else's (``kept_independent``);
    * ``keep`` (the grant is still warranted elsewhere): only ``source`` is dropped from the origins, when another origin
      remains; the grant itself always stays (``kept_other_source``);
    * not granted any more (``absent``), no such account (``no_account``), a staff account (admin / engineer role)
      whose access is the role's, never touched (``staff``).  One load, one atomic save under the registry lock."""
    email, key, source = _norm(email), str(key or "").strip(), str(source or "").strip()
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if not isinstance(rec, dict):
            return GRANT_NO_ACCOUNT
        if str(rec.get("role") or "") in ("admin", "engineer"):
            return GRANT_STAFF
        stored = rec.get("motors") if isinstance(rec.get("motors"), dict) else None
        cfgs = normalize_config_grants((stored or {}).get("configs"))
        if key not in cfgs:
            return GRANT_ABSENT
        raw_sources = dict(stored.get("sources") or {}) if isinstance(stored.get("sources"), dict) else {}
        origins = normalize_grant_sources(raw_sources, [key]).get(key, [])
        if source in origins:
            rest = [o for o in origins if o != source]
            if rest:
                raw_sources[key] = rest
                rec["motors"] = normalize_grants({**stored, "sources": raw_sources})
                _save(users)
                return GRANT_KEPT_OTHER_SOURCE
            if keep:
                return GRANT_KEPT_OTHER_SOURCE
        elif origins or not legacy:
            return GRANT_KEPT_INDEPENDENT
        if keep:
            return GRANT_KEPT_OTHER_SOURCE
        raw_sources.pop(key, None)
        rec["motors"] = normalize_grants({**stored, "configs": [c for c in cfgs if c != key],
                                          "sources": raw_sources})
        _save(users)
        return GRANT_REMOVED


# ── invites ──────────────────────────────────────────────────────────────────
# An invite is NOT a second store.  There is one registry, and an invite is a
# row in it that the vendor created on purpose, stamped with who invited whom,
# when and why:  `invite: {"by", "at", "note", "role"}`.  A second file would
# have to be kept in step with users.json on every rename, disable and delete —
# and the one thing this deployment cannot afford is two answers to "may this
# person in?".
#
# No e-mail is sent, and none can be: the host blocks outbound 25/465, so the
# admin tells the person to sign in with Google.  The row exists first, which is
# what makes the difference between an invited account (its tier and its motors
# are already decided) and an unknown Google address (auto-registered at `free`
# with NOTHING granted — see auth._registry_role).
#
# The password of an invited account is RANDOM and nobody holds it: the door is
# Google sign-in, or an admin password reset.  It is not left empty, because an
# empty hash is a hash somebody might one day match.

def invite_user(email: str, *, role: str = "user", name: str = "",
                by: str = "", note: str = "") -> dict:
    """Create — or re-invite — the account `email`, and stamp the invite.

    Re-inviting an EXISTING account is deliberate and idempotent: it sets the
    tier, clears `disabled` (an invite is "come in", and refusing the person at
    the door because an old row says disabled is the worst kind of silent no)
    and re-stamps who/when/why.  It never touches the password: an account that
    already signs in keeps signing in.
    """
    email = _norm(email)
    if not email or "@" not in email:
        raise ValueError(f"'{email}' is not an email address")
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    stamp = {"by": _norm(by) or "admin",
             "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "note": str(note or "")[:500],
             "role": role}
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            rec = {"role": role,
                   "name": name or "",
                   "disabled": False,
                   "has_password": False,
                   "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
            _apply_pw(rec, secrets.token_urlsafe(32))
            users[email] = rec
        else:
            if rec.get("kind") == "agent" and role not in ("user", "engineer"):
                raise ValueError("agent role must be user or engineer")
            if rec.get("kind") != "agent":
                _check_role_change(users, email, role)
            rec["role"] = role
            rec["disabled"] = False
            if name:
                rec["name"] = str(name)
        rec["invite"] = stamp
        _save(users)
    return public_user(email)


def invite_of(email: str) -> Optional[dict]:
    """The invite stamp on an account, or None if it was never invited."""
    inv = (_load_soft().get(_norm(email)) or {}).get("invite")
    return dict(inv) if isinstance(inv, dict) else None


def list_invites() -> list[dict]:
    """Every INVITED account, newest invite first: the public record + stamp.

    Accounts that arrived by themselves (an unknown Google address signing in)
    carry no stamp and are not listed here — they are in `list_users()`.
    """
    out = []
    for email, rec in _load_soft().items():
        inv = rec.get("invite")
        if not isinstance(inv, dict):
            continue
        out.append({**public_user(email),
                    "invited_by": inv.get("by") or "",
                    "invited_at": inv.get("at") or "",
                    "note": inv.get("note") or ""})
    out.sort(key=lambda r: r.get("invited_at") or "", reverse=True)
    return out


def any_users() -> bool:
    return bool(_load_soft())


# ── login / tokens ───────────────────────────────────────────────────────────

def authenticate(email: str, password: str, *, upgrade: bool = True) -> tuple[str, Optional[dict]]:
    """Password check with a status: ("ok", rec) | ("bad", None) |
    ("unverified", None) | ("disabled", None).

    The hash is ALWAYS computed (a dummy one for unknown addresses), and the
    non-"bad" statuses are only reachable with the CORRECT password, so a
    caller that reveals them reveals nothing to someone who does not already
    hold the credential.  A legacy PBKDF2 hash is upgraded to argon2id here."""
    email = _norm(email)
    u = _load_soft().get(email)
    if not _verify_pw(None if u and u.get("kind") == "agent" else u, password):
        return "bad", None
    if u.get("disabled"):
        return "disabled", None
    if not is_verified(u):
        return "unverified", None
    if upgrade and u.get("pw_algo") != "argon2id":        # upgrade=False: a frozen (migrating) account keeps its hash
        try:
            with _LOCK:
                users = _load()
                if email in users and users[email].get("pw_algo") != "argon2id":
                    _apply_pw(users[email], password)
                    users[email].pop("pw_changed", None)
                    _save(users)
                    log.info("auth: upgraded %s's password hash to argon2id", email)
        except Exception as e:                              # pragma: no cover
            log.warning("auth: argon2 rehash of %s failed (%s)", email, e)
    return "ok", u


def check_login(email: str, password: str) -> Optional[dict]:
    """Back-compat: the record when the password is right AND the account may
    sign in, else None."""
    status, rec = authenticate(email, password)
    return rec if status == "ok" else None


def issue_token(email: str, sid: Optional[str] = None,
                ttl_s: Optional[int] = None) -> str:
    """Sign a bearer for `email`.  `sid` names the server-side session; it is
    optional only so old call sites (and tests) keep working — a token without
    one simply cannot be listed or revoked, and is refused where
    ``MOTRES_TOKEN_NEEDS_SESSION`` is on.  A script takes ``server_token.open_token``."""
    email = _norm(email)
    u = _load_soft().get(email) or {}
    if u.get("kind") == "agent":
        raise ValueError("agent accounts authenticate only with agent keys")
    now = int(time.time())
    claims = {"sub": email, "email": email, "role": u.get("role", "user"),
              "iat": now, "exp": now + int(ttl_s or _TOKEN_TTL_S),
              "iss": "motor-ai-sim"}
    if sid:
        claims["sid"] = sid
    return jwt.encode(claims, _secret(), algorithm="HS256")


def token_exp(token: str) -> float:
    """`exp` of a token WITHOUT verifying it — for logging a rejection."""
    try:
        return float(jwt.decode(token, options={"verify_signature": False})
                     .get("exp") or 0.0)
    except Exception:
        return 0.0


def _unverified(token: str) -> dict:
    try:
        d = jwt.decode(token, options={"verify_signature": False})
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def verify_token(token: str, *, renew: bool = False) -> TokenResult:
    """Verify OUR HS256 token and SAY WHY when it fails.

    The reason is the whole point.  Before this existed, `/api/me` answered
    "rejected" for an expired token, a disabled account AND a users.json that
    happened to be locked by a virus scanner — and the frontend wiped the
    session for all three.  Only the first two are the user's problem.

    `renew=True` additionally mints a replacement token (same sid, exp pushed
    to now + _TOKEN_TTL_S) when the presented one is inside RENEW_WINDOW_S of
    expiry, so a session in daily use never runs out under the user.  A token
    without a sid is never renewed: nothing issues one any more, it runs out.
    """
    if not token or not isinstance(token, str):
        return TokenResult("malformed")
    try:
        secret = _secret()
    except StoreUnavailable:
        return TokenResult("store_unavailable")

    raw = _unverified(token)
    email_hint = _norm(str(raw.get("email") or raw.get("sub") or ""))[:320]      # any JSON value may stand here
    sid_hint = str(raw.get("sid") or "")[:80]

    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"],
                            issuer="motor-ai-sim",
                            options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError:
        return TokenResult("expired", email=email_hint, sid=sid_hint,
                           exp=float(raw.get("exp") or 0.0))
    except jwt.InvalidSignatureError:
        return TokenResult("bad_signature", email=email_hint, sid=sid_hint)
    except jwt.InvalidIssuerError:
        # Someone else's HS256 token, or ours from before the issuer existed.
        return TokenResult("bad_signature", email=email_hint, sid=sid_hint)
    except Exception:
        return TokenResult("malformed", email=email_hint, sid=sid_hint)

    email = _norm(claims.get("email") or claims.get("sub") or "")
    sid = str(claims.get("sid") or "")
    exp = float(claims.get("exp") or 0.0)

    try:
        users = _load()
    except StoreUnavailable:
        return TokenResult("store_unavailable", email=email, sid=sid, exp=exp)

    u = users.get(email)
    if u is None:
        return TokenResult("unknown_user", email=email, sid=sid, exp=exp)
    if u.get("kind") == "agent":
        return TokenResult("disabled", email=email, sid=sid, exp=exp)
    if u.get("disabled"):
        return TokenResult("disabled", email=email, sid=sid, exp=exp)

    if not sid and token_needs_session():
        return TokenResult("no_session", email=email, exp=exp)

    # The session registry is consulted only for tokens that CARRY a sid; a
    # legacy token predates the registry and cannot be revoked through it.
    if sid:
        from motor_ai_sim import sessions as S
        try:
            rec = S.get(sid)
        except StoreUnavailable:
            return TokenResult("store_unavailable", email=email, sid=sid, exp=exp)
        # A token whose session the readable registry does not know is refused like a revoked one (security
        # audit 2026-10-18): revocations live in the registry, so an unknown sid cannot be shown to be live.
        if not isinstance(rec, dict):
            return TokenResult("revoked", email=email, sid=sid, exp=exp)
        if rec.get("revoked"):
            # A session closed for idling keeps saying so, so every later request with its token gets the
            # distinct reason (the app shows "signed out after 30 minutes") and not a generic "revoked".
            return TokenResult("idle_timeout" if rec.get("revoked_reason") == S.IDLE_REASON else "revoked",
                               email=email, sid=sid, exp=exp)
        # Idle expiry of a WEB session (sessions.py docstring): only when no user activity AND no computation of
        # the account for the idle limit.  Agent tokens / API keys never reach this registry.
        from motor_ai_sim import session_activity as _SA
        if S.check_idle(sid, rec, activity=_SA.request_is_activity()):
            return TokenResult("idle_timeout", email=email, sid=sid, exp=exp)
        S.maybe_sweep_idle()

    renewed = None
    # (a token of a server command keeps the end it was given)
    if renew and sid and exp and (exp - time.time()) < RENEW_WINDOW_S and rec.get("login_method") != S.SERVER:
        try:
            renewed = issue_token(email, sid=sid)
            from motor_ai_sim import sessions as S
            S.extend(sid, time.time() + _TOKEN_TTL_S)
        except Exception as e:                              # pragma: no cover
            log.warning("auth: token renewal failed for %s (%s: %s)",
                        email, type(e).__name__, e)
            renewed = None

    return TokenResult("ok", user={"uid": email, "email": email,
                                   "role": u.get("role", "user")},
                       email=email, sid=sid, exp=exp, renewed_token=renewed)


def resolve_local_token(token: str) -> Optional[dict]:
    """Back-compat shim: `verify_token(...).user` or None.  New code should
    call `verify_token` and act on the REASON."""
    return verify_token(token).user


def set_own_name(email: str, name: str) -> dict:
    """The person sets their own name (the "What is your name?" window, the account menu).  An empty name or an address is refused; an agent has no such name."""
    email = _norm(email)
    clean = clean_person_name(name, email)
    if not clean:
        raise ValueError("enter your name")
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            raise KeyError(email)
        if rec.get("kind") == "agent":
            raise PermissionError("agent account")
        rec["name"] = clean
        _save(users)
    return public_user(email)


def ensure_account_id(email: str) -> str:
    """The permanent id of an account in our other applications (OpenID Connect ``sub``): random, made at the first use, never derived from the address and never changed or given to another account."""
    email = _norm(email)
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None:
            raise KeyError(email)
        if not rec.get("account_id"):
            rec["account_id"] = secrets.token_hex(16)
            _save(users)
        return rec["account_id"]


def email_of_account_id(account_id: str) -> Optional[str]:
    """The address of the account with this permanent id (``ensure_account_id``), or None.  Raises StoreUnavailable like ``_load``."""
    wanted = str(account_id or "")
    if not wanted:
        return None
    return next((e for e, rec in _load().items() if isinstance(rec, dict) and rec.get("account_id") == wanted), None)


def fill_name_if_missing(email: str, name: str) -> bool:
    """Write ``name`` (the profile name Google gave) into an account that has none; an account that has one keeps it.  True when it wrote."""
    email = _norm(email)
    clean = clean_person_name(name, email)
    if not clean:
        return False
    with _LOCK:
        users = _load()
        rec = users.get(email)
        if rec is None or not needs_name(rec, email):
            return False
        rec["name"] = clean
        _save(users)
    return True
