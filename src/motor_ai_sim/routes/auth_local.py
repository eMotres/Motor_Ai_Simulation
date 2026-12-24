"""Login and user administration for the self-hosted deployment.

Identity comes from Google sign-in (GIS ID tokens, verified in auth.py) or
from a password account below; RIGHTS always come from our registry
(config/users.json + ADMIN_EMAILS).  This router adds:

- POST /api/auth/login        — password login → our HS256 token
- GET  /api/auth/users        — admin: list accounts
- POST /api/auth/users        — admin: create a password account
- PATCH /api/auth/users/{email} — admin: role / disabled / name / new password
- DELETE /api/auth/users/{email} — admin: remove an account
- POST /api/auth/password     — self-service password change (signed in)
- GET  /api/auth/sessions     — the caller's own sessions
- POST /api/auth/sessions/{sid}/revoke — sign one of them out
- POST /api/auth/logout       — revoke the session this request is using
- POST /api/auth/heartbeat    — "the user is here": refreshes the session's idle clock (session_activity.py)
- POST /api/auth/register     — self-service e-mail/password sign-up (unverified); needs ``accept_terms`` + ``terms_version`` (Terms of Use + Privacy Policy, legal_texts.py)
- POST /api/auth/verify       — consume the e-mail confirmation link, with the sign-up's password
- POST /api/auth/register/resend        — mail the confirmation link again (rate-limited)
- POST /api/auth/register/change-email  — an unverified account fixes a mistyped address (password proves it is theirs)
- POST /api/auth/reset/request, /reset/confirm — password reset by link
- GET  /api/auth/methods      — which sign-in methods the form may offer
- GET  /api/auth/pending, POST /api/auth/pending/{email}/approve — admin
- POST /api/auth/region-handoff — consume a sign-in hand-off ticket minted by the other region's server (regions/handoff.py)

TWO REGIONS (docs/regions/DESIGN.md sections 5 and 8): an e-mail this server must not serve (regions/routing.py:
a migrated account whose home is the peer, or an address only the peer hosts) gets ``421 wrong_region`` with the
peer's base URL from the login (BEFORE any password check), Google, sign-up and link-token routes, and the mail links
show a page that leads there.  A sign-up also asks the peer synchronously (2 s) whether it hosts the address.  The
reset request and the resend do NOT answer 421: they answer the usual 202 (the reset mail is sent by the home server,
relayed over the peer channel).  A frozen account (migration running) gets 423 on the password and reset routes.

Login is rate-limited in-memory per account and per IP (auth_email.Limiter).  WHAT AN ANSWER REVEALS: the reset and
resend answers never reveal whether an address has an account or where it lives.  The login and sign-up 421 DO reveal
that an address is hosted by the other region (the person must be sent there); every such 421 counts against the same
per-IP limit as a failed sign-in (30 / 15 min), so addresses cannot be sorted by region faster than passwords can be
tried.  A sign-up of an address THIS server hosts still answers the same 202 as a new one.  The other thing these routes
say, because it depends on the input alone, is that the DOMAIN of the address does not exist (email_domain.py): a
mistyped domain bounces every mail and locks the person out, so it is refused before anything is sent.

Every sign-in now creates a SERVER-SIDE session (sessions.py) whose sid rides
in the token, and appends a line to logs/auth_events.jsonl.  Before that, a
sign-in left one INFO line and nothing else: there was no way to answer "why
was I signed out" or "which browser is that".
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from motor_ai_sim import auth_email as E
from motor_ai_sim import sessions as S
from motor_ai_sim import users as U
from motor_ai_sim import admin_audit as _AA
from motor_ai_sim import email_domain as ED
from motor_ai_sim.api_errors import ApiError
from motor_ai_sim.auth import require_admin, resolve_user_detail
from motor_ai_sim.safe_paths import request_path

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])


def _who(request: Optional[Request]) -> tuple[str, str]:
    """(ip, user agent) — both go into the session record and the event log."""
    ip = _ip(request)
    ua = request.headers.get("user-agent", "") if request else ""
    return ip, ua


def _start_session(email: str, *, method: str, request: Optional[Request], proof_at: Optional[float] = None) -> str:
    """Record the session, return the signed token that names it.  ``proof_at``: when Google confirmed who the person is.

    FIRST SIGN-IN PROVISIONING (Stage 10): the account's workspace is created
    and seeded HERE, before the token leaves the building.  The middleware would
    also do it on the first request that arrives, but then the very first
    ``/api/config`` of a brand-new account is racing a directory copy — and if
    the seed fails, it fails inside a route instead of at the door where the
    log line is about sign-in.  ``workspace.provision`` is a no-op when
    ``WORKSPACES_ROOT`` is unset, so this workstation is unaffected.
    """
    if U.is_agent(email):
        raise HTTPException(401, detail="wrong email or password")
    ip, ua = _who(request)
    from motor_ai_sim import workspace as W
    W.provision(email)
    # Development invites sent before this account existed become memberships now - only when the person has shown that the
    # address is theirs (Google, a mailed link); an administrator's approval alone does not. Never blocks the sign-in.
    if method == "google" or U.address_proven(U.get_user(email)):
        try:
            from motor_ai_sim.development.routes import claim_pending_invites
            claim_pending_invites(email)
        except Exception:  # noqa: BLE001
            log.exception("development invite claim failed for a sign-in")
        # an NDA signed outside the platform and listed by an admin before the account existed (owner 2026-10-27)
        from motor_ai_sim import nda_preapproval as _NP
        _NP.apply(email)
    sid = S.create(email, expires=time.time() + U._TOKEN_TTL_S,
                   login_method=method, ip=ip, user_agent=ua, proof_at=proof_at)
    token = U.issue_token(email, sid=sid)
    S.record_event("login", email=email, sid=sid, reason=method, ip=ip,
                   user_agent=ua, path="/api/auth/" + method)
    return token

def _ip(request: Optional[Request]) -> str:
    """Client IP for the per-IP limits: forwarding headers are honoured only
    from a trusted proxy (``motor_ai_sim.client_ip``, env TRUSTED_PROXIES)."""
    from motor_ai_sim import client_ip as _cip
    return _cip.from_request(request) or "?"


def end_all_sessions(email: str, keep_sid: str = "", *, taken_over: bool = False, at: Optional[float] = None) -> dict:
    """Every sign-in of an account ends, here (but ``keep_sid``) and in our other applications, which ask that session again.
    ``taken_over`` = somebody else used the account: its agent keys and OAuth grants end too, and the applications end the keys they
    gave out themselves."""
    from motor_ai_sim import oidc, sign_on_people
    out = {"sessions": S.revoke_all(email, keep_sid=keep_sid), "sign_on_grants": oidc.end_all_grants(email)}
    sign_on_people.ended(email, taken_over=taken_over, at=at)
    return out | (_end_keys(email) if taken_over else {})


def _end_keys(email: str) -> dict:
    from motor_ai_sim import agent_keys as K
    from motor_ai_sim import oauth as O
    return {"agent_keys": K.revoke_all_keys(email), "oauth_grants": O.revoke_all_grants(email)}


def _revoke_access(email: str, keep_sid: str = "", *, at: Optional[float] = None) -> dict:
    """The password of an account changed or the account was disabled: everything that was signed in or authorized before ends - its
    sessions (but ``keep_sid``, the session making the change), its agent keys and its OAuth grants."""
    return end_all_sessions(email, keep_sid, at=at) | _end_keys(email)


def _locked(email: str, ip: str) -> None:
    if E.LOGIN_ACCOUNT.blocked(email) or E.LOGIN_IP.blocked(ip):
        raise HTTPException(429, detail=(
            "too many failed sign-ins — wait 15 minutes and try again"))


def own_password_ok(email: str, password: str, request: Optional[Request]) -> bool:
    """The signed-in person proves the password once more (a new password, the deletion of the account).  A wrong one counts like a
    failed sign-in, in the same two counters: 429 when they are full."""
    ip, email = _ip(request), U._norm(email)
    _locked(email, ip)
    if U.check_login(email, password) is not None:
        return True
    E.LOGIN_ACCOUNT.hit(email)
    E.LOGIN_IP.hit(ip)
    return False


def _elsewhere(email: str) -> Optional[str]:
    """The other region's name when this server must not serve ``email`` (regions/routing.py), else None.  Never
    raises: a broken directory means "serve here", exactly as before stage 3."""
    if not email:
        return None
    try:
        from motor_ai_sim.regions import routing as RR
        return RR.serving_region(email)
    except Exception:                                        # noqa: BLE001
        log.exception("regions: serving-region lookup failed; served here")
        return None


def _peer_hosts(email: str) -> Optional[str]:
    """The peer region when the PEER hosts this e-mail and this server has no account for it: the last directory sync
    first, then a synchronous ``GET /directory?email=`` (2 s).  An unreachable peer is None - the caller goes on
    locally and the next directory sync shows the duplicate to the admin (never merged automatically)."""
    try:
        from motor_ai_sim.regions import config as RC
        from motor_ai_sim.regions import store as RS
        if not RC.peer_configured() or U.get_user(email) is not None:
            return None
        if RS.email_taken_elsewhere(email):
            return RC.peer_region()
        look = RS.peer_lookup(email, timeout=2.0)
        if look and look.get("hosted"):
            try:
                RS.upsert_remote_entry(email, look.get("entry") or {}, RC.peer_region())
            except (OSError, ValueError):
                pass
            return RC.peer_region()
    except Exception:                                        # noqa: BLE001
        log.exception("regions: peer directory lookup failed; sign-up goes on here")
    return None


def _refuse_region(region: str, *, reason: str, ip: str, ticket: str = "") -> HTTPException:
    """The 421 of a sign-in route.  It says which region hosts an address, so EVERY one counts against the per-IP
    sign-in limit (30 / 15 min): an address list cannot be sorted by region faster than passwords can be guessed."""
    from motor_ai_sim.regions import routing as RR
    if E.LOGIN_IP.blocked(ip):
        return HTTPException(429, detail="too many failed sign-ins — wait 15 minutes and try again")
    E.LOGIN_IP.hit(ip)
    return RR.refuse(region, ticket=ticket, signin=not ticket, reason=reason)


def _refuse_if_frozen(email: str) -> None:
    """423 on the password / reset routes of an account whose migration bundle is being built: a password changed on
    the source during the freeze would be lost on the target (``finish`` also compares the password digest and refuses
    on a change).  These routes are exempt from the guard middleware (/api/auth/), so they check it themselves."""
    if not email:
        return
    from motor_ai_sim.regions import guard as G
    from motor_ai_sim.regions import store as RS
    rec = U.get_user(email)
    if RS.is_frozen(rec):
        raise HTTPException(G.FROZEN_STATUS, detail=G.frozen_body()["detail"])


def _login_elsewhere(email: str, password: str, ip: str) -> None:
    """421 for an e-mail the other region serves, decided BEFORE any password check.  Only when this server still holds
    the account's (migrated, not yet deleted) copy AND the password matches it does the answer carry a hand-off ticket,
    so the person is not asked again on the target; a wrong password counts as a failed sign-in and gets the 421
    without a ticket.  The hash is never upgraded here (that would change the copy the target compares against)."""
    region = _elsewhere(email)
    if region is None:
        return
    if E.LOGIN_IP.blocked(ip):
        raise HTTPException(429, detail="too many failed sign-ins — wait 15 minutes and try again")
    ticket = ""
    rec = U.get_user(email)
    if rec is not None and not E.LOGIN_ACCOUNT.blocked(email):
        if U._verify_pw(rec, password):
            if not rec.get("disabled") and U.is_verified(rec):
                from motor_ai_sim.regions import handoff as H
                ticket = H.mint(email, region, method="password", rec=rec)
        else:
            E.LOGIN_ACCOUNT.hit(email)                      # the IP is counted by _refuse_region, like every 421
            S.record_event("login_failed", email=email, reason="bad_password", ip=ip, path="/api/auth/login")
    S.record_event("login_redirected", email=email, reason="region:" + region + (":handoff" if ticket else ""), ip=ip,
                   path="/api/auth/login")
    raise _refuse_region(region, reason="login", ip=ip, ticket=ticket)


class LoginReq(BaseModel):
    email: str
    password: str


@router.post("/login")
def login(req: LoginReq, request: Request):
    """Password login.  Rate limited per ACCOUNT (8 failures / 15 min, keyed
    on the normalized address whether or not it exists — so the lockout itself
    reveals nothing) and per IP (30 / 15 min)."""
    ip = _ip(request)
    email = U._norm(req.email)
    _login_elsewhere(email, req.password, ip)
    _locked(email, ip)
    from motor_ai_sim.regions import store as _RS
    # a frozen account's legacy PBKDF2 hash is NOT upgraded at sign-in: the new hash would differ from the bundle's and
    # make finish refuse (password digest) although nobody changed the password
    status, _rec = U.authenticate(email, req.password, upgrade=not _RS.is_frozen(U.get_user(email)))
    if status == "bad":
        E.LOGIN_ACCOUNT.hit(email)
        E.LOGIN_IP.hit(ip)
        S.record_event("login_failed", email=email, reason="bad_password",
                       ip=ip, path="/api/auth/login")
        # One message for wrong password AND unknown user — no user enumeration.
        raise HTTPException(401, detail="wrong email or password")
    # Past this point the caller holds the correct password.
    if status == "unverified":
        raise HTTPException(403, detail=(
            "confirm your e-mail first — use the link we sent you"))
    if status == "disabled":
        raise HTTPException(403, detail="this account is disabled")
    E.LOGIN_ACCOUNT.clear(email)
    token = _start_session(email, method="password", request=request)
    log.info("auth: password login ok for %s from %s", email, ip)
    return {"token": token, "user": U.public_user(email)}


# ── self-service registration / verification / reset ─────────────────────────

_ACCEPTED = {"ok": True, "message": (
    "If this address can be used, we sent it a link. Check your inbox.")}


def _mail_allowed(email: str, ip: str) -> bool:
    """Mail-sending endpoints: a flooded IP gets 429 (says nothing about any
    account); a flooded ADDRESS is silently not mailed again (a 429 there
    would reveal that the address had been asked about)."""
    if E.MAIL_IP.blocked(ip):
        raise HTTPException(429, detail="too many requests — try again later")
    E.MAIL_IP.hit(ip)
    if E.MAIL_ACCOUNT.blocked(email):
        return False
    E.MAIL_ACCOUNT.hit(email)
    return True


def _check_domain(email: str) -> None:
    """422 when the domain of the address is known not to exist (nothing is sent, nothing is created).  A resolver that cannot
    tell (timeout, no network) never blocks: the mail is sent."""
    c = ED.check(email)
    if not c.ok:
        code = "auth.email_domain_unknown_suggest" if c.suggestion else "auth.email_domain_unknown"
        raise ApiError(422, code, ED.message(c), {"domain": c.domain, "suggestion": c.suggestion})


def _stored_lang(email: str) -> str:
    rec = U.get_user(email) or {}
    return str(rec.get("lang") or "")


def _send_verification(email: str, return_path: str = "", return_host: str = "", lang: str = "", next_path: str = "",
                       application: str = "") -> None:
    sid = U.issue_short_link(email, "verify", return_path=return_path, next_path=next_path)
    url = E.short_link("verify", sid)
    subj, body = E.verify_mail(email, url, return_path, return_host, zh=E.wants_zh(lang or _stored_lang(email), email),
                              application=application)
    if not E.send(email, subj, body, kind="verify"):
        U.mark_pending_approval(email, "smtp_not_configured")
        # the link itself is never logged: whoever reads the log must not be able to confirm an address
        log.warning("auth: the verification mail for %s was not sent (SMTP not configured or refused) "
                    "- approve the account in Admin -> Pending sign-ups", email)


def _valid_email(email: str) -> bool:
    if not email or len(email) > 254 or email.count("@") != 1:
        return False
    if any(c.isspace() for c in email):
        return False
    local, dom = email.split("@")
    return bool(local) and "." in dom and not dom.startswith(".") \
        and not dom.endswith(".")


class RegisterReq(BaseModel):
    email: str
    password: str
    name: str = ""
    newsletter: bool = False        # RETIRED: accepted for old clients, ignored (see comm_prefs below)
    #: The four opt-in topics of the communication preferences ({topic: bool}, all unticked by default) and the language the
    #: wording was shown in; recorded with the consent proof (motor_ai_sim.comm_prefs) once the account exists.
    comm_prefs: Optional[dict] = None
    lang: str = "en"
    #: The unticked box of the sign-up form (Terms of Use + Privacy Policy, "I use AeroStator for business and accept ...") and the
    #: version of the texts it was shown for; a new account is refused (422 ``terms_required``) without both (motor_ai_sim.legal_texts).
    #: The wording of the box as shown is kept with the record (section 15.3).  No capacity, country or business name is asked here:
    #: the Platform Agreement is accepted at the start of a simulation (routes/legal.py ``/api/legal/accept-agreement``); a client
    #: that still sends them is ignored.
    accept_terms: bool = False
    terms_version: str = ""
    accept_label: str = ""
    #: Sign-up started inside an OAuth authorization window (MCP connector):
    #: the consent-page path ``/agent-consent?request=<id>``.  A NEW account
    #: then gets a single-use continuation bound to {request, this address};
    #: the confirmation link carries it (docs/MCP_DISCOVERY.md "Sign-up").
    return_to: Optional[str] = None
    #: A shared link to an app page the visitor opened before registering (``/production/<die>/<config>/documents?since=...``).
    #: Validated by ``return_path.safe_app_path``; anything else is ignored (the account is still created).  The path only says
    #: where the confirmed visitor lands - it grants nothing.
    next: Optional[str] = None


def _next_path(raw) -> str:
    """The validated same-origin app path of a sign-up/resend request, or '' (never an error: a bad value just means "home")."""
    from motor_ai_sim import return_path as RP
    return RP.safe_app_path(raw) or ""


def _oauth_rid(return_to: Optional[str]) -> Optional[str]:
    """None, or the id of the PENDING request whose consent page ``return_to``
    is (loud 422 / 410 otherwise)."""
    if not return_to:
        return None
    from motor_ai_sim import oauth as O, oidc
    rid = O.request_id_from_return_path(return_to)
    if rid is None:
        raise HTTPException(422, detail="return_to must be the consent page of a "
                                        "pending authorization")
    if O.describe_request(rid) is None and oidc.describe_request(rid) is None:
        raise HTTPException(410, detail=(
            "this authorization request expired; start again from the "
            "application you came from"))
    return rid


def _continuation(rid: Optional[str], email: str) -> dict:
    """What the confirmation mail of a new account registered from a consent page (or from the sign-in of one of our applications)
    needs for the way back, as ``_send_verification`` arguments; {} when there is none."""
    if not rid:
        return {}
    from motor_ai_sim import oauth as O, oidc
    info = O.describe_request(rid) or {}
    ours = oidc.describe_request(rid) or {}
    secret = O.create_continuation(rid, email)
    if not secret:
        return {}
    import re
    from urllib.parse import urlencode
    host = re.sub(r"[^A-Za-z0-9.:\[\]-]", "", str(info.get("redirect_host") or ""))[:100]
    return {"return_path": O.consent_path(rid) + "&" + urlencode({"continue": secret}), "return_host": host,
            "application": ours.get("client_name") or ""}


def _comm_prefs_ticked(raw) -> dict:
    """The topics the sign-up form ticked ({topic: True}); loud 422 for anything that is not {known topic: bool}."""
    if raw in (None, {}):
        return {}
    from motor_ai_sim import comm_prefs as CP
    try:
        checked = CP._check(raw)
    except ValueError as e:
        raise HTTPException(422, detail=str(e))
    return {t: True for t, v in checked.items() if v}


def _record_signup_topics(email: str, topics: dict, source: str, ip: str, lang: str) -> None:
    """Consent given at sign-up; a failure to store it never blocks the account (the user can tick the boxes again)."""
    try:
        from motor_ai_sim import comm_prefs as CP
        CP.set_topics(email, topics, source=source, ip=ip, lang=lang)
    except Exception as e:                                   # noqa: BLE001
        log.warning("comm_prefs: sign-up consent of a new account was not stored (%s)", type(e).__name__)


def _require_terms(req: Any) -> None:
    """A NEW account exists only with the ticked box for the current Terms of Use and Privacy Policy (loud 422 ``terms_required``
    otherwise).  ``req`` is the register / Google request."""
    from motor_ai_sim import legal_texts as LT
    if not LT.acceptance_required():
        return
    if not LT.accepted_now(req.accept_terms, req.terms_version):
        raise ApiError(422, "terms_required",
                       "Tick the box to accept the Terms of Use and the Privacy Policy (version %s)." % LT.TERMS_VERSION)


def _record_terms(email: str, source: str, request: Request, req: Any) -> None:
    """The Terms-only acceptance of a new account, stored with the hashes of the texts shown; a storage failure never blocks the account."""
    from motor_ai_sim import legal_texts as LT
    if LT.acceptance_required():
        LT.record_signup(email, source=source, labels=LT.clean_labels(req.accept_label), lang=req.lang, ip=_ip(request),
                         user_agent=request.headers.get("user-agent", ""))


@router.post("/register", status_code=202)
def register(req: RegisterReq, request: Request):
    """Create an unverified account and mail the confirmation link.

    The answer is IDENTICAL whether the address was new, pending or already
    registered — only format and password-policy errors (which depend on the
    input alone) are reported."""
    ip = _ip(request)
    email = U._norm(req.email)
    if not _valid_email(email):
        raise HTTPException(422, detail="enter a valid e-mail address")
    try:
        U.check_password_policy(req.password, email)
    except U.PasswordPolicyError as e:
        raise HTTPException(422, detail=str(e))
    if not U.clean_person_name(req.name, email):               # empty, or the address itself
        raise HTTPException(422, detail="enter your name")
    _require_terms(req)
    _check_domain(email)
    if E.SIGNUP_IP.blocked(ip):
        raise HTTPException(429, detail="too many sign-ups from this network — try again later")
    # two regions: an address the other region hosts is "already registered" there - sign in on that server
    elsewhere = _elsewhere(email) or _peer_hosts(email)
    if elsewhere:
        E.SIGNUP_IP.hit(ip)
        S.record_event("register", email=email, reason="registered_elsewhere:" + elsewhere, ip=ip, path="/api/auth/register")
        raise _refuse_region(elsewhere, reason="registered_elsewhere", ip=ip)
    rid = _oauth_rid(req.return_to)
    nxt = _next_path(req.next)
    topics = _comm_prefs_ticked(req.comm_prefs)
    E.SIGNUP_IP.hit(ip)
    may_mail = _mail_allowed(email, ip)
    outcome = U.register_self(email, req.password, U.clean_person_name(req.name, email))
    S.record_event("register", email=email, reason=outcome, ip=ip,
                   path="/api/auth/register")
    if outcome == "created" and req.lang:
        U.set_lang(email, req.lang)
    if outcome == "created":
        try:
            from motor_ai_sim.directory.service import on_user_registered
            on_user_registered(email, name=req.name.strip(), source="signup")
        except Exception as e:                               # noqa: BLE001
            log.warning("directory: on_user_registered failed for %s (%s)", email, e)
    if outcome == "created":
        # Only a row THIS request created records an acceptance: a repeated sign-up of an existing address must not file one for it.
        _record_terms(email, "oauth_signup" if rid else "signup", request, req)
    if outcome == "created" and topics:
        # The ticked topics are recorded with the wording shown; mailing needs the verified address anyway.
        _record_signup_topics(email, topics, "signup", ip, req.lang)
    if may_mail and not U.is_agent(email):
        if outcome == "created":
            # Only a row THIS request created gets the continuation: an older
            # pending row was not necessarily registered by this browser.
            _send_verification(email, **_continuation(rid, email), lang=req.lang, next_path=nxt)
        elif outcome == "exists_unverified":
            _send_verification(email, next_path=nxt)
        else:
            subj, body = E.exists_mail(email)
            E.send(email, subj, body)
    elif outcome == "created":
        # Throttled address, fresh row: still make it reachable for the admin.
        U.mark_pending_approval(email, "mail_throttled")
    return _ACCEPTED


class ResendReq(BaseModel):
    email: str
    next: Optional[str] = None      # the shared page the visitor came for (see RegisterReq.next)


@router.post("/register/resend", status_code=202)
def register_resend(req: ResendReq, request: Request):
    """Mail the confirmation link again to an unconfirmed account.  Same answer whatever the address is; limited per address
    (E.MAIL_ACCOUNT, 3 an hour) and per IP."""
    ip = _ip(request)
    email = U._norm(req.email)
    if not _valid_email(email):
        raise HTTPException(422, detail="enter a valid e-mail address")
    if _elsewhere(email):
        return _ACCEPTED            # an account the other region serves is confirmed there: same answer, nothing sent
    may_mail = _mail_allowed(email, ip)
    if U.is_agent(email):
        return _ACCEPTED
    rec = U.get_user(email)
    if may_mail and rec is not None and not U.is_verified(rec) and not rec.get("disabled"):
        _send_verification(email, next_path=_next_path(req.next))
    return _ACCEPTED


class ChangeEmailReq(BaseModel):
    email: str          # the address the account was registered with (a typo)
    password: str       # proves the account is the caller's
    new_email: str
    lang: str = "en"


@router.post("/register/change-email", status_code=202)
def register_change_email(req: ChangeEmailReq, request: Request):
    """An UNCONFIRMED account fixes a mistyped address and gets a new confirmation link there.

    The password proves the account is the caller's (failures count against the same limits as a sign-in).  A new address that
    already has an account changes nothing and gets the usual "someone tried to register" note - the answer is the same either
    way."""
    ip = _ip(request)
    old, new = U._norm(req.email), U._norm(req.new_email)
    if not _valid_email(old) or not _valid_email(new):
        raise HTTPException(422, detail="enter a valid e-mail address")
    _locked(old, ip)
    _check_domain(new)
    rec = U.get_user(old)
    if rec is None or U.is_verified(rec) or rec.get("disabled") or not U._verify_pw(rec, req.password):
        E.LOGIN_ACCOUNT.hit(old)
        E.LOGIN_IP.hit(ip)
        raise HTTPException(400, detail="could not change the address: check the e-mail and the password you registered with")
    if new == old:
        if _mail_allowed(old, ip):
            _send_verification(old)
        return _ACCEPTED
    if not _mail_allowed(new, ip):
        return _ACCEPTED
    if _elsewhere(new) or _peer_hosts(new):
        # the other region hosts the new address: one address is never two accounts - same answer, nothing changes
        S.record_event("email_change_refused", email=old, reason="registered_elsewhere", ip=ip,
                       path="/api/auth/register/change-email")
        return _ACCEPTED
    if U.get_user(new) is not None:
        subj, body = E.exists_mail(new)
        E.send(new, subj, body)
        return _ACCEPTED
    try:
        U.change_unverified_email(old, new)
    except (KeyError, ValueError):
        raise HTTPException(400, detail="could not change the address: check the e-mail and the password you registered with")
    try:
        from motor_ai_sim import comm_prefs as CP
        CP.move(old, new, ip=ip)
    except Exception as e:                                   # noqa: BLE001 - the choices can be ticked again
        log.warning("comm_prefs: sign-up choices did not follow the address change (%s)", type(e).__name__)
    S.record_event("email_changed", email=new, reason="signup_typo", ip=ip, path="/api/auth/register/change-email")
    _send_verification(new)
    return _ACCEPTED


class TokenReq(BaseModel):
    token: str


class VerifyReq(TokenReq):
    #: The ``continue`` secret of the confirmation link (sign-up started in an
    #: OAuth window).  The return target is DERIVED from its stored record —
    #: a caller-supplied path is never accepted here.
    continuation: Optional[str] = None
    #: The password of this sign-up.  Whoever registered an address need not be whoever reads its mail, so the link alone never
    #: activates that password (the link page also lets the reader of the mail choose their own).
    password: str = ""


@router.post("/verify")
def verify_email(req: VerifyReq, request: Request):
    invalid = HTTPException(400, detail=(
        "this link is invalid, already used or expired — sign up again "
        "to get a new one"))
    email = U.peek_link_token(req.token, "verify")
    if not email:
        info = U.find_short_link(req.token, "verify")
        email = info["email"] if info and info["state"] == "valid" else ""
    if not email:
        raise invalid
    elsewhere = _elsewhere(email)
    if elsewhere:
        raise _refuse_region(elsewhere, reason="verify", ip=_ip(request))
    if not U._verify_pw(U.get_user(email), req.password):
        raise ApiError(403, "auth.verify_password", "Open the link in the mail and enter your password to confirm this address.")
    if not (U.consume_link_token(req.token, "verify") or U.consume_short_link(req.token, "verify")):
        raise invalid
    U.mark_verified(email, by="link")
    S.record_event("verified", email=email, reason="link", ip=_ip(request),
                   path="/api/auth/verify")
    out = {"ok": True, "email": email}
    if req.continuation:
        # Only the continuation minted for THIS address at sign-up resumes an
        # authorization; it is single use and binds the request to the address.
        from motor_ai_sim import oauth as O
        rid = O.consume_continuation(req.continuation, email)
        out["authorization_pending"] = bool(rid)
        if rid:
            out["return_to"] = O.consent_path(rid)
    return out


def _send_reset_mail(email: str) -> None:
    sid = U.issue_short_link(email, "reset")
    url = E.short_link("reset", sid)
    subj, body = E.reset_mail(email, url, zh=E.wants_zh(_stored_lang(email), email))
    if not E.send(email, subj, body, kind="reset"):
        log.warning("auth: the password-reset mail for %s was not sent (SMTP not configured or refused)", email)


def _relay_reset(email: str, region: str) -> None:
    """Ask the peer (signed, ``POST /api/peer/v1/auth/reset-mail``) to mail its own reset link - in a background
    thread, so the time of the 202 answer does not tell whether the peer was asked (a local address answers at once).
    Never raises: a peer that is down means no mail, and the caller answers the same 202 either way."""
    def _go() -> None:
        try:
            from motor_ai_sim.regions import config as RC
            from motor_ai_sim.regions import peer as P
            if RC.peer_configured() and RC.peer_region() == region:
                P.post("/auth/reset-mail", {"email": email}, timeout=4.0)
        except Exception:                                    # noqa: BLE001
            log.exception("regions: reset-mail relay to the peer failed")
    threading.Thread(target=_go, name="region-reset-relay", daemon=True).start()


def send_reset_for_peer(email: str) -> bool:
    """The peer asked THIS server to mail a reset link (its user typed the address there).  Only for an account this
    server is the home of, enabled and not frozen, and within the usual per-address mail limit."""
    from motor_ai_sim.regions import config as RC
    from motor_ai_sim.regions import store as RS
    em = U._norm(email)
    if U.is_agent(em):
        return False
    rec = U.get_user(em)
    if (not isinstance(rec, dict) or rec.get("disabled") or RS.is_frozen(rec)
            or RS.effective_region(rec) != RC.local_region() or E.MAIL_ACCOUNT.blocked(em)):
        return False
    E.MAIL_ACCOUNT.hit(em)
    _send_reset_mail(em)
    S.record_event("reset_requested", email=em, reason="via_peer", path="/api/peer/v1/auth/reset-mail")
    return True


class EmailReq(BaseModel):
    email: str


@router.post("/reset/request", status_code=202)
def reset_request(req: EmailReq, request: Request):
    """Mail a reset link if the account exists.  Same answer either way.
    Also the way a Google-only account gets a password.

    Two regions: an account the other region serves gets its reset mail FROM that server (it holds the account and
    issues the link): the request is relayed over the signed peer channel and the answer here stays the same 202, so
    this route says nothing about where an address lives.  A frozen account (migration running) gets no link."""
    ip = _ip(request)
    email = U._norm(req.email)
    if not _valid_email(email):
        raise HTTPException(422, detail="enter a valid e-mail address")
    _check_domain(email)
    may_mail = _mail_allowed(email, ip)
    elsewhere = _elsewhere(email)
    if elsewhere:
        if may_mail:
            _relay_reset(email, elsewhere)
        return _ACCEPTED
    rec = U.get_user(email)
    from motor_ai_sim.regions import store as _RS
    if may_mail and rec is not None and not U.is_agent(email) and not rec.get("disabled") and not _RS.is_frozen(rec):
        _send_reset_mail(email)
        S.record_event("reset_requested", email=email, ip=ip,
                       path="/api/auth/reset/request")
    return _ACCEPTED


class ResetReq(BaseModel):
    token: str
    password: str


@router.post("/reset/confirm")
def reset_confirm(req: ResetReq, request: Request):
    """Set a new password from a reset link; every session is revoked."""
    try:
        U.check_password_policy(req.password)
    except U.PasswordPolicyError as e:
        raise HTTPException(422, detail=str(e))
    peek = U.peek_link_token(req.token, "reset") or ((U.find_short_link(req.token, "reset") or {}).get("email") or "")
    if peek and U.is_agent(peek):
        raise HTTPException(400, detail="this link is invalid")
    elsewhere = _elsewhere(peek)
    if elsewhere:
        raise _refuse_region(elsewhere, reason="reset", ip=_ip(request))
    _refuse_if_frozen(peek)
    email = U.consume_link_token(req.token, "reset") or U.consume_short_link(req.token, "reset")
    if not email:
        raise HTTPException(400, detail=(
            "this link is invalid, already used or expired — ask for a new one"))
    try:
        U.reset_password(email, req.password)
    except U.PasswordPolicyError as e:
        raise HTTPException(422, detail=str(e))
    except KeyError:
        raise HTTPException(400, detail="this link is invalid")
    n = _revoke_access(email)
    E.LOGIN_ACCOUNT.clear(email)
    S.record_event("password_reset", email=email, reason=f"revoked {n}",
                   ip=_ip(request), path="/api/auth/reset/confirm")
    log.info("auth: password reset for %s, revoked %s", email, n)
    return {"ok": True, "email": email}


# ── the links in the account mails: tiny server-rendered pages, no JavaScript ─────────────────────────
# A visitor in China (2026-10-15) opened the confirmation link, but the single-page app's 1.2 MB bundle aborted on the China ->
# Germany line, so the browser-side confirmation call never ran.  These routes confirm / reset on the server and answer with a
# page of a few kB (link_pages.py) that works in any in-app browser and with scripts off.
#
# OPENING a link changes nothing: a mail scanner fetches every link it sees, and the address is not its to confirm.  The page holds a
# form, and its POST confirms - with the password, because whoever registered an address need not be whoever reads its mail.  The
# sign-up's own password confirms at once; another one, typed twice, replaces it, so the reader of the mail always ends up holding
# the account's password.  Sign-up stays automatic: nobody approves anything.

_LINK_HEADERS = {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}


def _html(content: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status, headers=_LINK_HEADERS)


def _link_lang(request: Request, email: str = "") -> str:
    from motor_ai_sim import link_pages as LP
    return LP.pick_lang(query=request.query_params.get("lang", ""), stored=_stored_lang(email) if email else "",
                        accept_language=request.headers.get("accept-language", ""), email=email)


def _switch(request: Request, lang: str) -> str:
    """The same page in the other language (GET pages only; a spent link then says "already confirmed", which is fine)."""
    from urllib.parse import urlencode
    other = "en" if lang == "zh-CN" else "zh"
    q = {k: v for k, v in request.query_params.items() if k != "lang"}
    q["lang"] = other
    return request_path(request) + "?" + urlencode(q)


def _urls(lang: str) -> tuple[str, str]:
    base = E.app_url()
    home = base + ("/zh-cn/" if lang == "zh-CN" else "/")
    return home, home + "?signin=1"


def _link_guard(request: Request) -> None:
    if E.LINK_IP.blocked(_ip(request)):
        raise HTTPException(429, detail="too many requests - try again later")


def _bad_link(request: Request) -> None:
    E.LINK_IP.hit(_ip(request))


def _continue_url(return_path: str, secret: str, email: str) -> str:
    """After a sign-up started in an AI app's authorization window: the consent page the confirmation resumes (None-safe)."""
    from urllib.parse import parse_qs, urlsplit
    secret = secret or (parse_qs(urlsplit(return_path or "").query).get("continue") or [""])[0]
    if not secret:
        return ""
    try:
        from motor_ai_sim import oauth as O
        rid = O.consume_continuation(secret, email)
        return E.app_url() + O.consent_path(rid) if rid else ""
    except Exception:                                        # noqa: BLE001
        return ""


