"""Support assistant — proxies the in-app chat to an AI provider (Claude or Gemini).

POST /api/support/chat takes the running conversation and returns the assistant's
reply. API keys live ONLY on the backend and are NEVER shipped to the browser.

Config resolution (admin override > env > auto), per field:
  - provider:  Firestore config/ai.provider  >  SUPPORT_PROVIDER env  >  auto
  - keys/models: Firestore config/ai.*  >  env  >  built-in default

Admins set the override from the Admin UI (POST /api/admin/support -> set_overrides),
which writes config/ai in Firestore via the Admin SDK. Keys are write-only: the
status endpoint returns only a masked hint, never the key. IMPORTANT: lock your
Firestore rules so clients cannot read the `config` collection (see firestore.rules).

When no key is configured anywhere, the endpoint returns a flagged mock reply.

NO TRAINING ON USERS' WORDS (owner decision D3, 2026-10-31).  The unpaid Gemini API tier lets Google use the prompts
to improve its products (and its terms allow only paid services for EEA users), and paid Gemini is not an option for
us.  So the production provider is ANTHROPIC (commercial API: inputs are not used for training); the model comes from
``ANTHROPIC_SUPPORT_MODEL`` (default ``claude-haiku-5-5``) and the key from ``ANTHROPIC_API_KEY``.  Gemini stays in the
code, behind a GUARD in ``_effective``: when the effective provider is Gemini and the key is not explicitly marked
paid (``GEMINI_PAID_TIER=1``), Gemini is REFUSED - logged once, and the call falls back to Anthropic when an Anthropic
key exists, else to the existing "assistant unavailable" path (the flagged mock reply).  This holds whatever chose
Gemini: the Firestore override, ``SUPPORT_PROVIDER`` or the automatic pick.  The automatic pick now prefers Anthropic.
The same ``_effective`` serves the specification assistant (``development/spec_assistant.py``).

The session snapshot the widget sends (``context``) is reduced before it reaches ANY model (``support_context.
model_view``): the page name and non-engineering UI state only - no geometry, configuration values or results.  The
full sanitised snapshot is still stored with a ticket the user confirms (our own store, not a model).

ANONYMOUS CALLERS (2026-09-17).  The landing page shows this widget to a
signed-out visitor, so the route is on ``auth._ANON_OK_PATHS`` and no longer
carries a tier — otherwise the product's own "how can I get access?" answer was
a 401 that the widget printed as "Sorry — I couldn't answer just now".  It is
the only open route that costs money per call, so the bill is held down here
instead of at the door:

  * per IP: ``ANON_BURST_MAX`` messages per ``ANON_BURST_WINDOW_S`` and
    ``ANON_DAY_MAX`` per day (the address nginx hands us — ``client_ip``);
  * for the anonymous audience as a whole: ``ANON_GLOBAL_DAY_MAX`` per day;
  * the history is cut to ``ANON_MAX_TURNS`` and each message to
    ``ANON_MAX_CHARS`` before it is spent on a provider call.

Over a cap the caller gets a polite canned reply with 429 and NO provider call,
and one line reaches the log.  These counters are keyed on "no credentials
presented" and nothing else.  They are in-memory (one API process) and
thread-safe; a restart forgives everyone, which is the right failure for a limit
whose job is to bound a bill, not to punish.

SIGNED-IN CALLERS (2026-11-07) spend the same key, so each account outside the
staff has ``ACCOUNT_DAY_MAX`` messages per UTC day.  That counter lives in a file
beside ``users.json``: it holds across a deploy and across the API processes.

WHERE A VISITOR'S WORDS GO (2026-09-17, the owner's question: "how will the
messages they write to the bot reach us?").  Two things happen to an
ANONYMOUS turn after the provider answers, and neither to a signed-in one:

  * every turn is appended to the day's visitor log
    (``support_store.log_visitor_turn``) — including the ones the limiter
    refused, so "forty questions then a wall" is visible;
  * if the reply ends with the assistant's ACCESS-REQUEST MARKER, the marker is
    parsed, STRIPPED from what the visitor reads, and filed as a structured
    request in the admin inbox, with a Telegram push if the owner configured one.

The marker is this codebase's substitute for a tool API — the provider call here
is one plain text completion, with no tools and no function calling, so the only
channel the model has back to us is the text itself::

    [[ACCESS_REQUEST: name="…"; company="…"; email="…"; note="…"]]

``VISITOR_NOTE`` is the contract that tells it when to write one.  The parser is
deliberately forgiving about quoting and unknown keys and deliberately strict
about ONE thing — the e-mail — because that is the field the record is keyed and
de-duplicated on, and an invented address is worse than no request at all.

EVERYTHING A SIGNED-IN USER REPORTS GOES THROUGH THE ASSISTANT (2026-10-05).
There is no report form.  The widget sends the conversation plus a snapshot of
the session (``context``: tab, motor, Configure knobs and tiles, build, browser,
the last failed API calls - sanitised by ``support_context``, never a token or
another user's data); the model gets the snapshot as hidden context and the
prompt FOR THE CALLER'S ROLE (``support_prompt``: a regular account sees only
Motors + Configure, staff see every tab).  When the user has a bug, a request, an
account problem or a question the model cannot answer, it ends its reply with a
``[[TICKET_DRAFT {json}]]`` marker (``parse_ticket_draft``): the marker is
stripped and returned as ``ticketDraft``, the widget shows it as a card, and the
user edits it and presses Send, which posts to ``POST /api/support/tickets``
with the conversation and context attached.  Nothing is filed by the model.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, Body, Header, Request
from fastapi.responses import JSONResponse

from motor_ai_sim import support_catalog, support_context
from motor_ai_sim.client_ip import bucket as _counted
from motor_ai_sim.support_prompt import (
    CREATE_SPEC_PROTOCOL, DATA_RULES, FULL_UI_ROLES, NO_PRICE_RULE, STAFF_PROMPT, TICKET_PROTOCOL, USER_PROMPT, prompt_for_role,
    web_search_note,
)
from motor_ai_sim.waiting import in_waiting_thread

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/support", tags=["support"])

_MAX_TURNS = 20

# Env defaults (used when there's no admin override in Firestore).
ENV_PROVIDER = os.environ.get("SUPPORT_PROVIDER", "").strip().lower()
ENV_GEMINI_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
ENV_GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest").strip()
ENV_ANTHROPIC_KEY = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
ENV_ANTHROPIC_MODEL = (os.environ.get("ANTHROPIC_SUPPORT_MODEL") or "claude-haiku-5-5").strip()

#: The FULL prompt (every tab).  Kept under its old name for the admin settings
#: page and for callers that want "the" prompt; what a given caller is actually
#: sent is ``prompt_for_role`` (a regular account gets the Motors + Configure
#: one - see ``support_prompt``).
SYSTEM_PROMPT = STAFF_PROMPT


#: Appended to the system prompt for a caller with NO account (the landing page
#: widget).  A visitor is not a user: they cannot open a tab, they have no
#: granted motors, and the only answer they are actually after is how to get in.
#:
#: It also carries the ACCESS-REQUEST CONTRACT — the marker that turns "somebody
#: chatted with the bot" into a row in the team's inbox.  There is no tool API in
#: this call, so the contract is written the way a person would be told it, and
#: the backend (``parse_access_request``) is what actually enforces it: the line
#: never reaches the visitor, and a request without a valid e-mail is never filed.
VISITOR_NOTE = """

## Visitor mode — this person is NOT signed in
They are on the public landing page and have no account yet. Answer product
questions briefly and plainly — what the portal is for, what it analyses, what a
motor design involves — in two or three sentences. **Signing up needs no
approval**: on aerostator.com they press **Sign in with Google** (in at once), or
**Sign in with e-mail** and choose **Create account** (the **Request access**
button opens the same form) and click the confirmation link we send.
Never say that the team must grant or approve an account first.
Our engineers run the simulations of a project; a customer fills in the
specification. In FREE mode the engineering data may train our own AI models; in
PRIVATE mode, which is paid, they do not.
You MAY say which motors are open to a new account and what they deliver, but
only from the "Published motors" list given below (when there is one). Do NOT
describe internal data, any motor that is not in that list, any specific
customer machine or geometry, and do not walk them step by step through
tabs they cannot open yet.

### What to do, and when
1. **A question about the product or the open motors** → answer it, briefly.
   Nothing else needed. **They just want an account** → tell them to sign up
   (above); do not collect their details for that.
2. **They want to order motors, a manufacturing licence, a demo, or to be contacted** → collect
   their details, ONE QUESTION AT A TIME, in a sentence, never as a form or a
   list of fields: their name, then the company, then their work e-mail, then in
   one sentence what they want to do (which machine, what power / torque /
   speed, what it is for). Never ask again for something they already told you.
   As soon as you have a valid e-mail — even if the rest is still missing —
   finish that reply with the confirmation *"I've passed this to the team —
   you'll hear from support@aerostator.com."* and then, as the VERY LAST line of
   the message, on its own line, exactly this:
   [[ACCESS_REQUEST: name="…"; company="…"; email="…"; note="…"]]
   Fill in what you know and leave "" for what you do not. Write it at most ONCE
   per reply, never in a reply that carries no e-mail address, and never mention
   it, explain it, repeat it or offer it as an example — it is for the team's
   system, not for the visitor, who never sees it.
