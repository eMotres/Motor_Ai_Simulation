"""Firebase ID-token verification + role gating for expensive endpoints.

Stateless and credential-free: a Firebase ID token is an RS256-signed JWT.
We verify its signature against Google's public x509 certs (cached, public —
no service account needed), then check audience == project, issuer, expiry.
This runs fine on Cloud Run with zero secrets.

Gating is OFF unless the env var AUTH_ENFORCE is truthy, so local development
is completely unaffected (every endpoint stays open). In production we set
AUTH_ENFORCE=1 and ADMIN_EMAILS=<owner emails>; those accounts get the admin
role, everyone else is 'user'. There are only two roles — user and admin —
no per-account plans or billing tiers.

Only a small allowlist of genuinely expensive endpoints is gated (live FEM,
optimization, CAD generation). Catalog / presets / geometry / analytical
preview stay free for everyone.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.request
from typing import Optional

logger = logging.getLogger(__name__)

from motor_ai_sim import client_ip as _client_ip
from motor_ai_sim.safe_paths import request_path
from fastapi import Header, HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

# Lazy/defensive import: if pyjwt+cryptography are absent the module still loads;
# verification then raises and (when enforcing) the gate fails closed.
try:
    import jwt
    from cryptography.x509 import load_pem_x509_certificate
    _HAS_JWT = True
except Exception:  # pragma: no cover
    _HAS_JWT = False

PROJECT_ID = os.environ.get("FIREBASE_PROJECT_ID", "aerostator-core-simulation")
_CERT_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)
_ISSUER = f"https://securetoken.google.com/{PROJECT_ID}"

AUTH_ENFORCE = os.environ.get("AUTH_ENFORCE", "0").strip().lower() in (
    "1", "true", "yes", "on",
)
_ADMIN_EMAILS = {
    e.strip().lower()
    for e in os.environ.get("ADMIN_EMAILS", "").split(",")
    if e.strip()
}

# Optional static token for headless read-only automation (the nightly tickets
# agent). When set, a `Bearer <ADMIN_API_TOKEN>` header authenticates admin READ
# endpoints without a Firebase session. NEVER honour it on mutating endpoints.
ADMIN_API_TOKEN = os.environ.get("ADMIN_API_TOKEN", "").strip()

#: "engineer" (owner 2026-10-14) sits between: every route a "user" may call, plus the per-workspace ones in
#: ``_ENGINEER_WORKSPACE_GATES`` below; never an "admin" route.
_ROLE_RANK = {"anon": -1, "user": 0, "oem": 1, "engineer": 2, "admin": 3}

# ── PUBLIC_EXHIBIT — is there an anonymous audience at all? ──────────────────
#
# Until 2026-09-16 an anonymous caller on the public server could read
# /api/family/tree (the "public exhibit": the dies carrying a passport card),
# their full geometry and duty payloads, and could BUILD THE REPORT
# (/api/family/report/...).  That was a deliberate marketing rule written when
# the app only ever ran on the owner's workstation (motor_access.MODE_ANONYMOUS)
# — and it is the wrong rule for an internet-facing host, where the standing
# requirement is that a new visitor sees NOTHING until an account is granted it.
#
# `PUBLIC_EXHIBIT=1` (the DEFAULT) is that old behaviour, byte for byte: this
# workstation and every test that does not set the variable are unaffected.
# `PUBLIC_EXHIBIT=0` closes it: a caller with no valid credentials gets 401 on
# every /api route except the three below, whatever AUTH_ENFORCE says — the two
# switches answer different questions ("which tier may run this?" vs "is anyone
# allowed in without signing in?") and closing the door must not depend on the
# tier table being enforced.
#
# Read PER CALL (not bound at import) so the server can flip it with a restart
# of the process only, and so a test can monkeypatch the environment.
_ENV_PUBLIC_EXHIBIT = "PUBLIC_EXHIBIT"


def public_exhibit() -> bool:
    """Is the anonymous public exhibit open?  Default: yes (today's behaviour)."""
    return os.environ.get(_ENV_PUBLIC_EXHIBIT, "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


#: The ONLY /api paths an anonymous caller may reach with the exhibit closed.
#: /api/health is the container's liveness probe; /api/me must answer (with the
#: anonymous shape) or the SPA cannot tell "not signed in" from "server down"
#: and never renders its login screen; /api/version is the header badge and the
#: frontend/backend skew check, which run BEFORE sign-in — it returns the app
#: version, a git sha and a build timestamp, and nothing about a machine.
#:
#: Every other pre-sign-in request the SPA makes (geometry, geometry/schema,
#: config, materials, parts, mesh/config, winding/config, sweep/config, modules,
#: family/tree, family/context, my_motors …) DOES describe a machine or the
#: catalog, so it stays closed and the page renders without it (2026-09-16: the
#: landing was checked against the live network log, not against a guess).
#:
#: 2026-09-17 adds ONE more: POST /api/support/chat, the "Help & feedback" chat
#: the landing page already renders for a signed-out visitor.  It was tier
#: "free" (and therefore 401 at the door), so the one question a visitor
#: actually has — "how do I get access?" — got "Sorry — I couldn't answer just
#: now".  It is the only open route that COSTS money per call, so it is also the
#: only one with a rate limit: routes/support.py caps an anonymous caller per IP
#: (burst + daily) and the anonymous audience as a whole per day, and answers a
#: canned notice instead of calling the provider once a cap is hit.  It
#: describes the product, never a machine: the visitor prompt forbids catalog
#: contents and customer designs, and the route hands the model no app state.
_ANON_OK_PATHS = frozenset({"/api/health", "/api/me", "/api/version", "/api/notice",
                            "/api/support/chat",
                            # the legal texts are public (the sign-up box links to them); /api/legal/status and /accept need a session
                            "/api/legal/terms", "/api/legal/privacy", "/api/legal/platform-agreement", "/api/legal/schedules",
                            "/api/legal/countries",
                            # the landing page's motor preview: allow-listed datasheet numbers of the public
                            # motors, cached 5 min and rate-limited per IP (routes/public_motors.py)
                            "/api/public/motors",
                            # node agents: own per-node bearer, checked in the route
                            "/api/admin/nodes/metrics",
                            # two regions: this server's region and public base URLs (routes/regions.py; nothing personal)
                            "/api/region"})
#: …plus the sign-in endpoints themselves: the password login, the Google GIS
#: token exchange, and logout (which must work for a token we are rejecting).
#: NOT the rest of routes/auth_local.py — /api/auth/users, /api/auth/sessions and
#: /api/auth/password are admin/account surface and keep their own require_admin.
_ANON_OK_PREFIXES = ("/api/auth/login", "/api/auth/google", "/api/auth/logout",
                     "/api/auth/register", "/api/auth/verify",
                     "/api/auth/reset", "/api/auth/methods",
                     # two regions: the sign-in hand-off ticket from the other region's server IS the credential
                     # (regions/handoff.py, routes/auth_local.py)
                     "/api/auth/region-handoff",
                     # the links in the account mails: small server-rendered pages, no JavaScript needed (routes/auth_local.py)
                     "/api/auth/link",
                     # the data-export ZIP: the signed single-use token in the
                     # query IS the credential (routes/account_data.py)
                     "/api/account/export/download",
                     # one-click unsubscribe of mails sent before the newsletter was
                     # retired (mail clients POST without a session; rate-limited in
                     # routes/newsletter.py)
                     "/api/newsletter/unsubscribe",
                     # communication preferences by signed e-mail link and the
                     # RFC 8058 one-click POST (the token is the credential;
                     # failures are rate-limited in routes/comm_prefs.py)
                     "/api/comm-prefs",
                     # the applicant's personal reply page (no session: the signed token in the path is the credential; bad tokens are
                     # rate-limited in routes/verification.py).  /api/verification/mine and the admin routes keep their own checks.
                     "/api/verification/reply",
                     # MOTRES ERP pulls the companies catalogue and the motor prices with its own service token
                     # (ERP_SYNC_TOKEN, checked in routes/erp_export.py; without it the route asks for an admin).
                     "/api/erp-export",
                     # the server-to-server channel of the two regions: the HMAC signature is the credential, checked in
                     # routes/regions.py (404 when unsigned or when no peer is configured)
                     "/api/peer",
                     # the chat server's calls: the HMAC signature is the credential, checked in routes/chat_integration.py
                     # (404 while MOTRES_CHAT_CALLS_SECRET is not set)
                     "/api/integrations/chat")


#: The worker-facing routes of docs/BYO_COMPUTE.md (heartbeat, lease, progress,
#: complete, fail) and the public worker installer files.
_NODE_AGENT_PATH = re.compile(
    r"^/api/nodes/(heartbeat|jobs/lease|jobs/[A-Za-z0-9_.-]+/(progress|complete|fail|release)"
    r"|worker/(install\.sh|motres_compute_worker\.py))$")


#: Owner-queue agent routes (docs/OWNER_QUEUE.md): create / read / withdraw the agent's OWN items.
_OWNER_QUEUE_AGENT_PATH = re.compile(
    r"^/api/owner-queue/agent/(items|items/[A-Za-z0-9_-]+|items/[A-Za-z0-9_-]+/withdraw|priority)$")


#: The package of a sent order (production/order_send.py): the unguessable token in the path IS the credential (14 days, every download logged).  GET only, nothing else
#: under /api/order-links/, so a supplier without a login can open the link in a mail (owner 2026-12-05).
_ORDER_LINK_PATH = re.compile(r"^/api/order-links/[A-Za-z0-9_-]{20,80}$")


#: The documents of the public site (routes/public_documents.py): the list of one shop SKU and the file behind a random id.  GET / HEAD only.
_PUBLIC_DOCUMENT_PATH = re.compile(r"^/api/public/documents(/[0-9a-f]{32}/file)?$")
#: One model file for the editor's own page, which sends no bearer: the random ticket in the path (120 s, bound to one file and its name) is the
#: credential.  The name is a stored version or the design's own name (packed copy): the same rule as _OPEN_NAME in routes/cad_editor.py.
_CAD_EDITOR_OPEN_PATH = re.compile(r"^/api/cad-editor/open/[A-Za-z0-9_-]{43}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.sc$")


def anonymous_allowed(path: str, method: str = "GET") -> bool:
    """May a caller WITHOUT credentials reach `path` when the exhibit is closed?

    Everything outside /api passes: the SPA's own HTML/JS/CSS is served by nginx
    on the server and by the dev server locally, and a login screen nobody can
    download is not a login screen.
    """
    p = (path or "/").rstrip("/") or "/"
    if not (p == "/api" or p.startswith("/api/")):
        return True
    if p in _ANON_OK_PATHS:
        return True
    # user-owned compute nodes: own mcnode_ bearer, checked in routes/compute_nodes
    if _NODE_AGENT_PATH.fullmatch(p):   # fullmatch: `$` alone accepts a trailing newline
        return True
    # owner queue agents: own oq_ bearer, checked in routes/owner_queue
    if _OWNER_QUEUE_AGENT_PATH.fullmatch(p):
        return True
    # a sent order's package link: the token is the credential, and only a read (GET / HEAD) is let through
    if _ORDER_LINK_PATH.fullmatch(p) or _PUBLIC_DOCUMENT_PATH.fullmatch(p):
        return str(method or "").upper() in ("GET", "HEAD")
    if _CAD_EDITOR_OPEN_PATH.fullmatch(p):
        return str(method or "").upper() in ("GET", "HEAD")
    return any(p == pfx or p.startswith(pfx + "/") for pfx in _ANON_OK_PREFIXES)

# ── SOLVE_ADMIN_ONLY — who may START a calculation? ──────────────────────────
#
# Owner 2026-11-04: «расчёты никто не может запускать кроме меня пока».  For now only an admin starts a
# simulation; everybody else reads what is stored (Configure, projects, Production, Tests, catalog).
#
# ONE server setting, read in ONE place: env ``MOTRES_SOLVE_ADMIN_ONLY`` (DEFAULT ON = closed).  Set it to 0 / false / no / off
# and every route below behaves exactly as it did before (its old tier).  Read PER CALL, like PUBLIC_EXHIBIT, so a restart of the
# process is the only thing needed to flip it, and a test can monkeypatch the environment.
#
# How a route joins the class: its entry in the tier tables names the tier ``"solve:<old>"`` - ``<old>`` is the tier the route
# had before this rule (``user``, ``engineer``, ``admin``, or ``open`` for a route that had none).  ``required_role`` resolves it:
# ``admin`` while the setting is on, ``<old>`` (or no tier at all for ``open``) when it is off.  A job queue admission
# (``jobs.require_solve_allowed``) and the MCP ``simulate`` tool check the same setting, so a path that does not meet the
# middleware (an in-process call, ``/mcp``) is closed by the same rule.
_ENV_SOLVE_ADMIN_ONLY = "MOTRES_SOLVE_ADMIN_ONLY"

#: What a refused caller reads (web: ``errors.json`` ``solve.admin_only``, EN + zh-CN; MCP: ``user_message``).  No price, no quote.
SOLVE_REFUSAL = "Simulations are run by MOTRES for now."
SOLVE_REFUSAL_CODE = "solve.admin_only"
_SOLVE_TIER = "solve:"


def solve_admin_only() -> bool:
    """Is starting a calculation closed to everybody but admins?  Default: yes."""
    return os.environ.get(_ENV_SOLVE_ADMIN_ONLY, "1").strip().lower() not in ("0", "false", "no", "off")


def solve_exempt_account(email: str) -> bool:
    """Is this a MOTRES agent account (registry ``kind: agent``, not disabled) that may START a calculation although
    SOLVE_ADMIN_ONLY is on?  Owner 2026-11-29: agents compute through the web interface under agent1..4 (role user/engineer,
    never admin), so the solve rule does not close the solve routes to them; every other tier check is unchanged (a solve
    route still needs its old tier, e.g. ``solve:engineer`` needs an engineer).  An unreadable registry answers False."""
    ident = (email or "").strip().lower()
    if not ident:
        return False
    try:
        from motor_ai_sim import users as _users
        rec = _users._load().get(ident)
    except Exception:                       # noqa: BLE001 - fail closed
        return False
    return isinstance(rec, dict) and rec.get("kind") == "agent" and not rec.get("disabled")


#: Admin-tier routes that are NOT solves but belong to running an optimisation (owner 2026-11-29: «да, открой агентам и
#: оптимизацию»): cancel, apply a picked point, resolve run settings, save / reopen the optimiser's own results, plan / compare.
#: An agent account meets them as an engineer.  Server maintenance and deletions stay admin (the exclusions below); no catalog
#: write is reachable here (catalog writes live under /api/catalog, /api/presets and stay admin).
_AGENT_OPTIMISE_PREFIX = ("POST", "/api/optimization/")
_AGENT_OPTIMISE_EXCLUDED = frozenset({"/api/optimization/scan/clear_cache", "/api/optimization/saved/rebuild"})


def agent_optimise_route(method: str, path: str) -> bool:
    """Is this an optimisation route an agent account may call as an engineer (see ``_AGENT_OPTIMISE_PREFIX``)?"""
    return (method == _AGENT_OPTIMISE_PREFIX[0] and path.startswith(_AGENT_OPTIMISE_PREFIX[1])
            and path not in _AGENT_OPTIMISE_EXCLUDED)


#: What belongs to a 3-D run beside its start (the start itself is a solve route, open to an agent account since 2026-11-29): the plan the page asks for
#: before it (checks and estimate, writes nothing; the start makes the same plan again) and the cancel of the caller's own run (``jobs.cancel_run`` refuses
#: somebody else's).  Owner 2026-12-28: an agent starts the 3-D run itself.  Deleting stored runs stays admin.
_AGENT_RUN3D_ROUTES = re.compile(r"^/api/static3d/runs/(plan|[A-Za-z0-9][A-Za-z0-9_.-]{0,170}/cancel)$")


def agent_run3d_route(method: str, path: str) -> bool:
    """Is this a route beside the start of a 3-D run that an agent account may call as an engineer?"""
    return method == "POST" and _AGENT_RUN3D_ROUTES.fullmatch(path) is not None


#: The three admin-tier routes that put a taken motor into the caller's OWN workspace (load machine, assign materials, operating point): what the take itself
#: does in-process (``routes.takes._load_into_workspace``), and the geometry write of the loaded machine (``PUT /api/geometry``: the keys of a configuration, e.g.
#: turns, wire, insulation; it never creates a die for an agent - ``routes.geometry.update_geometry`` refuses ``allow_new_die`` - and the sheet sync stays behind
#: the take guards).  An agent account meets them as an engineer, and only while it names an active take it holds
#: (owner 2026-12-02: agent1..4 go the whole way of a motor change under their own take).  Exact paths: nothing else under the same prefixes opens.
_AGENT_TAKE_ROUTES = frozenset({("PUT", "/api/geometry/load"), ("PUT", "/api/geometry"), ("PATCH", "/api/materials"), ("PATCH", "/api/simulation/config")})


def agent_take_route(method: str, path: str, email: str, take_id: str) -> bool:
    """Is this one of ``_AGENT_TAKE_ROUTES``, called by an agent account (registry ``kind: agent``, not disabled) that holds the ACTIVE take ``take_id`` (the
    ``X-Take-Id`` of the request)?  No take, somebody else's take, a released take: False, and the route stays admin."""
    if (method, path) not in _AGENT_TAKE_ROUTES or not take_id:
        return False
    ident = (email or "").strip().lower()
    if not ident or not solve_exempt_account(ident):
        return False
    try:
        from motor_ai_sim import takes as _tk
        return any(t.get("holder") == ident and t.get("id") == take_id for t in _tk.active())
    except Exception:                       # noqa: BLE001 - fail closed
        return False


#: The stored 3-D models of the model editor (owner 2026-12-28: one file per motor for the page and the agents): list, history, read a version,
#: store a version, return to a version, create a project model, rename one.  The editor's ticket and everything else under the prefix stay admin.  Exact paths.
_AGENT_CAD_MODEL_ROUTES = (
    ("GET", re.compile(r"^/api/cad-editor/models$")),
    ("GET", re.compile(r"^/api/cad-editor/models/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}/history$")),
    ("GET", re.compile(r"^/api/cad-editor/models/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}/profile$")),
    ("GET", re.compile(r"^/api/cad-editor/models/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}/versions/v\d{4}\.sc/file$")),
    ("PUT", re.compile(r"^/api/cad-editor/models/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")),
    ("PATCH", re.compile(r"^/api/cad-editor/models/prj-[A-Za-z0-9_.-]{1,124}$")),        # the title of a project's model
    ("POST", re.compile(r"^/api/cad-editor/models/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}/return$")),
    ("POST", re.compile(r"^/api/cad-editor/projects/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}/models$")),
)


def agent_cad_model_route(method: str, path: str) -> bool:
    """Is this a route of the stored 3-D models an agent account may call as an engineer?"""
    return any(method == m and pattern.fullmatch(path) for m, pattern in _AGENT_CAD_MODEL_ROUTES)


def cad_model_agent(user: Optional[dict]) -> bool:
    """Is this caller a MOTRES agent account (not disabled) with the engineer role?  The routes ask it again behind the gate."""
    return (isinstance(user, dict) and user.get("role") == "engineer"
            and solve_exempt_account(str(user.get("email") or user.get("uid") or "")))


def principal_is_admin(email: str) -> bool:
    """Is the account behind an MCP agent key an admin?  The same definition ``_is_admin_caller`` gives a web session (the
    unconfigured local backend is the admin too)."""
    ident = (email or "").strip().lower()
    if not ident:
        return False
    try:                                    # a read-only look: never provision an account from a permission question
        from motor_ai_sim import users as _users
        rec = _users._load().get(ident)
    except Exception:                       # noqa: BLE001 - an unreadable registry cannot prove an admin: fail CLOSED (never the allowlist alone)
        return False
    if isinstance(rec, dict) and (rec.get("kind") == "agent" or rec.get("disabled") or str(rec.get("role") or "") == "oem"):
        return False                        # a disabled or stored factory (oem) identity is never an admin, listed or not
    if not AUTH_ENFORCE and not _ADMIN_EMAILS:
        return True
    if ident == ADMIN_OWNER:
        return True
    if ident in _ADMIN_EMAILS:              # the allowlist raises a tier (a missing record is the owner's own, as before)
        return True
    return isinstance(rec, dict) and str(rec.get("role") or "") == "admin"


def allowlist_elevates(email: str, rec=None) -> bool:
    """Does ``ADMIN_EMAILS`` raise this address to admin?  Only when its stored record is not a disabled or factory (oem)
    identity: the allowlist raises a tier, it never re-enables an account and never turns a factory identity into staff.
    ``rec`` is the stored record when the caller already holds it; otherwise it is read once, and an unreadable registry
    answers False (the helper is for labels, counts, quotas and recipients, never a way in)."""
    ident = (email or "").strip().lower()
    if not ident or ident not in _ADMIN_EMAILS:
        return False
    if rec is None:
        try:
            from motor_ai_sim import users as _users
            rec = _users._load().get(ident)
        except Exception:                   # noqa: BLE001
            return False
    return not (isinstance(rec, dict) and (rec.get("kind") == "agent" or rec.get("disabled") or str(rec.get("role") or "") == "oem"))


def solve_refusal_body(your_role: str = "") -> dict:
    """The JSON a refused solve answers with (HTTP 403): the unchanged English ``detail`` plus the translatable ``code``."""
    return {"detail": SOLVE_REFUSAL, "code": SOLVE_REFUSAL_CODE, "params": {},
            "required_role": "admin", "your_role": your_role}


def refuse_solve_unless_admin(identity: Optional[dict]) -> None:
    """Route / queue hook: HTTP 403 ``solve.admin_only`` while the setting is on and ``identity`` (``caller_identity``'s dict, or
    ``workspace.caller()``) names a caller who is not an admin.  ``None`` (a direct call, a CLI run, a test without a caller)
    is never refused - the middleware already stands in front of every HTTP request."""
    if not solve_admin_only() or not isinstance(identity, dict) or identity.get("is_admin"):
        return
    if identity.get("solve_exempt") or solve_exempt_account(str(identity.get("id") or "")):
        return                              # a MOTRES agent account (owner 2026-11-29)
    from motor_ai_sim.api_errors import ApiError
    raise ApiError(403, SOLVE_REFUSAL_CODE, SOLVE_REFUSAL)


# (HTTP method, exact path) -> minimum tier required to call it.
# Everything not listed here (and not matched by _GATED_PREFIX below) is open.
_GATED: dict[tuple[str, str], str] = {
    ("GET",  "/api/simulation/physics/fem_transient"): "solve:user",
    ("GET",  "/api/simulation/physics/fem_field2d"): "solve:user",
    # The no-load cogging torque of a configuration (owner 2026-10-26): one FEM transient, the same tier as the solves above.
    ("POST", "/api/simulation/cogging/run"): "solve:user",
    # SOLVE_ADMIN_ONLY (owner 2026-11-04) - the routes below were NOT in this table (or sat at a lower tier) although each one
    # starts a calculation.  "solve:open" = no tier before; the rule above closes them to everybody but an admin.
    #  * the small-signal Ld/Lq bench probe is a pair of FEM runs, and the PWM calculator starts that same probe when Ld / Lq are not given
    ("GET",  "/api/simulation/physics/bench_ldq"): "solve:open",
    ("GET",  "/api/simulation/pwm_waveform"): "solve:open",
    #  * the inverter loss / junction-temperature model (circuit arithmetic on the duty's stored record, but a calculation)
    ("POST", "/api/controller/solve"): "solve:open",
    #  * the 3-D holder FEM job (a stub today - 501 - listed so that wiring it to the queue cannot open a door)
    ("POST", "/api/mechanical/holder_fem_job"): "solve:open",
    #  * "My compute nodes": a job sent to the caller's own (or a shared) node is a solve started by the caller
    ("POST", "/api/nodes/jobs/submit"): "solve:open",
    ("POST", "/api/nodes/jobs/submit-shared"): "solve:admin",
    #  * the System graph's run (engineer tier before)
    ("POST", "/api/system/run"): "solve:engineer",
    ("POST", "/api/system/graphs/run"): "solve:engineer",
    #  * static 3-D: the tet-mesh build behind GET /mesh (gmsh); the solve itself was admin already
    ("GET",  "/api/static3d/mesh"): "solve:open",
    ("POST", "/api/static3d/solve"): "solve:admin",
    ("POST", "/api/static3d/runs"): "solve:admin",
    ("POST", "/api/static3d/runs/mesh"): "solve:admin",
    ("POST", "/api/simulation/run"): "solve:admin",
    #  * admin before and after; named here so that a refused non-admin reads the same sentence as everywhere else
    #    (the rest of /api/optimization, /api/pipeline and /api/static3d keeps the prefix entries below)
    ("POST", "/api/optimization/run"): "solve:admin",
    ("POST", "/api/optimization/refine"): "solve:admin",
    ("POST", "/api/optimization/scan"): "solve:admin",
    ("POST", "/api/optimization/scan/validate_point"): "solve:admin",
    ("POST", "/api/optimization/scan/seed_cache"): "solve:admin",
    ("POST", "/api/optimization/doe/start"): "solve:admin",
    ("POST", "/api/optimization/descent/start"): "solve:admin",
    ("POST", "/api/optimization/descent/baseline"): "solve:admin",
    ("POST", "/api/optimization/descent/validate_point"): "solve:admin",
    ("POST", "/api/optimization/auto"): "solve:admin",
    ("POST", "/api/pipeline/generate"): "solve:admin",
    # The System graph (Simulations > System): how the simulations are chained.  A read of the
    # code's structure plus the caller's own last-run status; the Simulation menus' audience.
    ("GET",  "/api/system/graph"): "engineer",
    # Physics-cache diagnostics: what the server is holding in memory for the
    # SHARED machine.  Owner-only, like every other shared-store view/mutation.
    ("GET",  "/api/simulation/caches"): "admin",
    # The results ledger: what stored runs exist for the SHARED machine, and
    # throwing them away.  Same class as the cache view above — owner-only.
    ("GET",  "/api/simulation/ledger"): "admin",
    ("DELETE", "/api/simulation/ledger"): "admin",
    # The History popover's three verbs on ONE ledger row (2026-09-22) — same
    # shared-store bargain as the whole-ledger view/clear just above, not the
    # per-workspace "user" role `/api/history` gets away without gating at all.
    ("GET",  "/api/simulation/ledger/recent"): "admin",
    # "Have you already computed exactly this?" — a hash lookup, no solve, but
    # it answers a question only a paying engineering user gets to ask, so it
    # rides the same tier as the run it is a pre-flight for.
    ("GET",  "/api/simulation/physics/fem_transient/ledger_match"): "solve:user",
    # Rotor structural solve — same class of compute as the field solves above
    # (a gmsh mesh + an FE solve per call), so the same tier.
    ("GET",  "/api/mechanical/rotor_stress"): "solve:user",
    ("GET",  "/api/mechanical/materials"): "user",
    # Modal analysis, added 2026-09-05 ("we also need to do modal analysis,
    # to understand all the frequencies — that's very important for 20000 rpm").  /modes is a
    # gmsh mesh + a sparse eigensolve and /critical_speeds is a Campbell sweep
    # of dense eigenvalue problems: the same class of compute as the solves
    # above, so the same tier.
    ("GET",  "/api/mechanical/modes"): "solve:user",
    ("GET",  "/api/mechanical/critical_speeds"): "solve:user",
    # Added 2026-09-06 with "if there are [results] — the last result gets
    # loaded": /last hands back a structural result that was already paid for
    # and /mesh runs the same gmsh pass the solve does, so both ride the tier of
    # the solves they serve rather than being open because they are cheaper.
    ("GET",  "/api/mechanical/last"): "user",
    ("GET",  "/api/mechanical/mesh"): "solve:user",
    # Thermal, split out of the simulation router on 2026-09-07 and gated
    # IDENTICALLY to mechanical above, because it is the same bargain: /field is
    # a full EM transient plus a conduction solve, /coupled is up to twelve of
    # them, /mesh runs the same gmsh pass the solve does, and /last hands back a
    # result that was already paid for.  The route it replaces
    # (/api/simulation/physics/thermal_field2d) was never listed here — an
    # oversight, not a decision: it was always heavier than /physics/fem_field2d,
    # which IS gated, since it CALLS it.
    ("GET",  "/api/thermal/field"): "solve:user",
    ("GET",  "/api/thermal/coupled"): "solve:user",
    ("GET",  "/api/thermal/last"): "user",
    ("GET",  "/api/thermal/mesh"): "solve:user",
    # Which Electromagnetic run the next Solve will use (2026-09-30) — it
    # reads the caller's run store, so it rides the tier of the solve it
    # describes.
    ("GET",  "/api/thermal/em_run"): "user",
    # The DUTY CYCLE (2026-09-14): one conduction solve plus a transient
    # integration over up to 200 cycles, and /duty_cycle/last hands back a
    # result that was already paid for — the same bargain the four above make.
    ("POST", "/api/thermal/duty_cycle"): "solve:user",
    ("GET",  "/api/thermal/duty_cycle/last"): "user",
    # The EM<->thermal orchestrator (2026-09-08).  /run is up to six FULL
    # electromagnetic transients plus a conduction solve each — the heaviest
    # single request in this backend — so it rides the same tier as the two
    # solves it drives.  /cancel and /last follow the pattern their transient and
    # thermal equivalents set: the Stop button is gated with the run it stops,
    # and /last hands back a result that was already paid for.
    ("POST", "/api/coupled/run"): "solve:user",
    ("POST", "/api/coupled/cancel"): "user",
    ("GET",  "/api/coupled/last"): "user",
    # Added 2026-11-04 (read-only Simulation view audit): three more solves that were NOT in this table although each
    # starts the same class of work as its siblings - /coupled/continuous_rating and /coupled/constants_20c queue a
    # coupled / cold electromagnetic pass, /mechanical/limit_speed a structural solve, /physics/harm_screening an FEM
    # transient.  Same tier as the routes beside them; nothing is widened and nobody who could use them loses them.
    ("POST", "/api/coupled/continuous_rating"): "solve:user",
    ("POST", "/api/coupled/constants_20c"): "solve:user",
    ("POST", "/api/mechanical/limit_speed"): "solve:user",
    ("GET",  "/api/simulation/physics/harm_screening"): "solve:user",
    # NOT listed, and that is the decision, not an oversight (2026-09-07):
    #   GET /api/mechanical/progress
    #   GET /api/thermal/progress
    #   GET /api/coupled/progress
    # They mirror GET /api/simulation/physics/fem_transient/progress, which has
    # been open since it was written.  A progress endpoint carries no physics —
    # a step counter, an elapsed time and a phase name — and it is polled twice
    # a second for the whole of a solve the user is ALREADY paying the gated
    # tier for.  Gating them would mean a progress bar that 401s over a running
    # solve, i.e. the one moment the user most needs to see something.
    ("GET",  "/api/simulation/mesh/build2d"): "solve:user",
    ("GET",  "/api/simulation/mesh/build2d_sliding_band"): "solve:user",
    # The component library (product composer, stage 1): ComponentCards built read-only from the
    # existing stores - the Simulation menus' audience, like the System graph.  The per-card
    # route /api/components/{id} is in _GATED_PREFIX below.
    ("GET",  "/api/components"): "engineer",
    # The CAD exports of the caller's own workspace machine (security review 2026-10-20): the electromagnetic geometry
    # as a FreeCAD bundle / Fusion Parameter I/O rows.  A signed-in account of any role, no NDA (they carry no construction
    # dimensions); an anonymous exhibit visitor gets 401.  The in-Fusion scripts call the workstation, where AUTH_ENFORCE
    # is off and this table is not applied.
    ("GET",  "/api/freecad/export"): "user",
    ("GET",  "/api/fusion/params.csv"): "user",
    ("GET",  "/api/fusion/params.json"): "user",
    # NOT listed since 2026-09-17: POST /api/support/chat.  It was "free" —
    # "calls the paid provider API, so require a signed-in account so an
    # anonymous visitor can't run up the bill" — which is the right worry and
    # was the wrong lever: the landing page shows the chat widget to a visitor,
    # so the gate turned the product's own "how can I get access?" answer into
    # "Sorry — I couldn't answer just now" (tested twice by the owner as a
    # visitor, 2026-09-17).  The bill is now held down where it is actually
    # spent — routes/support.py rate-limits the ANONYMOUS caller per IP and the
    # anonymous audience as a whole, and stops calling the provider at the cap —
    # so the door can stay open for the question a visitor has.
}

# (HTTP method, path PREFIX) -> minimum tier.  Checked when the exact table
# above has no entry; FIRST matching prefix wins (order the list from the
# most to the least specific).  This is the deployment write-protection:
# ordinary users work on a CLIENT-SIDE copy of a motor (their geometry and
# materials travel per-request as ?geo= / ?mat= overrides), so every route
# that mutates the SHARED server config/stores is the owner's alone.  Routes
# family.py / presets.py / admin.py / auth_local.py protect themselves with
# require_admin already — entries here are the belt for the rest.
_GATED_PREFIX: list[tuple[str, str, str]] = [
    ("GET",    "/api/cad-editor/models", "admin"),
    ("POST",   "/api/cad-editor/models", "admin"),
    ("POST",   "/api/cad-editor/projects", "admin"),
    ("PUT",    "/api/cad-editor/models", "admin"),
    ("PATCH",  "/api/cad-editor/models", "admin"),
    ("GET",    "/api/components/", "engineer"),
    # a tab's remembered input fields — per signed-in user, the same tier as
    # the solves whose inputs they are
    ("GET",    "/api/panel_settings", "user"),
    ("PUT",    "/api/panel_settings", "user"),
    # heavy compute a signed-up engineering user may run on their own copy.  The kernel's ``cost`` capability is the
    # exception: admin-only like the Cost tab, refused in routes/kernel.py (refuse_admin_only) because this table gates
    # by path, not by the capability named in the body.
    ("POST",   "/api/kernel/run", "solve:user"),
    ("POST",   "/api/kernel/study", "solve:user"),
    ("POST",   "/api/simulation/physics/fem_transient/cancel", "user"),
    # The History popover's load/delete on ONE ledger row — a path param, so
    # the exact table above cannot name it; same "admin" bargain as the
    # ledger's exact-path GET/DELETE and .../ledger/recent right next to them.
    ("POST",   "/api/simulation/ledger/", "admin"),
    ("DELETE", "/api/simulation/ledger/", "admin"),
    # Which parameters Sweep / Optimize / DOE may vary (the workspace's sweep_whitelist).  Listed BEFORE
    # "/api/geometry" because the first matching prefix wins: reading is a simulation-account matter, writing is the
    # owner's on the one shared config and the caller's own once the per-user workspaces are on (below).
    ("GET",    "/api/geometry/optimizable", "engineer"),
    ("PUT",    "/api/geometry/optimizable", "admin"),
    # shared-config / shared-store mutations → owner only
    ("PUT",    "/api/geometry", "admin"),
    ("POST",   "/api/geometry/parameter", "admin"),
    ("DELETE", "/api/geometry/parameter", "admin"),
    ("POST",   "/api/geometry/reset", "admin"),
    ("PATCH",  "/api/materials", "admin"),
    ("POST",   "/api/materials/global", "admin"),
    ("DELETE", "/api/materials/global", "admin"),
    ("PATCH",  "/api/mesh/config", "admin"),
    ("PATCH",  "/api/simulation/config", "admin"),
    ("PUT",    "/api/sweep/config", "admin"),
    ("POST",   "/api/simulation/caches/clear", "admin"),
    # reference catalogues (bearings, devices): ONE machine-wide library, never
    # a per-workspace copy — admin even with the layering on (owner 2026-09-28).
    # Listed BEFORE "/api/catalog" because the first matching prefix wins.
    ("POST",   "/api/catalog/cards", "admin"),
    ("POST",   "/api/controller/devices", "admin"),
    ("POST",   "/api/catalog", "admin"),
    ("DELETE", "/api/catalog", "admin"),
    ("POST",   "/api/presets", "admin"),
    ("PATCH",  "/api/presets", "admin"),
    ("DELETE", "/api/presets", "admin"),
    # Saved-sims = the ENGINEER'S Compare tab (clients compare saved
    # configurations inside Configure instead — user's call 2026-08-25, which
    # also reverted the brief "free" opening of these writes).
    ("POST",   "/api/sims/saved", "admin"),
    ("PATCH",  "/api/sims/saved", "admin"),
    ("DELETE", "/api/sims/saved", "admin"),
    # the optimizer burns the whole machine on the shared config — owner's tool
    ("POST",   "/api/optimization", "admin"),
    ("DELETE", "/api/optimization", "admin"),
    ("POST",   "/api/pipeline", "admin"),
    ("POST",   "/api/static3d", "admin"),
    ("DELETE", "/api/static3d", "admin"),
    # The own-propeller designer (Simulations > Propellers, owner 2026-11-15): blade-element evaluations and the caller's own drafts.
    # Gated like a solve - admin while SOLVE_ADMIN_ONLY is on, an engineer when it is off - and listed BEFORE nothing else: the plain
    # catalogue routes under /api/propellers stay open for Configure.
    ("GET",    "/api/propellers/design", "solve:engineer"),
    ("POST",   "/api/propellers/design", "solve:engineer"),
    ("PUT",    "/api/propellers/design", "solve:engineer"),
    ("DELETE", "/api/propellers/design", "solve:engineer"),
    # The Mission tab (range / endurance of a propeller + motor + battery): a computation run on the compute worker through the job
    # queue, gated like any solve (admin while SOLVE_ADMIN_ONLY is on, an engineer when it is off).
    ("GET",    "/api/propellers/mission", "solve:engineer"),
    ("POST",   "/api/propellers/mission", "solve:engineer"),
    ("DELETE", "/api/propellers/mission", "solve:engineer"),
    # Flow and heat (CFD), staff only first (owner 2026-12-26).  Which motor's results: the route's own gate (routes/flow.py).
    ("GET",    "/api/thermal/flow", "engineer"),
    ("POST",   "/api/thermal/flow", "engineer"),
    ("DELETE", "/api/thermal/flow", "admin"),
]

# (HTTP method, path REGEX matched from the start) -> minimum tier, for the routes whose path carries a parameter and that
# no prefix can name without catching their neighbours.  Checked after the exact table, BEFORE the prefix list.
_GATED_PATTERN: list[tuple[str, "re.Pattern[str]", str]] = [
    # The Tests tab's "Compute it": writes test duties into the catalog and queues their solve (motor_tests/compute.py)
    ("POST", re.compile(r"^/api/motor-tests/[^/]+/[^/]+/compute$"), "solve:open"),
    # Strength of any part (Simulations > Mechanical > Any part): reading a STEP and the calculation are jobs of the queue; who may do
    # it in this project is decided by the route (structural/runs.py)
    ("POST", re.compile(r"^/api/structural/[^/]+/(?:geometry|runs)$"), "solve:user"),
    # Flow and heat (CFD): starting a run is a solve; the rest is staff only (the prefix entries below), deleting a result is the owner's
    ("POST", re.compile(r"^/api/thermal/flow/runs$"), "solve:engineer"),
    # The catalog passport: minutes of FEM (and a Stage A subprocess on a miss) inside the request - admin before and after
    ("POST", re.compile(r"^/api/catalog/[^/]+/passport$"), "solve:admin"),
]

#: The four shared-store writes above that stop being SHARED the moment the
#: multi-user layering is on: ``presets``, ``catalog``, ``saved-sims`` and the
#: sweep config all resolve their file through ``workspace.root()``, so with
#: ``WORKSPACES_ROOT`` set each account writes ITS OWN copy and "owner only" is
#: the wrong rule — it is the same bargain ``routes/family.py`` makes for the
#: die catalog (``require_catalog_write``).
#:
#: With the env var UNSET — this workstation, and every test that does not set
#: it — there is one copy of each of these files and it is the owner's, so the
#: entries above stay ``admin`` character for character.
_WORKSPACE_STORE_PREFIXES = frozenset({
    "/api/presets", "/api/catalog", "/api/sims/saved", "/api/sweep/config",
})
#: What those writes require instead: a REGISTERED account (anonymous not).
WORKSPACE_STORE_MIN_ROLE = "user"

#: Admin routes that an ENGINEER may call once the per-user workspaces are on: the run ledger of the History popover.  The ledger
#: lives under ``workspace.root()``, so with ``WORKSPACES_ROOT`` set it is the caller's own; with it unset it is the owner's single
#: ledger and these stay admin.  (Everything else admin-gated - optimizer, 3-D passports, pipeline, physics caches, the legacy
#: PINN run, the machine-wide libraries and every ``require_admin`` route - stays admin for an engineer.)
_ENGINEER_WORKSPACE_GATES = frozenset({
    ("GET", "/api/simulation/ledger"), ("DELETE", "/api/simulation/ledger"), ("GET", "/api/simulation/ledger/recent"),
    ("POST", "/api/simulation/ledger/"), ("DELETE", "/api/simulation/ledger/"),
    # the optimizable set is a key of the caller's OWN workspace config once layering is on
    ("PUT", "/api/geometry/optimizable"),
})
ENGINEER_WORKSPACE_MIN_ROLE = "engineer"


def _layering_on() -> bool:
    """Is the per-user workspace layering active?  Late import on purpose:
    ``workspace`` reaches back into this module for the caller's identity."""
    try:
        from motor_ai_sim.workspace import layering
        return bool(layering())
    except Exception:                                   # noqa: BLE001
        return False


def _resolve_solve_tier(need: Optional[str]) -> Optional[str]:
    """``"solve:<old>"`` -> ``"admin"`` while SOLVE_ADMIN_ONLY is on, else the route's old tier (``None`` = it had none)."""
    if need is None or not need.startswith(_SOLVE_TIER):
        return need
    if solve_admin_only():
        return "admin"
    old = need[len(_SOLVE_TIER):]
    return None if old == "open" else old


def raw_tier(method: str, path: str) -> Optional[str]:
    """The tier a route's table entry names, BEFORE the per-workspace relaxations and the solve rule resolve it
    (exact table, then patterns, then the first matching prefix); ``None`` = no entry."""
    need = _GATED.get((method, path))
    if need is not None:
        return need
    for _m, _rx, _role in _GATED_PATTERN:
        if method == _m and _rx.match(path):
            return _role
    for _m, _pfx, _role in _GATED_PREFIX:
        if method == _m and path.startswith(_pfx):
            return _role
    return None


def is_solve_route(method: str, path: str) -> bool:
    """Does this route's table entry put it in the solve class (SOLVE_ADMIN_ONLY)?"""
    need = raw_tier(method, path)
    return need is not None and need.startswith(_SOLVE_TIER)


def required_role(method: str, path: str) -> Optional[str]:
    """The minimum tier for one request, or ``None`` when the route is open.

    The exact table wins, then the path patterns; otherwise the FIRST matching prefix does, with the
    per-workspace relaxation above applied to the four stores that are the
    caller's own once layering is on.  A ``solve:<old>`` entry resolves through
    :func:`_resolve_solve_tier` (admin while SOLVE_ADMIN_ONLY is on).
    """
    need = _GATED.get((method, path))
    if need is not None:
        if need == "admin" and (method, path) in _ENGINEER_WORKSPACE_GATES and _layering_on():
            return ENGINEER_WORKSPACE_MIN_ROLE
        return _resolve_solve_tier(need)
    for _m, _rx, _role in _GATED_PATTERN:
        if method == _m and _rx.match(path):
            return _resolve_solve_tier(_role)
    for _m, _pfx, _role in _GATED_PREFIX:
        if method == _m and path.startswith(_pfx):
            if (_role == "admin" and _pfx in _WORKSPACE_STORE_PREFIXES
                    and _layering_on()):
                return WORKSPACE_STORE_MIN_ROLE
            if _role == "admin" and (_m, _pfx) in _ENGINEER_WORKSPACE_GATES and _layering_on():
                return ENGINEER_WORKSPACE_MIN_ROLE
            return _resolve_solve_tier(_role)
    return None


_certs: dict = {}
_certs_exp: float = 0.0
_lock = threading.Lock()


def _load_certs(force: bool = False) -> dict:
    """Fetch + cache Google's securetoken x509 public keys, keyed by `kid`."""
    global _certs, _certs_exp
    with _lock:
        if not force and _certs and time.time() < _certs_exp:
            return _certs
        with urllib.request.urlopen(_CERT_URL, timeout=5) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            cache_control = resp.headers.get("Cache-Control", "") or ""
        max_age = 3600
        for tok in cache_control.split(","):
            tok = tok.strip()
            if tok.startswith("max-age="):
                try:
                    max_age = int(tok.split("=", 1)[1])
                except ValueError:
                    pass
        _certs = {
            kid: load_pem_x509_certificate(pem.encode("utf-8")).public_key()
            for kid, pem in raw.items()
        }
        _certs_exp = time.time() + max(60, max_age)
        return _certs


def verify_id_token(id_token: str) -> dict:
    """Return verified claims for a Firebase ID token, or raise on any failure."""
    if not _HAS_JWT:
        raise RuntimeError("pyjwt/cryptography not installed")
    kid = jwt.get_unverified_header(id_token).get("kid")
    key = _load_certs().get(kid) or _load_certs(force=True).get(kid)
    if key is None:
        raise jwt.InvalidTokenError("unknown key id")
    return jwt.decode(
        id_token,
        key=key,
        algorithms=["RS256"],
        audience=PROJECT_ID,
        issuer=_ISSUER,
        options={"require": ["exp", "iat", "sub"]},
    )


def _role_for(claims: dict) -> str:
    email = (claims.get("email") or "").strip().lower()
    try:
        from motor_ai_sim import users as _users
        if _users.is_agent(email):
            return "engineer" if claims.get("role") == "engineer" else "user"
    except Exception:
        return "user"
    if email and email in _ADMIN_EMAILS:
        return "admin"
    claimed = claims.get("role")
    if claimed in _ROLE_RANK:
        return claimed
    return "user"


# ── Google Identity Services (direct, post-Firebase) ────────────────────────
# The Firebase project is gone (deleted 2026-08-20); Google sign-in now runs
# through GIS: the frontend gets a Google ID token (RS256, iss accounts.google.com,
# aud = our OAuth client id) and we verify it against Google's JWKS.  Identity
# comes from Google; the TIER comes from OUR user registry (users.json) with
# ADMIN_EMAILS on top — rights stay under our control.
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
_GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_gjwks: dict = {}
_gjwks_exp: float = 0.0
_gjwks_fetched_at: float = 0.0
#: At most one network fetch of Google's keys per this many seconds, whatever callers ask (security audit
#: 2026-10-18): a token with an unknown key id used to force a blocking fetch under the global lock on EVERY
#: request, so a stream of junk tokens could stall sign-in for everybody.  Google rotates keys hours apart.
JWKS_MIN_REFETCH_S = 60.0


def _google_keys(force: bool = False) -> dict:
    global _gjwks, _gjwks_exp, _gjwks_fetched_at
    with _lock:
        now = time.time()
        if _gjwks and (now < _gjwks_exp and not force):
            return _gjwks
        if now - _gjwks_fetched_at < JWKS_MIN_REFETCH_S:
            # fetched (or failed) a moment ago: answer from what we have instead of hitting Google again
            return _gjwks
        _gjwks_fetched_at = now
        with urllib.request.urlopen(_GOOGLE_JWKS_URL, timeout=5) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        _gjwks = {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(k))
                  for k in raw.get("keys", [])}
        _gjwks_exp = now + 3600
        return _gjwks


def _verify_google_token(token: str) -> Optional[dict]:
    if not (_HAS_JWT and GOOGLE_CLIENT_ID):
        return None
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        key = _google_keys().get(kid) or _google_keys(force=True).get(kid)
        if key is None:
            logger.warning("google verify: unknown kid %r (JWKS has %d keys)",
                           str(kid)[:80], len(_gjwks))      # a real one has 40 characters
            return None
        return jwt.decode(token, key=key, algorithms=["RS256"],
                          audience=GOOGLE_CLIENT_ID,
                          issuer=["https://accounts.google.com",
                                  "accounts.google.com"],
                          # ±60 s: a rebooted workstation's clock is routinely
                          # a few seconds off; GIS tokens carry nbf/iat.
                          leeway=60,
                          options={"require": ["exp", "iat", "sub"]})
    except Exception as e:
        # The REASON must reach the log — "was not accepted" alone sent us
        # blind when live sign-ins started failing (2026-08-21).  For an
        # audience mismatch, SAY both audiences: it is the classic split
        # between the frontend's baked-in client id and the backend env.
        try:
            _aud = jwt.decode(token, options={"verify_signature": False}).get("aud")
        except Exception:
            _aud = "<unreadable>"
        logger.warning("google verify failed: %s: %s | token aud=%r vs "
                       "GOOGLE_CLIENT_ID=%r", type(e).__name__, str(e)[:200], str(_aud)[:200],
                       GOOGLE_CLIENT_ID[:20] + "...")
        return None


def _registry_role(email: str, fallback: str = "user", fail_closed: bool = False) -> str:
    """OUR user registry decides the tier; ADMIN_EMAILS overrides upward.
    Auto-provisions a record on first sight so the admin panel can manage
    every account that ever signed in.  A disabled record resolves to None
    upstream (checked here via a sentinel).

    A registry that momentarily cannot be READ must not silently demote anyone:
    it would answer "no such user" and hand back the fallback tier, so an admin
    mid-edit would start getting 403s from the gated routes for the duration of
    a file lock.  On a read failure we keep the tier the caller already proved
    (the `fallback`, which for a verified token is its own claim) and provision
    nothing."""
    ident = (email or "").strip().lower()
    allowed = bool(ident) and ident in _ADMIN_EMAILS
    try:
        from motor_ai_sim import users as _users
        store = _users._load()
    except Exception as e:                                  # noqa: BLE001
        logger.error("auth: registry unreadable while resolving the tier of "
                     "%r (%s: %s) — keeping %r, provisioning nothing",
                     email, type(e).__name__, e, fallback)
        # never an unchecked allowlist elevation: the allowlist cannot tell a disabled or factory (oem) account
        return "__unavailable__" if fail_closed else fallback
    u = store.get(ident) if ident else None
    if isinstance(u, dict):
        if u.get("kind") == "agent":
            if u.get("disabled"):
                return "__disabled__"
            return u.get("role") if u.get("role") in ("user", "engineer") else "user"
        # one snapshot, in this order: disabled, then a stored factory (oem) identity (never elevated), then the allowlist
        if u.get("disabled"):
            return "__disabled__"
        if str(u.get("role") or "") == "oem":
            return "oem"
        if allowed:
            return "admin"
        return u.get("role", fallback)
    if allowed:
        return "admin"                                      # a listed address without a record is the owner's own
    if email:
        try:
            import secrets as _sec
            _users.create_user(email, _sec.token_hex(16), role=fallback, signup=True)
        except Exception:                                   # noqa: BLE001
            pass
    return fallback


# ── verification with a REASON ───────────────────────────────────────────────
# Until 2026-09-03 this whole path answered `None` and logged nothing, so
# "expired", "account disabled" and "users.json was locked for 40 ms" were
# indistinguishable from the outside — and the frontend signed the user out for
# all three.  Every answer now carries a reason code (users.REASONS plus
# 'no_token' and 'google_rejected'), every rejection reaches the log, and
# `store_unavailable` is explicitly NOT a rejection.

#: Rejections repeat on every request of a broken session; log/record one per
#: (reason, sid|email) per minute instead of one per request.
_REJECT_QUIET_S = 60.0
_reject_seen: dict[tuple, float] = {}


#: A "malformed" rejection names no account and no session, so its only
#: identity is where it came from.  A broken poller repeats it forever
#: (2026-10-04: one every 60 s filled the 200-entry auth-event ring with
#: context-free rows), so it is recorded far less often.
_REJECT_QUIET_ANON_S = 900.0


_SIDLESS_QUIET_S = 3600.0


#: Refusals that name no account for certain: one address gets this many rows for them in ``_REJECT_QUIET_ANON_S``, so a
#: broken client that changes its token or its path every time does not fill the list either.
_UNPROVEN = frozenset({"malformed", "bad_signature", "service_token_invalid"})
_UNPROVEN_ROWS = 30
_unproven_rows: dict[str, list] = {}                        # address -> [start of its quarter of an hour, rows written]


def _unproven_room(ip: str, *, take: bool = False) -> bool:
    """May one more row of this kind be written for the address?  ``take`` counts it."""
    now = time.time()
    with _lock:
        for k in [k for k, (t, _n) in _unproven_rows.items() if now - t >= _REJECT_QUIET_ANON_S]:
            del _unproven_rows[k]
        row = _unproven_rows.get(ip)
        if row is not None and row[1] >= _UNPROVEN_ROWS:
            return False
        if take:
            _unproven_rows.setdefault(ip, [now, 0])[1] += 1
        return True


def _should_report(key: tuple, quiet_s: float = _REJECT_QUIET_S) -> bool:
    now = time.time()
    with _lock:
        if now - _reject_seen.get(key, 0.0) < quiet_s:
            return False
        _reject_seen[key] = now
        if len(_reject_seen) > 2000:                       # pragma: no cover
            for k, t in list(_reject_seen.items()):
                if now - t > 10 * _REJECT_QUIET_S:
                    _reject_seen.pop(k, None)
        return True


def resolve_user_detail(authorization: Optional[str], *, renew: bool = False,
                        ip: str = "", user_agent: str = "",
                        path: str = "") -> dict:
    """Full verification result for a `Bearer <token>` header.

    ``{"user": {uid,email,tier}|None, "reason": str, "sid": str, "email": str,
       "presented": bool, "renewedToken": str|None}``

    `reason` is 'ok' on success, 'no_token' when no credentials arrived, and
    otherwise one of ``users.REASONS`` / 'google_rejected'.  ONLY a reason that
    blames the token itself may sign a user out; 'store_unavailable' means our
    own filesystem hiccuped and the client must keep its session.
    """
    from motor_ai_sim import sessions as _sessions
    from motor_ai_sim import users as _users

    # Route helpers that resolve the same request again often omit path. Recover
    # it from the outer ASGI context so diagnostics retain the real endpoint.
    _request_info = None
    try:
        from motor_ai_sim import session_activity as _sa
        _request_info = _sa.current_request()
    except Exception:
        pass
    if not path:
        try:
            _request = _request_info
            if _request is not None:
                path = _request.path
                _request_info = _request
                ip = ip or _request.ip
                user_agent = user_agent or _request.user_agent
        except Exception:
            pass

    # ERP's dedicated credential is valid only on its anonymous-OK export
    # routes. The route uses this same validator before serving data.
    if path.startswith("/api/erp-export/") and anonymous_allowed(path):
        from motor_ai_sim.routes.erp_export import valid_service_credential
        if valid_service_credential(authorization):
            return {"user": None, "reason": "service_token", "sid": "",
                    "email": "", "presented": True, "renewedToken": None}

    def _out(user, reason, sid="", email="", renewed=None, presented=True):
        return {"user": user, "reason": reason, "sid": sid, "email": email,
                "presented": presented, "renewedToken": renewed}

    if not isinstance(authorization, str) or not authorization.strip():
        return _out(None, "no_token", presented=False)
    from motor_ai_sim.agent_keys import bearer_token as _bearer_token
    token = _bearer_token(authorization)
    if not token:
        return _out(None, "malformed")

    if token.startswith("emk_"):
        if _request_info is not None:
            cached = _request_info.auth_cache.get(authorization)
            if cached is not None:
                return cached
        detail = _resolve_web_api_key(authorization, path=path, ip=ip,
                                      user_agent=user_agent)
        if _request_info is not None:
            _request_info.auth_cache[authorization] = detail
        return detail

    # 1) our own account token
    try:
        res = _users.verify_token(token, renew=renew)
    except Exception as e:                                  # pragma: no cover
        logger.error("auth: token verification crashed (%s: %s) — reporting "
                     "store_unavailable, NOT signing the session out",
                     type(e).__name__, e)
        if _should_report(("store_unavailable", type(e).__name__, ip)):
            _sessions.record_event("store_unavailable", reason=type(e).__name__,
                                   ip=ip, user_agent=user_agent, path=path)
        return _out(None, "store_unavailable")

    if res.reason == "store_unavailable":
        if _should_report(("store_unavailable", res.sid or res.email)):
            logger.error("auth: STORE UNAVAILABLE while verifying a token "
                         "(email=%r sid=%r ip=%s ua=%r path=%s) — the session "
                         "is kept, the client will retry",
                         res.email, res.sid, ip, user_agent[:80], path)
            _sessions.record_event("store_unavailable", email=res.email,
                                   sid=res.sid, reason="store_unavailable",
                                   ip=ip, user_agent=user_agent, path=path)
        return _out(None, "store_unavailable", sid=res.sid, email=res.email)

    if res.ok and res.user is not None:
        role = _registry_role(res.user["email"], fallback=res.user.get("role", "user"), fail_closed=True)
        if role == "__unavailable__":
            logger.error("auth: registry unreadable while verifying a token (email=%r) - store_unavailable, session kept",
                         res.email)
            return _out(None, "store_unavailable", sid=res.sid, email=res.email)
        if role == "__disabled__":
            _report_reject("disabled", res.email, res.sid, ip, user_agent, path)
            return _out(None, "disabled", sid=res.sid, email=res.email)
        _sessions.touch(res.sid, ip=ip, user_agent=user_agent)
        if not res.sid and _should_report(("sidless", res.email, ip), _SIDLESS_QUIET_S):
            # a token that carries no session id is not in the registry and cannot be revoked there: record who still uses one
            # (once per hour per account and address) so the list of live ones is known before their behaviour changes
            _sessions.record_event("sidless", email=res.email, sid="", reason="no_session_id", ip=ip,
                                   user_agent=user_agent, path=path)
        if res.renewed_token:
            _sessions.record_event("renew", email=res.email, sid=res.sid,
                                   reason="sliding", ip=ip,
                                   user_agent=user_agent, path=path)
        return _out({"uid": res.user["uid"], "email": res.user["email"],
                     "role": role}, "ok", sid=res.sid, email=res.email,
                    renewed=res.renewed_token)

    # A token that is definitively OURS and definitively bad — do not waste a
    # Google round trip on it, and say so.
    if res.reason in ("expired", "revoked", "disabled", "unknown_user", "idle_timeout", "no_session"):
        if res.reason == "idle_timeout":
            from motor_ai_sim import session_activity as _sa
            _sa.note_auth_reason("idle_timeout")             # the response says so (X-Auth-Reason)
        _report_reject(res.reason, res.email, res.sid, ip, user_agent, path)
        return _out(None, res.reason, sid=res.sid, email=res.email)

    # 2) a raw Google ID token (RS256 — our HS256 decode called it malformed)
    claims = _verify_google_token(token)
    if claims is not None:
        email = (claims.get("email") or "").strip().lower()
        try:
            if _users.is_agent(email):
                _report_reject("agent_passwordless", email, "", ip, user_agent, path)
                return _out(None, "bad_signature", email=email)
        except Exception:
            logger.error("auth: registry unreadable while checking Google agent identity")
            return _out(None, "store_unavailable", email=email)
        if claims.get("email_verified") is not True:            # Google must say the address is verified
            _report_reject("google_unverified_email", email, "", ip, user_agent, path)
            return _out(None, "google_rejected", email=email)
        role = _registry_role(email, fail_closed=True)
        if role == "__unavailable__":
            logger.error("auth: registry unreadable while verifying a Google credential (email=%r) - store_unavailable", email)
            return _out(None, "store_unavailable", email=email)
        if role == "__disabled__":
            _report_reject("disabled", email, "", ip, user_agent, path)
            return _out(None, "disabled", email=email)
        if _should_report(("sidless", email, ip), _SIDLESS_QUIET_S):
            # a raw Google credential has no session id either: it is part of the same inventory of unrevocable access
            _sessions.record_event("sidless", email=email, sid="", reason="google_raw_credential", ip=ip,
                                   user_agent=user_agent, path=path)
        try:
            _users.link_google(email)       # Google proof verifies a pending row
        except Exception:                                   # pragma: no cover
            pass
        return _out({"uid": claims.get("sub"), "email": email, "role": role},
                    "ok", email=email)

    reason = ("service_token_invalid" if path.startswith("/api/erp-export/") and anonymous_allowed(path)
              and res.reason == "malformed" else res.reason)
    _report_reject(reason, res.email, res.sid, ip, user_agent, path)
    return _out(None, reason, sid=res.sid, email=res.email)


def web_api_account_allowed(email: str) -> bool:
    """Whether an existing, enabled, non-admin account is explicitly allowed."""
    return _web_api_owner(email) is not None


def _web_api_owner(email: str) -> Optional[dict]:
    ident = (email or "").strip().lower()
    listed = {e.strip().lower() for e in os.environ.get("AGENT_WEB_API_ACCOUNTS", "").split(",") if e.strip()}
    if not ident:
        return None
    try:
        from motor_ai_sim import users as _users
        record = _users._load().get(ident)
        if not isinstance(record, dict) or record.get("disabled"):
            return None
        if record.get("kind") == "agent":
            role = str(record.get("role") or "user").strip().lower()
            if role in ("user", "engineer"):
                return {"uid": ident, "email": ident, "role": role}
            return None
        if ident in _ADMIN_EMAILS:
            return None
        if ident not in listed:
            return None
        role = str(record.get("role") or "user").strip().lower()
        if role == "admin":
            return None
        return {"uid": ident, "email": ident, "role": role}
    except Exception:  # noqa: BLE001 - fail closed on unreadable account state
        return None


def _resolve_web_api_key(authorization: str, *, path: str, ip: str,
                         user_agent: str) -> dict:
    from motor_ai_sim import agent_keys as _keys
    principal, reason = _keys.verify(authorization)
    if principal is None:
        return {"user": None, "reason": "invalid_token", "sid": "", "email": "",
                "presented": True, "renewedToken": None}
    owner = _web_api_owner(principal.email)
    if not principal.has("web_api") or owner is None:
        return {"user": None, "reason": "invalid_token", "sid": "",
                "email": principal.email, "presented": True, "renewedToken": None}
    return {"user": owner,
            "reason": "ok", "sid": "", "email": principal.email,
            "presented": True, "renewedToken": None,
            "agent_principal": principal}


def _report_reject(reason: str, email: str, sid: str, ip: str,
                   user_agent: str, path: str) -> None:
    from motor_ai_sim import sessions as _sessions
    try:
        from motor_ai_sim import session_activity as _sa
        _request = _sa.current_request()
        if _request is not None and not _request.mark_auth_reject((reason, sid, email)):
            return
    except Exception:
        pass
    if reason in _UNPROVEN and not _unproven_room(ip):
        return
    if reason in ("malformed", "service_token_invalid") and not (sid or email):
        # keyed by origin (ip + path), not by the empty identity, so two
        # different sources are both visible; each is recorded once per 15 min
        if not _should_report((reason, ip, path), _REJECT_QUIET_ANON_S):
            return
    elif not _should_report((reason, sid or email)):
        return
    if reason in _UNPROVEN:
        _unproven_room(ip, take=True)
    logger.warning("auth: token REJECTED (%s) email=%r sid=%r ip=%s ua=%r path=%s",
                   reason, email or "?", sid or "-", ip or "?",
                   (user_agent or "")[:80], path or "-")
    _sessions.record_event("reject", email=email, sid=sid, reason=reason,
                           ip=ip, user_agent=user_agent, path=path)


def resolve_user(authorization: Optional[str], *, ip: str = "",
                 user_agent: str = "", path: str = "") -> Optional[dict]:
    """Parse a `Bearer <token>` header → {uid,email,tier}, or None.

    Accepts, in order: our own local HS256 token (password accounts /
    service use), then a Google ID token (GIS sign-in).  The legacy Firebase
    path is gone with its project.  `resolve_user_detail` is the same call
    with the reason attached — prefer it wherever the reason matters."""
    return resolve_user_detail(authorization, ip=ip, user_agent=user_agent,
                               path=path)["user"]


#: The deploy script's own calls (deploy/deploy_module.sh, run inside the API container): the live status and the
#: maintenance notice, reached DIRECTLY on loopback - never through a proxy.  routes/live.py checks the same again.
#: Stage 2 adds the compute worker's state / drain pair.  Those two are also reachable from the OTHER container of the
#: deployment (the API reads the worker's state to show it in Admin -> "Now on the site"): a request that carries the
#: deployment's internal key (roles.internal_key: an HMAC of the auth secret) passes the door as well.
_DEPLOY_LOOPBACK_PATHS = frozenset({"/api/admin/live", "/api/admin/notice", "/api/worker/state", "/api/worker/drain"})
_INTERNAL_PATHS = frozenset({"/api/worker/state", "/api/worker/drain"})


def _deploy_loopback(request: Request) -> bool:
    path = request_path(request)
    if path not in _DEPLOY_LOOPBACK_PATHS:
        return False
    host = request.client.host if request.client else ""
    if (host in ("127.0.0.1", "::1")
            and not request.headers.get("x-forwarded-for") and not request.headers.get("x-real-ip")):
        return True
    if path in _INTERNAL_PATHS:
        from motor_ai_sim import roles as _roles
        return _roles.internal_ok(request.headers)
    return False


def _idle_reason_field() -> dict:
    """``{"reason": "idle_timeout"}`` when the token of THIS request was refused for idling, else ``{}``."""
    from motor_ai_sim import session_activity as _sa
    r = _sa.current_request()
    return {"reason": "idle_timeout"} if r is not None and r.reason == "idle_timeout" else {}


def _gate_401(detail: str, need: str) -> dict:
    return {"detail": detail, "required_role": need, "your_role": "anon", **_idle_reason_field()}


class RoleGateMiddleware(BaseHTTPMiddleware):
    """Two gates, one place, in this order:

    1. THE DOOR (``PUBLIC_EXHIBIT=0``): a caller with no valid credentials gets
       401 on every /api route but health / me / the sign-in endpoints.  Off by
       default, so with the variable unset this costs one env read per request
       and nothing else changes.
    2. THE TIER TABLE (``AUTH_ENFORCE=1``): expensive or shared-store endpoints
       need the role ``required_role`` names.

    The identity is resolved AT MOST ONCE per request, whichever gate asks for
    it.  CORS preflight (OPTIONS) is never gated by either.
    """

    async def dispatch(self, request: Request, call_next):
        _authz = request.headers.get("authorization")
        path = request_path(request)
        is_agent_key = (path == "/api" or path.startswith("/api/")) and _is_agent_key_header(_authz)
        if request.method != "OPTIONS" and (is_agent_key or not _deploy_loopback(request)):
            closed = not public_exhibit() and not anonymous_allowed(path, request.method)
            need = required_role(request.method, path) if (AUTH_ENFORCE or is_agent_key) else None
            if is_agent_key or closed or need is not None:
                user = resolve_user(
                    _authz, ip=_client_ip.from_request(request),
                    user_agent=request.headers.get("user-agent", ""), path=path)
                if is_agent_key and user is None:
                    return JSONResponse(status_code=401, content=_gate_401("A valid web API agent key is required.", need or "user"))
                # The static ADMIN_API_TOKEN is a CREDENTIAL, not an anonymous
                # visitor: a headless agent presenting it is let through the
                # door and then meets the same require_admin_or_token its route
                # already carries.  With the variable unset (this workstation,
                # and the server today) this test is always False.
                if closed and user is None and not _has_service_token(_authz):
                    return JSONResponse(
                        status_code=401,
                        content=_gate_401("Sign in to use this server.", need or "user"),
                    )
                if (need == "admin" and user is not None and solve_admin_only() and is_solve_route(request.method, path)
                        and solve_exempt_account(str(user.get("email") or user.get("uid") or ""))):
                    # a MOTRES agent account (owner 2026-11-29: "главное чтобы всё считалось"): the route's tier from before the
                    # solve rule, at most engineer (an agent account is never admin; solve:admin routes such as /api/simulation/run
                    # are opened to it as an engineer)
                    old = raw_tier(request.method, path)[len(_SOLVE_TIER):]
                    need = None if old == "open" else ("engineer" if old == "admin" else old)
                elif (need == "admin" and user is not None
                        and (agent_optimise_route(request.method, path) or agent_run3d_route(request.method, path))
                        and solve_exempt_account(str(user.get("email") or user.get("uid") or ""))):
                    need = "engineer"               # an agent account running an optimisation (owner 2026-11-29) or a 3-D run (2026-12-28)
                elif (need == "admin" and user is not None
                        and agent_take_route(request.method, path, str(user.get("email") or user.get("uid") or ""),
                                             (request.headers.get("x-take-id") or "").strip())):
                    need = "engineer"               # an agent account loading its own take into its own workspace (owner 2026-12-02)
                elif need == "admin" and agent_cad_model_route(request.method, path) and cad_model_agent(user):
                    need = "engineer"               # an agent account at the stored 3-D models (owner 2026-12-28)
                if need is not None:
                    role = user["role"] if user else "anon"
                    if _ROLE_RANK.get(role, -1) < _ROLE_RANK[need]:
                        if user is not None and need == "admin" and solve_admin_only() and is_solve_route(request.method, path):
                            # SOLVE_ADMIN_ONLY: one short, translatable sentence (errors.json solve.admin_only), not the generic admin line
                            return JSONResponse(status_code=403,
                                                content={**solve_refusal_body(role), **_idle_reason_field()})
                        return JSONResponse(
                            status_code=401 if user is None else 403,
                            content={
                                "detail": (
                                    "Sign in to use this feature."
                                    if user is None
                                    else ("This feature requires an admin account." if need == "admin"
                                          else "This feature requires a simulation (engineer) account.")
                                ),
                                "required_role": need,
                                "your_role": role,
                                **_idle_reason_field(),
                            },
                        )
        return await call_next(request)


def install_role_gate(app) -> None:
    """Attach the role gate. Call BEFORE adding CORS so CORS stays outermost
    and 403/401 responses still carry CORS headers for the browser."""
    app.add_middleware(RoleGateMiddleware)


def _is_agent_key_header(authorization: Optional[str]) -> bool:
    from motor_ai_sim.agent_keys import bearer_token as _bearer_token
    token = _bearer_token(authorization)
    return bool(token and token.startswith("emk_"))


def _agent_key_id(authorization: str) -> str:
    from motor_ai_sim.agent_keys import bearer_token as _bearer_token
    token = _bearer_token(authorization)
    match = re.fullmatch(r"emk_([a-f0-9]{8})_[A-Za-z0-9_-]{1,}", token or "", flags=re.IGNORECASE)
    return match.group(1).lower() if match else ""


class WebApiKeyMiddleware:
    """Verify, rate-limit and audit each normal API request using a web key."""
    def __init__(self, app, allowed_origins=None):
        self.app = app
        self.allowed_origins = set(allowed_origins or [])

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or str(scope.get("path") or "").split("?", 1)[0] != "/api" and not str(scope.get("path") or "").startswith("/api/"):
            return await self.app(scope, receive, send)
        from starlette.datastructures import Headers
        headers = Headers(scope=scope)
        authz = headers.get("authorization", "")
        if not _is_agent_key_header(authz):
            return await self.app(scope, receive, send)

        from motor_ai_sim import agent_keys as _keys
        from motor_ai_sim.log_redaction import redact
        method = str(scope.get("method") or "")
        path = redact(str(scope.get("path") or "").split("?", 1)[0])[:512]
        kid = _agent_key_id(authz)
        client = scope.get("client") or ("", 0)
        principal = None
        try:
            detail = resolve_user_detail(authz, ip=str(client[0] or ""),
                                         user_agent=redact(headers.get("user-agent", ""))[:120],
                                         path=path)
            principal = detail.get("agent_principal")
        except Exception:  # noqa: BLE001 - auth store failures fail closed and are still audited
            detail = {"user": None, "reason": "store_unavailable"}

        async def respond(status: int, body: dict, extra_headers=()):
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            out_headers = [(b"content-type", b"application/json; charset=utf-8"),
                           (b"content-length", str(len(payload)).encode("ascii"))]
            origin = headers.get("origin", "")
            if origin and origin in self.allowed_origins:
                out_headers.extend([(b"access-control-allow-origin", origin.encode("latin-1")),
                                    (b"access-control-allow-credentials", b"true"),
                                    (b"vary", b"Origin")])
            if status == 429 and isinstance(body.get("retry_after"), int):
                out_headers.append((b"retry-after", str(body["retry_after"]).encode("ascii")))
            out_headers.extend(extra_headers)
            await send({"type": "http.response.start", "status": status, "headers": out_headers})
            await send({"type": "http.response.body", "body": payload})
            audit_id = principal.credential_id if principal is not None else kid
            _keys.audit_web_api(key_id=audit_id, principal=principal, method=method, path=path, status=status)

        if detail.get("reason") == "store_unavailable":
            await respond(503, {"detail": "Agent key authentication is temporarily unavailable."})
            return
        if principal is None:
            await respond(401, {"detail": "A valid web API agent key is required."})
            return
        allowed, retry_after = _keys.take_quota(principal.credential_id)
        if not allowed:
            await respond(429, {"detail": "Agent key request limit reached.",
                                "retry_after": retry_after})
            return

        try:
            from motor_ai_sim import users as _users
            from motor_ai_sim.regions import guard as _region_guard
            owner_record = _users._load().get(principal.email)
            if not isinstance(owner_record, dict) or owner_record.get("disabled"):
                await respond(401, {"detail": "A valid web API agent key is required."})
                return
            if not _region_guard.exempt(path):
                block = _region_guard.account_block(owner_record, method)
                if block == _region_guard.CODE:
                    region = _region_guard._misdirected(owner_record) or ""
                    await respond(_region_guard.STATUS, _region_guard.body_for(region),
                                  ((b"x-motres-region", _region_guard.RC.local_region().encode("ascii")),
                                   (b"cache-control", b"no-store")))
                    return
                if block == _region_guard.FROZEN_CODE:
                    await respond(_region_guard.FROZEN_STATUS, _region_guard.frozen_body(),
                                  ((b"cache-control", b"no-store"),))
                    return
        except Exception:  # noqa: BLE001 - a failed region check must not admit a key write
            await respond(503, {"detail": "Account region status is temporarily unavailable."})
            return

        status_seen = False
        async def audit_send(message):
            nonlocal status_seen
            if message.get("type") == "http.response.start" and not status_seen:
                status_seen = True
                _keys.audit_web_api(key_id=principal.credential_id, principal=principal, method=method,
                                    path=path, status=int(message.get("status", 500)))
            await send(message)
        try:
            await self.app(scope, receive, audit_send)
        except Exception:
            if not status_seen:
                _keys.audit_web_api(key_id=principal.credential_id, principal=principal, method=method,
                                    path=path, status=500)
            raise


def install_web_api_key_middleware(app, *, allowed_origins=None) -> None:
    """Install outside guards and the role gate; SessionContext should wrap it."""
    app.add_middleware(WebApiKeyMiddleware, allowed_origins=allowed_origins)


#: The account an MCP agent-key call acts for (set only by
#: ``use_agent_user``; ``{}`` = the local-dev admin owner with no e-mail).
import contextvars as _cv
from contextlib import contextmanager as _cm
_AGENT_USER: "_cv.ContextVar[Optional[dict]]" = _cv.ContextVar(
    "motor_ai_sim_agent_user", default=None)


@_cm
def use_agent_user(user: Optional[dict]):
    """Resolve credential-less in-process calls as `user` ({uid,email,tier})."""
    tok = _AGENT_USER.set(user)
    try:
        yield user
    finally:
        _AGENT_USER.reset(tok)


def agent_user_for(email: str) -> Optional[dict]:
    """{uid,email,tier} for an agent key's owner, or None when disabled.
    ``{}`` for the local-dev admin owner (``ADMIN_OWNER``)."""
    ident = (email or "").strip().lower()
    if not ident or ident == ADMIN_OWNER:
        return {}
    role = _registry_role(ident, fail_closed=True)
    if role in ("__disabled__", "__unavailable__"):
        return None                                         # disabled, or the registry cannot be read: never an elevated principal
    return {"uid": ident, "email": ident, "role": role}


def _is_admin_caller(authorization: Optional[str]) -> tuple[bool, Optional[dict]]:
    """(is_admin, user|None). Admin iff the signed-in account is admin-tier
    (email in ADMIN_EMAILS, or a 'role=admin' claim).

    Local/unconfigured dev — no enforcement AND no ADMIN_EMAILS configured — is
    treated as admin so the admin UI is reachable without credentials. As soon
    as ADMIN_EMAILS is set (which production must do), only those accounts are
    admin, even with AUTH_ENFORCE off — so the admin page never leaks to ordinary
    visitors."""
    user = None
    _agent = _AGENT_USER.get()
    if _agent is not None and not (isinstance(authorization, str)
                                   and authorization.strip()):
        # An MCP call acting for an agent key's owner (motor_ai_sim.mcp_app):
        # the owner's identity, resolved once, answers every in-process
        # permission question exactly as that owner's own web session would.
        user = _agent or None
    else:
        user = resolve_user(authorization)
    if (not AUTH_ENFORCE and not _ADMIN_EMAILS and not _is_agent_key_header(authorization)):
        return True, user
    return (user is not None and user.get("role") == "admin"), user


def account_info(authorization: Optional[str], *, ip: str = "",
                 user_agent: str = "") -> dict:
    """Resolve who's calling -> {uid,email,tier,isAdmin,enforced} for /api/me.

    Also reports WHY the caller is anonymous, which the frontend needs to tell
    three very different situations apart:
      * tokenPresented=False — no credentials reached us.  The browser may well
        still hold a perfectly good session (a request that raced the fetch
        interceptor, a hot-reloaded module, a proxy that dropped the header).
        Dropping the stored session here logs the user out for nothing — that
        is exactly how "the session kept dying" happened (2026-08-21).
      * authError='store_unavailable' — a token was presented and we could not
        CHECK it, because users.json / .sessions.json / .auth_secret was
        momentarily unreadable (a Windows file lock during the atomic replace,
        an antivirus hold).  Not the user's fault and NOT a logout: the client
        keeps the session and retries.  This is the case that used to masquerade
        as an expiry and is the prime suspect for the daily sign-outs.
      * tokenRejected=True — a token WAS presented and genuinely did not verify
        (expired, revoked, signature, account disabled/deleted).  `authError`
        names which.  Only this is a real logout.

    A valid token inside its last 7 days comes back with `renewedToken`: the
    same session, a fresh 30-day expiry, swapped into storage by the client.
    """
    det = resolve_user_detail(authorization, renew=True, ip=ip,
                              user_agent=user_agent, path="/api/me")
    user = det["user"]
    reason = det["reason"]
    if not AUTH_ENFORCE and not _ADMIN_EMAILS and not _is_agent_key_header(authorization):
        is_admin = True
    else:
        is_admin = user is not None and user.get("role") == "admin"
    presented = bool(det["presented"])
    # store_unavailable is OUR failure, never the client's — it must not read
    # as a rejected token, or the browser wipes a valid session over a 40 ms
    # file lock.
    rejected = presented and user is None and reason != "store_unavailable"
    out = {
        "uid": user["uid"] if user else ("local-dev" if is_admin else None),
        "email": user["email"] if user else None,
        "role": "admin" if is_admin else (user["role"] if user else "anon"),
        "isAdmin": is_admin,
        "enforced": AUTH_ENFORCE,
        "tokenPresented": presented,
        "tokenRejected": bool(rejected),
        "authError": None if reason in ("ok", "no_token") else reason,
        "sid": det["sid"] or None,
        # May this caller START a calculation?  False for a non-admin while SOLVE_ADMIN_ONLY is on: the web disables Run / Solve
        # and says why (SOLVE_REFUSAL); the server refuses the call anyway.
        "canSolve": bool(is_admin or not solve_admin_only()
                         or (user is not None and solve_exempt_account(str(user.get("email") or "")))),
    }
    # Which provider answers the in-app help chat (gemini | anthropic | none): the chat shows a notice above its input when it is
    # Gemini (free tier: Google may use the messages).  The kind only - never a key, model or override.
    try:
        from motor_ai_sim.routes import support as _support
        out["supportProvider"] = _support.effective_provider()
    except Exception:  # noqa: BLE001 - the help chat is optional; /api/me must never fail for it
        out["supportProvider"] = "none"
    # A person's account without a usable name is asked for it after sign-in (never an agent account).
    out["needsName"] = False
    out["name"] = ""
    if user is not None and user.get("email"):
        try:
            from motor_ai_sim import users as _u
            _rec = _u.get_user(user["email"])
            out["needsName"] = _u.needs_name(_rec, str(user["email"]).strip().lower())
            out["name"] = str((_rec or {}).get("name") or "")
        except Exception:                                   # noqa: BLE001
            pass
    # The motor Configure opens on for this account (admin-chosen, validated
    # against the grants by users.normalize_grants); null when none is set.
    out["defaultMotor"] = None
    if user is not None and user.get("email"):
        try:
            from motor_ai_sim import users as _users
            out["defaultMotor"] = _users.get_default_motor(user["email"])
            # A default that names a PRIVATE configuration the account holds no
            # grant for must not announce it (motor_access.may_see_config).
            dm = out["defaultMotor"]
            if isinstance(dm, dict):
                from motor_ai_sim import motor_access as _ma
                if not _ma.may_see_config(_ma.catalog_access(authorization),
                                          str(dm.get("die")), str(dm.get("config"))):
                    out["defaultMotor"] = None
        except Exception:                                   # noqa: BLE001
            out["defaultMotor"] = None
    if det.get("renewedToken"):
        out["renewedToken"] = det["renewedToken"]
    return out


# The owner string stamped on entries created by an admin (including the
# local-dev admin, who has no Firebase account and therefore no email).  Legacy
# entries — written before ownership existed — are back-filled to this, because
# the person who created them is the account that has been running this app.
ADMIN_OWNER = "admin"
# Every caller we cannot name.  Anonymous callers share this one identity: it
# protects a NAMED owner's motors from them, but it cannot tell two anonymous
# visitors apart.  Sign-in is what makes a motor yours alone.
ANON_OWNER = "anonymous"


def caller_identity(authorization: Optional[str] = None) -> dict:
    """Who is asking — `{"id": str, "is_admin": bool, "role": str}`.

    The id is the SAME dialect the stores spell in an entry's `owner` field, so
    "is this mine?" is one string comparison and not a translation step. It is
    the signed-in account's email (lower-cased, the form ADMIN_EMAILS is matched
    in), falling back to the Firebase uid for an account without one.

    Admin-ness is `_is_admin_caller`'s answer and nothing else — one definition
    of admin for the whole backend, including the local/unconfigured dev case
    where the developer IS the admin (otherwise every write on a laptop would
    have to be signed in to a Firebase project that local dev does not have).

    `tier` rides along because the identity is ALREADY resolved here and the
    job queue needs it (jobs.priority_for): re-resolving a bearer token deep
    inside a submit would mean a second verification per solve, and a queue
    class that could disagree with the tier the gate let through. It is the
    registry tier of a signed-in account, 'admin' for an admin caller (the
    local-dev one included) and 'anon' when no credentials were presented.
    """
    # A route handler called DIRECTLY (tests, internal call paths) still carries
    # FastAPI's unresolved `Header(...)` default in this slot.  Anything that is
    # not a string is "no credentials presented", never an object we probe for
    # `.lower()` — an in-process call must not raise where an HTTP one resolves.
    if not isinstance(authorization, str):
        authorization = None
    is_admin, user = _is_admin_caller(authorization)
    ident = ""
    if user:
        ident = (user.get("email") or "").strip().lower() or (user.get("uid") or "")
    if not ident:
        ident = ADMIN_OWNER if is_admin else ANON_OWNER
    role = "admin" if is_admin else str((user or {}).get("role") or "anon")
    out = {"id": ident, "is_admin": is_admin, "role": role}
    if not is_admin and user and solve_exempt_account(ident):
        out["solve_exempt"] = True          # a MOTRES agent account may start a calculation (owner 2026-11-29)
    return out


def require_admin(authorization: Optional[str] = Header(default=None)) -> dict:
    """FastAPI dependency: allow only admin callers (see _is_admin_caller).
    A non-admin gets 403, an anonymous caller 401."""
    is_admin, user = _is_admin_caller(authorization)
    if not is_admin:
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in required.")
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user or {"uid": "local-dev", "email": None, "role": "admin"}


def _has_service_token(authorization: Optional[str]) -> bool:
    """True if the request carries the configured ADMIN_API_TOKEN as a bearer."""
    if not ADMIN_API_TOKEN or not authorization:
        return False
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), ADMIN_API_TOKEN)


def require_admin_or_token(authorization: Optional[str] = Header(default=None)) -> dict:
    """Like require_admin, but ALSO accepts the static ADMIN_API_TOKEN bearer for
    headless read-only automation (the nightly tickets agent). Apply ONLY to GET
    read endpoints — mutating endpoints must keep require_admin."""
    if _has_service_token(authorization):
        return {"uid": "service-agent", "email": None, "role": "admin", "service": True}
    return require_admin(authorization)