def _confirmed_page(request: Request, email: str, *, already: bool, return_path: str = "", secret: str = "",
                    next_path: str = "") -> HTMLResponse:
    from motor_ai_sim import link_pages as LP
    lang = _link_lang(request, email)
    home, signin = _urls(lang)
    cont = "" if already else _continue_url(return_path, secret, email)
    # a shared page the visitor registered for: both buttons lead there (re-validated: the stored value is data, not trust);
    # a signed-out visitor meets the sign-in dialog on that very URL, a signed-in one lands on the page
    nxt = "" if cont else _next_path(next_path)
    if nxt:
        home = E.app_url() + nxt
        signin = home + ("&" if "?" in home else "?") + "signin=1"
    return _html(LP.verified(lang, email, already=already, open_url=home, signin_url=signin, continue_url=cont,
                             switch_url=_switch(request, lang), open_label="open_next" if nxt else ""))


def _moved_page(request: Request, email: str) -> Optional[HTMLResponse]:
    """The page of a mail link whose account now lives on the other region's server (nothing is changed here), or None."""
    region = _elsewhere(email)
    if region is None:
        return None
    from motor_ai_sim import link_pages as LP
    from motor_ai_sim.regions import config as RC
    lang = _link_lang(request, email)
    target = RC.base_url(region) + ("/zh-cn/" if lang == "zh-CN" else "/") + "?signin=1"
    return _html(LP.moved(lang, open_url=target, switch_url=_switch(request, lang) if request.method == "GET" else ""))