3. **A bug, an idea, or something that looks broken** → thank them and say the
   team reads these conversations, so it has been passed on. Ask for one detail
   (what they did and what happened) so it is useful.
4. **Never promise a timeline, a plan, a tier, a trial or a callback within any
   particular time.** The team answers every request
   personally, and that is all you may say about when."""


# ── the access-request marker ────────────────────────────────────────────────
#: What the assistant appends when it has collected a visitor's contact details.
#: Values may be double-quoted, single-quoted or bare (a model is not a parser
#: generator); keys other than the four are ignored rather than fatal; a `]` can
#: never appear inside, which is what stops a half-written marker from eating the
#: rest of the reply.
_MARKER_RE = re.compile(r"\[\[\s*ACCESS_REQUEST\s*:(?P<body>[^\]]*)\]\]",
                        re.IGNORECASE | re.DOTALL)
#: The same thing with the blanks behind it.
_MARKER_CUT_RE = re.compile(r"\[\[\s*ACCESS_REQUEST\s*:[^\]]*\]\][ \t]*",
                            re.IGNORECASE | re.DOTALL)
#: A marker the model started and never closed: it must still not reach the
#: visitor, and there is nothing after it worth keeping.
_MARKER_TAIL_RE = re.compile(r"\[\[\s*ACCESS_REQUEST\s*:", re.IGNORECASE)


def _without_markers(text: str) -> str:
    """The reply without its markers, and without the whitespace before each: it only separated the marker from the sentence above, and
    would leave the visitor's message ending in a hole.  Looked for from the marker backwards, so a reply is read once."""
    out, pos = [], 0
    for m in _MARKER_CUT_RE.finditer(text):
        out.append(text[pos:m.start()].rstrip())
        pos = m.end()
    clean = "".join(out) + text[pos:]
    open_ = _MARKER_TAIL_RE.search(clean)
    return clean[:open_.start()].rstrip() if open_ else clean


_FIELD_RE = re.compile(
    r"""(?<![A-Za-z_])(?P<key>[A-Za-z_]+)\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^;]*))""",
    re.DOTALL)
#: Deliberately plain: one @, a dotted domain, a 2+ letter TLD, no spaces.  It is
#: a guard against "the model wrote a sentence where the address goes", not an
#: RFC 5322 implementation — the team's reply is what proves an address real.
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$")
_FIELDS = ("name", "company", "email", "note")
#: Said in the visitor's place when stripping the marker leaves nothing — a
#: model that answers with the marker ALONE has still done the job, and an empty
#: bubble would tell the visitor their details went nowhere.
ACCESS_CONFIRMATION = (
    "Thank you — I've passed this to the team. You'll hear from "
    "support@aerostator.com."
)


def valid_email(value: str) -> bool:
    v = (value or "").strip()
    return bool(v) and len(v) <= 254 and bool(_EMAIL_RE.match(v))


def _fields_of(body: str) -> dict:
    out: dict = {}
    for m in _FIELD_RE.finditer(body or ""):
        key = (m.group("key") or "").strip().lower()
        if key not in _FIELDS:
            continue
        raw = m.group("dq")
        if raw is None:
            raw = m.group("sq")
        if raw is None:
            raw = m.group("bare") or ""
        out[key] = raw.strip().strip(",").strip()
    return out


def parse_access_request(reply: str) -> tuple[str, Optional[dict]]:
    """Split one assistant reply into (what the visitor reads, the request).

    The marker NEVER survives into the first half — not when it parses, not when
    it is malformed, not when the model wrote three of them.  The second half is
    the LAST marker that carries a valid e-mail, or ``None``: a request with a
    made-up address is a row nobody can answer, and filing it would only teach
    the inbox to be ignored.
    """
    text = reply or ""
    best: Optional[dict] = None
    for m in _MARKER_RE.finditer(text):
        f = _fields_of(m.group("body"))
        email = (f.get("email") or "").strip().lower()
        if not valid_email(email):
            continue
        best = {"name": f.get("name", "")[:200],
                "company": f.get("company", "")[:200],
                "email": email,
                "note": f.get("note", "")[:1000]}
    clean = _without_markers(text)
    # Collapse the blank lines the removal left behind, so the visitor's bubble
    # does not end in a hole where the marker used to be.
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, best


# ── the ticket-draft marker ──────────────────────────────────────────────────
#: What the assistant appends when it has prepared a ticket for a SIGNED-IN user
#: (``support_prompt.TICKET_PROTOCOL``)::
#:
#:     [[TICKET_DRAFT {"type": "bug", "title": "…", "description": "…"}]]
#:
#: Like the access-request marker it is this codebase's substitute for a tool API
#: (the provider call is one plain text completion).  Unlike it, the payload is
#: JSON, because a description is free text and may contain ``]``.  The parser
#: is forgiving (a ``key="value"`` body is accepted too) and the marker NEVER
#: survives into what the user reads - parsed, malformed or unclosed.  A draft is
#: only a proposal: the widget shows it, the user edits it and presses Send, and
#: only ``POST /api/support/tickets`` files anything.
_DRAFT_START_RE = re.compile(r"\[\[\s*TICKET_DRAFT\b", re.IGNORECASE)
_DRAFT_FIELD_RE = re.compile(
    r"""(?P<key>type|title|description)\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^;\]]*))""",
    re.IGNORECASE | re.DOTALL)


def _draft_type(raw) -> str:
    t = str(raw or "").strip().lower()
    for key, name in (("bug", "bug"), ("feat", "feature"), ("account", "account"),
                      ("access", "account"), ("login", "account"), ("sign", "account")):
        if key in t:
            return name
    return "question"


def _draft_from(fields: dict) -> Optional[dict]:
    from motor_ai_sim import ticket_store as T
    title = re.sub(r"\s+", " ", str(fields.get("title") or "")).strip()
    if not title:
        return None
    desc = str(fields.get("description") or "").strip()
    return {"type": _draft_type(fields.get("type")),
            "title": title[:T.MAX_TITLE],
            "description": desc[:T.MAX_DESCRIPTION]}