def _invalid_page(request: Request, kind: str, email: str = "") -> HTMLResponse:
    from motor_ai_sim import link_pages as LP
    _bad_link(request)
    lang = _link_lang(request, email)
    return _html(LP.invalid(lang, kind=kind, email=email, action="/api/auth/link/resend", switch_url=_switch(request, lang)))


def _do_verify(request: Request, email: str, sid: str = "", next_path: str = "") -> None:
    U.mark_verified(email, by="link")
    if sid:
        U.spend_short_links(email, "verify", sid, next_path=next_path)
    S.record_event("verified", email=email, reason="link", ip=_ip(request), path="/api/auth/link")


def _confirm_page(request: Request, email: str, fields: dict, new_password: bool = False, error: str = "") -> HTMLResponse:
    from motor_ai_sim import link_pages as LP
    lang = _link_lang(request, email)
    # a language chosen on the page holds through the POST
    action = "/api/auth/link/verify" + (f"?lang={lang}" if request.query_params.get("lang") else "")
    return _html(LP.confirm_form(lang, email=email, action=action, fields=fields, new_password=new_password,
                                 error=error, switch_url=_switch(request, lang) if request.method == "GET" else ""))


@router.get("/link/v/{sid}")
def link_verify(sid: str, request: Request):
    """The confirmation link of a mail (short id): the confirm form, or what became of the link.  Changes nothing."""
    _link_guard(request)
    info = U.find_short_link(sid, "verify")
    if info is None:
        return _invalid_page(request, "verify")
    moved = _moved_page(request, info["email"])
    if moved is not None:
        return moved
    email, rec = info["email"], U.get_user(info["email"])
    if rec is None:
        return _invalid_page(request, "verify")
    if U.is_verified(rec):
        return _confirmed_page(request, email, already=True, next_path=info.get("next_path", ""))
    if info["state"] == "valid" and not rec.get("disabled"):
        return _confirm_page(request, email, {"id": sid}, new_password=not rec.get("has_password"))
    return _invalid_page(request, "verify", email)