def parse_ticket_draft(reply: str) -> tuple[str, Optional[dict]]:
    """Split one assistant reply into (what the user reads, the ticket draft).

    Every ``[[TICKET_DRAFT ...]]`` span is cut out of the text, whether or not it
    parses; the draft is the LAST span with a non-empty title, else ``None``.
    """
    text = reply or ""
    draft: Optional[dict] = None
    out: list[str] = []
    pos = 0
    dec = json.JSONDecoder(strict=False)   # a model writes raw newlines inside strings
    while True:
        m = _DRAFT_START_RE.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        out.append(text[pos:m.start()])
        i = m.end()
        fields: Optional[dict] = None
        end = len(text)
        j = text.find("{", i)
        if j != -1 and not text[i:j].strip(" \t\r\n:"):
            try:
                obj, k = dec.raw_decode(text, j)
            except ValueError:
                obj, k = None, j
            if isinstance(obj, dict):
                fields = obj
                end = k
                close = text.find("]]", k)
                if close != -1 and not text[k:close].strip():
                    end = close + 2
        if fields is None:
            close = text.find("]]", i)
            body = text[i: close if close != -1 else len(text)]
            fields = {}
            for fm in _DRAFT_FIELD_RE.finditer(body):
                raw = fm.group("dq")
                if raw is None:
                    raw = fm.group("sq")
                if raw is None:
                    raw = fm.group("bare") or ""
                fields[fm.group("key").lower()] = raw.strip()
            end = (close + 2) if close != -1 else len(text)
        d = _draft_from(fields)
        if d is not None:
            draft = d
        pos = end
    clean = "".join(out)
    clean = re.sub(r"(?<![ \t])[ \t]+\n", "\n", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, draft


# ── Firestore-backed admin overrides (config/ai) ─────────────────────────────
_fb_done = False
_fb_db = None


def _firestore():
    """Firestore client via the Admin SDK, or None if unavailable (local dev)."""
    global _fb_done, _fb_db
    if _fb_done:
        return _fb_db
    _fb_done = True
    try:
        import firebase_admin
        from firebase_admin import firestore
        if not firebase_admin._apps:
            firebase_admin.initialize_app()
        _fb_db = firestore.client()
    except Exception:
        _fb_db = None
    return _fb_db


_ov_cache: dict = {}
_ov_exp: float = 0.0


def _load_overrides() -> dict:
    """Admin overrides from Firestore config/ai, cached ~20s. {} if unavailable."""
    global _ov_cache, _ov_exp
    now = time.time()
    if now < _ov_exp:
        return _ov_cache
    data: dict = {}
    db = _firestore()
    if db is not None:
        try:
            snap = db.collection("config").document("ai").get()
            if getattr(snap, "exists", False):
                data = snap.to_dict() or {}
        except Exception:
            data = {}
    _ov_cache, _ov_exp = data, now + 20.0
    return data


def _str(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def gemini_paid() -> bool:
    """True only when the owner marked the Gemini key as a PAID-tier key (``GEMINI_PAID_TIER=1``).  Read on every
    call so a deploy-time env change needs no import-time state."""
    return os.environ.get("GEMINI_PAID_TIER", "").strip() == "1"


_gemini_refusal_logged = False


def _log_gemini_refusal(fallback: str) -> None:
    """One log line per process, however many calls are refused."""
    global _gemini_refusal_logged
    if _gemini_refusal_logged:
        return
    _gemini_refusal_logged = True
    logger.warning(
        "support: Gemini refused - the key is not marked paid (GEMINI_PAID_TIER=1); the unpaid tier lets Google train "
        "on user content. Using %s instead.", fallback)


def _effective() -> dict:
    """Merge admin overrides over env defaults. Keys resolve admin > env.

    The provider is the Firestore override, else ``SUPPORT_PROVIDER``, else automatic (Anthropic when it has a key,
    else Gemini).  Gemini is then GUARDED: unless ``GEMINI_PAID_TIER=1`` it is replaced by Anthropic (when a key
    exists) or by "none" (the unavailable path) - see the module docstring."""
    ov = _load_overrides()
    gem_key = _str(ov.get("gemini_key")) or ENV_GEMINI_KEY
    gem_src = "admin" if _str(ov.get("gemini_key")) else ("env" if ENV_GEMINI_KEY else "none")
    ant_key = _str(ov.get("anthropic_key")) or ENV_ANTHROPIC_KEY
    ant_src = "admin" if _str(ov.get("anthropic_key")) else ("env" if ENV_ANTHROPIC_KEY else "none")
    gem_model = _str(ov.get("gemini_model")) or ENV_GEMINI_MODEL
    ant_model = _str(ov.get("anthropic_model")) or ENV_ANTHROPIC_MODEL
    prov = (_str(ov.get("provider")) or ENV_PROVIDER).lower()
    if prov not in ("anthropic", "gemini"):
        prov = "anthropic" if ant_key else ("gemini" if gem_key else "none")
    blocked = False
    if prov == "gemini" and not gemini_paid():
        blocked = True
        prov = "anthropic" if ant_key else "none"
        _log_gemini_refusal("Anthropic" if ant_key else "nothing (assistant unavailable)")
    return {
        "provider": prov,
        "gemini_blocked": blocked,
        "gemini": {"key": gem_key, "model": gem_model, "key_source": gem_src},
        "anthropic": {"key": ant_key, "model": ant_model, "key_source": ant_src},
    }


def _effective_prompt(role: Optional[str] = None) -> str:
    """Admin-overridden system prompt (config/ai.system_prompt, one text for every
    caller) or the default FOR THE CALLER'S ROLE (``support_prompt.prompt_for_role``;
    no role = the full prompt, which is what the admin settings page shows)."""
    custom = _str(_load_overrides().get("system_prompt"))
    if custom:
        return custom
    return STAFF_PROMPT if role is None else prompt_for_role(role)


def effective_provider() -> str:
    """The provider that answers the help chat right now: ``gemini`` | ``anthropic`` | ``none`` (no key / mock replies).  The kind only;
    ``/api/me`` hands it to the web, which shows the Gemini notice above the chat input."""
    eff = _effective()
    p = eff["provider"]
    if p == "gemini" and eff["gemini"]["key"]:
        return "gemini"
    if p == "anthropic" and eff["anthropic"]["key"]:
        return "anthropic"
    return "none"


def _mask(k: str):
    if not k:
        return None
    return (k[:4] + "…" + k[-4:]) if len(k) > 9 else ("…" + k[-2:])


def provider_status() -> dict:
    """Non-secret status for the admin UI — never returns a key, only a masked hint."""
    eff = _effective()
    g, a = eff["gemini"], eff["anthropic"]
    active = eff["provider"]
    model = g["model"] if active == "gemini" else a["model"] if active == "anthropic" else None
    configured = bool(g["key"]) if active == "gemini" else bool(a["key"]) if active == "anthropic" else False
    return {
        "provider": active, "model": model, "configured": configured,
        "providerOverride": _str(_load_overrides().get("provider")),  # "" = auto
        "geminiBlocked": bool(eff.get("gemini_blocked")),  # chosen but refused: key not marked paid
        "store": "firestore" if _firestore() is not None else "env-only",
        "gemini": {"model": g["model"], "configured": bool(g["key"]), "hint": _mask(g["key"]), "keySource": g["key_source"]},
        "anthropic": {"model": a["model"], "configured": bool(a["key"]), "hint": _mask(a["key"]), "keySource": a["key_source"]},
        "systemPrompt": _effective_prompt(),
        "promptIsCustom": bool(_str(_load_overrides().get("system_prompt"))),
    }


def set_overrides(data: dict, who: str = "admin") -> dict:
    """Persist admin overrides to Firestore config/ai. Keys are write-only.
    Returns {ok: False, error} when the store is unavailable (local dev)."""
    db = _firestore()
    if db is None:
        return {"ok": False, "error": "Settings store unavailable (Firebase Admin SDK not configured on this server). Configure via env vars in local dev."}
    patch: dict = {}
    prov = _str(data.get("provider")).lower()
    if prov in ("", "auto"):
        patch["provider"] = ""
    elif prov in ("anthropic", "gemini"):
        patch["provider"] = prov
    for f in ("gemini_model", "anthropic_model"):
        if isinstance(data.get(f), str):
            patch[f] = _str(data.get(f))
    # System prompt (the assistant's project knowledge). Empty -> falls back to default.
    if isinstance(data.get("system_prompt"), str):
        patch["system_prompt"] = _str(data.get("system_prompt"))
    for name in ("gemini", "anthropic"):
        kf = f"{name}_key"
        if data.get(f"{name}_key_clear"):
            patch[kf] = ""               # explicit clear
        elif _str(data.get(kf)):
            patch[kf] = _str(data.get(kf))  # set only when a non-empty value is provided
    patch["updatedBy"] = who
    try:
        from firebase_admin import firestore as _fs
        patch["updatedAt"] = _fs.SERVER_TIMESTAMP
    except Exception:
        pass
    db.collection("config").document("ai").set(patch, merge=True)
    global _ov_exp
    _ov_exp = 0.0  # invalidate cache so the change takes effect immediately
    return {"ok": True}


# ── Model discovery (live from each provider, with a static fallback) ─────────
_STATIC_MODELS = {
    "gemini": [
        "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash",
        "gemini-2.0-flash-lite", "gemini-1.5-pro", "gemini-1.5-flash",
    ],
    "anthropic": [
        "claude-haiku-5-5", "claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-4-6", "claude-haiku-4-5",
    ],
}


# Drop non-text-chat models (image / audio / music / robotics / etc.) from the
# picker — they can't power a text support chat even though they list generateContent.
_GEMINI_DENY = (
    "image", "tts", "audio", "music", "lyria", "robotics", "embedding",
    "computer-use", "nano-banana", "deep-research", "antigravity", "veo", "imagen",
)


def _gemini_models(key: str) -> list[str]:
    import urllib.request
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
    with urllib.request.urlopen(url, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out = []
    for m in data.get("models", []):
        if "generateContent" in (m.get("supportedGenerationMethods") or []):
            name = (m.get("name") or "").split("/")[-1]
            if name and not any(d in name for d in _GEMINI_DENY):
                out.append(name)
    return sorted(set(out))


def _anthropic_models(key: str) -> list[str]:
    import anthropic
    c = anthropic.Anthropic(api_key=key)
    return [m.id for m in c.models.list()]


def list_models() -> dict:
    """Available models per provider — live from the provider API when a key is
    present, else a curated static list. Never raises."""
    eff = _effective()
    res: dict = {}
    for name, fetch in (("gemini", _gemini_models), ("anthropic", _anthropic_models)):
        models, source = _STATIC_MODELS[name], "static"
        key = eff[name]["key"]
        if key:
            try:
                live = fetch(key)
                if live:
                    models, source = live, "live"
            except Exception:
                pass
        res[name] = {"models": models, "source": source}
    return res


# ── Provider clients ─────────────────────────────────────────────────────────
_ant_clients: dict = {}


def _anthropic_client(key: str):
    if not key:
        return None
    if key in _ant_clients:
        return _ant_clients[key]
    try:
        import anthropic
        c = anthropic.Anthropic(api_key=key)
    except Exception:
        c = None
    _ant_clients[key] = c
    return c


def _gemini_reply(messages: list[dict], key: str, model: str, system_prompt: str) -> str:
    """Call the Google Gemini REST API (no SDK dependency). Raises on failure."""
    import urllib.request
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    contents = [
        {"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]}
        for m in messages
    ]
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        # headroom for a ticket draft (a JSON line) after the answer
        "generationConfig": {"maxOutputTokens": 2048},
    }
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        out = json.loads(resp.read().decode("utf-8"))
    cands = out.get("candidates") or []
    parts = (cands[0].get("content", {}).get("parts") if cands else None) or []
    return "".join(p.get("text", "") for p in parts).strip()


# ── one retry, for the provider's own bad minute ─────────────────────────────
#: Statuses that mean "not now", not "no": Gemini answers 503 "the model is
#: overloaded" often enough that a visitor's FIRST and only question lands on
#: one (seen live on 2026-09-17, on the old prompt as well as the new one — the
#: same call succeeded two seconds later).  A visitor does not press send twice;
#: they read "Sorry — I couldn't answer just now" and leave.
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_RETRY_PAUSE_S = 1.2


def _is_transient(e: Exception) -> bool:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code in _RETRY_STATUS:
        return True
    m = str(e).lower()
    return any(w in m for w in ("unavailable", "overloaded", "timed out",
                                "timeout", "resource_exhausted"))


def _call_provider(fn, *, attempts: int = 2, pause: Optional[float] = None):
    """Run one provider call, retrying ONCE on a transient failure.

    Deliberately not a backoff ladder: the caller is a person watching a
    "thinking…" dot, and the rate limiter counts the request, not the attempts.
    """
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:                              # noqa: BLE001
            if i + 1 >= attempts or not _is_transient(e):
                raise
            logger.warning("support: provider call failed (%s: %s) — retrying once",
                           type(e).__name__, str(e)[:120])
            time.sleep(_RETRY_PAUSE_S if pause is None else pause)


# ── the one provider call (help chat, spec mode, the relay's EU side) ────────────────────────────────────────────────────────
#: Web lookup (owner 2026-11-11: «если агент не найдёт ответа на сервере, пусть ищет в интернете»): Anthropic's server-side web
#: search tool, offered to SIGNED-IN callers only, a few searches per turn and a per-account daily cap; never for visitors.
WEB_SEARCH_PER_TURN = 3
WEB_SEARCH_DAY_MAX = 20
#: Models with the dynamic-filtering variant; the others (Haiku 5.5 among them) get the basic tool.
_WEB_DYNAMIC_PREFIXES = ("claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-sonnet-5",
                         "claude-sonnet-4-6", "claude-fable", "claude-mythos")


def web_search_tool(model: str, uses: int) -> dict:
    kind = "web_search_20260209" if str(model or "").startswith(_WEB_DYNAMIC_PREFIXES) else "web_search_20250305"
    return {"type": kind, "name": "web_search", "max_uses": max(1, int(uses))}


def _block_get(b, key, default=None):
    return b.get(key, default) if isinstance(b, dict) else getattr(b, key, default)


#: Room for one answer.  The current models think before they answer (adaptive thinking is on by default) and the thinking
#: counts against ``max_tokens``: at 2048 a reply with form markers was cut off after its first marker (2026-11-12).
ANSWER_MAX_TOKENS = 8192


def _effort_kw() -> dict:
    """``SUPPORT_EFFORT`` (low | medium | high) sets the model's effort; unset keeps the model's own default."""
    e = (os.environ.get("SUPPORT_EFFORT") or "").strip().lower()
    return {"extra_body": {"output_config": {"effort": e}}} if e in ("low", "medium", "high") else {}


def anthropic_answer(client, model: str, system: str, messages: list[dict], *, max_tokens: int = ANSWER_MAX_TOKENS,
                     web_search: int = 0) -> dict:
    """One Messages call, with the web_search tool when ``web_search`` > 0: ``{text, searches, sources, tokens_in, tokens_out}``.
    Every text block is joined (a searched answer comes in several, with citations); the searches (queries) and the result URLs are
    returned for the archive.  A paused turn (the server-side loop's own limit) is resumed once."""
    kw = {"tools": [web_search_tool(model, web_search)]} if web_search > 0 else {}
    eff = _effort_kw()
    try:
        resp = _call_provider(lambda: client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=messages, **kw, **eff))
    except Exception as e:                                   # noqa: BLE001
        # web search switched off for the organisation (or the model): answer without it rather than not at all
        if not kw or getattr(e, "status_code", None) not in (400, 403):
            raise
        logger.warning("support: the web_search tool was refused (%s) - answering without it", str(e)[:160])
        kw, web_search = {}, 0
        resp = _call_provider(lambda: client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=messages, **eff))
    blocks = list(_block_get(resp, "content", []) or [])
    if web_search > 0 and _block_get(resp, "stop_reason") == "pause_turn":
        again = messages + [{"role": "assistant", "content": blocks}]
        resp = _call_provider(lambda: client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=again, **kw, **eff))
        blocks += list(_block_get(resp, "content", []) or [])
    if _block_get(resp, "stop_reason") == "max_tokens":
        logger.warning("support: the answer of %s was cut off at max_tokens=%d", model, max_tokens)
    text = "".join(str(_block_get(b, "text", "") or "") for b in blocks if _block_get(b, "type") == "text").strip()
    searches, sources = [], []
    for b in blocks:
        kind = _block_get(b, "type")
        if kind == "server_tool_use" and _block_get(b, "name") == "web_search":
            q = _block_get(b, "input", {}) or {}
            searches.append(str(q.get("query") if isinstance(q, dict) else q)[:200])
        elif kind == "web_search_tool_result":
            content = _block_get(b, "content", [])
            for r in content if isinstance(content, list) else []:      # an error result is an object, not a list
                url = str(_block_get(r, "url", "") or "")
                if url.startswith(("http://", "https://")) and url not in [s["url"] for s in sources]:
                    sources.append({"url": url[:300], "title": str(_block_get(r, "title", "") or "")[:200]})
    usage = _block_get(resp, "usage")
    return {"text": text, "searches": searches, "sources": sources[:12],
            "tokens_in": int(_block_get(usage, "input_tokens", 0) or 0) if usage is not None else 0,
            "tokens_out": int(_block_get(usage, "output_tokens", 0) or 0) if usage is not None else 0}