@router.get("/link/verify")
def link_verify_legacy(request: Request, t: str = ""):
    """The long link of a mail sent before the short ones (``/?verify=<token>``; nginx redirects the old SPA URL here).  Changes nothing."""
    _link_guard(request)
    email = U.peek_link_token(t, "verify")
    moved = _moved_page(request, email or U.link_token_subject(t))
    if moved is not None:
        return moved
    rec = U.get_user(email) if email else None
    if rec is not None and not U.is_verified(rec) and not rec.get("disabled"):
        fields = {"t": t}
        if request.query_params.get("continue"):
            fields["continue"] = request.query_params["continue"]
        return _confirm_page(request, email, fields, new_password=not rec.get("has_password"))
    sub = U.link_token_subject(t)
    rec = U.get_user(sub) if sub else None
    if rec is not None and U.is_verified(rec):
        return _confirmed_page(request, sub, already=True)
    return _invalid_page(request, "verify", sub)


@router.post("/link/verify")
def link_verify_submit(request: Request, id: str = Form(""), t: str = Form(""), password: str = Form(""), password2: str = Form(""),
                       secret: str = Form("", alias="continue")):
    """The confirm form (a plain HTML POST).  The link is checked first and burned only when the address is confirmed."""
    from motor_ai_sim import link_pages as LP
    _link_guard(request)
    if id:
        info = U.find_short_link(id, "verify") or {}
        email, live = info.get("email", ""), info.get("state") == "valid"
        fields = {"id": id}
    else:
        info = {}
        email = U.peek_link_token(t, "verify") or ""
        email, live = email or U.link_token_subject(t), bool(email)
        fields = {"t": t}
        if secret:
            fields["continue"] = secret
    moved = _moved_page(request, email)
    if moved is not None:
        return moved
    rec = U.get_user(email) if email else None
    if rec is not None and U.is_verified(rec):                # a second submit of the form
        return _confirmed_page(request, email, already=True, next_path=info.get("next_path", ""))
    if rec is None or rec.get("disabled") or not live:
        return _invalid_page(request, "verify", email if rec else "")
    if not U._verify_pw(rec, password):
        lang = _link_lang(request, email)
        if not password2:
            return _confirm_page(request, email, fields, new_password=True)
        if password != password2:
            return _confirm_page(request, email, fields, new_password=True, error=LP.STRINGS[lang]["mismatch"])
        try:
            U.check_password_policy(password, email)
            U.set_pending_password(email, password)
        except U.PasswordPolicyError as e:
            return _confirm_page(request, email, fields, new_password=True, error=LP.policy_message(lang, str(e)))
        except KeyError:
            return _invalid_page(request, "verify")
    if not id and U.consume_link_token(t, "verify") != email:
        return _invalid_page(request, "verify", email)
    _do_verify(request, email, id, next_path=info.get("next_path", ""))
    return _confirmed_page(request, email, already=False, return_path=info.get("return_path", ""),
                           secret=secret, next_path=info.get("next_path", ""))


def _reset_page(request: Request, email: str, fields: dict, error: str = "") -> HTMLResponse:
    from motor_ai_sim import link_pages as LP
    lang = _link_lang(request, email)
    return _html(LP.reset_form(lang, email=email, action="/api/auth/link/reset", fields=fields, error=error,
                               switch_url=_switch(request, lang) if request.method == "GET" else ""))


@router.get("/link/r/{sid}")
def link_reset_form(sid: str, request: Request):
    _link_guard(request)
    info = U.find_short_link(sid, "reset")
    moved = _moved_page(request, (info or {}).get("email", ""))
    if moved is not None:
        return moved
    if info is None or info["state"] != "valid":
        return _invalid_page(request, "reset", (info or {}).get("email", ""))
    return _reset_page(request, info["email"], {"id": sid})


@router.get("/link/reset")
def link_reset_form_legacy(request: Request, t: str = ""):
    """The long reset link of an older mail (``/?reset=<token>``; nginx redirects the old SPA URL here)."""
    _link_guard(request)
    email = U.peek_link_token(t, "reset")
    moved = _moved_page(request, email or U.link_token_subject(t))
    if moved is not None:
        return moved
    if not email:
        return _invalid_page(request, "reset", U.link_token_subject(t))
    return _reset_page(request, email, {"t": t})