def provider_answer(messages: list[dict], system: str, *, web_search: int = 0, max_tokens: int = ANSWER_MAX_TOKENS) -> dict:
    """``{text, source, model, searches, sources}`` from the configured provider (relay, Gemini behind its guard, Anthropic);
    ``source == "mock"`` when none is configured.  Raises on a provider failure (the caller answers it)."""
    from motor_ai_sim.regions import relay as _RL
    if _RL.relay_enabled():
        ans = _RL.support_answer(messages, system, max_tokens, web_search=web_search)
        return {"text": ans.get("text") or "", "source": "claude", "model": ans.get("model") or "",
                "searches": ans.get("searches") or [], "sources": ans.get("sources") or []}
    eff = _effective()
    if eff["provider"] == "gemini" and eff["gemini"]["key"]:
        g = eff["gemini"]
        text = _call_provider(lambda: _gemini_reply(messages, g["key"], g["model"], system))
        return {"text": text or "", "source": "gemini", "model": g["model"], "searches": [], "sources": []}
    if eff["provider"] == "anthropic":
        a = eff["anthropic"]
        client = _anthropic_client(a["key"])
        if client is not None:
            out = anthropic_answer(client, a["model"], system, messages, max_tokens=max_tokens, web_search=web_search)
            return {**out, "source": "claude", "model": a["model"]}
    return {"text": "", "source": "mock", "model": "", "searches": [], "sources": []}


def _web_usage_file():
    from pathlib import Path

    from motor_ai_sim import users as U
    return Path(U._USERS_FILE).parent / ".support_web_search_day.json"


def _web_day_max() -> int:
    try:
        return max(0, int(os.environ.get("SUPPORT_WEB_SEARCH_DAY_MAX") or WEB_SEARCH_DAY_MAX))
    except ValueError:
        return WEB_SEARCH_DAY_MAX


def web_search_budget(ident: str, now: Optional[float] = None) -> int:
    """How many web searches this account may run this turn (0: a visitor, the cap is used up, or it is switched off)."""
    import hashlib

    from motor_ai_sim import json_store
    if not ident:
        return 0
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() if now is None else now))
    key = hashlib.sha256(str(ident).strip().lower().encode("utf-8")).hexdigest()
    try:
        doc = json_store.read_json(_web_usage_file(), {})
    except Exception:                                        # noqa: BLE001
        return 0
    used = int(((doc.get("counts") or {}) if isinstance(doc, dict) and doc.get("day") == day else {}).get(key) or 0)
    return max(0, min(WEB_SEARCH_PER_TURN, _web_day_max() - used))


def charge_web_search(ident: str, n: int, now: Optional[float] = None) -> None:
    """Record ``n`` searches an account ran (hash of the address only, today's rows only).  Never raises."""
    import hashlib

    from motor_ai_sim import json_store
    if not ident or n <= 0:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() if now is None else now))
    key = hashlib.sha256(str(ident).strip().lower().encode("utf-8")).hexdigest()

    def _mut(doc):
        rows = doc.get("counts") if isinstance(doc, dict) and doc.get("day") == day else None
        rows = rows if isinstance(rows, dict) else {}
        rows[key] = int(rows.get(key) or 0) + int(n)
        return {"day": day, "counts": rows}
    try:
        json_store.mutate_json(_web_usage_file(), _mut, default={})
    except Exception as e:                                   # noqa: BLE001
        logger.warning("support: the web-search counter is unavailable (%s)", type(e).__name__)


def _sanitize(raw, *, max_turns: int = _MAX_TURNS, max_chars: int = 4000) -> list[dict]:
    """Coerce the client payload into a clean alternating-friendly message list.

    An anonymous caller gets the SHORTER caps (``ANON_MAX_TURNS`` /
    ``ANON_MAX_CHARS``): the history is what a chat costs per call, and a
    visitor's question fits in a paragraph.
    """
    out: list[dict] = []
    for m in (raw or [])[-max_turns:]:
        if not isinstance(m, dict):
            continue
        role, content = m.get("role"), m.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            out.append({"role": role, "content": content[:max_chars]})
    while out and out[0]["role"] != "user":  # the API requires a leading user turn
        out.pop(0)
    return out