@router.post("/link/reset")
def link_reset_submit(request: Request, id: str = Form(""), t: str = Form(""), password: str = Form(""), password2: str = Form("")):
    """The new-password form (a plain HTML POST).  The link is checked first and burned only when the password is accepted."""
    from motor_ai_sim import link_pages as LP
    _link_guard(request)
    if id:
        info = U.find_short_link(id, "reset")
        email = info["email"] if info and info["state"] == "valid" else ""
        fields = {"id": id}
    else:
        email = U.peek_link_token(t, "reset") or ""
        fields = {"t": t}
    if not email:
        return _invalid_page(request, "reset")
    moved = _moved_page(request, email)
    if moved is not None:
        return moved
    lang = _link_lang(request, email)
    from motor_ai_sim.regions import store as _RS
    if _RS.is_frozen(U.get_user(email)):                     # migration running: the link stays valid for later
        from motor_ai_sim import link_pages as LP
        return _reset_page(request, email, fields, LP.STRINGS[lang]["frozen"])
    if password != password2:
        return _reset_page(request, email, fields, LP.STRINGS[lang]["mismatch"])
    try:
        U.check_password_policy(password, email)
    except U.PasswordPolicyError as e:
        return _reset_page(request, email, fields, LP.policy_message(lang, str(e)))
    if not id and U.consume_link_token(t, "reset") != email:
        return _invalid_page(request, "reset", email)
    try:
        U.reset_password(email, password)
    except (U.PasswordPolicyError, KeyError):
        return _invalid_page(request, "reset", email)
    n = _revoke_access(email)
    E.LOGIN_ACCOUNT.clear(email)
    S.record_event("password_reset", email=email, reason=f"revoked {n}", ip=_ip(request), path="/api/auth/link/reset")
    home, signin = _urls(lang)
    return _html(LP.reset_done(lang, signin_url=signin, open_url=home))


@router.post("/link/resend")
def link_resend(request: Request, email: str = Form(""), kind: str = Form("verify")):
    """The "send a new link" form of an expired-link page (a plain HTML POST).  The answer is the same page whatever the address."""
    from motor_ai_sim import link_pages as LP
    _link_guard(request)
    ip = _ip(request)
    addr = U._norm(email)
    lang = _link_lang(request, addr)
    home, _signin = _urls(lang)
    if not _valid_email(addr):
        return _html(LP.invalid(lang, kind=kind, email=email, action="/api/auth/link/resend"))
    moved = _moved_page(request, addr)
    if moved is not None:
        return moved
    if _mail_allowed(addr, ip):
        rec = U.get_user(addr)
        if rec is not None and not rec.get("disabled"):
            if kind == "reset":
                _send_reset_mail(addr)
                S.record_event("reset_requested", email=addr, ip=ip, path="/api/auth/link/resend")
            elif not U.is_verified(rec):
                _send_verification(addr)
    return _html(LP.sent(lang, open_url=home))


@router.get("/methods")
def auth_methods():
    """What the login form may offer (no secrets, anonymous)."""
    from motor_ai_sim.auth import GOOGLE_CLIENT_ID
    return {"google": bool(GOOGLE_CLIENT_ID), "password": True,
            "register": True, "mail": E.smtp_configured()}


# ── admin: pending accounts ──────────────────────────────────────────────────

@router.get("/pending")
def pending_list(_admin: dict = Depends(require_admin)):
    _AA.record(_AA.actor_of(_admin), "session.list", str("pending"), subject=str(""), details=None)
    return {"pending": U.list_pending(), "smtp": E.smtp_configured()}


@router.post("/pending/{email}/approve")
def pending_approve(email: str, _admin: dict = Depends(require_admin)):
    _AA.record(_AA.actor_of(_admin), "user.approve", str(email), subject=str(email), details=None)
    if U.get_user(email) is None:
        raise HTTPException(404, detail=f"user '{email}' not found")
    U.mark_verified(email, by="admin")
    S.record_event("verified", email=U._norm(email), reason="admin",
                   path="/api/auth/pending/approve")
    log.info("auth: %s approved by admin %s", email, (_admin or {}).get("email"))
    return {"ok": True, "user": U.public_user(email)}


class GoogleReq(BaseModel):
    credential: str            # the GIS ID token from the Google button
    newsletter: bool = False   # RETIRED: accepted for old clients, ignored
    comm_prefs: Optional[dict] = None   # the four opt-in topics under the button; FIRST sign-in only
    lang: str = "en"
    accept_terms: bool = False          # the sign-up box; required for the FIRST sign-in only (an existing account is never blocked)
    terms_version: str = ""
    accept_label: str = ""


def _first_use(credential: str, exp) -> None:
    """A Google credential gives one thing once: a session here or a hand-off ticket to the other region."""
    from motor_ai_sim import google_credentials as GC
    try:
        first = GC.spend(credential, exp)
    except GC.StoreUnavailable:
        raise HTTPException(503, detail="auth store busy", headers={"Retry-After": "2"})
    if not first:
        raise HTTPException(401, detail="Google token was used already - sign in with Google again")