# ── The anonymous audience: how much it may ask ──────────────────────────────
#: Per IP, per ``ANON_BURST_WINDOW_S`` — a real visitor asks a handful of
#: questions; eight in ten minutes is more than the owner's own two test runs
#: and far less than a script's.
ANON_BURST_MAX = 8
ANON_BURST_WINDOW_S = 600.0
#: Per IP, per day.
ANON_DAY_MAX = 40
#: And the whole anonymous audience per day — the ceiling on the bill even if
#: the traffic arrives from a thousand addresses.
ANON_GLOBAL_DAY_MAX = 500
#: Per signed-in account outside the staff, per UTC day (``SUPPORT_ACCOUNT_DAY_MAX``).  Far above a working day's questions.
ACCOUNT_DAY_MAX = 100
#: What an anonymous conversation may carry into a provider call.
ANON_MAX_TURNS = 6
ANON_MAX_CHARS = 1000

_DAY_S = 86400.0
#: Env overrides, read per call so a server can retune without a code change.
_CAP_ENV = {
    "burst": "SUPPORT_ANON_BURST_MAX",
    "day": "SUPPORT_ANON_DAY_MAX",
    "global": "SUPPORT_ANON_GLOBAL_DAY_MAX",
    "account_day": "SUPPORT_ACCOUNT_DAY_MAX",
}


def _cap(name: str) -> int:
    default = {"burst": ANON_BURST_MAX, "day": ANON_DAY_MAX,
               "global": ANON_GLOBAL_DAY_MAX, "account_day": ACCOUNT_DAY_MAX}[name]
    raw = os.environ.get(_CAP_ENV[name], "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


#: The address families that can only be a hop of OUR OWN plumbing — the docker
#: bridge (172.16/12), a host-local proxy (127/8), a LAN (10/8, 192.168/16) —
#: and never a visitor arriving from the internet.  Spelled out rather than
#: taken from ``ip.is_private``, which in Python also answers True for the
#: documentation ranges (192.0.2/24, 198.51.100/24, 203.0.113/24) that tests and
#: examples are written in: those must behave like the visitors they stand for.
_INTERNAL_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
    "169.254.0.0/16", "0.0.0.0/32", "::1/128", "fc00::/7", "fe80::/10",
))


def _is_internal(ip: str) -> bool:
    """Is this hop our own plumbing rather than a visitor?"""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(a in n for n in _INTERNAL_NETS if n.version == a.version)


def client_ip(request: Optional[Request]) -> str:
    """The VISITOR's address, read out of the proxy chain in front of us.

    On the server a request crosses TWO nginxes: the host one (TLS, port 443)
    and the container one (``deploy/nginx.conf``, in front of the API).  Both
    use ``$proxy_add_x_forwarded_for``, i.e. each APPENDS the peer it saw, so
    what arrives is

        <whatever the client itself sent>, <the real client>, 172.18.0.x

    — the last entry is the docker bridge and is the same for every visitor on
    earth (seen in the live log on 2026-09-17: ``ip=172.18.0.1`` for a per-IP
    limit, which would have made ONE bucket for the whole internet).  The last
    entry a client can forge is never the last PUBLIC one either, because every
    hop appends after it: dropping the internal tail and taking what remains is
    both correct and unforgeable.  ``X-Real-IP`` is rewritten by the inner nginx
    to that same bridge address, so it is only a fallback for a one-hop
    deployment; last comes the socket peer, which is what a local run without a
    proxy has.
    """
    if request is None:
        return ""
    try:
        headers = request.headers
    except Exception:                                        # pragma: no cover
        return ""
    xff = (headers.get("x-forwarded-for") or "").strip()
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        while hops and _is_internal(hops[-1]):
            hops.pop()
        if hops:
            return hops[-1]
        last = [h.strip() for h in xff.split(",") if h.strip()]
        if last:                       # an all-internal chain: a LAN/dev call
            return last[-1]
    real = (headers.get("x-real-ip") or "").strip()
    if real:
        return real
    client = getattr(request, "client", None)
    return getattr(client, "host", "") or ""


_rl_lock = threading.Lock()
_ip_hits: dict[str, list[float]] = {}
_global_hits: list[float] = []

#: What the visitor reads instead of an answer.  It is still an ANSWER to the
#: question they came with - how do I get in - so it names the way in (free, instant sign-up).
_LIMIT_REPLIES = {
    "ip_burst": (
        "I've answered as many questions as I can from this connection for the "
        "moment — please try again in a few minutes.\n\n"
        "If you're after access: the service is free and sign-up is instant — "
        "use **Sign in** on this page and create an account, or write to "
        "support@aerostator.com."
    ),
    "ip_day": (
        "That's my daily limit for questions from this connection. Please write "
        "to support@aerostator.com — we answer every request personally. "
        "Sign-up on this page is free and instant."
    ),
    "global_day": (
        "The assistant has reached today's limit for visitors. Please write to "
        "support@aerostator.com — we answer every request personally. "
        "Sign-up on this page is free and instant."
    ),
}
_RETRY_AFTER = {"ip_burst": int(ANON_BURST_WINDOW_S), "ip_day": 3600,
                "global_day": 3600}


def reset_limits() -> None:
    """Forget every counter (tests; a fresh process starts here anyway)."""
    with _rl_lock:
        _ip_hits.clear()
        _global_hits.clear()


def _charge_anonymous(ip: str, now: Optional[float] = None) -> Optional[str]:
    """Check AND record one anonymous message, atomically.

    Returns ``None`` when the call may go to the provider, else the key of the
    cap it hit (``ip_burst`` | ``ip_day`` | ``global_day``).  A refused call is
    NOT recorded: the counters measure what was spent, and a refusal spends
    nothing.
    """
    now = time.time() if now is None else now
    key = _counted(ip) or "?"
    with _rl_lock:
        hits = [t for t in _ip_hits.get(key, ()) if now - t < _DAY_S]
        recent = sum(1 for t in hits if now - t < ANON_BURST_WINDOW_S)
        glob = [t for t in _global_hits if now - t < _DAY_S]
        _global_hits[:] = glob
        if recent >= _cap("burst"):
            _ip_hits[key] = hits
            return "ip_burst"
        if len(hits) >= _cap("day"):
            _ip_hits[key] = hits
            return "ip_day"
        if len(glob) >= _cap("global"):
            _ip_hits[key] = hits
            return "global_day"
        hits.append(now)
        _ip_hits[key] = hits
        _global_hits.append(now)
        if len(_ip_hits) > 5000:                             # pragma: no cover
            for k, v in list(_ip_hits.items()):
                if not v or now - v[-1] > _DAY_S:
                    _ip_hits.pop(k, None)
        return None


#: What an account reads over its daily cap, in the language it works in.
_ACCOUNT_LIMIT_REPLIES = {
    "en": ("You have used today's questions to the assistant for your account. They come back at midnight UTC. "
           "If it can't wait, write to support@aerostator.com — we answer every request personally."),
    "zh-CN": ("您的账户今天向助手提问的次数已用完，将在 UTC 午夜恢复。"
              "如有急事，请发邮件至 support@aerostator.com，我们会亲自回复每一个请求。"),
}


def _account_usage_file():
    from pathlib import Path

    from motor_ai_sim import users as U
    return Path(U._USERS_FILE).parent / ".support_account_day.json"


def _charge_account(ident: str, now: Optional[float] = None) -> bool:
    """Check AND record one message of a signed-in account, atomically: ``False`` when it is over today's cap (a refusal is not
    recorded)."""
    return charge_day(ident, "", _cap("account_day"), 1, now)


def charge_day(ident: str, what: str, cap: int, times: int = 1, now: Optional[float] = None) -> bool:
    """``times`` more of ``what`` ("" = messages) for one account today, when that stays within ``cap``.  Only a hash of the address is
    stored and only today's rows are kept.  A store that cannot be read or written never blocks the chat."""
    import hashlib

    from motor_ai_sim import json_store
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() if now is None else now))
    key = hashlib.sha256((str(ident).strip().lower() + (" " + what if what else "")).encode("utf-8")).hexdigest()
    allowed = {"ok": False}

    def _mut(doc):
        rows = doc.get("counts") if isinstance(doc, dict) and doc.get("day") == day else None
        rows = rows if isinstance(rows, dict) else {}
        n = int(rows.get(key) or 0)
        if n + times <= cap:
            rows[key] = n + times
            allowed["ok"] = True
        return {"day": day, "counts": rows}
    try:
        json_store.mutate_json(_account_usage_file(), _mut, default={})
    except Exception as e:                                   # noqa: BLE001
        logger.warning("support: the per-account counter is unavailable (%s) - the message goes through", type(e).__name__)
        return True
    return allowed["ok"]


def _account_limit_reply(request: Optional[Request], ident: str, context) -> str:
    from motor_ai_sim import link_pages as LP
    from motor_ai_sim import users as U
    wanted = context.get("lang") if isinstance(context, dict) else ""
    lang = LP.pick_lang(query=str(wanted or ""), stored=str((U.get_user(ident) or {}).get("lang") or ""),
                        accept_language=(request.headers.get("accept-language", "") if request else ""), email=ident)
    return _ACCOUNT_LIMIT_REPLIES[lang]