@router.post("/google")
def google_login(req: GoogleReq, request: Request):
    """Exchange a Google ID token (1-hour life) for OUR 30-day HS256 token.
    Identity is Google's; the role comes from the registry (auto-provisioned
    on first sign-in) with ADMIN_EMAILS on top."""
    from motor_ai_sim.auth import _registry_role, _verify_google_token, GOOGLE_CLIENT_ID
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(503, detail=(
            "Google sign-in is not configured on this server "
            "(GOOGLE_CLIENT_ID is not set)"))
    claims = _verify_google_token(req.credential)
    if claims is None:
        raise HTTPException(401, detail="Google token was not accepted")
    if claims.get("email_verified") is not True:
        raise HTTPException(403, detail="Google account email is not verified")
    email = (claims.get("email") or "").strip().lower()
    if U.is_agent(email):
        raise HTTPException(401, detail="Google sign-in was not accepted")
    # two regions: Google has just proved who this is, so an account the other region serves gets the 421 WITH a
    # hand-off ticket (no second sign-in there); a first sign-in also asks the peer, so one address is never two accounts
    elsewhere = _elsewhere(email) or _peer_hosts(email)
    if elsewhere:
        from motor_ai_sim.regions import handoff as H
        _first_use(req.credential, claims.get("exp"))
        ticket = H.mint(email, elsewhere, method="google")
        S.record_event("login_redirected", email=email, reason="region:" + elsewhere + (":handoff" if ticket else ""),
                       ip=_ip(request), path="/api/auth/google")
        raise _refuse_region(elsewhere, reason="google", ip=_ip(request), ticket=ticket)
    first_sign_in = U.get_user(email) is None
    topics = _comm_prefs_ticked(req.comm_prefs) if first_sign_in else {}
    if first_sign_in:
        _require_terms(req)                                          # BEFORE _registry_role: that call provisions the account
    role = _registry_role(email, fail_closed=True)
    if role == "__unavailable__":                            # the registry cannot be read: no session, no link, try again
        raise HTTPException(503, detail="auth store busy", headers={"Retry-After": "2"})
    if role == "__disabled__":
        raise HTTPException(403, detail="this account is disabled")
    _first_use(req.credential, claims.get("exp"))
    # Same address by password and by Google = one account.  Google's proof
    # of the mailbox verifies a pending password account (and discards its
    # unproven password — see users.link_google).
    U.link_google(email)
    U.fill_name_if_missing(email, claims.get("name") or "")        # a new account takes the profile name; an old one without a name gets it now
    token = _start_session(email, method="google", request=request, proof_at=claims.get("iat"))
    if first_sign_in:
        try:
            from motor_ai_sim.directory.service import on_user_registered
            on_user_registered(email, name=claims.get("name") or "", source="google")
        except Exception as e:                               # noqa: BLE001
            log.warning("directory: on_user_registered (google) failed for %s (%s)", email, e)
    if first_sign_in:
        _record_terms(email, "google", request, req)
    if topics:
        _record_signup_topics(email, topics, "google", _ip(request), req.lang)
    ip = _ip(request)
    log.info("auth: Google login ok for %s (role %s) from %s", email, role, ip)
    return {"token": token,
            "user": {**U.public_user(email), "role": role,
                     "name": claims.get("name") or U.public_user(email).get("name", "")}}


class HandoffReq(BaseModel):
    ticket: str


@router.post("/region-handoff")
def region_handoff(req: HandoffReq, request: Request):
    """Open a session from a hand-off ticket the other region's server minted (regions/handoff.py): 60 s, single use,
    for an account this server is the home of.  Every refusal is the same 400 (the reason goes to the event log only)."""
    from motor_ai_sim.regions import handoff as H
    ip = _ip(request)
    if E.LINK_IP.blocked(ip):
        raise HTTPException(429, detail="too many requests - try again later")
    try:
        got = H.consume(req.ticket)
    except H.HandoffError as e:
        E.LINK_IP.hit(ip)
        S.record_event("login_failed", reason="region_handoff:" + e.reason, ip=ip, path="/api/auth/region-handoff")
        raise ApiError(400, "auth.region_handoff_invalid",
                       "This sign-in hand-over has expired or was already used. Sign in with your e-mail.")
    email = got["email"]
    if U.is_agent(email):
        raise ApiError(400, "auth.region_handoff_invalid",
                       "This sign-in hand-over has expired or was already used. Sign in with your e-mail.")
    token = _start_session(email, method="region_handoff", request=request)
    log.info("auth: region hand-off sign-in ok for %s (%s) from %s", email, got["method"], ip)
    return {"token": token, "user": U.public_user(email)}


class CreateReq(BaseModel):
    email: str
    password: str
    role: str = "user"
    name: str = ""


class CreateAgentReq(BaseModel):
    email: str
    name: str = ""
    role: str = "user"


@router.post("/users/agent")
def create_agent_account(req: CreateAgentReq, _admin: dict = Depends(require_admin)):
    if req.role not in ("user", "engineer"):
        raise HTTPException(422, detail="agent role must be user or engineer")
    try:
        user = U.create_agent_user(req.email, req.role, req.name)
        _AA.record(_AA.actor_of(_admin), "user.create_agent", str(req.email), subject=str(req.email), details={"role": req.role})
        return {"ok": True, "user": user}
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc))


@router.get("/users")
def users_list(_admin: dict = Depends(require_admin)):
    """Every account; ``cpu_h_month`` = CPU-hours the account's finished jobs used this UTC month (None when the usage store
    cannot be read)."""
    from motor_ai_sim import usage_stats as US
    used = US.month_cpu_h_by_user()
    from motor_ai_sim.development import project_limits as PL
    limits = PL.overrides()
    rows = U.list_users()
    for r in rows:
        r["cpu_h_month"] = None if used is None else used.get(r["email"], 0.0)
        r["project_limit"] = limits.get(r["email"])       # None = the default; an int or "unlimited" = the admin's override
    return {"users": rows, "project_limit_default": PL.DEFAULT_OPEN_LIMIT}


@router.get("/project-limits")
def project_limits_list(_admin: dict = Depends(require_admin)):
    """Every open-projects override, also those of an address with no account yet (it applies on sign-up)."""
    from motor_ai_sim.development import project_limits as PL
    have = {u["email"] for u in U.list_users()}
    return {"default": PL.DEFAULT_OPEN_LIMIT,
            "limits": [{"email": e, "limit": v, "account": e in have} for e, v in sorted(PL.overrides().items())]}


class ProjectLimitReq(BaseModel):
    limit: Any = None     # raw JSON on purpose (pydantic would turn true into 1): a whole number, "unlimited", or null / "" for the default


@router.put("/project-limits/{email}")
def project_limit_set(email: str, req: ProjectLimitReq, _admin: dict = Depends(require_admin)):
    """Set the open-projects limit of one e-mail (an account or a not-yet-registered address)."""
    from motor_ai_sim.development import project_limits as PL
    try:
        stored = PL.set_override(email, req.limit)
    except ValueError as e:
        raise HTTPException(422, detail=str(e))
    _AA.record(_AA.actor_of(_admin), "user.project_limit", str(email), subject=str(email), details={"limit": stored})
    return {"ok": True, "email": U._norm(email), "limit": stored, "default": PL.DEFAULT_OPEN_LIMIT}


@router.post("/users")
def users_create(req: CreateReq, _admin: dict = Depends(require_admin)):
    _AA.record(_AA.actor_of(_admin), "user.create", str(req.email), subject=str(req.email), details={"role": req.role})
    try:                                                      # the name is optional here: an account without one is shown by its address
        out = U.create_user(req.email, req.password, role=req.role, name=U.clean_person_name(req.name, req.email))
        U.set_password(req.email, req.password, by_admin=True)
        return {"ok": True, "user": out}
    except ValueError as e:
        raise HTTPException(422, detail=str(e))


class PatchReq(BaseModel):
    role: Optional[str] = None
    disabled: Optional[bool] = None
    name: Optional[str] = None
    password: Optional[str] = None      # admin reset
    new_email: Optional[str] = None     # an UNVERIFIED account's address (a typo at sign-up); a new confirmation link is mailed there
    nda_signed: Optional[bool] = None   # 3D model menu: full model + STEP only when True
    nda_date: Optional[str] = None      # YYYY-MM-DD (default today)
    sim_quota_cpu_h_month: Optional[float] = None   # CPU-hours per month; send null to clear (stored only, not enforced)


@router.patch("/users/{email}")
def users_patch(email: str, req: PatchReq, _admin: dict = Depends(require_admin)):
    _AA.record(_AA.actor_of(_admin), "user.update", str(email), subject=str(email), details={k: v for k, v in req.model_dump().items() if v is not None and k != "password"} | {"password_reset": req.password is not None})
    try:
        if req.password is not None or req.disabled is not None or req.new_email is not None:
            _refuse_if_frozen(U._norm(email))                # finish compares the record with the bundle: change nothing
        if req.new_email is not None:
            new = U._norm(req.new_email)
            if not _valid_email(new):
                raise HTTPException(422, detail="enter a valid e-mail address")
            _check_domain(new)
            try:
                old_email, email = email, U.change_unverified_email(email, new)
            except ValueError as e:
                raise HTTPException(409, detail=str(e))
            if email != U._norm(old_email):
                try:
                    from motor_ai_sim import comm_prefs as CP
                    CP.move(old_email, email)
                except Exception:                              # noqa: BLE001
                    log.warning("comm_prefs: sign-up choices did not follow the admin's address change")
                _send_verification(email)
        before = (U.get_user(email) or {}).get("role", "user")
        if req.password is not None:
            U.set_password(email, req.password, by_admin=True)
            _revoke_access(email)
        if req.nda_signed is not None:
            _AA.record(_AA.actor_of(_admin), "user.nda", str(email), subject=str(email),
                       details={"signed": req.nda_signed, "date": req.nda_date})
            U.set_nda(email, req.nda_signed, req.nda_date, by=_AA.actor_of(_admin))
        quota = ({"sim_quota_cpu_h_month": req.sim_quota_cpu_h_month}
                 if "sim_quota_cpu_h_month" in req.model_fields_set else {})
        out = U.update_user(email, role=req.role, disabled=req.disabled,
                            name=req.name, **quota)
        if req.disabled:                                     # enabling it again gives nothing of this back
            _revoke_access(email)
        elif req.password is not None and not out.get("disabled"):
            _send_reset_mail(email)                          # our other applications wait for a password only the person knows
        if req.role is not None and out["role"] != before:
            _AA.record(_AA.actor_of(_admin), "user.role", str(email), subject=str(email),
                       details={"from": before, "to": out["role"]})
        log.info("auth: user %s updated (%s)", email,
                 {k: v for k, v in req.model_dump().items()
                  if v is not None and k != "password"})
        return {"ok": True, "user": out}
    except KeyError:
        raise HTTPException(404, detail=f"user '{email}' not found")
    except U.RoleProtected as e:
        raise HTTPException(409, detail=str(e))
    except ValueError as e:
        raise HTTPException(422, detail=str(e))


@router.delete("/users/{email}")
def users_delete(email: str, _admin: dict = Depends(require_admin)):
    """Admin delete = the same full purge as a self-service deletion after its
    grace period (audit 2026-09-29 #5): users.json, workspace, published work,
    sessions, agent keys, OAuth grants, newsletter, support requests; audit
    logs pseudonymised.  See motor_ai_sim.account_lifecycle."""
    from motor_ai_sim import account_lifecycle as AL
    _AA.record(_AA.actor_of(_admin), "user.delete", str(email), subject=str(email),
               details={"mode": "purge"})
    if U.get_user(email) is None:
        raise HTTPException(404, detail=f"user '{email}' not found")
    rep = AL.purge(email, actor=_AA.actor_of(_admin), reason="admin")
    log.warning("auth: account %s PURGED by admin", rep["subject"])
    return {"ok": rep["ok"], "subject": rep["subject"], "steps": rep["steps"]}


class SelfPassword(BaseModel):
    old_password: str
    new_password: str


@router.post("/password")
def change_password(req: SelfPassword, request: Request,
                    authorization: str = Header(default=None)):
    """Change the caller's own password.  Every other session, agent key and OAuth grant of the account ends; the session making
    the change stays signed in."""
    det = resolve_user_detail(authorization)
    me = det["user"]
    if me is None or not me.get("email"):
        raise HTTPException(401, detail="sign in first")
    _refuse_if_frozen(me["email"])
    moved = _elsewhere(me["email"])
    if moved:                                                # a migrated account changes its password at home
        from motor_ai_sim.regions import routing as RR
        raise RR.refuse(moved, signin=True, reason="password")
    if not own_password_ok(me["email"], req.old_password, request):
        raise HTTPException(403, detail="current password does not match")
    try:
        U.check_password_policy(req.new_password, me["email"])
        U.set_password(me["email"], req.new_password)
    except ValueError as e:
        raise HTTPException(422, detail=str(e))
    now = time.time()
    n = _revoke_access(me["email"], keep_sid=det["sid"] or "", at=now)
    if det["sid"]:
        S.proved(det["sid"], now)
    ip, ua = _who(request)
    S.record_event("password_changed", email=me["email"], sid=det["sid"] or "", reason=f"revoked {n}",
                   ip=ip, user_agent=ua, path="/api/auth/password")
    return {"ok": True, "revoked": n}


# ── sessions (own) ───────────────────────────────────────────────────────────

@router.get("/sessions")
def my_sessions(request: Request, authorization: str = Header(default=None)):
    """Every sign-in of the calling account: when, from where, with what.

    This is the list that makes an invisible cause visible — a session that
    only ever appears once and never comes back is a browser profile whose
    storage does not survive (a preview pane, a private window), not an expiry.
    """
    det = resolve_user_detail(authorization)
    me = det["user"]
    if me is None or not me.get("email"):
        raise HTTPException(401, detail="sign in first")
    rows = [S.public(r) for r in S.list_for(me["email"])]
    return {"email": me["email"], "current": det["sid"] or None,
            "count": len(rows), "sessions": rows}


class EndAllReq(BaseModel):
    taken_over: bool = False


@router.post("/sessions/end-all")
def end_my_sessions(req: EndAllReq, request: Request, response: Response, authorization: str = Header(default=None)):
    """Sign ME out everywhere, this browser included.  ``taken_over`` is the person's own word that somebody else used the account."""
    det = resolve_user_detail(authorization)
    me = det["user"]
    if me is None or not me.get("email"):
        raise HTTPException(401, detail="sign in first")
    n = end_all_sessions(me["email"], taken_over=req.taken_over)
    from motor_ai_sim import oidc
    oidc.clear_cookie(response)
    ip, ua = _who(request)
    S.record_event("revoke", email=me["email"], sid=det["sid"] or "", reason="self_taken_over" if req.taken_over else "self_all",
                   ip=ip, user_agent=ua, path="/api/auth/sessions/end-all", count=n["sessions"])
    return {"ok": True, "revoked": n}


@router.post("/sessions/{sid}/revoke")
def revoke_my_session(sid: str, request: Request,
                      authorization: str = Header(default=None)):
    """Sign one of MY sessions out.  Someone else's sid is a 404, not a 403 —
    an account must not be able to probe for other people's session ids."""
    det = resolve_user_detail(authorization)
    me = det["user"]
    if me is None or not me.get("email"):
        raise HTTPException(401, detail="sign in first")
    try:
        rec = S.get(sid)
    except S.StoreUnavailable as e:
        raise HTTPException(503, detail=f"session store is busy: {e}")
    if not isinstance(rec, dict) or (rec.get("email") or "") != me["email"]:
        raise HTTPException(404, detail="no such session")
    S.revoke(sid)
    ip, ua = _who(request)
    S.record_event("revoke", email=me["email"], sid=sid, reason="self",
                   ip=ip, user_agent=ua, path="/api/auth/sessions/revoke")
    log.info("auth: session %s revoked by its owner %s", sid, me["email"])
    return {"ok": True, "sid": sid}


@router.post("/logout")
def logout(request: Request, authorization: str = Header(default=None), response: Response = None):
    """Revoke the session this request is authenticated with.

    Called by the frontend BEFORE it clears localStorage, so a token copied out
    of a browser stops working the moment the user signs out — and so the event
    log records a deliberate logout instead of a session that simply stops
    being seen."""
    det = resolve_user_detail(authorization)
    ip, ua = _who(request)
    sid = det["sid"]
    email = det["email"] or ((det["user"] or {}).get("email") or "")
    if sid:
        S.revoke(sid)
    from motor_ai_sim import oidc as _oidc
    if response is not None:
        _oidc.clear_cookie(response)
    if sid and email:
        try:
            _oidc.end_grants(email, sid)                # our other applications end with it
        except Exception as e:                          # noqa: BLE001 - the revoked session ends them at their next check anyway
            log.warning("auth: application grants of a signed-out session not closed (%s)", type(e).__name__)
    S.record_event("logout", email=email, sid=sid, reason=det["reason"],
                   ip=ip, user_agent=ua, path="/api/auth/logout")
    return {"ok": True, "sid": sid or None}


@router.post("/heartbeat")
def heartbeat(request: Request, authorization: str = Header(default=None)):
    """The web app's "the user is here" signal: sent at most once a minute, only while the tab is visible and
    there was real input since the previous one.  It is user activity by definition (session_activity), so
    verifying the token refreshes the session's ``last_activity``; a session already closed for idling answers
    401 ``{"reason": "idle_timeout"}``.  Carries no content and stores nothing else."""
    ip, ua = _who(request)
    det = resolve_user_detail(authorization, ip=ip, user_agent=ua, path="/api/auth/heartbeat")
    if det["user"] is None:
        if det["reason"] == "store_unavailable":
            return JSONResponse(status_code=503, content={"detail": "auth store busy", "reason": "store_unavailable"})
        return JSONResponse(status_code=401, content={"detail": "Sign in required.", "reason": det["reason"]})
    from motor_ai_sim import session_activity as _SA
    return {"ok": True, "idleTimeoutS": _SA.idle_timeout_s()}