def _seconds_to_utc_midnight(now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    return max(1, int(_DAY_S - now % _DAY_S))


def _caller_role(authorization: Optional[str]) -> str:
    """The caller's role - 'anon' | 'user' | 'admin'.  `caller_identity` is the ONE
    definition of who is calling in this backend, role 'anon' its answer for
    "nobody presented any" — which also keeps the local/unconfigured workstation
    (where the developer IS the admin) out of the limiter, exactly as it is out
    of every other gate."""
    try:
        from motor_ai_sim.auth import caller_identity
        return str(caller_identity(authorization).get("role") or "anon")
    except Exception:                                        # pragma: no cover
        return "anon"


def _is_anonymous(authorization: Optional[str]) -> bool:
    """No credentials at all?  (see `_caller_role`)"""
    return _caller_role(authorization) == "anon"


def _window_block(ui: Any, lang: Any) -> str:
    """The "user is here" part for a caller with no session snapshot (a visitor: the tab ids only)."""
    from motor_ai_sim.help_context import render_window
    return render_window(ui, lang=str(lang or "en")) if isinstance(ui, dict) and ui else ""


def _feedback_help_block(lang: Any) -> str:
    """Fixed, role-neutral Help & feedback guidance for every ordinary help chat."""
    from pathlib import Path

    language = "zh-CN" if str(lang or "").lower().replace("_", "-").startswith("zh") else "en"
    path = Path(__file__).resolve().parents[1] / "help_docs" / f"help.feedback.{language}.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return "\n\n### Help & feedback guidance\n" + text if text else ""


def _project_help_block(lang: Any) -> str:
    """Project guidance is attached only after the project route authorizes membership."""
    from pathlib import Path

    language = "zh-CN" if str(lang or "").lower().replace("_", "-").startswith("zh") else "en"
    path = Path(__file__).resolve().parents[1] / "help_docs" / f"development.{language}.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return "\n\n### Project help for this authorized project\n" + text if text else ""


def _normal_project_help(request: Any, place: Any, *, anon: bool, lang: Any) -> str:
    """Authorize a separate ordinary-project locator; never invoke spec mode."""
    if anon or not isinstance(place, dict):
        return ""
    project_place = place.get("project")
    raw_id = project_place.get("project_id") if isinstance(project_place, dict) else None
    if not isinstance(raw_id, str) or not 0 < len(raw_id) <= 120 or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", raw_id.lower()):
        return ""
    try:
        from motor_ai_sim.development import access as DA
        DA.require_project(request, raw_id.lower())
        return _project_help_block(lang)
    except Exception as exc:  # authorization, lookup, and storage failures fail closed
        logger.info("support: project help omitted (%s)", type(exc).__name__)
        return ""


def build_system_prompt(role: str, *, anon: bool, context: Optional[dict] = None,
                        authorization: Optional[str] = None, spec: bool = False,
                        request: Any = None) -> str:
    """Everything the model is told for one call.

    * a visitor: the customer prompt + the visitor note + the
      "Published motors" block for a brand-new account, and nothing about a
      session - a visitor has none;
    * a signed-in caller: the prompt FOR THEIR ROLE (an admin's custom prompt, if
      any, replaces it for everyone) + the ticket protocol + the "Published
      motors" block for THAT caller's access (``authorization`` is their header) +
      the hidden session context, which the server has already sanitised.

    A customer's or visitor's prompt always carries ``NO_PRICE_RULE``, also under an admin's custom prompt.
    """
    if anon:
        block = support_catalog.published_motors_block(None, visitor=True)
        sp = _effective_prompt("anon")
        return (sp + VISITOR_NOTE + ("" if NO_PRICE_RULE in sp else "\n" + NO_PRICE_RULE) + ("\n\n" + block if block else "")
                + "\n\n" + DATA_RULES + "\n\n" + CREATE_SPEC_PROTOCOL + "\n" + VISITOR_CREATE_NOTE
                + _feedback_help_block((context or {}).get("lang"))
                + _window_block((context or {}).get("ui_context"), (context or {}).get("lang")))
    sp = _effective_prompt(role)
    if NO_PRICE_RULE not in sp and str(role or "").lower() not in FULL_UI_ROLES:
        sp += "\n\n" + NO_PRICE_RULE
    if "TICKET_DRAFT" not in sp:
        sp += "\n\n" + TICKET_PROTOCOL
    block = support_catalog.published_motors_block(authorization)
    if block:
        sp += "\n\n" + block
    if not spec:                                 # spec mode adds the data rules and the spec section itself (spec_assistant.turn)
        sp += "\n\n" + DATA_RULES + "\n\n" + CREATE_SPEC_PROTOCOL
        sp += _feedback_help_block((context or {}).get("lang"))
        safe_context = support_context.sanitize_context(context or {}, role)
        if safe_context.get("ui_context", {}).get("tab") == "orders" and request is not None:
            from motor_ai_sim.production import help_agent as HA
            sp += HA.menu_block_for(request, lang=str(safe_context.get("lang") or "en"))
    return sp + support_context.render_for_model(context or {}, role=role, window=not spec)


#: A visitor has no account to create a project in: the server keeps the values and shows a sign-up button that carries them.
VISITOR_CREATE_NOTE = ("- This caller has NO account yet: [[CREATE_SPEC]] does not create a project for them; the server keeps the "
                       "values and shows a button that goes through the free sign-up and then opens the specification with them. "
                       "Say that in one sentence.")


_UNAVAILABLE_REPLY = {
    "en": "The assistant is not available right now. Please write to support@aerostator.com and we will answer you there.",
    "zh-CN": "助手暂时无法使用。请发送邮件至 support@aerostator.com，我们会通过邮件回复您。",
}


def _mock_reply(messages: list[dict], lang: Any = "") -> str:
    """The answer when no provider is switched on: one friendly line in the language of the screen (else of the question)."""
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    zh = str(lang).lower().startswith("zh") if lang else any("\u4e00" <= c <= "\u9fff" for c in last)
    return _UNAVAILABLE_REPLY["zh-CN" if zh else "en"]


def _ui_lang(body: dict) -> Any:
    ctx = body.get("context")
    return body.get("lang") or (ctx.get("lang") if isinstance(ctx, dict) else "")


def _visitor_turn(messages: list[dict]) -> str:
    """The question this call is answering (the last user message)."""
    return next((m["content"] for m in reversed(messages)
                 if m.get("role") == "user"), "")


def _deliver(reply: str, source: str, *, anon: bool, messages: list[dict],
             ip: str = "", ua: str = "", model: str = "", limit: str = "",
             **extra) -> dict:
    """The ONE exit of the chat route for a caller who asked something.

    A ticket-draft marker never reaches the reader: it is parsed and STRIPPED for
    everybody, and handed back as ``ticketDraft`` only to a SIGNED-IN caller (the
    widget shows it as a card the user confirms; nothing is filed here).  A
    visitor has no account to file under, so for them a draft is dropped.

    For a SIGNED-IN caller the rest is a pass-through: their chat is theirs, it
    is not logged here, and no access-request marker is looked for (the note that
    defines one is only appended to a visitor's prompt).

    For a VISITOR it does the three things the owner asked for: strip and file
    the access-request marker, push it, and write the turn to the day's log.
    None of it may fail the reply — everything below either swallows its own
    errors (`support_store`, `notify`) or is wrapped here.
    """
    reply, draft = parse_ticket_draft(reply)
    out: dict = {"reply": reply, "source": source}
    if model:
        out["model"] = model
    if limit:
        out["limit"] = limit
    out.update(extra)
    if not anon:
        if draft is not None:
            out["ticketDraft"] = draft
        elif not reply.strip():
            out["reply"] = "(no reply)"
        return out
    if not reply.strip():
        reply = "(no reply)"
        out["reply"] = reply

    filed = None
    try:
        clean, req = parse_access_request(reply)
        if req is not None:
            from motor_ai_sim import notify, support_store
            transcript = [{"role": m.get("role"), "content": m.get("content")}
                          for m in messages]
            transcript.append({"role": "assistant", "content": clean})
            filed = support_store.file_access_request(
                email=req["email"], name=req["name"], company=req["company"],
                note=req["note"], transcript=transcript, ip=ip, user_agent=ua)
            if filed is not None:
                notify.access_request(filed)
        if not clean.strip():
            # The marker WAS the whole message.  Never hand back an empty bubble.
            clean = ACCESS_CONFIRMATION if req is not None else reply
        out["reply"] = clean
    except Exception as e:                                   # noqa: BLE001
        logger.warning("support: access-request handling failed (%s: %s) — the "
                       "visitor still gets their answer", type(e).__name__, e)

    try:
        from motor_ai_sim import notify, support_store
        support_store.log_visitor_turn(
            ip=ip, user_agent=ua, messages=messages,
            user_message=_visitor_turn(messages), reply=out["reply"],
            source=source, model=model, limit=limit)
        notify.maybe_daily_digest()
    except Exception:                                        # noqa: BLE001
        pass
    return out


def _archive_turn(body: dict, authorization: Optional[str], anon: bool, messages: list, out: dict) -> None:
    """Keep the turn for service analysis (owner 2026-11-11): the visitor's text and our reply, the page name, the model and any
    error - never the system prompt or the hidden context.  A visitor is keyed by the random session id their browser made up,
    never by the IP.  ONE assistant: ``assistant="assistant"`` with ``context="help"`` here (the spec mode logs ``"spec"``).
    Never raises."""
    try:
        from motor_ai_sim import assistant_archive as AR
        acct = ""
        if not anon:
            from motor_ai_sim.auth import caller_identity
            acct = str(caller_identity(authorization).get("id") or "").lower()
        raw_ctx = body.get("context") if isinstance(body.get("context"), dict) else {}
        page = str(raw_ctx.get("tab") or raw_ctx.get("tabLabel") or "")
        AR.log_turn(assistant="assistant", context="help",
                    conv_id=AR.conv_key("assistant", AR.valid_sid(body.get("sid")) or acct or "nosid"),
                    account=acct, page=page, user_text=_visitor_turn(messages), reply=out.get("reply", ""),
                    model=out.get("model", ""), source=out.get("source", ""),
                    error=out.get("detail", "") or ("error" if out.get("source") == "error" else ""),
                    applied=out.get("applied"), proposed=out.get("proposals"), searches=out.get("searches"),
                    sources=out.get("sources"), project_id=str((out.get("project") or {}).get("id") or ""))
    except Exception:                                        # noqa: BLE001
        pass


_CREATED = {
    "en": "I created the project «{title}» and filled {n} fields of its specification: {fields}. The Specification is open now; "
          "every value shows its basis and can be undone.",
    "zh-CN": "我已创建项目「{title}」，并填写了规格书的 {n} 个字段：{fields}。规格书现已打开，每个值都标明了依据，并可撤销。",
}
_HANDOFF_LINES = {
    "agreement_required": {"en": "Before the project starts, the Platform Agreement needs your acceptance - I am opening it now.",
                           "zh-CN": "项目开始前需要您接受平台协议，我现在为您打开。"},
    "sign_up": {"en": "Sign up (free) with the button below and the specification opens with these values.",
                "zh-CN": "请通过下方按钮免费注册，注册后规格书会带着这些数值打开。"},
    "failed": {"en": "I could not create the project just now; the values are kept for two hours - press the button below to try again.",
               "zh-CN": "暂时无法创建项目；这些数值会保留两小时，请按下方按钮重试。"},
}


def _lang2(lang: Any) -> str:
    return "zh-CN" if str(lang or "").lower().startswith("zh") else "en"


def _marker_values(found: list[dict]) -> list[dict]:
    """The model's SPEC_PROPOSAL markers of a help-chat reply as hand-off values (validated when they are applied)."""
    import re as _re
    out = []
    for f in found:
        fid = str(f.get("field") or "").strip().strip("\"'")
        if not fid:
            continue
        basis = str(f.get("basis") or "assumed").strip().lower()
        nky = str(f.get("status") or "").strip().lower().replace(" ", "_") in ("not_known_yet", "unknown")
        reason = " ".join(str(f.get("reason") or "").split())
        out.append({"field": fid, "value": f.get("value"), "reason": reason, "basis": basis if basis in ("stated", "derived", "assumed")
                    else "assumed", "answer_status": "not_known_yet" if nky else "filled",
                    "sources": _re.findall(r"https?://[^\s)\]\"'<>,;]+", reason)})
    return out


def _handoff(found: list[dict], est: Optional[dict], messages: list[dict], reply: str, *, anon: bool, request: Request,
             lang: str) -> tuple[dict, str]:
    """[[CREATE_SPEC]] in a help-chat reply: keep the values; for a signed-in user create the project at once.  -> (fields for the
    answer, one server line for the reply)."""
    from fastapi import HTTPException

    from motor_ai_sim import assistant_estimate as E, assistant_handoff as HO
    values = E.spec_values(est, lang)
    have = {v["field"] for v in values}
    values += [v for v in _marker_values(found) if v["field"] not in have]       # the catalogue's numbers win over the model's
    conv = [{"role": m["role"], "text": m["content"]} for m in messages] + [{"role": "assistant", "text": reply}]
    zh = "/zh-cn" if lang == "zh-CN" else ""
    if anon:
        token = HO.put(values, conv, account="", lang=lang)
        return ({"handoff": {"token": token, "status": "sign_up", "path": f"{zh}/projects?new=spec&handoff={token}", "values": len(values)}},
                _HANDOFF_LINES["sign_up"][lang])
    from motor_ai_sim.development import access as DA
    user = DA.require_signed_in(request)
    token = HO.put(values, conv, account=str(user.get("email") or ""), lang=lang)
    try:
        made = HO.create_for(user, token)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if exc.status_code == 428:
            return {"handoff": {"token": token, "status": "agreement_required"}}, _HANDOFF_LINES["agreement_required"][lang]
        msg = str(detail.get("message") or exc.detail or "")
        return {"handoff": {"token": token, "status": "failed", "message": msg[:300]}}, (msg or _HANDOFF_LINES["failed"][lang])
    except Exception as exc:                                  # noqa: BLE001 - the reply still goes out
        logger.warning("support: hand-off create failed (%s: %s)", type(exc).__name__, str(exc)[:160])
        return {"handoff": {"token": token, "status": "failed"}}, _HANDOFF_LINES["failed"][lang]
    from motor_ai_sim.development import spec_assistant as A
    names = "; ".join(A._label(made["project"]["id"], p["field_id"], lang) for p in made["applied"]) or "-"
    line = _CREATED[lang].format(title=made["project"]["title"], n=len(made["applied"]), fields=names)
    return {"project": made["project"], "applied": made["applied"], "proposals": made["open"], "openSpec": True}, line


def _spec_chat(request: Request, body: dict, authorization: Optional[str], role: str, project_id: str) -> Optional[dict]:
    """The chat inside a project's Specification: the spec mode of the ONE assistant (``spec_assistant.turn``).  ``None`` when the
    caller may not use it there (the help mode answers then)."""
    from fastapi import HTTPException

    from motor_ai_sim.development import access as DA, spec_assistant as A, spec_assistant_routes as SR
    try:
        user, project, _ = DA.require_project(request, project_id)
    except HTTPException:
        return None
    if not A.may_use(user, project):
        return None
    can_apply = DA.can_edit_spec(user, project)
    ctx = support_context.sanitize_context(body.get("context"), role)
    base = build_system_prompt(role, anon=False, context=ctx, authorization=authorization, spec=True)
    base += _project_help_block(_ui_lang(body)) + _feedback_help_block(_ui_lang(body))
    ident = str(user.get("email") or "").lower()
    web = web_search_budget(ident)
    out = A.turn(project_id, project, user, body.get("messages"), _ui_lang(body), can_apply=can_apply,
                 fill=can_apply and body.get("fill") is not False, base_prompt=base, web_search=web)
    charge_web_search(ident, len(out.get("searches") or []))
    reply, draft = parse_ticket_draft(out.get("reply") or "")
    out["reply"] = reply or out.get("reply") or ""
    if draft is not None:
        out["ticketDraft"] = draft
    out.update(mode="spec", projectId=project_id, can_apply=can_apply)
    SR._remember(project_id, user, body.get("messages"), out)
    return out


@router.post("/chat")
async def chat_answer(request: Request, body: dict = Body(default={}),
                      authorization: Optional[str] = Header(default=None)):
    return await in_waiting_thread(chat, request, body, authorization)


def chat(request: Request, body: dict, authorization: Optional[str] = None):
    role = _caller_role(authorization)
    anon = role == "anon"
    messages = _sanitize(
        body.get("messages"),
        max_turns=ANON_MAX_TURNS if anon else _MAX_TURNS,
        max_chars=ANON_MAX_CHARS if anon else 4000,
    )
    place = body.get("place") if isinstance(body.get("place"), dict) else {}
    project_id = str(place.get("project_id") or "").strip().lower()
    if not messages and not (project_id and not anon):
        return {"reply": "Hi! How can I help you with the motor simulator?", "source": "mock"}

    ua = ""
    try:
        ua = (request.headers.get("user-agent") or "") if request else ""
    except Exception:                                        # pragma: no cover
        ua = ""
    ip = client_ip(request) if anon else ""
    def deliver(reply, source, **kw):
        out = _deliver(reply, source, anon=anon, messages=messages, ip=ip, ua=ua, **kw)
        _archive_turn(body, authorization, anon, messages, out)
        return out

    # The limiters sit in front of the provider call and nowhere else: they must
    # bound what is SPENT, and a refusal never reaches the provider.
    from motor_ai_sim import platform_agreement as _PA
    ident = ""
    if not anon:
        from motor_ai_sim.auth import caller_identity
        ident = str(caller_identity(authorization).get("id") or "")
    if not anon and not _PA.is_staff(role):
        if ident and not _charge_account(ident):
            logger.warning("support: signed-in chat REFUSED (account_day)")
            return JSONResponse(
                status_code=429,
                content=deliver(_account_limit_reply(request, ident, body.get("context")), "rate_limited", limit="account_day"),
                headers={"Retry-After": str(_seconds_to_utc_midnight())},
            )
    if anon:
        hit = _charge_anonymous(ip)
        if hit is not None:
            logger.warning("support: anonymous chat REFUSED (%s) ip=%s ua=%r",
                           hit, ip or "?", ua)
            # Logged like any other turn — "forty questions and then a wall" is
            # something the team must be able to see in the visitor log.
            return JSONResponse(
                status_code=429,
                content=deliver(_LIMIT_REPLIES[hit], "rate_limited", limit=hit),
                headers={"Retry-After": str(_RETRY_AFTER[hit])},
            )

    # ONE assistant: inside a project's Specification the spec mode answers (fill mode, markers, Undo, submit on confirmation)
    if project_id and not anon:
        spec_out = _spec_chat(request, body, authorization, role, project_id)
        if spec_out is not None:
            return spec_out
        if not messages:
            return {"reply": "Hi! How can I help you with the motor simulator?", "source": "mock"}

    eff = _effective()
    provider = eff["provider"]
    ui_lang = _ui_lang(body)
    lang = _lang2(ui_lang)
    from motor_ai_sim.regions import relay as _RL
    relayed = _RL.relay_enabled()
    if provider == "none" and not relayed:
        return deliver(_mock_reply(messages, ui_lang), "mock")

    from motor_ai_sim import assistant_estimate as E, assistant_ops as OPS
    from motor_ai_sim.development import spec_assistant as A
    est = None
    try:
        est = E.estimate(m["content"] for m in messages if m["role"] == "user")
    except Exception as exc:                                  # noqa: BLE001 - no estimate is not a failed answer
        logger.warning("support: propeller estimate failed (%s: %s)", type(exc).__name__, str(exc)[:160])
    web = 0 if anon else web_search_budget(ident)
    # a visitor keeps the tab ids of the window only (no session snapshot); a signed-in caller's ui_context is checked against the role
    raw_ctx = body.get("context") if isinstance(body.get("context"), dict) else {}
    ctx = (support_context.sanitize_context({k: raw_ctx[k] for k in ("ui_context", "lang") if k in raw_ctx}, "anon") if anon
           else support_context.sanitize_context(raw_ctx, role))
    sp = build_system_prompt(role, anon=anon, context=ctx, authorization=authorization, request=request)
    # A separate locator for ordinary project-page help. Never treat it as the
    # specification-mode project_id; independently authorize before loading
    # even static project guidance.
    sp += _normal_project_help(request, place, anon=anon, lang=lang)
    if not anon:                                             # inside a production: orders help + the asker's server-checked rights (names never forwarded)
        pp = place.get("production") if isinstance(place.get("production"), dict) else {}
        if isinstance(pp.get("die"), str) and isinstance(pp.get("config"), str):
            from motor_ai_sim.production import help_agent as _HA
            sp += _HA.block_for(request, pp["die"][:120], pp["config"][:120], lang)
        from motor_ai_sim.production import assistant_orders as _AO       # the operations of the table open to this person here (owner 2026-12-25)
        block = _AO.prompt(request, pp, place.get("project"))
        sp += "\n\n" + block if block else ""
    sp += "\n\n" + web_search_note(web) + ("\n\n" + E.render_for_model(est) if est else "")
    asked = [m["content"] for m in messages if m.get("role") == "user"]
    sp += "\n\n" + OPS.answer_language(asked, lang)            # last: nothing in another language stands after it
    try:
        ans = provider_answer(messages, sp, web_search=web)
    except Exception as e:
        msg = str(e)
        rate_limited = "429" in msg or "quota" in msg.lower() or "RESOURCE_EXHAUSTED" in msg
        logger.warning("support: provider call failed (%s: %s)%s",
                       type(e).__name__, msg[:160],
                       " [anonymous]" if anon else "")
        # There is no model to draft a ticket right now, so everybody gets the
        # address; a visitor's is also the way in.
        where = ("write to support@aerostator.com — we answer every request "
                 "personally"
                 if anon else
                 "write to support@aerostator.com")
        return deliver(
            (f"The assistant is busy right now (usage limit reached). Please try "
             f"again in a minute — or {where}."
             if rate_limited else
             f"Sorry — I couldn't answer just now. Please try again, or {where}."),
            "error", **({"detail": msg[:200]} if not anon and _PA.is_staff(role) else {}))    # the provider's own words: for our people
    if ans.get("source") == "mock":
        return deliver(_mock_reply(messages, ui_lang), "mock")
    charge_web_search(ident, len(ans.get("searches") or []))
    text, flags = A.take_flags(ans.get("text") or "")
    text, found = A.parse_proposals(text)
    text, named = OPS.parse(text)                            # always cut out; only a signed-in person gets a card
    extra: dict = {}
    if named and not anon:
        from motor_ai_sim.production import assistant_orders as _AO
        try:
            extra["operation"] = _AO.answer(request, place.get("production"), named[0]["name"], named[0]["input"], str(body.get("sid") or ""), place.get("project"))
        except Exception as exc:                             # noqa: BLE001 - the reply still goes out, with a card that says it did not work
            logger.warning("support: operation %s failed (%s: %s)", named[0]["name"][:60], type(exc).__name__, str(exc)[:160])
            extra["operation"] = {"name": named[0]["name"][:60], "kind": "refused", "reason": "failed"}
        # the model wrote its sentence before the answer: beside a refusal it must not read as done; and it stands in the language of the question
        spoken = OPS.spoken(asked, lang)
        if not text or extra["operation"].get("kind") == "refused" or (OPS.script(text) or spoken) != spoken:
            text = OPS.BELOW[spoken]
    if ans.get("searches"):
        extra.update(searches=ans["searches"], sources=ans.get("sources") or [])
    if flags.get("create"):
        try:
            more, line = _handoff(found, est, messages, text, anon=anon, request=request, lang=lang)
            extra.update(more)
            text = f"{text}\n\n{line}".strip() if line else text
        except Exception as exc:                              # noqa: BLE001 - the reply still goes out
            logger.warning("support: hand-off failed (%s: %s)", type(exc).__name__, str(exc)[:160])
    out = deliver(text or "(no reply)", ans.get("source") or "claude", model=ans.get("model") or "", **extra)
    if not anon and ident and out.get("source") not in ("rate_limited", "mock", "error"):
        try:
            from motor_ai_sim.development import spec_assistant_history as H
            last = _visitor_turn(messages)
            H.append_general(ident, ([{"role": "user", "text": last}] if last else []) + [{"role": "assistant", "text": out["reply"]}])
        except Exception:                                    # noqa: BLE001 - the history is a convenience
            pass
    return out


@router.get("/history")
def chat_history(request: Request):
    """The signed-in user's kept help conversation (outside a project's Specification)."""
    from motor_ai_sim.development import access as DA, spec_assistant_history as H
    user = DA.require_signed_in(request)
    return {"messages": H.load_general(str(user.get("email") or ""))}


@router.delete("/history")
def chat_history_clear(request: Request):
    """Clear the user's own view of the help conversation (the service archive keeps it, see ``assistant_archive``)."""
    from motor_ai_sim.development import access as DA, spec_assistant_history as H
    user = DA.require_signed_in(request)
    H.clear_general(str(user.get("email") or ""))
    return {"messages": []}


@router.post("/handoff/{token}/create")
def handoff_create(request: Request, token: str):
    """Create the project from a kept hand-off as the signed-in caller (after the Platform Agreement, or after a visitor signed up
    with the hand-off link).  The create path's 428 / 429 pass through, so the app's agreement dialog repeats this call."""
    from fastapi import HTTPException

    from motor_ai_sim import assistant_handoff as HO
    from motor_ai_sim.development import access as DA
    user = DA.require_signed_in(request)
    try:
        made = HO.create_for(user, token)
    except HO.HandoffError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    try:
        from motor_ai_sim import assistant_archive as AR
        email = str(user.get("email") or "").lower()
        AR.log_event(assistant="assistant", event="handoff_create", conv_id=AR.conv_key("assistant", email), account=email,
                     project_id=made["project"]["id"])
    except Exception:                                        # noqa: BLE001
        pass
    return {**made, "openSpec": True}


# -- user tickets (bug / feature / question / account) -----------------------
# Self-hosted (ticket_store); the owner is ALWAYS the verified caller.

def _ticket_caller(authorization: Optional[str]) -> str:
    from fastapi import HTTPException
    from motor_ai_sim.auth import resolve_user
    user = resolve_user(authorization)
    email = str((user or {}).get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=401, detail="sign in to use tickets")
    return email


@router.post("/tickets")
def create_ticket(body: dict = Body(default={}),
                  authorization: Optional[str] = Header(default=None)):
    """File a ticket as the signed-in caller (identity never read from the body).

    Called by the widget when the user presses Send on the assistant's draft (the
    user may have edited it).  ``conversation`` and ``context`` ride along: the
    chat that led to the ticket and the session snapshot, both sanitised here
    (credential-shaped strings scrubbed, bounded), plus the facts only the
    server knows - the caller's role and the deployed build."""
    from fastapi import HTTPException
    from motor_ai_sim import ticket_store as T
    email = _ticket_caller(authorization)
    body = body if isinstance(body, dict) else {}
    ctx = support_context.sanitize_context(body.get("context"), _caller_role(authorization))
    ctx["server"] = support_context.server_facts(_caller_role(authorization))
    try:
        t = T.create(email, body.get("type"), body.get("title"),
                     body.get("description"),
                     conversation=support_context.sanitize_conversation(body.get("conversation")),
                     context=ctx)
    except T.TicketError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    return {"ok": True, "ticket": t}


@router.get("/tickets")
def my_tickets(authorization: Optional[str] = Header(default=None)):
    """The caller's own tickets, newest first."""
    from motor_ai_sim import ticket_store as T
    rows = T.list_for(_ticket_caller(authorization))
    return {"count": len(rows), "tickets": rows}
